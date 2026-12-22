"""Put real stock into a specific location through the Core services (P0006.2 fixture).

Used by the Designer acceptance run: the location was created by the Designer, and the stock
arrives through the ordinary inbound path, so the occupancy view, the putaway recommendation and
the stock query all observe a genuine business fact.

    backend/.venv/bin/python tools/wms-ops/seed_location_stock.py \
        --warehouse DSN-WH --location BIG-A-A01-R01-L1-S1 --qty 4
"""
from __future__ import annotations

import argparse
import os
import uuid
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from factoryflow.domain.masterdata import Owner, Uom
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.services import inbound_service, masterdata_service, task_service
from factoryflow.services.inbound_service import InboundLineInput


def ensure_product(session) -> Product:
    """A product to receive: created through the master-data service when the DB is empty."""
    owner = session.scalar(select(Owner).where(Owner.code == "DSN-OWNER"))
    if owner is None:
        owner = masterdata_service.create_owner(session, code="DSN-OWNER",
                                                name="Designer fixture owner")
    product = session.scalar(select(Product).where(Product.sku == "DSN-SKU", Product.owner_id == owner.id))
    if product is not None:
        if product.uom != "DSN-EA":
            raise SystemExit("Designer fixture product has another unit")
        return product
    if session.scalar(select(Uom).where(Uom.code == "DSN-EA")) is None:
        masterdata_service.create_uom(session, code="DSN-EA", name="设计器件")
    session.flush()
    return masterdata_service.create_product(
        session, sku="DSN-SKU", name="Designer 验收物料", uom="DSN-EA",
        owner_id=owner.id)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--warehouse", required=True)
    parser.add_argument("--location", required=True)
    parser.add_argument("--qty", default="1")
    args = parser.parse_args()
    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        raise SystemExit("FFWMS_DATABASE_URL is required")

    engine = create_engine(url)
    with Session(engine) as session:
        warehouse = session.scalar(select(Warehouse).where(Warehouse.code == args.warehouse))
        target = session.scalar(select(Location).where(
            Location.warehouse_id == warehouse.id, Location.code == args.location))
        if target is None:
            raise SystemExit(f"unknown location {args.location}")
        product = ensure_product(session)
        dock = session.scalar(select(Location).where(
            Location.warehouse_id == warehouse.id, Location.kind == "dock"))
        if dock is None:
            dock = Location(warehouse_id=warehouse.id,
                            code=f"DOCK-{uuid.uuid4().hex[:6]}", name="Dock", kind="dock")
            session.add(dock)
            session.flush()

        suffix = uuid.uuid4().hex[:6]
        order = inbound_service.create_inbound_order(
            session, order_no=f"DSN-IN-{suffix}", warehouse_id=warehouse.id,
            owner_id=product.owner_id,
            lines=[InboundLineInput(product_id=product.id, expected_qty=Decimal(args.qty))])
        session.flush()
        inbound_service.dispatch_inbound_order(session, order.id, actor="designer-fixture")
        receipt = inbound_service.create_receipt(
            session, receipt_no=f"DSN-RCV-{suffix}", inbound_order_id=order.id,
            dock_location_id=dock.id, actor="designer-fixture")
        session.flush()
        inbound_service.register_arrival(session, receipt_id=receipt.id,
                                         actor="designer-fixture")
        inbound_service.confirm_receipt_line(
            session, receipt_id=receipt.id, line_no=1, qty=args.qty,
            command_ref=f"designer-recv-{suffix}", actor="designer-fixture")
        session.flush()
        for task in task_service.create_putaway_tasks(session, warehouse_id=warehouse.id,
                                                      actor="designer-fixture"):
            task_service.assign_task(session, task.id, assignee="designer-fixture")
            task_service.start_task(session, task.id)
            for line in task.lines:
                task_service.confirm_task_line(session, task_id=task.id, line_no=line.line_no,
                                               to_location_id=target.id,
                                               actor="designer-fixture")
            task_service.post_task(session, task.id, actor="designer-fixture")
        session.commit()
        print(f"placed {args.qty} into {args.location}")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
