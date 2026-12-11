"""Create the example warehouse for the product-owner trial (P0006.3 §3-B).

Everything here goes through the same Core services the console calls, so the trial data is a real
business fact from the first row: the stock arrives through an inbound order, a receipt and a
putaway task; the outbound side allocates, reserves, picks, stages and ships through postings; the
container holds what its balances say. Nothing writes a balance directly and nothing is invented.

The script is idempotent per object code: re-running it keeps what already exists and only adds
what is missing, so the trial warehouse survives restarts.

    bash tools/wms-ops/trial.sh init
    bash tools/wms-ops/trial.sh demo
"""
from __future__ import annotations

import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from sqlalchemy import create_engine, select                      # noqa: E402
from sqlalchemy.orm import Session                                 # noqa: E402

from factoryflow.domain.masterdata import (                        # noqa: E402
    LocationType, Owner, Uom, Zone,
)
from factoryflow.domain.models import Location, Product, Warehouse   # noqa: E402
from factoryflow.services import (                                 # noqa: E402
    count_service, hu_service, inbound_service, masterdata_service, outbound_service,
    task_service,
)
from factoryflow.services.inbound_service import InboundLineInput  # noqa: E402

ACTOR = "trial-seed"
WAREHOUSE = "TR-HZ-01"
OWNER = "TR-OWNER"
SKU = "TR-SKU-1001"
SKU2 = "TR-SKU-2002"


def _one(session, model, **where):
    return session.scalar(select(model).filter_by(**where))


def ensure_owner(session: Session) -> Owner:
    owner = _one(session, Owner, code=OWNER)
    if owner is None:
        owner = masterdata_service.create_owner(
            session, code=OWNER, name="示例货主（杭州家电）")
        session.flush()
        print(f"owner {owner.code}")
    return owner


def ensure_warehouse(session: Session) -> Warehouse:
    site = _one(session, Warehouse, code=WAREHOUSE)
    if site is not None:
        return site
    site_row = session.scalars(select(__import__("factoryflow.domain.masterdata",
                                                 fromlist=["Site"]).Site)).first()
    if site_row is None:
        site_row = masterdata_service.create_site(
            session, code="TR-SITE", name="示例园区（杭州）")
    warehouse = masterdata_service.create_warehouse(
        session, code=WAREHOUSE, name="示例仓（杭州 1 号库）", site_id=site_row.id)
    session.flush()
    print(f"warehouse {warehouse.code}")
    return warehouse


def ensure_zone(session: Session, warehouse: Warehouse, code: str, name: str,
                kind: str) -> Zone:
    """`kind` is a business fact: a staging zone must never be promisable (CAP-OUT-010)."""
    zone = _one(session, Zone, warehouse_id=warehouse.id, code=code)
    if zone is None:
        zone = masterdata_service.create_zone(
            session, warehouse_id=warehouse.id, code=code, name=name, kind=kind)
        session.flush()
    return zone


def location_type(session: Session, kind: str) -> LocationType | None:
    return session.scalars(
        select(LocationType).where(LocationType.kind == kind).order_by(LocationType.id)
    ).first()


def ensure_location(session: Session, warehouse: Warehouse, zone: Zone, code: str, name: str,
                    kind: str, **kwargs) -> Location:
    location = _one(session, Location, warehouse_id=warehouse.id, code=code)
    if location is not None:
        return location
    form = location_type(session, kind)
    location = masterdata_service.create_location(
        session, warehouse_id=warehouse.id, code=code, name=name, zone_id=zone.id,
        location_type_id=None if form is None else form.id, kind=kind, **kwargs)
    session.flush()
    return location


def ensure_uom(session: Session, code: str, name: str) -> None:
    if session.scalar(select(Uom).where(Uom.code == code)) is None:
        masterdata_service.create_uom(session, code=code, name=name)
        session.flush()


