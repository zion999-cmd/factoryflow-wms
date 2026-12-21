#!/usr/bin/env python3
"""0063（未回填）上对 0062 存量脱托暂存单做真实业务操作：确认被拒绝的位置与错误类型。

在 `alembic upgrade 0063` 之后、执行 0064 之前，用当前代码运行：

    FFWMS_DATABASE_URL=<dsn>/<db> \
        backend/.venv/bin/python tools/wms-ops/upgrade_0062_0063/verify_refusal_0063.py <ids.json>

只读探测（每次操作后回滚），不写入任何业务事实。预期：证明规则拒绝未证明的脱托绑定，
装箱（经暂存授权）、建发运单、退拣预览、取消出库单全部被拒绝。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.db import get_engine
from factoryflow.domain.outbound import OutboundAllocation, OutboundOrder, StagingBinding
from factoryflow.security.authorization import DataScope
from factoryflow.services import (
    hu_service, outbound_service, packing_unit_service, putback_service,
    staging_pack_service,
)


def show(label, fn):
    try:
        fn()
        print(f"{label}: OK")
    except Exception as exc:  # noqa: BLE001 - the point is which refusal comes out
        print(f"{label}: REFUSED {type(exc).__name__}: {exc}")


def main():
    ids = json.loads(Path(sys.argv[1]).read_text())
    wh, owner = ids["warehouse_id"], ids["owner_id"]
    with Session(get_engine()) as s:
        scope = DataScope(warehouse_ids=frozenset({wh}), owner_ids=frozenset({owner}))
        for label in ("A", "B"):
            order = s.get(OutboundOrder, ids["orders"][label])
            binding = s.get(StagingBinding, ids["bindings"][label])
            allocation = s.get(OutboundAllocation, binding.allocation_id)
            print(f"order {order.order_no} binding {binding.id}: "
                  f"valid_binding={staging_pack_service.valid_binding(s, allocation, binding)}")
        s.rollback()

        a = ids["orders"]["A"]
        b = ids["orders"]["B"]
        show("A create_shipment(20)", lambda: outbound_service.create_shipment(
            s, order_id=a, shipment_no="SHP62-A", lines=[{"binding_id": ids["bindings"]["A"],
                                                          "qty": "20"}], scope=scope))
        s.rollback()
        show("B create_shipment(30)", lambda: outbound_service.create_shipment(
            s, order_id=b, shipment_no="SHP62-B", lines=[{"binding_id": ids["bindings"]["B"],
                                                          "qty": "30"}], scope=scope))
        s.rollback()
        def try_pack():
            box = hu_service.create_hu(s, code="BOX62A-NO", owner_id=owner, hu_type="pallet",
                                       warehouse_id=wh)
            box.location_id = ids["stage_id"]
            s.flush()
            unit = packing_unit_service.open_unit(s, code="PK62A-NO", hu=box, actor="probe")
            s.flush()
            staging_pack_service.change_staged(
                s, scope=scope, unit=unit, order_id=a, binding_id=ids["bindings"]["A"],
                qty="20", command_ref="probe-pack-0063", actor="probe", unload=False)

        show("A pack 20", try_pack)
        s.rollback()
        show("A putback preview", lambda: putback_service.process(
            s, scope, "probe", {"order_id": a}, apply=False))
        s.rollback()
        show("B cancel", lambda: outbound_service.cancel_outbound_order(
            s, b, reason="0063 兼容性探针", scope=scope))
        s.rollback()


if __name__ == "__main__":
    main()
