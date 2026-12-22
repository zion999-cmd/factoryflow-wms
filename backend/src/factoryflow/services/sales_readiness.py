"""出库行按当前可分配实物核对。只产生风险依据，不生成分配或优先级。"""
from collections import defaultdict
from decimal import Decimal as D
from itertools import groupby

from sqlalchemy import func, select

from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.outbound import OutboundLine, OutboundOrder
from factoryflow.errors import ConflictError
from factoryflow.services import fulfilment_service, inventory_service, material_coverage, shelf_life


def risks(db, scope, wh, owner, now):
    line, order = OutboundLine, OutboundOrder
    claims = fulfilment_service._claims().where(*scope.predicates(order)).subquery()
    booked = select(claims.c.line_id, func.sum(claims.c.remaining).label("qty")).group_by(claims.c.line_id).subquery()
    pending = line.qty - line.shipped_qty - line.waived_qty - func.coalesce(booked.c.qty, 0)
    stmt = (fulfilment_service._lines(scope, dict(warehouse_id=wh, owner_id=owner), now)
            .outerjoin(booked, booked.c.line_id == line.id)
            .where(order.state != "draft", line.state != "cancelled", pending != 0)
            .add_columns(pending)
            .order_by(line.product_id, line.uom, order.id, line.line_no))
    for (product, uom), lines in groupby(db.execute(stmt), key=lambda r: (r[0].product_id, r[0].uom)):
        rows = list(lines)
        if any(r[-1] < 0 for r in rows):
            raise ConflictError("出库余量小于活动占用，请核对原单。")
        candidates = inventory_service.candidates(db, warehouse_id=wh, owner_id=owner, product_id=product,
                                                  qty=D("Infinity"))
        pool = [(item, db.get(InventoryIdentity, item.identity_id)) for item in candidates]
        if any(i is None or i.uom != uom for _, i in pool):
            raise ConflictError("库存单位与需求不符，请核对物料。")
        free = sum((item.allocatable for item, _ in pool), D(0))
        production = material_coverage._production(db, wh, owner, rows[0][0], None)
        totals = defaultdict(D)
        for row in rows:
            totals[row[1].id] += row[-1]
        need = sum(totals.values(), production)
        used = defaultdict(D)
        for demand, parent, sku, _, _, remaining in rows:
            gap = remaining
            for candidate, identity in pool:
                key = (parent.id, candidate.location_id, candidate.identity_id)
                capacity = candidate.allocatable - used[key]
                if not capacity or (demand.lot_code and (identity.lot is None or identity.lot.code != demand.lot_code)):
                    continue
                if shelf_life.for_identity(db, identity, wh, minimum=demand.min_remaining_days,
                                           promised_at=parent.promised_at):
                    continue
                amount = min(gap, capacity)
                used[key] += amount
                gap -= amount
                if not gap:
                    break
            if gap:
                reason = f"按原单行序未占需求 {remaining}，符合批次和效期的库存尚缺 {gap} {uom}"
            elif need > free and need > totals[parent.id]:
                reason = f"本行可覆盖，同物料未占需求 {need}，可分配 {free} {uom}，存在争用"
            else:
                continue
            yield demand.id, parent.order_no, demand.line_no, sku, reason
