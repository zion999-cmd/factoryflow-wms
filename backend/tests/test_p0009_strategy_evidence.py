"""策略当时版本、实际采用、原单授权和说明。"""

from sqlalchemy import select, func
from factoryflow.domain.masterdata import StrategyRun, QUALITY_STATUSES
from factoryflow.domain.task import TASK_KINDS
from factoryflow.services import definition_service as definitions
from test_p00051_capability_http_matrix import scene, http, operator, uniq  # noqa: F401
from test_p0008_route import route_data
from test_p0008_strategy import target, WRITE
from test_p0008_receipt_access import account, accepted, post, refused, retain
from test_p00054_acceptance import _receive_task
from test_p00051_http_outbound import _stocked, _stage
from test_p0007_document_review import ok


def test_registered_definitions_are_fixed():
    groups = {g.code: g for g in definitions.GROUPS}
    for name, values in [
        ("task.kind", TASK_KINDS),
        ("quality.status", QUALITY_STATUSES),
        ("order.priority", ("normal", "urgent")),
    ]:
        assert groups[name].kind == "fixed"
        assert [r.code for r in groups[name].items] == list(values)


def test_scoped_policy_history_and_actual_decisions(db, scene):  # noqa: F811
    c = http(db)
    manager = operator(db, scene, permissions=WRITE)
    user = operator(db, scene)
    _, role, viewer = account(db, scene, ["stock.read", "task.read", "outbound.read"])
    other = operator(
        db,
        scene,
        owner=scene["oy"].id,
        permissions=["stock.read", "task.read", "outbound.read"],
    )
    data = route_data(db, scene)
    area = target(scene)
    product = data["product_id"]
    sku = dict(area, product_id=product)
    _stocked(db, c, user, scene, 8)
    stage = _stage(db, scene)
    cmd, query = "CAP-RES-015", "CAP-RES-013"
    accepted(c, manager, cmd, data, uniq("route"))
    accepted(
        c,
        manager,
        cmd,
        dict(area, action="set_config", enabled=True, expected_version=0),
        uniq("weight"),
    )
    count = select(func.count()).select_from(StrategyRun).filter_by(**area)
    before = db.scalar(count)
    ok(c, manager, query, dict(sku, action="recommend", qty="1", uom="EA"))
    assert db.scalar(count) == before
    task = _receive_task(db, c, user, scene, 5)
    order_no = uniq("ALLOC")
    order = ok(
        c,
        user,
        "CAP-OUT-001",
        dict(
            area,
            order_no=order_no,
            staging_location_id=stage.id,
            lines=[dict(product_id=product, qty="3")],
        ),
    )["order_id"]
    ok(c, user, "CAP-OUT-002", dict(order_id=order, command_ref=uniq("allocate")))
    stop = dict(sku, action="set_route", enabled=False, expected_version=1)
    accepted(c, manager, cmd, stop, uniq("stop"))
    assert post(c, manager, cmd, stop, uniq("stale")).status_code == 409
    first = ok(c, manager, query, dict(sku, action="route_history", limit=1))
    assert first["total"] == 2 and not first["rows"][0]["result"]["enabled"]
    assert first["rows"][0]["basis"]["previous"]["version"] == 1
    assert ok(c, manager, query, dict(sku, action="route_history", offset=1))["rows"][
        0
    ]["result"]["enabled"]
    assert ok(c, manager, query, dict(area, action="score_history"))["total"] == 1
    events = ok(c, user, "CAP-AUD-003", dict(area, action="events", topic="strategy"))[
        "rows"
    ]
    published = {r["event_key"]: r for r in events if "发布" in r["title"]}
    uses = [r for r in events if r["title"] == "策略实际采用"]
    assert len(published) == 3 and len(uses) == 2
    for item in uses:
        assert published[item["parent_key"]]["detail"]["version"] == 1
        if item["task"]:
            assert published[item["detail"]["score_parent"]]["title"] == "评分版本发布"
    for key in ("putaway_references", "allocation_references"):
        req = dict(sku, action=key)
        ref = uniq("scope")
        assert post(c, manager, query, req, uniq("forbidden")).status_code == 403
        assert post(c, other, query, req, uniq("scope")).status_code == 404
        result = accepted(c, viewer, query, req, ref)
        assert result["total"] == 1
        (row,) = result["rows"]
        assert row["basis"]["route"]["version"] == 1
        if key == "putaway_references":
            assert (
                row["result"]["task"] == task
                and row["basis"]["scoring"]["version"] == 1
            )
            assert row["result"]["location"] == scene["bin2"].code
            assert row["state"] == "created"
        else:
            assert row["result"]["number"] == order_no and row["state"] == "allocated"
        rights = (
            ["stock.read", "outbound.read"]
            if key == "putaway_references"
            else ["stock.read"]
        )
        retain(db, role, rights)
        refused(c, viewer, query, req, ref)


def test_policy_changes_rollback_with_evidence(db, scene):  # noqa: F811
    from factoryflow.services import warehouse_route
    from factoryflow.services.locks import acquire_scope_lock

    data = route_data(db, scene)
    ids = target(scene)
    count = (
        select(func.count())
        .select_from(StrategyRun)
        .filter_by(code="route.version", **ids)
    )
    assert db.scalar(count) == 0
    with db.begin_nested() as attempt:
        acquire_scope_lock(db, ids["warehouse_id"])
        warehouse_route.configure(db, ids, "tester", data)
        db.flush()
        assert db.scalar(count) == 1
        attempt.rollback()
    assert db.scalar(count) == 0
    assert warehouse_route.view(db, ids, data["product_id"])["version"] == 0
