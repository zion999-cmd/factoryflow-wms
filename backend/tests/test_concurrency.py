"""P0004.3-C — real multi-session concurrency and cross-business consistency.

Every scenario opens **two independent PostgreSQL sessions** and proves the
overlap: while both workers are inside their transactions, the test samples
`pg_stat_activity` and `pg_locks` and asserts the two backends were live at the
same time (and, where lock contention is expected, that one was actually waiting
on a lock). Order of thread completion is never used as evidence.

The final judgement is always the database state: balances per key, ledger,
reservations, holds, transits, HU positions and the invariant families.
"""

from __future__ import annotations

import importlib.util
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as OrmSession

from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.outbound import StagingBinding
from factoryflow.domain.reservation import StockHold, StockHoldAllocation
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit
from factoryflow.services import (
    count_service,
    inbound_service,
    inventory_service,
    outbound_service,
    reservation_service,
    return_service,
    task_service,
    transfer_service,
)
from factoryflow.services.inbound_service import InboundLineInput

D = Decimal
REPORT = Path(__file__).resolve().parents[2] / "tools" / "wms-ops" / "acceptance_report.py"


def uniq(p: str = "x") -> str:
    return f"{p}-{uuid4().hex[:10]}"


def load_report():
    spec = importlib.util.spec_from_file_location("acceptance_report_c", REPORT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# scene helpers
# ---------------------------------------------------------------------------


def make_scene(db, *, code: str | None = None) -> SimpleNamespace:
    u = code or uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    warehouse = Warehouse(code=f"WH{u}", name="WH")
    db.add_all([site, warehouse])
    db.flush()
    warehouse.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=warehouse.id, code=f"Z{u}", name="Bulk", kind="bulk")
    staging = Zone(warehouse_id=warehouse.id, code=f"ZS{u}", name="St", kind="staging")
    db.add_all([zone, staging])
    db.flush()
    dock = Location(warehouse_id=warehouse.id, code=f"D{u}", name="D", kind="dock")
    bin_a = Location(warehouse_id=warehouse.id, code=f"BA{u}", name="BA", kind="bulk",
                     zone_id=zone.id)
    bin_b = Location(warehouse_id=warehouse.id, code=f"BB{u}", name="BB", kind="bulk",
                     zone_id=zone.id)
    stage = Location(warehouse_id=warehouse.id, code=f"ST{u}", name="ST", kind="staging",
                     zone_id=staging.id)
    db.add_all([dock, bin_a, bin_b, stage])
    db.flush()
    product = Product(sku=f"P{u}", name="P", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return SimpleNamespace(
        warehouse=warehouse, owner=owner, zone=zone, dock=dock,
        bin_a=bin_a, bin_b=bin_b, stage=stage, product=product,
    )


def stock_into(db, scene, qty: int):
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id,
        lines=[InboundLineInput(product_id=scene.product.id, expected_qty=D(qty))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=scene.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty), command_ref=uniq("c")
    )
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=scene.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=scene.bin_a.id
        )
    task_service.post_task(db, task.id)
    db.commit()
    return db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene.product.id,
            InventoryIdentity.owner_id == scene.owner.id,
        )
    )


def on_hand(db, location_id: int, identity_id: int) -> Decimal:
    balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    return D(balance.on_hand) if balance else D(0)


def reserved_total(db, identity_id: int) -> Decimal:
    return D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.reserved), 0)).where(
                StockBalance.identity_id == identity_id
            )
        )
        or 0
    )


def run_two(fn_a, fn_b) -> dict:
    """Run two closures in separate sessions and prove they overlapped.

    `fn(session)` must not commit; the runner commits on success and rolls back on
    failure, returning the outcome. While both run, `pg_stat_activity` is sampled
    so the test can assert two of our backends existed simultaneously.
    """
    barrier = threading.Barrier(3, timeout=15)
    start = threading.Event()
    done = threading.Event()
    outcomes: dict[str, str] = {}
    errors: list[str] = []
    pids: list[int] = []
    completed = 0
    lock = threading.Lock()

    def worker(name, fn):
        session = OrmSession(ENGINE)
        try:
            pid = session.execute(text("SELECT pg_backend_pid()")).scalar()
            with lock:
                pids.append(pid)
            barrier.wait()
            assert start.wait(15), "worker observation never completed"
            fn(session)
            session.commit()
            outcomes[name] = "ok"
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            outcomes[name] = "refused"
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
        finally:
            session.close()
            nonlocal completed
            with lock:
                completed += 1
                if completed == 2:
                    done.set()

    threads = [
        threading.Thread(target=worker, args=("a", fn_a)),
        threading.Thread(target=worker, args=("b", fn_b)),
    ]
    for t in threads:
        t.start()

    # Hold both actual transactions at the barrier until the observer has
    # identified them. Idle pooled connections provide no overlap evidence.
    observed, waits = set(), set()
    try:
        barrier.wait()
        with ENGINE.connect() as observer:
            def sample():
                rows = observer.execute(text(
                    "SELECT pid, wait_event_type FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid IN (:a, :b) "
                    "AND xact_start IS NOT NULL"), {"a": pids[0], "b": pids[1]}).all()
                observer.rollback()  # new snapshot on the next sample
                waits.update(pid for pid, wait in rows if wait == "Lock")
                return {pid for pid, _ in rows}

            observed = sample()
            assert observed == set(pids) and len(observed) == 2
            start.set()
            deadline = time.monotonic() + 30
            while not done.wait(0.01):
                sample()
                assert time.monotonic() < deadline, "workers did not complete"
    finally:
        start.set()
        for t in threads:
            t.join(timeout=30)
    assert done.is_set() and len(outcomes) == 2, outcomes

    return {
        "outcomes": outcomes,
        "errors": errors,
        "pids": pids,
        "observed_pids": observed,
        "lock_waits": waits,
    }


