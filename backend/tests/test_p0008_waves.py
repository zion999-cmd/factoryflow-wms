"""波次按业务事实接续。"""

from sqlalchemy import select
from factoryflow.domain.masterdata import Wave
from factoryflow.domain.models import StockBalance
from factoryflow.domain.outbound import OutboundAllocation, OutboundOrder
from test_p00051_capability_http_matrix import scene, operator, http, uniq, call
from test_p00051_http_outbound import _stocked
from test_p00054_ops import _order, _stage
from test_p0008_strategy import target

KEY = "CAP-OUT-014"


def send(c, auth, action, w=None, ref=None, **values):
    if w:
        values["wave_id"] = w
    return c.post(
        "/v1/capabilities/" + KEY,
        headers=auth,
        json=dict(payload=dict(action=action, **values), command_ref=ref or uniq("wv")),
    )


def ok(c, auth, action, w=None, **values):
    r = send(c, auth, action, w, **values)
    assert r.status_code == 200, r.text
    return r.json()["result"]


def attached(db, scene):
    c = http(db)
    a = operator(db, scene)
    _stocked(db, c, a, scene, 20)
    st = _stage(db, scene)
    oid = _order(db, c, a, scene, 5, st)
    w = ok(c, a, "create", wave_no=uniq("wave"), **target(scene))["wave"]["id"]
    ok(c, a, "add_orders", w, order_ids=[oid])
    return c, a, st.id, oid, w


def reserved(db, scene):
    db.expire_all()
    return db.scalar(
        select(StockBalance.reserved).filter_by(location_id=scene["bin"].id)
    )


def test_order_ready_for_next_shift(db, scene):
    c, a, stage, oid, w = attached(db, scene)
    ok(c, a, "release", w, staging_location_id=stage)
    assert reserved(db, scene) == 5
    ok(c, a, "cancel", w, reason="下班改组")
    assert reserved(db, scene) == 0
    order = db.get(OutboundOrder, oid)
    assert order.lines[0].allocated_qty == 0
    assert order.state == "open"
    assert (
        db.scalar(
            select(OutboundAllocation.state).filter_by(order_line_id=order.lines[0].id)
        )
        == "released"
    )
    another = ok(
        c, a, "auto_group", wave_no=uniq("next"), params={"limit": 1}, **target(scene)
    )
    assert another["released"] == [oid]
    ok(c, a, "release", another["wave"]["id"], staging_location_id=stage)
    assert reserved(db, scene) == 5


def test_terminal_wave_is_immutable(db, scene):
    c, a, stage, oid, w = attached(db, scene)
    ok(c, a, "cancel", w, reason="撤销编组")
    assert send(c, a, "add_orders", w, order_ids=[oid]).status_code == 409


def test_membership_must_be_in_scope(db, scene):
    c, a, stage, oid, w = attached(db, scene)
    other = operator(db, scene, owner=scene["oy"].id)
    assert send(c, other, "history", w).status_code == 404
    assert send(c, other, "release", w, staging_location_id=stage).status_code == 404
    assert reserved(db, scene) == 0


def test_planning_alone_does_not_authorize_reservation(db, scene):
    c, a, stage, oid, w = attached(db, scene)
    clerk = operator(db, scene, permissions=["outbound.write", "outbound.read"])
    assert send(c, clerk, "release", w, staging_location_id=stage).status_code == 403
    assert reserved(db, scene) == 0
    assert db.get(Wave, w).state == "draft"


def detail(c, a, **data):
    return call(c, a, "CAP-OUT-022", data)


def test_zone_consolidation_still_unwinds_both_orders(db, scene):
    from factoryflow.domain.models import Location

    c, a, stage, oid, w = attached(db, scene)
    second = _order(db, c, a, scene, 4, db.get(Location, stage))
    auto = ok(
        c, a, "auto_group", wave_no="A" * 64, params={"limit": 1}, **target(scene)
    )
    assert auto["released"] == [second]
    old = auto["wave"]["id"]
    ok(c, a, "remove_order", old, order_id=second)
    assert send(c, a, "add_orders", old, order_ids=[second]).status_code == 409
    ok(c, a, "add_orders", w, order_ids=[second])
    ok(c, a, "release", w, staging_location_id=stage)
    assert reserved(db, scene) == 9
    split = ok(c, a, "generate_zone_tasks", w)
    assert len(split["tasks"]) == 1
    page = detail(c, a, **target(scene), wave_id=w).json()["result"]["rows"][0]
    assert {row["order_id"] for row in page["zones"]} == {oid, second}
    assert len(page["progress"]["tasks"]) == 3
    assert len(ok(c, a, "cancel", w, reason="夜班重新安排")["released_groups"]) == 2
    assert reserved(db, scene) == 0
    assert [db.get(OutboundOrder, key).state for key in [oid, second]] == [
        "open",
        "open",
    ]
    after = detail(c, a, **target(scene), wave_id=w).json()["result"]["rows"][0]
    assert not after["progress"]["complete"] and after["progress"]["progress"] == 0
    assert detail(c, a, **target(scene), search="A" * 64).json()["result"]["total"] == 1
    assert (
        detail(c, a, **target(scene), search="%", limit=1).json()["result"]["total"]
        == 0
    )


