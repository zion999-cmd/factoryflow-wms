#!/usr/bin/env python3
"""0062 真实业务造数：整托 100 件上两次部分拣货，产生脱托暂存订单（必须跑在 0062 代码上）。

这是「0062 → 0064 存量业务升级兼容性」验证的第一步，不是产品路径。先准备一个空库并迁移到
0062（`alembic upgrade 0062`），再用 0062 基线代码的运行环境执行本脚本：

    FFWMS_DATABASE_URL=<dsn>/<db> PYTHONPATH=<0062 基线>/backend/src \
        backend/.venv/bin/python tools/wms-ops/upgrade_0062_0063/seed_0062.py <ids.json>

数据：一个货主一个物料，托盘 HU62 在 BIN62 收 100 件；出库单 OUT62-A 部分拣 40、OUT62-B 部分拣 30，
两次都从容器身份脱托到同一暂存散件身份（STG62）。余量、预占、流水保持 0062 的真实结果。
输出 ids.json 供升级后的验证脚本读取。
"""
from __future__ import annotations

import json
import sys
from decimal import Decimal as D
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.db import get_engine
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.domain.outbound import OutboundAllocation, StagingBinding
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.services import hu_service, outbound_service, task_service


def pick_order(s, *, wh, owner, product, stage, order_no, qty, task_no):
    order = outbound_service.create_outbound_order(
        s, order_no=order_no, warehouse_id=wh.id, owner_id=owner.id,
        staging_location_id=stage.id, lines=[{"product_id": product.id, "qty": str(qty)}])
    s.commit()
    outbound_service.allocate_order(s, order_id=order.id, command_ref=f"alloc-{order_no}")
    s.commit()
    outbound_service.reserve_order(s, order_id=order.id, command_ref=f"res-{order_no}")
    s.commit()
    task = outbound_service.create_pick_task(
        s, order_id=order.id, staging_location_id=stage.id, task_no=task_no)
    s.commit()
    task_service.assign_task(s, task.id, assignee="picker62")
    s.commit()
    outbound_service.confirm_pick_line(s, task_id=task.id, line_no=task.lines[0].line_no, qty=qty)
    s.commit()
    outbound_service.post_pick_task(s, task.id)
    s.commit()
    return order.id, task.id


def main():
    ids_path = Path(sys.argv[1] if len(sys.argv) > 1 else "ids-0062.json")
    with Session(get_engine()) as s:
        site = Site(code="SITE62", name="Site 62")
        wh = Warehouse(code="WH62", name="Warehouse 62")
        s.add_all([site, wh])
        s.flush()
        wh.site_id = site.id
        owner = Owner(code="OW62", name="Owner 62")
        s.add(owner)
        s.flush()
        zone = Zone(warehouse_id=wh.id, code="ZB62", name="Bulk", kind="bulk")
        s.add(zone)
        s.flush()
        dock = Location(warehouse_id=wh.id, code="DOCK62", name="Dock", kind="dock", zone_id=zone.id)
        bin_ = Location(warehouse_id=wh.id, code="BIN62", name="Bin", kind="bulk",
                        zone_id=zone.id, pick_sequence=1)
        stage_zone = Zone(warehouse_id=wh.id, code="ZS62", name="Stage", kind="staging")
        s.add(stage_zone)
        s.flush()
        stage = Location(warehouse_id=wh.id, code="STG62", name="Stage", kind="staging",
                         zone_id=stage_zone.id)
        s.add_all([dock, bin_, stage])
        s.flush()
        product = Product(sku="SKU62", name="Widget 62", uom="EA", owner_id=owner.id)
        s.add(product)
        s.commit()

        pallet = hu_service.create_hu(s, code="HU62", owner_id=owner.id, hu_type="pallet",
                                      warehouse_id=wh.id)
        s.commit()
        line = PostingLine(location_id=bin_.id, product_id=product.id, qty_change=D(100),
                           uom="EA", movement_type="receipt", owner_id=owner.id, hu_id=pallet.id)
        post(s, command_ref="rcv62", payload_hash=compute_payload_hash([line]), lines=[line])
        pallet.location_id = bin_.id
        s.commit()

        order_a, task_a = pick_order(s, wh=wh, owner=owner, product=product, stage=stage,
                                     order_no="OUT62-A", qty=40, task_no="PICK62-A")
        order_b, task_b = pick_order(s, wh=wh, owner=owner, product=product, stage=stage,
                                     order_no="OUT62-B", qty=30, task_no="PICK62-B")
        s.expire_all()
        bindings = s.execute(select(StagingBinding).order_by(StagingBinding.id)).scalars().all()
        ids = {
            "warehouse_id": wh.id, "owner_id": owner.id, "product_id": product.id,
            "bin_id": bin_.id, "stage_id": stage.id, "pallet_hu_id": pallet.id,
            "orders": {"A": order_a, "B": order_b}, "tasks": {"A": task_a, "B": task_b},
            "bindings": {"A": bindings[0].id, "B": bindings[1].id},
        }
        ids_path.write_text(json.dumps(ids, ensure_ascii=False, indent=2))
        print(json.dumps({**ids, "bindings_detail": [
            {"id": b.id, "allocation_id": b.allocation_id, "identity_id": b.identity_id,
             "hu_id": b.hu_id, "qty": str(b.qty), "state": b.state} for b in bindings]},
            ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