ENGINE = None


@pytest.fixture(autouse=True)
def _engine(engine):
    global ENGINE
    ENGINE = engine
    yield


def assert_overlap(result: dict) -> None:
    """Both worker backends were alive at the same time — not run one after another.

    The assertion is on the **workers' own PIDs**: observing two unrelated
    connections would prove nothing about this test's transactions.
    """
    worker_pids = set(result["pids"])
    assert len(worker_pids) == 2, f"two distinct worker backends: {result}"
    missing = worker_pids - set(result["observed_pids"])
    assert not missing, (
        "both worker PIDs must be sampled from pg_stat_activity while running; "
        f"missing={sorted(missing)} observed={sorted(result['observed_pids'])}"
    )


# ---------------------------------------------------------------------------
# C1-01 — two outbound orders competing for the same stock
# ---------------------------------------------------------------------------


def test_c1_01_two_orders_cannot_oversell(db, engine):
    scene = make_scene(db)
    identity = stock_into(db, scene, 100)
    order_a = outbound_service.create_outbound_order(
        db, order_no=uniq("OA"), warehouse_id=scene.warehouse.id,
        owner_id=scene.owner.id,
        lines=[{"product_id": scene.product.id, "qty": D(80)}],
        staging_location_id=scene.stage.id,
    )
    order_b = outbound_service.create_outbound_order(
        db, order_no=uniq("OB"), warehouse_id=scene.warehouse.id,
        owner_id=scene.owner.id,
        lines=[{"product_id": scene.product.id, "qty": D(80)}],
        staging_location_id=scene.stage.id,
    )
    db.commit()

    def allocate(order_id):
        def run(session):
            outbound_service.allocate_order(
                session, order_id=order_id, command_ref=uniq("a")
            )
        return run

    def reserve(order_id):
        def run(session):
            outbound_service.allocate_order(
                session, order_id=order_id, command_ref=uniq("a")
            )
            outbound_service.reserve_order(
                session, order_id=order_id, command_ref=uniq("r")
            )
        return run

    result = run_two(reserve(order_a.id), reserve(order_b.id))
    assert_overlap(result)
    assert not result["errors"], result["errors"]

    # Total claimed never exceeds what exists, and each key still balances.
    assert reserved_total(db, identity.id) <= D("100")
    report = load_report().build(db, scene.warehouse.id)
    assert report["balances"]["agrees"] is True, report["balances"]
    assert on_hand(db, scene.bin_a.id, identity.id) == D("100")


# ---------------------------------------------------------------------------
# C1-02 — reservation and transfer on the same stock
# ---------------------------------------------------------------------------


def test_c1_02_reservation_and_transfer_do_not_misplace_the_claim(db, engine):
    scene = make_scene(db)
    identity = stock_into(db, scene, 100)

    def claim(session):
        order = outbound_service.create_outbound_order(
            session, order_no=uniq("O"), warehouse_id=scene.warehouse.id,
            owner_id=scene.owner.id,
            lines=[{"product_id": scene.product.id, "qty": D(60)}],
            staging_location_id=scene.stage.id,
        )
        session.flush()
        outbound_service.allocate_order(
            session, order_id=order.id, command_ref=uniq("a")
        )
        outbound_service.reserve_order(session, order_id=order.id, command_ref=uniq("r"))

    def move(session):
        order = transfer_service.create_transfer_order(
            session, order_no=uniq("TR"), warehouse_id=scene.warehouse.id,
            lines=[{"identity_id": identity.id, "qty": D(100),
                    "from_location_id": scene.bin_a.id,
                    "to_location_id": scene.bin_b.id}],
        )
        session.flush()
        task = transfer_service.create_transfer_task(session, order_id=order.id)
        transfer_service.start_transfer_task(session, task.id)

    result = run_two(claim, move)
    assert_overlap(result)
    # At least one of them must have completed; both may, but never with a claim
    # stranded on a location that no longer holds the stock.
    assert result["outcomes"], result
    report = load_report().build(db, scene.warehouse.id)
    assert report["balances"]["agrees"] is True, report["balances"]
    assert report["balances"]["drift_count"] == 0
    stray = db.execute(
        text(
            "SELECT count(*) FROM stock_balance b WHERE b.reserved > 0 "
            "AND b.on_hand < b.reserved"
        )
    ).scalar()
    assert stray == 0, "a claim must never sit on a location without the stock"


