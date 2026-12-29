"""Real commands, role changes, and shared ledger facts."""

from test_p0007_counting_closure import world
from test_p0007_integration import link
from test_p0009_flow_rules import designer
from decimal import Decimal
from sqlalchemy import select, func
from factoryflow.domain.business_origin import BusinessOrigin
from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.models import StockLedger
from test_p00051_capability_http_matrix import scene, call, uniq, operator
from test_p0007_putaway import ok, start, accept, claim, queue, confirm
from test_p0009_flow_rules import reviewer, post, read, retain

CAP = "CAP-AUD-003"


def args(s, topic="inbound", **kw):
    return dict(
        action="events", warehouse_id=s["wh"].id, owner_id=s["ox"].id, topic=topic, **kw
    )


def test_timeline_backtrace_rebuild_and_replay(db, scene):
    c, h, key, receipt = start(db, scene)
    accept(c, h, receipt, 10)
    task = claim(c, h, scene, queue(db, receipt))
    confirm(c, h, scene, task, 1, 10)
    ref = uniq("gateway-post")
    payload = {"task_id": task, "command_ref": uniq("physical")}
    assert post(c, h, "CAP-PA-005", payload, ref).status_code == 200
    doc = db.get(InboundOrder, key).order_no
    query = args(scene, document=doc)

    def totals():
        return [
            db.scalar(select(func.count()).select_from(t))
            for t in (StockLedger, BusinessOrigin)
        ]

    before = totals()
    response = ok(c, h, CAP, query)
    rows = response["rows"]
    assert len(rows) == response["result"]["total"] and len(
        {r["event_key"] for r in rows}
    ) == len(rows)
    assert post(c, h, "CAP-PA-005", payload, ref).json()["replayed"]
    assert ok(c, h, CAP, query) == response
    assert ok(c, h, CAP, dict(query, limit=3, offset=2))["rows"] == rows[2:5]
    ids = {r["event_key"] for r in rows}
    assert all(r["parent_key"] in ids for r in rows if r["parent_key"])
    assert {
        "task_evidence",
        "warehouse_task",
        "receipt_confirmation",
        "task_execution",
        "putaway_demand",
    } <= {r["source"] for r in rows}
    moves = [r for r in rows if r["source"] == "stock_ledger"]
    assert sorted(Decimal(r["detail"]["change"]) for r in moves) == [-10, 10, 10]
    links = [r for r in moves if r["command_ref"] == ref]
    assert len(links) == 2 and all(
        r["capability_id"] == "CAP-PA-005" and r["recorded_at"] and r["my_roles"]
        for r in links
    )
    assert read(c, h, ref).status_code == 200
    for r in moves:
        data = dict(query, ledger_id=r["detail"]["ledger_id"])
        assert ok(c, h, CAP, data)["rows"] == [r]
        stock = ok(
            c, h, CAP, dict(data, topic="stock", document=r["detail"]["posting"])
        )["rows"]
        assert len(stock) == 1 and stock[0]["event_key"] == r["event_key"]
    assert totals() == before
    outsider = operator(db, scene)
    assert all(
        not r["my_roles"] and not r["command_ref"]
        for r in ok(c, outsider, CAP, query)["rows"]
    )
    assert read(c, outsider, ref).status_code == 404


def test_scoped_receipt_and_revocation(db, scene):
    c, h, key, receipt = start(db, scene)
    accept(c, h, receipt, 4)
    _, role, reader, _ = reviewer(
        db, scene, {"stock.read", "inbound.read", "task.read"}
    )
    ref = uniq("audit")
    data = args(scene, document=db.get(InboundOrder, key).order_no)
    assert post(c, reader, CAP, data, ref).status_code == 200
    assert read(c, reader, ref).status_code == 200
    other = operator(db, scene, owner=scene["oy"].id)
    assert call(c, other, CAP, data).status_code == 404
    assert (
        ok(c, other, CAP, dict(data, owner_id=scene["oy"].id))["result"]["total"] == 0
    )
    retain(db, role, ["stock.read", "task.read"])
    assert call(c, reader, CAP, data).status_code == 403
    assert read(c, reader, ref).status_code == 403
    assert post(c, reader, CAP, data, ref).status_code == 403
    assert ok(c, reader, CAP, args(scene, "stock"))["rows"]
    assert call(c, h, CAP, dict(data, since="2026-02-02")).status_code == 422


