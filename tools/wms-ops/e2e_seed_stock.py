"""Arrange stock for the P0006.1 browser acceptance run.

Inbound *operation screens* are P0006.3, but the acceptance needs real stock to scrap and to
show on the control room. This fixture drives the same core services the API drives (dispatch,
receive, putaway) so the resulting facts are ordinary business facts - not inserted rows.

Usage (the web E2E runner calls this):
    FFWMS_DATABASE_URL=... python tools/wms-ops/e2e_seed_stock.py --warehouse E2E-WH \
        --sku E2E-SKU --location E2E-BIN --qty 10
"""

from __future__ import annotations

import argparse
import os
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from factoryflow.services.inbound_service import InboundLineInput
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.services import inbound_service, task_service


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--warehouse", required=True)
    parser.add_argument("--sku", required=True)
    parser.add_argument("--location", required=True)
    parser.add_argument("--qty", default="10")
    args = parser.parse_args()

    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        raise SystemExit("FFWMS_DATABASE_URL is required")
    engine = create_engine(url)
    with Session(engine) as session:
        warehouse = session.scalar(select(Warehouse).where(Warehouse.code == args.warehouse))
        product = session.scalar(select(Product).where(Product.sku == args.sku))
        target = session.scalar(select(Location).where(
            Location.warehouse_id == warehouse.id, Location.code == args.location))
        dock = session.scalar(select(Location).where(
            Location.warehouse_id == warehouse.id, Location.kind == "dock"))
        if dock is None:
            dock = Location(warehouse_id=warehouse.id, code=f"{args.location}-DOCK",
                            name="Dock", kind="dock")
            session.add(dock)
            session.flush()

        order = inbound_service.create_inbound_order(
            session, order_no=f"E2E-IN-{os.urandom(3).hex()}",
            warehouse_id=warehouse.id, owner_id=product.owner_id,
            lines=[InboundLineInput(product_id=product.id, expected_qty=Decimal(args.qty))])
        session.flush()
        inbound_service.dispatch_inbound_order(session, order.id, actor="e2e-fixture")
        receipt = inbound_service.create_receipt(
            session, receipt_no=f"E2E-RCV-{os.urandom(3).hex()}",
            inbound_order_id=order.id, dock_location_id=dock.id, actor="e2e-fixture")
        session.flush()
        # A receipt becomes `arrived` when the truck is at the dock; only then may a line be
        # confirmed. That is the documented state chain, not a shortcut.
        inbound_service.register_arrival(session, receipt_id=receipt.id, actor="e2e-fixture")
        session.flush()
        inbound_service.confirm_receipt_line(
            session, receipt_id=receipt.id, line_no=1, qty=args.qty,
            command_ref=f"e2e-receive-{os.urandom(4).hex()}", actor="e2e-fixture")
        session.flush()

        tasks = task_service.create_putaway_tasks(
            session, warehouse_id=warehouse.id, actor="e2e-fixture")
        for task in tasks:
            task_service.assign_task(session, task.id, assignee="e2e-fixture")
            task_service.start_task(session, task.id)
            for line in task.lines:
                task_service.confirm_task_line(
                    session, task_id=task.id, line_no=line.line_no,
                    to_location_id=target.id, actor="e2e-fixture")
            task_service.post_task(session, task.id, actor="e2e-fixture")
        session.commit()
        print(f"seeded {args.qty} of {args.sku} into {args.location} of {args.warehouse}")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
