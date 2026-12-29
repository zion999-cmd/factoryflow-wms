"""收货需求跟随实作及质量过账，始终保留原收货来源。"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.audit.service import record_audit
from factoryflow.domain.errors import ConflictError
from factoryflow.domain.inbound import PutawayDemand
from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.domain.task import TaskLine, WarehouseTask


def split_pending(session: Session, row: PutawayDemand, *, keep: Decimal,
                  actor: str) -> PutawayDemand:
    if not 0 < keep < row.qty:
        raise ConflictError("待上架份额已变化，请刷新后核对实物。")
    remainder = PutawayDemand(
        receipt_id=row.receipt_id, receipt_line_id=row.receipt_line_id,
        warehouse_id=row.warehouse_id, location_id=row.location_id,
        identity_id=row.identity_id, hu_id=row.hu_id, qty=row.qty - keep,
        uom=row.uom, created_at=row.created_at, state="pending",
    )
    row.qty = keep
    session.add(remainder)
    session.flush()
    record_audit(session, action="putaway.split", entity_type="putaway_demand",
                 entity_id=row.id, actor_id=actor,
                 metadata={"remaining_id": remainder.id, "remaining_qty": str(remainder.qty),
                           "keep": str(keep), "receipt_line_id": row.receipt_line_id})
    from factoryflow.services.flow_receipts import split
    split(session, row, remainder, actor)
    return remainder


def quality_plan(session: Session, balance: StockBalance,
                 qty: Decimal, *, quarantine: bool = False) -> list[tuple[PutawayDemand, Decimal, TaskLine | None]]:
    """仓库锁内确定份额。不能用库存汇总猜测一部分货物的收货单。"""
    rows = session.scalars(select(PutawayDemand).where(
        PutawayDemand.identity_id == balance.identity_id,
        PutawayDemand.location_id == balance.location_id,
        PutawayDemand.state.in_(("pending", "claimed")),
    ).order_by(PutawayDemand.id).with_for_update().execution_options(populate_existing=True)).all()
    if not rows:
        return []
    if any(row.state == "claimed" for row in rows):
        identity = session.get(InventoryIdentity, balance.identity_id)
        if (quarantine and identity.quality_status == "AVAILABLE" and identity.serial_id
                and len(rows) == 1 and qty == balance.on_hand == rows[0].qty == 1):
            from factoryflow.services.task_service import _check_claim, demand_claiming_tasks
            claims = demand_claiming_tasks(session, rows[0].id)
            if len(claims) == 1:
                task = session.get(WarehouseTask, claims[0])
                lines = [line for line in task.lines if line.putaway_demand_id == rows[0].id]
                if (task.kind == "putaway" and len(lines) == 1 and lines[0].state == "pending"
                        and not lines[0].confirmed_at and not lines[0].confirmed_qty and not lines[0].posted_qty):
                    _check_claim(session, task, lines[0])
                    return [(rows[0], qty, lines[0])]
        raise ConflictError("该库存已有上架任务，请先完成上架或取消任务并释放需求。")
    if (sum(row.qty for row in rows) != balance.on_hand or
            (qty != balance.on_hand and len({row.receipt_line_id for row in rows}) > 1)):
        raise ConflictError("相同库存存在多种来源，无法确认检验份额。请先按收货行上架分开存放。")
    plan = []
    for row in rows:
        if qty <= 0:
            break
        portion = min(qty, row.qty)
        plan.append((row, portion, None))
        qty -= portion
    return plan


def apply_quality(session: Session, plan: list[tuple[PutawayDemand, Decimal, TaskLine | None]],
                  result, actor: str) -> int:
    if result.replayed:
        raise ConflictError("该过账引用已使用，请核对原检验结果。")
    positive, = [r for r in result.ledger_rows if r.qty_change > 0]
    for row, portion, line in plan:
        if portion < row.qty:
            split_pending(session, row, keep=portion, actor=actor)
        original = row.identity_id
        row.identity_id = positive.identity_id
        from factoryflow.services.flow_receipts import quality
        quality(session, row, actor, original, result.command_id)
        if line is not None:
            line.identity_id = row.identity_id
            line.suggested_location_id = None
        record_audit(session, action="putaway.quality_changed", entity_type="putaway_demand",
                     entity_id=row.id, actor_id=actor,
                     metadata={"from": original, "to": row.identity_id,
                               "qty": str(portion), "command_id": result.command_id,
                               "task_line_id": line.id if line else None})
    return positive.identity_id