def test_reissue_same_material(db, scene):
    from test_p0007_production_execution import Run

    run = Run(db, scene)
    first = run.prepare(7)
    sent = run.step("deliver", 7, **first, destination=run.target.code)
    run.step("handover", 7, **first)
    run.step("consume", 4, **first)
    run.step("return", 3, destination=run.origin.code, note="回库复用", **first)
    second = run.prepare(6)
    run.step("deliver", 6, **second, destination=run.target.code)
    data = args(scene, "production", document=sent["order_no"])
    rows = ok(run.client, run.auth, CAP, data)["rows"]
    entries = {r["event_key"]: r for r in rows if r["source"] == "production_event"}
    moves = [r for r in rows if r["source"] == "stock_ledger"]
    assert len(entries) == 7
    assert sorted(Decimal(m["detail"]["change"]) for m in moves) == [
        -7,
        -6,
        -4,
        -3,
        3,
        6,
        7,
    ]
    assert all(entries[m["parent_key"]]["task"] == m["task"] for m in moves)
    assert (
        len([m for m in moves if entries[m["parent_key"]]["title"] == "生产退料"]) == 2
    )


def test_depalletised_pick_reload_dispatch(db, scene):
    from test_p0007_depallet_pack_chain import depalletised, open_box, pack, draft
    from factoryflow.domain.outbound import OutboundOrder

    c, h, _, _, key, b = depalletised(db, scene)
    code, box = open_box(db, scene, c, h)
    first = ok(c, h, "CAP-OUT-012", pack(code, key, b.id, 20))
    ok(c, h, "CAP-OUT-012", pack(code, key, first["binding_id"], 20, unload=True))
    again = ok(c, h, "CAP-OUT-012", pack(code, key, first["binding_id"], 20))
    ok(c, h, "CAP-OUT-012", {"action": "seal", "code": code})
    ship = ok(c, h, "CAP-WEB-010", draft(key, again["binding_id"], 20))["shipment_id"]
    ok(c, h, "CAP-OUT-012", dict(action="link_shipment", code=code, shipment_id=ship))
    ok(c, h, "CAP-OUT-005", dict(shipment_id=ship))
    data = args(scene, "outbound", document=db.get(OutboundOrder, key).order_no)
    rows = ok(c, h, CAP, data)["rows"]
    assert len({x["event_key"] for x in rows}) == len(rows)
    assert len([x for x in rows if x["source"] == "staging_pack_event"]) == 3
    moves = [r for r in rows if r["source"] == "stock_ledger"]
    assert len(moves) == 9 and sum(Decimal(m["detail"]["change"]) for m in moves) == -20
    assert len([m for m in moves if m["detail"]["movement"] == "pick"]) == 2
    subset = ok(c, h, CAP, dict(data, hu=box.code))["rows"]
    assert any(r["detail"].get("movement") == "shipment" for r in subset)


def test_scope_first_incident_repack(db, scene):
    from test_p0007_incident_repack import (
        setup,
        decide,
        box,
        execute,
        PACK,
        step,
        WRITE,
    )

    c, h, body = setup(db, scene)
    lead = operator(db, scene)
    case = decide(c, h, lead, body)
    target = box(db, scene)
    current = ok(c, h, PACK, execute(case, target, scene))
    ok(c, h, WRITE, step(current, "close"))
    data = args(scene, "incident", document=body["reference"])
    who = operator(db, scene, permissions={"stock.read", "incident.read"})
    rows = ok(c, who, CAP, data)["rows"]
    assert {"独立判定换装", "实际换装", "异常结案"} <= {r["title"] for r in rows}
    signed = next(r for r in rows if r["title"] == "独立判定换装")
    action = next(r for r in rows if r["title"] == "实际换装")
    assert (
        signed["actor"] != action["actor"]
        and action["parent_key"] == signed["event_key"]
    )
    moves = [r for r in rows if r["source"] == "stock_ledger"]
    assert sorted(Decimal(r["detail"]["change"]) for r in moves) == [-4, 4]
    assert all(r["parent_key"] == action["event_key"] for r in moves)