def ensure_product(session: Session, owner: Owner, sku: str, name: str,
                   weight: str, volume: str) -> Product:
    product = _one(session, Product, sku=sku)
    if product is not None:
        return product
    product = masterdata_service.create_product(
        session, sku=sku, name=name, uom="EA", owner_id=owner.id, batch_tracked=True,
        unit_net_weight_kg=Decimal(weight), unit_volume_l=Decimal(volume))
    session.flush()
    masterdata_service.create_packaging_spec(
        session, product_id=product.id, code="CARTON-12", qty_per=Decimal("12"), uom="EA")
    session.flush()
    print(f"product {product.sku} + packaging spec CARTON-12")
    return product


def receive(session: Session, warehouse: Warehouse, owner: Owner, product: Product,
            dock: Location, racks: list[Location], order_no: str, receipt_no: str,
            qty: str) -> None:
    """Bring stock in through the ordinary path: order → receipt → putaway → posting."""
    if _one(session, __import__("factoryflow.domain.inbound", fromlist=["InboundOrder"])
            .InboundOrder, order_no=order_no) is not None:
        return
    order = inbound_service.create_inbound_order(
        session, order_no=order_no, warehouse_id=warehouse.id, owner_id=owner.id,
        lines=[InboundLineInput(product_id=product.id, expected_qty=Decimal(qty))])
    session.flush()
    inbound_service.dispatch_inbound_order(session, order.id, actor=ACTOR)
    receipt = inbound_service.create_receipt(
        session, receipt_no=receipt_no, inbound_order_id=order.id,
        dock_location_id=dock.id, actor=ACTOR)
    session.flush()
    inbound_service.register_arrival(session, receipt_id=receipt.id, actor=ACTOR)
    # 批次受管物料必须扫批次：这是真实规则，不是脚本可以省掉的步骤
    inbound_service.confirm_receipt_line(
        session, receipt_id=receipt.id, line_no=1, qty=qty,
        lot_code=f"{order_no}-L1", command_ref=f"trial-recv-{receipt_no}", actor=ACTOR)
    session.flush()
    for task in task_service.create_putaway_tasks(
            session, warehouse_id=warehouse.id, actor=ACTOR):
        task_service.assign_task(session, task.id, assignee=ACTOR)
        task_service.start_task(session, task.id)
        for line in task.lines:
            target = racks[(task.id + line.line_no) % len(racks)]
            task_service.confirm_task_line(
                session, task_id=task.id, line_no=line.line_no,
                to_location_id=target.id, actor=ACTOR)
        task_service.post_task(session, task.id, actor=ACTOR)
    print(f"received {qty} of {product.sku} via {order_no} and put it away")


def ship_some(session: Session, warehouse: Warehouse, owner: Owner, product: Product,
              staging: Location, order_no: str, shipment_no: str, qty: str) -> None:
    """Take demand all the way through allocation, reservation, picking and shipping."""
    from factoryflow.domain.outbound import OutboundOrder
    if _one(session, OutboundOrder, order_no=order_no) is not None:
        return
    order = outbound_service.create_outbound_order(
        session, order_no=order_no, warehouse_id=warehouse.id, owner_id=owner.id,
        staging_location_id=staging.id, customer_ref="示例客户",
        lines=[{"product_id": product.id, "qty": Decimal(qty), "uom": "EA"}], actor=ACTOR)
    session.flush()
    outbound_service.allocate_order(
        session, order_id=order.id, command_ref=f"trial-alloc-{order_no}", actor=ACTOR)
    session.flush()
    outbound_service.reserve_order(
        session, order_id=order.id, command_ref=f"trial-res-{order_no}", actor=ACTOR)
    session.flush()
    task = outbound_service.create_pick_task(
        session, order_id=order.id, staging_location_id=staging.id, actor=ACTOR)
    session.flush()
    task_service.assign_task(session, task.id, assignee=ACTOR)
    task_service.start_task(session, task.id)
    for line in task.lines:
        outbound_service.confirm_pick_line(
            session, task_id=task.id, line_no=line.line_no, actor=ACTOR)
    outbound_service.post_pick_task(session, task.id, actor=ACTOR)
    session.flush()
    from factoryflow.domain.outbound import OutboundLine, StagingBinding
    line_ids = [line.id for line in session.scalars(
        select(OutboundLine).where(OutboundLine.order_id == order.id)).all()]
    bindings = session.scalars(
        select(StagingBinding).where(StagingBinding.outbound_line_id.in_(line_ids))).all()
    shipment = outbound_service.create_shipment(
        session, order_id=order.id, shipment_no=shipment_no,
        lines=[{"binding_id": binding.id, "qty": binding.remaining}
               for binding in bindings], actor=ACTOR)
    session.flush()
    outbound_service.ship(session, shipment.id, actor=ACTOR)
    print(f"shipped {qty} of {product.sku} via {order_no} / {shipment_no}")


