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
from factoryflow.domain.task import TaskLine, WarehouseTask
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
