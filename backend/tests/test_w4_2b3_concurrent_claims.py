"""RP-01 W4-2B.3 — concurrent putaway generation (two real connections).

Sequential tests cannot show that two transactions racing for the same pending demand
settle to a single claimant, so this module opens **two independent sessions** on the
same database, releases them from a barrier, and inspects the committed result.
"""

from __future__ import annotations

import threading
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from factoryflow.config import settings
from factoryflow.domain.inbound import PutawayDemand
from factoryflow.domain.models import Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.services import inbound_service, task_service
from factoryflow.services.inbound_service import InboundLineInput

D = Decimal


@pytest.fixture()
def engine():
    eng = create_engine(settings.database_url, pool_size=4, max_overflow=4)
    yield eng
    eng.dispose()


def _seed(engine):
    """One warehouse, one owner, one product, one *pending* putaway demand."""
    with Session(engine) as s:
        u = uuid4().hex[:8]
        site = Site(code=f"S{u}", name="Site")
        wh = Warehouse(code=f"W{u}", name="W")
        s.add_all([site, wh])
        s.flush()
        owner = Owner(code=f"O{u}", name="O")
        s.add(owner)
        s.flush()
        zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
        s.add(zone)
        s.flush()
        dock = Location(warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock",
                        zone_id=zone.id, pick_sequence=9)
        bin_ = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
                        zone_id=zone.id, pick_sequence=1)
        s.add_all([dock, bin_])
        s.flush()
        product = Product(sku=f"SKU{u}", name="P", uom="EA")
        s.add(product)
        s.commit()

        order = inbound_service.create_inbound_order(
            s, order_no=f"IN-{u}", owner_id=owner.id, warehouse_id=wh.id,
            lines=[InboundLineInput(product_id=product.id, expected_qty=D(5))],
        )
        inbound_service.dispatch_inbound_order(s, order.id)
        receipt = inbound_service.create_receipt(
            s, receipt_no=f"RC-{u}", inbound_order_id=order.id, dock_location_id=dock.id,
        )
        inbound_service.register_arrival(s, receipt.id)
        inbound_service.confirm_receipt_line(
            s, receipt_id=receipt.id, line_no=1, qty=D(5), command_ref=f"c-{u}",
            hu_allocations=[],
        )
        s.commit()
        demands = s.execute(
            select(PutawayDemand.id).where(
                PutawayDemand.warehouse_id == wh.id, PutawayDemand.state == "pending"
            )
        ).scalars().all()
        return wh.id, demands


def _run_concurrently(engine, warehouse_id, *, workers=2):
    """Two sessions generate tasks at the same moment; returns (results, errors)."""
    barrier = threading.Barrier(workers)
    results: list[dict] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        session = Session(engine)
        try:
            barrier.wait(timeout=30)  # both transactions start together
            tasks = task_service.create_putaway_tasks(session, warehouse_id=warehouse_id)
            session.commit()
            with lock:
                results.append({"task_ids": [t.id for t in tasks]})
        except BaseException as exc:  # noqa: BLE001 - recorded, not swallowed
            session.rollback()
            with lock:
                errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results, errors


def test_concurrent_generation_claims_a_demand_once(engine):
    warehouse_id, demands = _seed(engine)
    assert len(demands) == 1, "one pending demand to fight over"

    results, errors = _run_concurrently(engine, warehouse_id)
    assert not errors, f"no unhandled unique/constraint error expected: {errors}"
    claimed = [r for r in results if r["task_ids"]]
    assert len(claimed) == 1, "exactly one transaction creates the task"
    assert len([r for r in results if not r["task_ids"]]) == 1, "the other finds nothing"

    with Session(engine) as s:
        demand = s.get(PutawayDemand, demands[0])
        assert demand.state == "claimed"
        # No duplicate claim: only one task line references this demand.
        lines = s.execute(
            select(TaskLine.task_id).where(TaskLine.putaway_demand_id == demands[0])
        ).scalars().all()
        assert len(lines) == 1, "the demand is claimed by exactly one task"
        tasks = s.execute(
            select(WarehouseTask.task_no).where(WarehouseTask.warehouse_id == warehouse_id)
        ).scalars().all()
        assert len(tasks) == len(set(tasks)), "task numbers stay unique"
        assert not s.execute(
            select(TaskLine.id).where(TaskLine.task_id.is_(None))
        ).scalars().all()


