#!/usr/bin/env python3
"""升级到 0064 后，在 0062 存量脱托暂存单上继续真实业务（当前代码 + 真实 PostgreSQL）。

    FFWMS_DATABASE_URL=<dsn>/<db> \
        backend/.venv/bin/python tools/wms-ops/upgrade_0062_0063/continue_0064.py <ids.json>

流程：
* 出库单 A（0062 拣了 40 的脱托暂存）：装箱 20 → 封箱 → 建发运单 → 关联包装单元 → 发运 20
  → 余下 20 退拣回原托 → 终止未发余量 20 → 关单（shipped 20 / waived 20）；
* 出库单 B（0062 拣了 30 的脱托暂存）：取消出库单 → 30 件退回原托、释放预占；
* 每步后核对库存/出库/任务不变量；末尾核对手在 80（收 100、实发 20）且预占 0。
"""
from __future__ import annotations

import json
import sys
from decimal import Decimal as D
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.capabilities.contracts import build_registry
from factoryflow.db import get_engine
from factoryflow.domain.models import InventoryIdentity, StockBalance, StockLedger
from factoryflow.domain.outbound import OutboundAllocation, OutboundOrder, PackingUnit, StagingBinding
from factoryflow.identity import AppPrincipal, create_principal, create_role, grant_role, set_scopes
from factoryflow.security.authorization import DataScope
from factoryflow.services import (
    disposition_service, hu_service, inventory_service, outbound_service,
    packing_unit_service, putback_service, staging_pack_service, task_service,
)

ACTOR = "verify62"


def ensure_operator(s, *, wh: int, owner: int) -> None:
    if s.scalar(select(AppPrincipal).where(AppPrincipal.code == ACTOR)) is not None:
        return
    permissions = sorted({p for c in build_registry().all() for p in c.permissions})
    create_principal(s, code=ACTOR, kind="user", password="verify-password-123")
    create_role(s, code="verify62-role", name="verify62", permissions=set(permissions))
    grant_role(s, code=ACTOR, role_code="verify62-role")
    set_scopes(s, code=ACTOR, warehouse_ids={wh}, owner_ids={owner})
    s.commit()


def invariants(s, wh: int) -> list[dict]:
    return (inventory_service.invariant_violations(s, warehouse_id=wh)
            + outbound_service.outbound_invariant_violations(s)
            + task_service.task_invariant_violations(s))