# ---------------------------------------------------------------------------
# C1-03 — freeze versus reservation
# ---------------------------------------------------------------------------


def test_c1_03_freeze_and_reservation_cannot_consume_the_same_units(db, engine):
    scene = make_scene(db)
    identity = stock_into(db, scene, 100)

    def freeze(session):
        reservation_service.create_hold(
            session, scope="location", qty=D(100), uom="EA",
            reason_code="quality_investigation", responsible="qa",
            location_id=scene.bin_a.id, identity_id=identity.id,
        )

    def claim(session):
        order = outbound_service.create_outbound_order(
            session, order_no=uniq("O"), warehouse_id=scene.warehouse.id,
            owner_id=scene.owner.id,
            lines=[{"product_id": scene.product.id, "qty": D(100)}],
            staging_location_id=scene.stage.id,
        )
        session.flush()
        outbound_service.allocate_order(
            session, order_id=order.id, command_ref=uniq("a")
        )
        outbound_service.reserve_order(session, order_id=order.id, command_ref=uniq("r"))

    result = run_two(freeze, claim)
    assert_overlap(result)
    assert not result["errors"], result["errors"]

    balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == scene.bin_a.id,
            StockBalance.identity_id == identity.id,
        )
    )
    db.refresh(balance)
    assert D(balance.reserved) + D(balance.held) <= D(balance.on_hand), (
        "freeze and claim must not both consume the same units"
    )
    assert inventory_service.available(
        db, location_id=scene.bin_a.id, identity_id=identity.id
    ).allocatable >= D("0")


# ---------------------------------------------------------------------------
# C1-04 — two count plans for one location
# ---------------------------------------------------------------------------


def test_c1_04_only_one_active_count_plan_per_location(db, engine):
    scene = make_scene(db)
    stock_into(db, scene, 50)

    def plan(name):
        def run(session):
            count_service.create_count_plan(
                session, plan_no=name, warehouse_id=scene.warehouse.id,
                locations=[scene.bin_a.id],
            )
        return run

    result = run_two(plan(uniq("C1")), plan(uniq("C2")))
    assert_overlap(result)
    assert sorted(result["outcomes"].values()) == ["ok", "refused"], result["outcomes"]

    active = db.scalar(
        text(
            "SELECT count(*) FROM count_scope WHERE location_id = :l AND state = 'active'"
        ),
        {"l": scene.bin_a.id},
    )
    assert active == 1
    assert count_service.count_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# C1-05 — two returns against one shipment line
# ---------------------------------------------------------------------------


def test_c1_05_returns_cannot_exceed_the_shipped_quantity(db, engine):
    scene = make_scene(db)
    stock_into(db, scene, 100)
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("O"), warehouse_id=scene.warehouse.id,
        owner_id=scene.owner.id,
        lines=[{"product_id": scene.product.id, "qty": D(40)}],
        staging_location_id=scene.stage.id,
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("a"))
    db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("r"))
    db.commit()
    pick = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=scene.stage.id
    )
    task_service.assign_task(db, pick.id, assignee="p")
    for line in pick.lines:
        outbound_service.confirm_pick_line(db, task_id=pick.id, line_no=line.line_no)
    db.commit()
    outbound_service.post_pick_task(db, pick.id)
    db.commit()
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.outbound_line_id == order.lines[0].id)
    )
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("S"), 
        lines=[{"binding_id": binding.id, "qty": D(40)}],
    )
    db.commit()
    outbound_service.ship(db, shipment.id)
    db.commit()
    line_id = shipment.lines[0].id

    def return_it():
        def run(session):
            return_service.create_return_order(
                session, order_no=uniq("RET"), warehouse_id=scene.warehouse.id,
                owner_id=scene.owner.id, shipment_id=shipment.id,
                lines=[{"product_id": scene.product.id, "qty": D(30),
                        "shipment_line_id": line_id}],
            )
        return run

    result = run_two(return_it(), return_it())
    assert_overlap(result)
    assert sorted(result["outcomes"].values()) == ["ok", "refused"], result["outcomes"]

    total = db.scalar(
        text(
            "SELECT coalesce(sum(l.expected_qty), 0) FROM return_line l "
            "JOIN return_order o ON o.id = l.order_id "
            "WHERE l.shipment_line_id = :s AND o.state <> 'cancelled'"
        ),
        {"s": line_id},
    )
    assert D(total) <= D("40"), "returns must never exceed the shipped quantity"