def test_concurrent_generation_of_two_receipts_gets_distinct_numbers(engine):
    """Two pending demands from different receipts, generated concurrently."""
    with Session(engine) as s:
        u = uuid4().hex[:8]
        site = Site(code=f"S{u}", name="Site")
        wh = Warehouse(code=f"W{u}", name="W")
        s.add_all([site, wh])
        s.flush()
        owner = Owner(code=f"O{u}", name="O")
        s.add(owner)
        s.flush()
        zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
        s.add(zone)
        s.flush()
        dock = Location(warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock",
                        zone_id=zone.id, pick_sequence=9)
        s.add(dock)
        s.flush()
        product = Product(sku=f"SKU{u}", name="P", uom="EA")
        s.add(product)
        s.commit()
        for i in range(2):
            order = inbound_service.create_inbound_order(
                s, order_no=f"IN-{u}-{i}", owner_id=owner.id, warehouse_id=wh.id,
                lines=[InboundLineInput(product_id=product.id, expected_qty=D(5))],
            )
            inbound_service.dispatch_inbound_order(s, order.id)
            receipt = inbound_service.create_receipt(
                s, receipt_no=f"RC-{u}-{i}", inbound_order_id=order.id,
                dock_location_id=dock.id,
            )
            inbound_service.register_arrival(s, receipt.id)
            inbound_service.confirm_receipt_line(
                s, receipt_id=receipt.id, line_no=1, qty=D(5),
                command_ref=f"c-{u}-{i}", hu_allocations=[],
            )
        s.commit()
        warehouse_id = wh.id

    results, errors = _run_concurrently(engine, warehouse_id)
    assert not errors, f"no unique violation expected: {errors}"
    with Session(engine) as s:
        numbers = s.execute(
            select(WarehouseTask.task_no).where(WarehouseTask.warehouse_id == warehouse_id)
        ).scalars().all()
        assert len(numbers) == len(set(numbers)), "concurrent numbering is unique"
        # Restrict to this warehouse: other tests leave historical lines behind.
        task_ids = s.execute(
            select(WarehouseTask.id).where(WarehouseTask.warehouse_id == warehouse_id)
        ).scalars().all()
        claims = s.execute(
            select(TaskLine.putaway_demand_id).where(
                TaskLine.putaway_demand_id.is_not(None),
                TaskLine.task_id.in_(task_ids),
            )
        ).scalars().all()
        assert len(claims) == len(set(claims)), "each demand claimed once"
        # No orphan: every created task has at least one line.
        orphans = [
            task_id
            for task_id in s.execute(
                select(WarehouseTask.id).where(
                    WarehouseTask.warehouse_id == warehouse_id
                )
            ).scalars()
            if not s.execute(
                select(TaskLine.id).where(TaskLine.task_id == task_id)
            ).scalars().all()
        ]
        assert not orphans, "no task was created without lines"


def test_sequential_round_trip_still_works(engine):
    """The sequential capability round trip is unchanged by the exclusive lock."""
    warehouse_id, demands = _seed(engine)
    with Session(engine) as s:
        tasks = task_service.create_putaway_tasks(s, warehouse_id=warehouse_id)
        s.commit()
        assert tasks
        first_no = tasks[0].task_no
        task_service.cancel_task(s, tasks[0].id, reason="redo")
        s.commit()
        again = task_service.create_putaway_tasks(s, warehouse_id=warehouse_id)
        s.commit()
        assert again and again[0].task_no != first_no


# ============ W4-2B.4: authorised set == claimed set =========================
def _client(engine, *, warehouse_ids, owner_ids, permissions=("task.write",)):
    """Capability client on its own connection, admitted through the test assembly."""
    from factoryflow.capabilities.client import CapabilityClient
    from factoryflow.capabilities.contracts import build_registry
    from factoryflow.testing import TestAdmissionClient, verified_test_context

    session = Session(engine)
    client = TestAdmissionClient(
        session,
        admitted={"CAP-PA-004"},
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids=set(warehouse_ids),
            owner_ids=set(owner_ids),
        ),
        registry=build_registry(),
    )
    return session, client