def test_authority_and_revision_evidence(db, scene):
    from test_p0007_demand_authority import pair, register, entry, send, handle

    a, b = pair(db, scene)
    c, h = a[:2]
    register(a, entry(a[4]))
    register(b, entry(b[4], role="reference"))
    for route in (b, a):
        msg = route[4]
        send(route, msg)
        assert send(route, msg)["duplicate"]
        handle(route, msg)
    rows = ok(c, h, CAP, args(scene, "releases_production", term="000008"))["rows"]
    from test_p0008_receipt_access import account, accepted, refused

    _, role, reader = account(
        db, scene, {"stock.read", "integration.read", "production.read"}
    )
    assert call(c, reader, CAP, args(scene, "releases_production")).status_code == 403
    assert call(c, reader, CAP, args(scene, "messages_supply")).status_code == 403
    data = args(scene, "messages_production")
    ref = uniq("channel")
    visible = accepted(c, reader, CAP, data, ref)
    assert len(visible["rows"]) == 4
    assert not any(x["source"] == "integration_release" for x in visible["rows"])
    retain(db, role, ["integration.read", "stock.read"])
    refused(c, reader, CAP, data, ref, 403)
    feeds = [x for x in rows if x["source"] == "integration_inbox"]
    assert len(feeds) == 2 and len({x["chain"] for x in feeds}) == 1
    assert {(x["detail"]["authority"], x["detail"]["current"]) for x in feeds} == {
        ("authority", "executed"),
        ("reference", "rejected"),
    }
    for x in feeds:
        (version,) = ok(
            c, h, CAP, args(scene, "releases_production", event_key=x["parent_key"])
        )["rows"]
        assert version["detail"]["version"] == x["detail"]["version"]
        (event,) = ok(
            c, h, CAP, args(scene, "releases_production", parent_key=x["event_key"])
        )["rows"]
        assert event["detail"]["result"] == x["detail"]["current"]


def test_late_master_document_continues(db, scene, link):
    from datetime import datetime, timedelta, timezone
    from test_p0007_document_review import inbound
    from test_p0007_integration import publish, send, handle

    c, h, _, key, msg, _ = link
    key.update(kind="supply")
    order = inbound(scene, dispatch=True)
    msg.update(
        type="supply",
        data=dict(
            expected_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            inbound_ref=order["order_no"],
            lines=[
                dict(
                    material=scene["product"].sku,
                    unit="EA",
                    inbound_line="01",
                    expected_qty="6",
                    line_ref="07",
                )
            ],
        ),
    )
    publish(c, h, key, msg)
    send(link, msg)
    assert handle(link, msg)["state"] == "failed"
    ok(c, h, "CAP-IN-006", order)
    assert handle(link, msg, 2)["state"] == "executed"
    rows = ok(c, h, CAP, args(scene, "messages_supply", document=msg["external_ref"]))[
        "rows"
    ]
    (origin,) = [r for r in rows if r["source"] == "integration_inbox"]
    outcomes = sorted(
        (r["detail"]["version"], r["detail"]["result"])
        for r in rows
        if r["parent_key"] == origin["event_key"]
    )
    assert outcomes == [(2, "failed"), (3, "executed")]


def test_approval_to_count_ledger(db, world, designer):
    import test_p0009_flow_runtime as flows

    flows.approved_count(db, world, designer)
    c = flows.counting.http(db)
    reader, _ = flows.counting._staff(
        db, world, "observer", ["stock.read", "count.read", "approval.read"]
    )
    rows = ok(c, reader, CAP, args(world, "counting"))["rows"]
    index = {r["event_key"]: r for r in rows}
    (led,) = [r for r in rows if r["source"] == "stock_ledger"]
    assert Decimal(led["detail"]["change"]) == -3
    chain = []
    while led:
        chain.append(led["title"])
        led = index.get(led["parent_key"])
    assert chain == [
        "库存过账",
        "批准调整",
        "复核差异",
        "盘点差异",
        "实盘记录",
        "盘点计划",
    ]
    approvals = ok(c, reader, CAP, args(world, "approval"))["rows"]
    assert {"提交审批", "审批决定", "使用批准凭证", "流程办理"} <= {
        r["title"] for r in approvals
    }
    assert any(
        r["detail"].get("step") == "notify" and r["detail"]["version"]
        for r in approvals
    )