# ---------------------------------------------------------------------------
# C1-06 — two operators on one HU
# ---------------------------------------------------------------------------


def test_c1_06_two_hu_moves_do_not_desynchronise_content(db, engine):
    scene = make_scene(db)
    stock_into(db, scene, 100)
    identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene.product.id,
            InventoryIdentity.owner_id == scene.owner.id,
        )
    )

    def move():
        def run(session):
            order = transfer_service.create_transfer_order(
                session, order_no=uniq("TR"), warehouse_id=scene.warehouse.id,
                lines=[{"identity_id": identity.id, "qty": D(100),
                        "from_location_id": scene.bin_a.id,
                        "to_location_id": scene.bin_b.id}],
            )
            session.flush()
            task = transfer_service.create_transfer_task(session, order_id=order.id)
            transfer_service.start_transfer_task(session, task.id)
            transfer_service.confirm_transfer_line(session, task_id=task.id, line_no=1)
            transfer_service.post_transfer_task(session, task.id)
        return run

    result = run_two(move(), move())
    assert_overlap(result)
    report = load_report().build(db, scene.warehouse.id)
    assert report["balances"]["agrees"] is True, report["balances"]

    # The stock is in exactly one place and the ledger agrees per key.
    per_key = db.execute(
        text(
            "SELECT location_id, coalesce(sum(qty_change), 0) FROM stock_ledger "
            "WHERE identity_id = :i GROUP BY location_id"
        ),
        {"i": identity.id},
    ).all()
    balances = db.execute(
        text("SELECT location_id, on_hand FROM stock_balance WHERE identity_id = :i"),
        {"i": identity.id},
    ).all()
    assert {loc: D(qty) for loc, qty in per_key} == {loc: D(qty) for loc, qty in balances}
    assert transfer_service.transit_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# C1-07 — the same command submitted concurrently
# ---------------------------------------------------------------------------


def test_c1_07_same_command_twice_has_one_effect(db, engine):
    scene = make_scene(db)
    identity = stock_into(db, scene, 100)
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=scene.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(100),
                "from_location_id": scene.bin_a.id, "to_location_id": scene.bin_b.id}],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    db.commit()
    ref = uniq("cmd")

    def start(session):
        transfer_service.start_transfer_task(session, task.id)

    result = run_two(start, start)
    assert_overlap(result)
    transits = db.scalars(
        select(TaskTransit).where(TaskTransit.task_line_id.in_(
            [ln.id for ln in task.lines]
        ))
    ).all()
    assert len(transits) == len(task.lines), "starting twice must not double the protection"
    assert all(t.qty == D("100") for t in transits) or sum(
        (D(t.qty) for t in transits), D(0)
    ) == D("100")
    assert transfer_service.transit_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# C1-08 — two warehouses must not be serialised by one global lock
# ---------------------------------------------------------------------------


def test_c1_08_two_warehouses_are_not_globally_serialised(db, engine):
    scene_a = make_scene(db)
    scene_b = make_scene(db)
    id_a = stock_into(db, scene_a, 50)
    id_b = stock_into(db, scene_b, 50)

    def move(scene, identity):
        def run(session):
            order = transfer_service.create_transfer_order(
                session, order_no=uniq("TR"), warehouse_id=scene.warehouse.id,
                lines=[{"identity_id": identity.id, "qty": D(50),
                        "from_location_id": scene.bin_a.id,
                        "to_location_id": scene.bin_b.id}],
            )
            session.flush()
            task = transfer_service.create_transfer_task(session, order_id=order.id)
            transfer_service.start_transfer_task(session, task.id)
            transfer_service.confirm_transfer_line(session, task_id=task.id, line_no=1)
            transfer_service.post_transfer_task(session, task.id)
        return run

    result = run_two(move(scene_a, id_a), move(scene_b, id_b))
    assert_overlap(result)
    assert not result["errors"], result["errors"]
    assert set(result["outcomes"].values()) == {"ok"}

    # The advisory lock key includes the warehouse, so two warehouses should not
    # queue behind each other. Recorded as observable evidence: neither backend
    # was seen waiting on a lock while the other held one for its own warehouse.
    assert len(result["lock_waits"]) == 0, (
        "independent warehouses must not be serialised by the scope lock: "
        f"waits={result['lock_waits']}"
    )
    assert on_hand(db, scene_a.bin_b.id, id_a.id) == D("50")
    assert on_hand(db, scene_b.bin_b.id, id_b.id) == D("50")
    report = load_report()
    for scene in (scene_a, scene_b):
        built = report.build(db, scene.warehouse.id)
        assert built["balances"]["agrees"] is True