def _seed_two_owners(engine):
    """Warehouse with owner A pending demand and owner B claim that can be released."""
    with Session(engine) as s:
        u = uuid4().hex[:8]
        site = Site(code=f"S{u}", name="Site")
        wh = Warehouse(code=f"W{u}", name="W")
        s.add_all([site, wh])
        s.flush()
        oa = Owner(code=f"OA{u}", name="A")
        ob = Owner(code=f"OB{u}", name="B")
        s.add_all([oa, ob])
        s.flush()
        zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
        s.add(zone)
        s.flush()
        dock = Location(warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock",
                        zone_id=zone.id, pick_sequence=9)
        s.add(dock)
        s.flush()
        product = Product(sku=f"SKU{u}", name="P", uom="EA")
        s.add(product)
        s.commit()

        def demand(owner, tag):
            order = inbound_service.create_inbound_order(
                s, order_no=f"IN-{u}-{tag}", owner_id=owner.id, warehouse_id=wh.id,
                lines=[InboundLineInput(product_id=product.id, expected_qty=D(5))],
            )
            inbound_service.dispatch_inbound_order(s, order.id)
            receipt = inbound_service.create_receipt(
                s, receipt_no=f"RC-{u}-{tag}", inbound_order_id=order.id,
                dock_location_id=dock.id,
            )
            inbound_service.register_arrival(s, receipt.id)
            inbound_service.confirm_receipt_line(
                s, receipt_id=receipt.id, line_no=1, qty=D(5),
                command_ref=f"c-{u}-{tag}", hu_allocations=[],
            )
            return receipt

        receipt_a = demand(oa, "a")
        receipt_b = demand(ob, "b")
        s.commit()
        demands_a = s.execute(
            select(PutawayDemand.id).where(PutawayDemand.receipt_id == receipt_a.id)
        ).scalars().all()
        demands_b = s.execute(
            select(PutawayDemand.id).where(PutawayDemand.receipt_id == receipt_b.id)
        ).scalars().all()
        assert demands_a and demands_b
        # Owner B's demand is *claimed* by a task, so it is invisible to the caller who
        # only holds owner A; it becomes pending again later.
        tasks_b = task_service.create_putaway_tasks(
            s, warehouse_id=wh.id, demand_ids=demands_b
        )
        s.commit()
        return dict(warehouse=wh.id, owner_a=oa.id, owner_b=ob.id,
                    demands_a=demands_a, demands_b=demands_b,
                    task_b=tasks_b[0].id)


def test_scenario_a_lock_time_reauthorisation_refuses_a_grown_set(engine):
    """The set is re-authorised *at the lock*, so growth between check and claim is caught.

    Deterministic interleaving: the handler-level check is skipped entirely by calling
    the service (the place where the authoritative check now lives) with the scope, at
    the moment owner B's demand is pending. If the service relied on the caller's
    earlier snapshot, this call would succeed and claim B's demand.
    """
    seeded = _seed_two_owners(engine)
    # Owner B's claim returns to pending in its own committed transaction, i.e. after
    # any earlier authorisation snapshot and before the generation runs.
    with Session(engine) as release:
        task_service.cancel_task(release, seeded["task_b"], reason="release for race")
        release.commit()

    session, _client_unused = _client(
        engine, warehouse_ids={seeded["warehouse"]}, owner_ids={seeded["owner_a"]}
    )
    assert _client_unused is not None
    try:
        from factoryflow.security import ScopeViolation
        from factoryflow.security.authorization import DataScope

        scope = DataScope(
            warehouse_ids=frozenset({seeded["warehouse"]}),
            owner_ids=frozenset({seeded["owner_a"]}),
        )
        with pytest.raises(ScopeViolation):
            task_service.create_putaway_tasks(
                session, warehouse_id=seeded["warehouse"], scope=scope
            )
        session.rollback()
    finally:
        session.close()
    with Session(engine) as s:
        assert s.get(PutawayDemand, seeded["demands_b"][0]).state == "pending"
        assert s.get(PutawayDemand, seeded["demands_a"][0]).state == "pending"
        assert s.execute(
            select(func.count()).select_from(WarehouseTask).where(
                WarehouseTask.warehouse_id == seeded["warehouse"]
            )
        ).scalar_one() == 1, "the refused batch created no task"


def test_scenario_a_new_foreign_demand_appearing_is_refused(engine):
    """A brand-new owner-B pending demand must not be claimed by an owner-A caller."""
    seeded = _seed_two_owners(engine)
    session, client = _client(
        engine, warehouse_ids={seeded["warehouse"]}, owner_ids={seeded["owner_a"]}
    )
    try:
        # B's claimed demand is released first, so the candidate set now holds it.
        task_service.cancel_task(session, seeded["task_b"], reason="release")
        session.commit()
        from factoryflow.security import ScopeViolation

        with pytest.raises(ScopeViolation):
            client.invoke("CAP-PA-004", {"warehouse_id": seeded["warehouse"]})
        session.rollback()
    finally:
        session.close()
    with Session(engine) as s:
        assert s.get(PutawayDemand, seeded["demands_b"][0]).state == "pending"
        assert s.get(PutawayDemand, seeded["demands_a"][0]).state == "pending"