def test_revoked_delegation_no_inherited_history(db, scene):
    from factoryflow import identity
    from test_p00051_third_review import _delegated_agent
    from test_p0008_receipt_access import account, accepted, refused

    c, h, _, receipt = start(db, scene)
    accept(c, h, receipt, 5)
    rights = {"copilot.use", "inbound.read", "task.read", "stock.read"}
    human, _, user = account(db, scene, rights)
    agent, delegated = _delegated_agent(db, scene, user_code=human, permissions=rights)
    query = args(scene)
    ref = uniq("delegated")
    timeline = accepted(c, delegated, CAP, query, ref)
    assert timeline["rows"] and not any(x["command_ref"] for x in timeline["rows"])
    refused(c, user, CAP, query, ref, 404)
    identity.revoke_delegation(db, agent_code=agent, delegator_code=human)
    db.commit()
    refused(c, delegated, CAP, query, ref, 401)


def test_outer_rollback_no_false_origin_or_receipt(db, scene, monkeypatch):
    from factoryflow.api import capability_api
    from factoryflow.errors import ConflictError

    c, h, _, receipt = start(db, scene)
    query = args(scene, verify_set=True)
    original = ok(c, h, CAP, query)
    previous = db.scalar(select(func.count()).select_from(BusinessOrigin))
    ref = uniq("warehouse")
    data = dict(receipt_id=receipt, line_no=1, qty="3", command_ref=uniq("physical"))
    written = []

    def fail(session, **kwargs):
        session.flush()
        written.append(session.scalar(select(func.count()).select_from(BusinessOrigin)))
        raise ConflictError("核验同事务失败")

    with monkeypatch.context() as patch:
        patch.setattr(capability_api, "audit_business", fail)
        assert post(c, h, "CAP-IN-008", data, ref).status_code == 409
    assert written and written[0] > previous
    assert db.scalar(select(func.count()).select_from(BusinessOrigin)) == previous
    assert ok(c, h, CAP, query) == original and read(c, h, ref).status_code == 404
    assert post(c, h, "CAP-IN-008", data, ref).status_code == 200
    again = ok(c, h, CAP, query)
    assert again["result"]["signature"] != original["result"]["signature"]
    (l,) = [x for x in again["rows"] if x["source"] == "stock_ledger"]
    assert Decimal(l["detail"]["change"]) == 3 and l["command_ref"] == ref


def drum_roundtrip(db, scene):
    from factoryflow.services import hu_service
    from test_p0007_production_execution import Run

    drum = hu_service.create_hu(
        db, code=uniq("DRUM"), owner_id=scene["ox"].id, warehouse_id=scene["wh"].id
    )
    db.commit()
    c, h, _, receipt = start(db, scene)
    ok(
        c,
        h,
        "CAP-IN-008",
        dict(
            receipt_id=receipt,
            line_no=1,
            qty="10",
            command_ref=uniq("drum"),
            hu_allocations=[dict(hu_id=drum.id, qty="10")],
        ),
    )
    key = claim(c, h, scene, queue(db, receipt))
    ok(c, h, "CAP-TASK-008", dict(task_id=key, assignee="clerk"))
    confirm(c, h, scene, key, 1, 10)
    ok(c, h, "CAP-PA-005", dict(task_id=key))
    run = Run(db, scene, stocked=False)
    first = run.prepare(10)
    run.step("deliver", 10, **first, destination=run.target.code)
    run.step("handover", 10, **first)
    run.step("consume", 4, **first)
    run.step("return", 6, destination=run.origin.code, note="原桶余量", **first)
    db.expire_all()
    assert drum.location_id == run.origin.id
    second = run.prepare(6)
    run.step("deliver", 6, **second, destination=run.target.code)
    db.expire_all()
    assert drum.location_id == run.target.id
    return c, h, drum


def test_same_drum_partial_consumption_and_return(db, scene):
    c, h, drum = drum_roundtrip(db, scene)
    all_rows = ok(c, h, CAP, args(scene, "stock", hu=drum.code))["rows"]
    ledger = {r["event_key"] for r in all_rows if r["source"] == "stock_ledger"}
    assert len(ledger) == 10
    links = []
    for topic in ("inbound", "production"):
        rows = ok(c, h, CAP, args(scene, topic, hu=drum.code))["rows"]
        links.extend(x for x in rows if x["source"] == "stock_ledger")
    assert len(links) == 10 and {r["event_key"] for r in links} == ledger
    assert sum(Decimal(r["detail"]["change"]) for r in links) == 6
    assert len({r["identity_id"] for r in links}) == 1