def test_replay_and_scope(db, scene):
    from factoryflow.approvals import ApiCommand
    from factoryflow.identity import (
        AppRole,
        AppPrincipalRole,
        AppPrincipal,
        replace_role_permissions,
    )
    from factoryflow.services.wave_access import required

    c, a, stage, oid, w = attached(db, scene)
    other = operator(db, scene, owner=scene["oy"].id)
    wh = scene["wh"].id
    assert detail(c, other, warehouse_id=wh).json()["result"] == {
        "rows": [],
        "total": 0,
    }
    assert detail(c, other, warehouse_id=wh, wave_id=w).status_code == 404
    planner = operator(db, scene, permissions=required("release"))
    ref = uniq("r")

    def execute():
        return send(c, planner, "release", w, ref, staging_location_id=stage)

    assert execute().status_code == 200
    assert execute().json()["replayed"]
    row = db.scalar(select(ApiCommand).filter_by(command_ref=ref))
    assert (row.warehouse_id, row.owner_id) == (wh, scene["ox"].id)
    assert set(row.required_permissions) == required("release")
    role = db.scalar(
        select(AppRole)
        .join(AppPrincipalRole)
        .join(AppPrincipal)
        .where(AppPrincipal.code == row.principal_id)
    )
    replace_role_permissions(
        db,
        code=role.code,
        permissions=required("release") - {"task.write"},
        expected_version=role.version,
    )
    db.commit()
    assert execute().status_code == 403
    assert reserved(db, scene) == 5


def test_late_cancel_rollback(db, scene, monkeypatch):
    from factoryflow.services import reservation_service
    from factoryflow.errors import ConflictError

    c, a, stage, oid, w = attached(db, scene)
    ok(c, a, "release", w, staging_location_id=stage)
    original = reservation_service.release

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise ConflictError("验证释放后回滚")

    with monkeypatch.context() as m:
        m.setattr(reservation_service, "release", fail)
        result = send(c, a, "cancel", w)
        assert result.status_code == 409 and "验证释放后回滚" in result.text
    assert reserved(db, scene) == 5
    assert db.get(Wave, w).state == "picking"
    assert db.get(OutboundOrder, oid).lines[0].allocated_qty == 5
    assert len(ok(c, a, "cancel", w)["cancelled_tasks"]) == 1
    assert reserved(db, scene) == 0


def test_only_one_release_under_contention(engine, db, scene, monkeypatch):
    from test_p0007_review_concurrency import _start, _pid_of
    from factoryflow.services import outbound_service
    import threading
    from time import monotonic
    from sqlalchemy import text

    c, a, stage, oid, w = attached(db, scene)
    entered, release = threading.Event(), threading.Event()
    holder = []
    original = outbound_service.create_pick_task

    def pause(session, **kwargs):
        result = original(session, **kwargs)
        holder.append(_pid_of(session))
        entered.set()
        assert release.wait(30)
        return result

    monkeypatch.setattr(outbound_service, "create_pick_task", pause)

    def execute(client):
        return send(client, a, "release", w, staging_location_id=stage)

    worker, first = _start(lambda: execute(c))
    try:
        assert entered.wait(15), first
        other, second = _start(lambda: execute(http(db)))
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(
                text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() and wait_event_type='Lock' and :holder=any(pg_blocking_pids(pid)))"
                ),
                dict(holder=holder[0]),
            ):
                observer.rollback()
                assert monotonic() < deadline, second
    finally:
        release.set()
    for thread, res, code in [(worker, first, 200), (other, second, 409)]:
        thread.join(timeout=20)
        assert res.get("result") == "ok", res
        assert res["value"].status_code == code, res["value"].text
    assert len(holder) == 1 and reserved(db, scene) == 5
    assert len(ok(c, a, "progress", w)["progress"]["tasks"]) == 1


def test_previous_release_can_use_only_proven_receipt(db, scene):
    from factoryflow.domain.task import WarehouseTask

    c, a, stage, oid, w = attached(db, scene)
    release = ok(c, a, "release", w, staging_location_id=stage)
    work = db.get(WarehouseTask, release["released"][0]["task_id"])
    work.params = None  # historical task had no release tag
    db.commit()
    page = detail(c, a, **target(scene), wave_id=w).json()["result"]["rows"][0]
    assert page["progress"]["tasks"][0]["id"] == work.id
    assert not page["progress"]["attribution_unknown"]
    ok(c, a, "cancel", w)
    assert reserved(db, scene) == 0


def test_old_unproven_dispatch_and_unrelated_work(db, scene):
    from factoryflow.domain.task import WarehouseTask

    c, a, stage, oid, w = attached(db, scene)
    result = call(
        c, a, KEY, dict(action="release", wave_id=w, staging_location_id=stage)
    ).json()["result"]
    work = db.get(WarehouseTask, result["released"][0]["task_id"])
    work.params = None
    db.commit()
    page = detail(c, a, **target(scene), wave_id=w).json()["result"]["rows"][0]
    assert page["progress"]["attribution_unknown"]
    assert send(c, a, "cancel", w).status_code == 409
    assert reserved(db, scene) == 5
    assert work.state == "created"


def test_draft_never_cancels_a_separate_pick(db, scene):
    from factoryflow.services import outbound_service

    c, a, stage, oid, w = attached(db, scene)
    outbound_service.allocate_order(db, order_id=oid, command_ref=uniq("plan"))
    outbound_service.reserve_order(db, order_id=oid, command_ref=uniq("reserve"))
    pick = outbound_service.create_pick_task(
        db, order_id=oid, staging_location_id=stage
    )
    db.commit()
    assert send(c, a, "release", w, staging_location_id=stage).status_code == 409
    assert ok(c, a, "cancel", w)["released_groups"] == []
    assert reserved(db, scene) == 5
    assert pick.state == "created"