def test_scenario_b_same_receipt_concurrent_generation(engine):
    """Two pending demands of one receipt, generated concurrently with distinct ids."""
    with Session(engine) as s:
        u = uuid4().hex[:8]
        site = Site(code=f"S{u}", name="Site")
        wh = Warehouse(code=f"W{u}", name="W")
        s.add_all([site, wh])
        s.flush()
        owner = Owner(code=f"O{u}", name="O")
        s.add(owner)
        s.flush()
        zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
        s.add(zone)
        s.flush()
        dock = Location(warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock",
                        zone_id=zone.id, pick_sequence=9)
        s.add(dock)
        s.flush()
        product = Product(sku=f"SKU{u}", name="P", uom="EA")
        s.add(product)
        s.commit()
        order = inbound_service.create_inbound_order(
            s, order_no=f"IN-{u}", owner_id=owner.id, warehouse_id=wh.id,
            lines=[InboundLineInput(product_id=product.id, expected_qty=D(10))],
        )
        inbound_service.dispatch_inbound_order(s, order.id)
        receipt = inbound_service.create_receipt(
            s, receipt_no=f"RC-{u}", inbound_order_id=order.id, dock_location_id=dock.id,
        )
        inbound_service.register_arrival(s, receipt.id)
        # Two separate confirmations on the same receipt → two pending demands.
        inbound_service.confirm_receipt_line(
            s, receipt_id=receipt.id, line_no=1, qty=D(10), command_ref=f"c-{u}-1",
            hu_allocations=[],
        )
        s.commit()
        demand_ids = list(
            s.execute(
                select(PutawayDemand.id).where(PutawayDemand.receipt_id == receipt.id)
            ).scalars()
        )
        warehouse_id = wh.id
        receipt_no = receipt.receipt_no
    if len(demand_ids) < 2:
        # One confirmation yields one demand; split it into two pending demands for
        # this receipt so the numbering race is representable.
        with Session(engine) as s:
            original = s.get(PutawayDemand, demand_ids[0])
            clone = PutawayDemand(
                receipt_id=original.receipt_id, receipt_line_id=original.receipt_line_id,
                warehouse_id=original.warehouse_id, location_id=original.location_id,
                identity_id=original.identity_id, hu_id=original.hu_id,
                qty=original.qty, uom=original.uom, state="pending",
            )
            s.add(clone)
            s.commit()
            demand_ids = list(
                s.execute(
                    select(PutawayDemand.id).where(
                        PutawayDemand.receipt_id == original.receipt_id,
                        PutawayDemand.state == "pending",
                    )
                ).scalars()
            )
    assert len(demand_ids) >= 2

    barrier = threading.Barrier(2)
    outcomes: list[dict] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(demand_id: int) -> None:
        session = Session(engine)
        try:
            barrier.wait(timeout=30)
            tasks = task_service.create_putaway_tasks(
                session, warehouse_id=warehouse_id, demand_ids=[demand_id]
            )
            session.commit()
            with lock:
                outcomes.append({"numbers": [t.task_no for t in tasks]})
        except BaseException as exc:  # noqa: BLE001
            session.rollback()
            with lock:
                errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(d,)) for d in demand_ids[:2]]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(t.is_alive() for t in threads), "every worker finished"
    assert not errors, f"no unique violation expected: {errors}"
    numbers = [n for outcome in outcomes for n in outcome["numbers"]]
    assert len(numbers) == 2, "both transactions generated their task"
    assert len(set(numbers)) == 2, "the numbers differ"
    assert all(receipt_no in n for n in numbers), "the receipt stays traceable"
    with Session(engine) as s:
        for demand_id in demand_ids[:2]:
            claimants = s.execute(
                select(TaskLine.task_id).where(TaskLine.putaway_demand_id == demand_id)
            ).scalars().all()
            assert len(set(claimants)) == 1, "each demand has exactly one claimant"
        task_ids = s.execute(
            select(WarehouseTask.id).where(WarehouseTask.warehouse_id == warehouse_id)
        ).scalars().all()
        orphans = [
            tid for tid in task_ids
            if not s.execute(select(TaskLine.id).where(TaskLine.task_id == tid)).scalars().all()
        ]
        assert not orphans, "no orphan task"


