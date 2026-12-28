"""Real HTTP contention across independent worker processes on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from decimal import Decimal
from threading import Barrier
import pytest
import httpx2 as httpx
from sqlalchemy import select
from factoryflow.audit import AuditEvent
from factoryflow.approvals import ApprovalRequest, ApiCommand
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.outbound import OutboundAllocation, OutboundLine, OutboundOrder
from factoryflow.domain.task import WarehouseTask
from p0008_live import instances
import test_p00051_capability_http_matrix as matrix
from test_p00051_capability_http_matrix import uniq, operator
from test_p00051_http_outbound import _stage
from test_p00051_http_concurrency import _scrap_setup
from test_p0007_putaway import claim, queue, confirm, stock
from test_p0007_receipt import start, accept
from test_p0007_remaining import demand, allocate


scene = matrix.scene  # register the shared PostgreSQL fixture in this opt-in suite


@pytest.fixture(scope="module")
def servers(tmp_path_factory):
    with instances(tmp_path_factory.mktemp("processes")) as urls, ExitStack() as stack:
        yield [
            stack.enter_context(httpx.Client(base_url=url, trust_env=False, timeout=20))
            for url in urls
        ]


def contend(db, clients, cap, users, bodies):
    for b in bodies:
        b["command_ref"] = uniq("race")
    refs = [b["command_ref"] for b in bodies]
    gate = Barrier(2, timeout=10)

    def fire(i):
        gate.wait()
        return clients[i].post(
            "/v1/capabilities/" + cap, headers=users[i], json=bodies[i]
        )

    db.rollback()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(fire, range(2)))
    statuses = [r.status_code for r in responses]
    print(
        cap,
        statuses,
        [r.text[:155] for r in responses if r.status_code != 200],
        flush=True,
    )
    assert statuses.count(200) == 1
    winner = statuses.index(200)
    failed = responses[1 - winner]
    if cap == "CAP-OUT-003":
        assert failed.status_code == 422
        error = failed.json()["error"]
        assert (
            error["code"] == "OUTBOUND_RULE_VIOLATION"
            and "could be pinned" in error["message"]
        )
    elif cap == "CAP-OUT-001":
        assert failed.status_code == 409, failed.text
        number = bodies[1 - winner]["payload"]["order_no"]
        assert failed.json() in (
            {"detail": "conflict"},
            {
                "error": {
                    "code": "CONFLICT",
                    "retryable": False,
                    "message": f"outbound order {number!r} already exists",
                }
            },
        )
    elif cap == "CAP-PA-005":
        assert (
            failed.status_code == 409
            and failed.json()["error"]["code"] == "TASK_STATE_INVALID"
        )
    else:
        assert (
            cap == "CAP-RET-004"
            and failed.status_code == 409
            and failed.json() == {"detail": "conflict"}
        )
    original = responses[winner].json()
    again = clients[1 - winner].post(
        "/v1/capabilities/" + cap, headers=users[winner], json=bodies[winner]
    )
    assert again.status_code == 200, again.text
    assert again.json()["replayed"] and again.json()["result"] == original["result"]
    db.expire_all()
    (cmd,) = db.scalars(select(ApiCommand).where(ApiCommand.command_ref.in_(refs)))
    assert cmd.command_ref == refs[winner] and cmd.result == original["result"]
    (audit,) = db.scalars(
        select(AuditEvent).where(
            AuditEvent.action == "capability.invoked",
            AuditEvent.entity_id == cap,
            AuditEvent.sanitized_metadata["command_ref"].astext.in_(refs),
        )
    )
    assert (
        audit.outcome == "success"
        and audit.sanitized_metadata["command_ref"] == refs[winner]
    )
    return winner, original["result"]


@pytest.mark.parametrize("round_no", range(10))
def test_real_races(servers, db, scene, round_no):
    c, who, _, receipt = start(db, scene)
    staff = [who, operator(db, scene)]
    accept(c, who, receipt, 10)
    task = claim(c, who, scene, queue(db, receipt))
    confirm(c, who, scene, task, 1, 10)
    contend(
        db,
        servers,
        "CAP-PA-005",
        staff,
        [dict(payload=dict(task_id=task, command_ref=uniq("task"))) for i in staff],
    )
    assert stock(db, scene, "bin") == 10 and stock(db, scene, "dock") == 0
    posted = db.get(WarehouseTask, task)
    assert posted.state == "posted" and posted.lines[0].posted_qty == 10
    assert [(r.state, r.qty) for r in queue(db, receipt)] == [("done", 10)]

    def balance():
        db.expire_all()
        return db.scalars(
            select(StockBalance).filter_by(
                location_id=scene["bin"].id, product_id=scene["product"].id
            )
        ).one()

    def ledger():
        return list(
            db.scalars(
                select(StockLedger.qty_change)
                .filter_by(product_id=scene["product"].id)
                .order_by(StockLedger.id)
            )
        )

    assert sorted(ledger()) == [-10, 10, 10]
    from factoryflow.domain.models import InventoryIdentity

    ident = db.get(InventoryIdentity, balance().identity_id)
    token, payload = _scrap_setup(db, c, who, scene, ident, 3)
    contend(
        db,
        servers,
        "CAP-RET-004",
        [who, who],
        [dict(payload=payload, approval_token=token) for i in staff],
    )
    approval = db.scalars(select(ApprovalRequest).filter_by(approval_id=token)).one()
    assert approval.status == "consumed" and approval.consumed_at is not None
    assert balance().on_hand == 7 and sorted(ledger()) == [-10, -3, 10, 10]
    stage = _stage(db, scene)
    keys = [demand(c, u, scene, stage, [7]) for u in staff]
    for u, key in zip(staff, keys):
        assert Decimal(allocate(c, u, key)["short"]) == 0
    winner, result = contend(
        db,
        servers,
        "CAP-OUT-003",
        staff,
        [dict(payload=dict(order_id=key, command_ref=uniq("res"))) for key in keys],
    )
    assert Decimal(result["reserved"]) == 7 and len(result["groups"]) == 1
    plans = dict(
        db.execute(
            select(OutboundLine.order_id, OutboundAllocation.reservation_group_id)
            .join(OutboundAllocation)
            .where(OutboundLine.order_id.in_(keys))
        ).all()
    )
    assert plans == {keys[winner]: result["groups"][0], keys[1 - winner]: None}
    row = balance()
    assert (row.on_hand, row.reserved, row.held) == (7, 7, 0)
    assert sorted(ledger()) == [-10, -3, 10, 10]


@pytest.mark.parametrize("round_no", range(10))
def test_one_order_number_across_workers(servers, db, scene, round_no):
    people = [operator(db, scene) for _ in servers]
    stage = _stage(db, scene)
    code = uniq("ORDER")
    product = scene["product"].id
    requests = [
        dict(
            payload=dict(
                order_no=code,
                warehouse_id=scene["wh"].id,
                owner_id=scene["ox"].id,
                staging_location_id=stage.id,
                lines=[dict(product_id=product, qty=str(qty))],
            )
        )
        for qty in (3, 7)
    ]
    winner, result = contend(db, servers, "CAP-OUT-001", people, requests)
    order = db.scalars(select(OutboundOrder).filter_by(order_no=code)).one()
    assert order.id == result["order_id"]
    assert [(line.product_id, line.qty) for line in order.lines] == [
        (product, (3, 7)[winner])
    ]
    assert not db.scalar(select(StockLedger.id).filter_by(product_id=product))