def counting(session: Session, warehouse: Warehouse, racks: list[Location]) -> None:
    from factoryflow.domain.counting import CountPlan
    if session.scalar(select(CountPlan)) is not None:
        return
    plan = count_service.create_count_plan(
        session, plan_no="TR-CNT-0001", warehouse_id=warehouse.id,
        locations=[racks[0].id], actor=ACTOR)
    session.flush()
    print(f"counting plan {plan.plan_no} opened over {racks[0].code} (freeze in place)")


def container(session: Session, warehouse: Warehouse, owner: Owner, code: str) -> None:
    from factoryflow.domain.hu import HandlingUnit
    if _one(session, HandlingUnit, code=code) is not None:
        return
    hu_service.create_hu(session, code=code, owner_id=owner.id, hu_type="pallet",
                         warehouse_id=warehouse.id)
    session.flush()
    print(f"container {code}")


def main() -> int:
    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        print("FFWMS_DATABASE_URL is required (use tools/wms-ops/trial.sh)", file=sys.stderr)
        return 2
    engine = create_engine(url)
    with Session(engine) as session:
        owner = ensure_owner(session)
        warehouse = ensure_warehouse(session)
        ensure_uom(session, "EA", "件")
        recv = ensure_zone(session, warehouse, "接收区", "收货月台", "staging")
        store = ensure_zone(session, warehouse, "存储区", "整箱存放", "bulk")
        ship = ensure_zone(session, warehouse, "发运区", "集货与发货", "staging")
        transit_zone = ensure_zone(session, warehouse, "在途区", "跨仓在途", "in_transit")

        dock = ensure_location(session, warehouse, recv, "TR-DOCK-01", "1 号月台", "dock")
        staging = ensure_location(session, warehouse, recv, "TR-STG-01", "暂存位 01", "staging")
        transit = ensure_location(session, warehouse, transit_zone,
                                  "TR-TRANSIT-01", "在途位", "in_transit")
        racks = [
            ensure_location(session, warehouse, store, code, f"货架 {code}", "shelf",
                            capacity=Decimal("120"), capacity_uom="EA",
                            max_weight=Decimal("800"), pick_sequence=index)
            for index, code in enumerate(
                ("TR-A-01-01", "TR-A-01-02", "TR-A-02-01", "TR-A-02-02",
                 "TR-A-02-03", "TR-A-02-04"), start=1)
        ]
        session.flush()
        print(f"locations: {dock.code} / {staging.code} / {transit.code} / "
              f"{', '.join(rack.code for rack in racks)}")

        product = ensure_product(session, owner, SKU, "示例物料 · 电水壶 1.7L", "1.2", "0.008")
        product2 = ensure_product(session, owner, SKU2, "示例物料 · 滤芯", "0.08", "0.0004")

        receive(session, warehouse, owner, product, dock, racks,
                "TR-IN-0001", "TR-RCV-0001", "120")
        receive(session, warehouse, owner, product2, dock, racks,
                "TR-IN-0002", "TR-RCV-0002", "60")
        session.flush()
        ship_some(session, warehouse, owner, product, staging,
                  "TR-OUT-0001", "TR-SHP-0001", "12")
        session.flush()
        container(session, warehouse, owner, "TR-HU-0001")
        counting(session, warehouse, racks)
        session.commit()
        print("trial demo ready")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