# ===== W4-2B-ADMIT 2.2: capability path, deterministic interleaving =========
def test_capability_path_reauthorises_after_the_first_check(engine, monkeypatch):
    """CAP-PA-004 → handler check passes → B's demand released → lock-time check refuses.

    The interleaving is forced with a test-only hook on the authorisation call the
    handler makes; no production interface is modified. Releasing B's demand in a
    separate committed transaction is exactly the "set grows while we wait" case.
    """
    import factoryflow.security.authorization as auth_module
    from factoryflow.security import ScopeViolation

    seeded = _seed_two_owners(engine)
    snapshot: dict = {}
    original = auth_module.authorize_putaway_demands

    def hook(session, scope, *, warehouse_id, demand_ids=None):
        # Runs *after* the candidate set was read but before the service takes the lock.
        result = original(session, scope, warehouse_id=warehouse_id, demand_ids=demand_ids)
        with Session(engine) as release:
            task_service.cancel_task(release, seeded["task_b"], reason="release mid-call")
            release.commit()
        # Snapshot the business facts *after* the legitimate cancellation and *before*
        # returning to the handler, so the comparison below isolates the refused call.
        with Session(engine) as snapshot_session:
            task_ids = snapshot_session.execute(
                select(WarehouseTask.id).where(
                    WarehouseTask.warehouse_id == seeded["warehouse"]
                )
            ).scalars().all()
            snapshot.update(
                lines=snapshot_session.execute(
                    select(func.count()).select_from(TaskLine).where(
                        TaskLine.task_id.in_(task_ids)
                    )
                ).scalar_one(),
                executions=snapshot_session.execute(
                    select(func.count()).select_from(TaskExecution).where(
                        TaskExecution.task_line_id.in_(
                            select(TaskLine.id).where(TaskLine.task_id.in_(task_ids))
                        )
                    )
                ).scalar_one(),
                ledger=snapshot_session.execute(
                    select(func.count()).select_from(StockLedger)
                ).scalar_one(),
                on_hand=snapshot_session.execute(
                    select(func.coalesce(func.sum(StockBalance.on_hand), 0))
                ).scalar_one(),
            )
        return result

    # The handler imports the function inside itself, so patching the module attribute
    # intercepts exactly the handler-side check.
    auth_module.authorize_putaway_demands = hook
    try:
        session, client = _client(
            engine, warehouse_ids={seeded["warehouse"]}, owner_ids={seeded["owner_a"]},
            permissions=("task.write", "task.read"),
        )
        try:
            with pytest.raises(ScopeViolation):
                client.invoke("CAP-PA-004", {"warehouse_id": seeded["warehouse"]})
            session.rollback()
        finally:
            session.close()
    finally:
        auth_module.authorize_putaway_demands = original

    with Session(engine) as s:
        # The legitimate cancellation from the separate transaction is expected:
        # B's task is cancelled and its demand back to pending. Everything else must be
        # exactly as it was before the refused call.
        assert s.get(PutawayDemand, seeded["demands_a"][0]).state == "pending"
        assert s.get(PutawayDemand, seeded["demands_b"][0]).state == "pending"
        scoped_tasks = s.execute(
            select(WarehouseTask.id).where(
                WarehouseTask.warehouse_id == seeded["warehouse"]
            )
        ).scalars().all()
        assert len(scoped_tasks) == 1, "no task was created by the refused call"
        cancelled = s.execute(
            select(func.count()).select_from(WarehouseTask).where(
                WarehouseTask.warehouse_id == seeded["warehouse"],
                WarehouseTask.state == "cancelled",
            )
        ).scalar_one()
        assert cancelled == 1, "only the interleaved cancellation exists"
        # No lines or executions were added by the refused call beyond that task's own.
        lines = s.execute(
            select(func.count()).select_from(TaskLine).where(
                TaskLine.task_id.in_(scoped_tasks)
            )
        ).scalar_one()
        executions = s.execute(
            select(func.count()).select_from(TaskExecution).where(
                TaskExecution.task_line_id.in_(
                    select(TaskLine.id).where(TaskLine.task_id.in_(scoped_tasks))
                )
            )
        ).scalar_one()
        assert lines == snapshot["lines"], "no task line was added"
        assert executions == snapshot["executions"], "no execution was added"
        assert s.execute(
            select(func.count()).select_from(StockLedger)
        ).scalar_one() == snapshot["ledger"], "no stock movement"
        assert s.execute(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0))
        ).scalar_one() == snapshot["on_hand"]