def main():
    ids = json.loads(Path(sys.argv[1]).read_text())
    wh, owner = ids["warehouse_id"], ids["owner_id"]
    stage, bin_ = ids["stage_id"], ids["bin_id"]
    out: dict = {}
    with Session(get_engine()) as s:
        ensure_operator(s, wh=wh, owner=owner)
        scope = DataScope(warehouse_ids=frozenset({wh}), owner_ids=frozenset({owner}))
        assert invariants(s, wh) == []

        # ---------------- order A: pack 20 -> seal -> shipment -> link -> ship -> putback 20 -> stop
        order_a = s.get(OutboundOrder, ids["orders"]["A"])
        binding_a = s.get(StagingBinding, ids["bindings"]["A"])
        pick_a_cmd = s.scalar(select(StockLedger.command_id).where(
            StockLedger.task_ref == "PICK62-A", StockLedger.qty_change > 0))
        assert pick_a_cmd is not None
        assert (binding_a.qty, binding_a.pick_command_id) == (D("40"), pick_a_cmd), binding_a
        box = hu_service.create_hu(s, code="BOX62A", owner_id=owner, hu_type="pallet",
                                   warehouse_id=wh)
        box.location_id = stage
        s.commit()
        unit = packing_unit_service.open_unit(s, code="PK62A", hu=box, actor=ACTOR)
        s.commit()
        out["A_packed"] = staging_pack_service.change_staged(
            s, scope=scope, unit=unit, order_id=order_a.id, binding_id=binding_a.id, qty="20",
            command_ref="verify62-pack-a", actor=ACTOR, unload=False)
        s.commit()
        s.expire_all()
        packed = s.get(StagingBinding, out["A_packed"]["binding_id"])
        left = s.get(StagingBinding, binding_a.id)
        assert packed.packing_unit_id is not None and packed.pick_command_id == pick_a_cmd
        assert (left.qty, left.identity_id, left.hu_id, left.pick_command_id) == (
            D("20"), binding_a.identity_id, None, pick_a_cmd)
        assert invariants(s, wh) == []

        packing_unit_service.seal_unit(s, unit=s.get(PackingUnit, unit.id), actor=ACTOR)
        s.commit()
        shipment = outbound_service.create_shipment(
            s, order_id=order_a.id, shipment_no="SHP62-A",
            lines=[{"binding_id": packed.id, "qty": "20"}], scope=scope, actor=ACTOR)
        s.commit()
        packing_unit_service.link_shipment(s, unit=s.get(PackingUnit, unit.id), shipment=shipment,
                                           actor=ACTOR)
        s.commit()
        outbound_service.ship(s, shipment.id, scope=scope, actor=ACTOR)
        s.commit()
        s.expire_all()
        out["A_packing_unit_state"] = s.get(PackingUnit, unit.id).state
        assert out["A_packing_unit_state"] == "shipped"
        assert invariants(s, wh) == []

        preview = putback_service.process(s, scope, ACTOR, {"order_id": order_a.id}, apply=False)
        s.rollback()
        payload = {
            "order_id": order_a.id, "digest": preview["digest"], "reason": "升级后余量退回原托",
            "observed": [{k: row[k] for k in ("step", "to_code", "qty", "hu_code", "serial_no")
                          if row[k] is not None} for row in preview["returns"]],
        }
        out["A_putback"] = putback_service.process(s, scope, ACTOR, payload, apply=True)["returns"]
        s.commit()
        assert invariants(s, wh) == []

        impact = disposition_service.dispose(s, scope, ACTOR, {"order_id": order_a.id,
                                                               "action": "stop"}, apply=False)
        s.rollback()
        disposition_service.dispose(s, scope, ACTOR, {
            "order_id": order_a.id, "action": "stop", "digest": impact["digest"],
            "reason": "客户确认余量不再交付"}, apply=True)
        s.commit()
        s.expire_all()
        order_a = s.get(OutboundOrder, order_a.id)
        line_a = order_a.lines[0]
        out["A_final"] = {"order_state": order_a.state, "shipped_qty": str(line_a.shipped_qty),
                          "waived_qty": str(line_a.waived_qty)}
        assert order_a.state == "closed"
        assert (line_a.shipped_qty, line_a.waived_qty) == (D("20"), D("20"))
        assert invariants(s, wh) == []

        # ---------------- order B: cancel the historical depalletised order
        out["B_cancel"] = outbound_service.cancel_outbound_order(
            s, ids["orders"]["B"], reason="升级后取消原脱托暂存单", scope=scope, actor=ACTOR)
        s.commit()
        s.expire_all()
        assert s.get(OutboundOrder, ids["orders"]["B"]).state == "cancelled"
        assert invariants(s, wh) == []

        # conservation: 100 received, 20 shipped, 80 back on the pallet with no claim left
        pallet_identity = s.scalar(select(OutboundAllocation).where(
            OutboundAllocation.id == binding_a.allocation_id)).identity_id
        rows = {str(r.location_id): [str(r.on_hand), str(r.reserved)]
                for r in s.scalars(select(StockBalance)).all()
                if r.identity_id == pallet_identity}
        total = sum(D(str(r.on_hand)) for r in s.scalars(select(StockBalance)).all())
        loose = s.get(InventoryIdentity, binding_a.identity_id)
        out["final"] = {
            "pallet_balance_by_location": rows,
            "warehouse_on_hand": str(total),
            "loose_identity_hu": loose.hu_id,
            "loose_identity_on_hand": str(s.scalar(select(StockBalance.on_hand).where(
                StockBalance.identity_id == loose.id)) or D(0)),
        }
        assert rows.get(str(bin_)) == ["80.0000", "0.0000"], rows
        assert total == D("80")
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
