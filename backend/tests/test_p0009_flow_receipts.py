"""真实收货，部分检验和装卸 。"""

# ruff: noqa: F401,F811
from sqlalchemy import select
from factoryflow.domain.flows import FlowRun, FlowEvent
from test_p00051_capability_http_matrix import operator, scene, uniq, call
from test_p0007_putaway import ok, start, accept, claim, queue, stock, confirm
from test_p0009_flow_graph import node, edge
from test_p0009_flow_rules import template, designer, reviewer, post, read, retain
from test_p0007_incidents import step, WRITE, DECIDE


def run_of(db, row):
    db.expire_all()
    return db.scalar(select(FlowRun).filter_by(demand_id=row.id))


def info(c, h, row):
    return ok(
        c, h, "CAP-WEB-001", dict(warehouse_id=row.warehouse_id, demand_id=row.id)
    )["demand_queue"]["rows"][0]["flow"]


def test_partial_inspection_and_two_posts(db, scene, designer):
    d = designer("receipt")
    d.publish(template("receipt"))
    c, h, _, receipt = start(db, scene)
    ok(
        c,
        h,
        "CAP-IN-008",
        dict(
            receipt_id=receipt,
            line_no=1,
            quality_status="QUARANTINE",
            qty="6",
            command_ref=uniq("receive"),
        ),
    )
    (row,) = queue(db, receipt)
    assert info(c, h, row)["target"] == "inspected"
    old = run_of(db, row).revision_id
    d.retire()
    ok(
        c,
        h,
        "CAP-RET-005",
        dict(
            identity_id=row.identity_id,
            location_id=row.location_id,
            qty="4",
            approve=True,
            reason="合格",
            command_ref=uniq("check"),
        ),
    )
    from decimal import Decimal

    trail = ok(
        c,
        h,
        "CAP-AUD-003",
        dict(
            action="events",
            topic="inbound",
            warehouse_id=scene["wh"].id,
            owner_id=scene["ox"].id,
            verify_set=True,
        ),
    )
    assert trail["result"]["signature"]
    (change,) = [x for x in trail["rows"] if x["source"] == "quality_transition"]
    assert change["detail"]["quality"] == "AVAILABLE"
    assert sorted(
        Decimal(x["detail"]["change"])
        for x in trail["rows"]
        if x["parent_key"] == change["event_key"]
    ) == [-4, 4]
    released, pending = queue(db, receipt)
    assert info(c, h, released)["ready"] and not info(c, h, pending)["ready"]
    assert (
        call(
            c,
            h,
            "CAP-PA-004",
            dict(warehouse_id=row.warehouse_id, demand_ids=[released.id, pending.id]),
        ).status_code
        == 409
    )
    assert [r.state for r in queue(db, receipt)] == ["pending", "pending"]
    for i in range(2):
        candidates = [
            r for r in queue(db, receipt) if r.id != pending.id and r.state == "pending"
        ]
        task = claim(c, h, scene, candidates)
        confirm(c, h, scene, task, 1, 2)
        assert stock(db, scene, "bin") == i * 2
        ok(c, h, "CAP-PA-005", dict(task_id=task, command_ref=uniq("post")))
    rows = queue(db, receipt)
    assert [(r.qty, run_of(db, r).state) for r in rows] == [
        (2, "done"),
        (2, "waiting"),
        (2, "done"),
    ]
    assert {run_of(db, r).revision_id for r in rows} == {old}
    assert stock(db, scene, "bin") == 4 and stock(db, scene, "dock") == 2


def test_manual_read_and_replay(db, scene, designer):
    right = ["inbound.read", "approval.decide"]
    _, role, h2, seat = reviewer(db, scene, right)
    g = template("receipt")
    g["nodes"].append(node("check", "manual", join="all", seats=[seat], minutes=1))
    g["edges"][:1] = [edge("start", "check"), edge("check", "frozen")]
    designer("receipt").publish(g)
    c, h, _, r = start(db, scene)
    accept(c, h, r, 5)
    (row,) = queue(db, r)
    progress = info(c, h2, row)
    assert progress["state"] == "pending" and not progress["ready"]
    data = dict(
        action="handover",
        warehouse_id=row.warehouse_id,
        owner_id=scene["ox"].id,
        demand_id=row.id,
        flow_version=progress["version"],
        note="交接单与到货核实",
    )
    assert (
        call(
            c, h, "CAP-PA-004", dict(warehouse_id=row.warehouse_id, demand_ids=[row.id])
        ).status_code
        == 409
    )
    assert call(c, h, "CAP-DOC-004", data).status_code == 403
    ref = uniq("confirm")

    def act():
        return post(c, h2, "CAP-DOC-004", data, ref)

    assert act().status_code == 200
    assert act().json()["replayed"]
    assert info(c, h2, row)["ready"]
    retain(db, role, ["approval.decide"])
    assert act().status_code == 403 and read(c, h2, ref).status_code == 403
    assert claim(c, h, scene, [row])
    # Another part must not be stranded behind an unstaffed gate. The entire receipt rolls back.
    rejected = call(
        c,
        h,
        "CAP-IN-008",
        dict(receipt_id=r, line_no=1, qty="2", command_ref=uniq("late")),
    )
    assert rejected.status_code == 409
    assert stock(db, scene, "dock") == 5
    assert len(queue(db, r)) == 1


def test_case_must_match_and_close(db, scene, designer):
    designer("receipt").publish(template("receipt"))
    c, h, _, r = start(db, scene)
    ok(
        c,
        h,
        "CAP-IN-008",
        dict(
            receipt_id=r,
            line_no=1,
            quality_status="BLOCKED",
            qty="4",
            command_ref=uniq("receive"),
        ),
    )
    (row,) = queue(db, r)
    flow = info(c, h, row)
    assert flow["target"] == "investigated"
    body = dict(
        action="report",
        reference=uniq("issue"),
        stage="receiving",
        category="quality",
        location_id=row.location_id,
        identity_id=row.identity_id,
        owner_id=scene["ox"].id,
        warehouse_id=row.warehouse_id,
        qty="4",
        note="到货破损",
        evidence="现场凭证",
        demand_id=row.id,
        flow_version=flow["version"],
    )
    assert call(c, h, WRITE, dict(body, qty="3")).status_code == 409
    case = ok(c, h, WRITE, body)
    case = ok(c, h, WRITE, step(case, "investigate"))
    case = ok(c, operator(db, scene), DECIDE, step(case, "restore"))
    case = ok(c, h, WRITE, step(case, "recover"))
    assert not info(c, h, row)["ready"]
    assert ok(c, h, WRITE, step(case, "close"))["state"] == "closed"
    assert run_of(db, row).state == "done" and stock(db, scene, "dock") == 4


def test_real_crossdock_shipment_is_not_putaway(db, scene, designer):
    import test_p0008_crossdock as crossing

    designer("receipt").publish(template("receipt"))
    crossing.test_six_for_despatch_four_for_storage(db, scene)
    runs = list(db.scalars(select(FlowRun).filter_by(warehouse_id=scene["wh"].id)))
    assert len(runs) == 2 and all(r.state == "done" for r in runs)
    facts = list(
        db.scalars(
            select(FlowEvent).where(
                FlowEvent.run_id.in_([r.id for r in runs]),
                FlowEvent.action.in_(["stored", "shipped"]),
            )
        )
    )
    from decimal import Decimal

    assert sorted((e.action, Decimal(e.detail["qty"])) for e in facts) == [
        ("shipped", 6),
        ("stored", 4),
    ]
