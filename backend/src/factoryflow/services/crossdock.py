"""采购收货份额分流。计划只改变待办归属与原出库预占，实作仍走拣货。"""

from decimal import Decimal

from sqlalchemy import func, select

from factoryflow.audit.service import record_audit
from factoryflow.domain.inbound import PutawayDemand, Receipt
from factoryflow.domain.models import InventoryIdentity, Location, Product, Warehouse
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.outbound import (
    OUTBOUND_TERMINAL,
    OutboundAllocation,
    OutboundLine,
    OutboundOrder,
)
from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.domain.task import TASK_OPEN, TaskLine, WarehouseTask
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import authorize_putaway_demand_rows
from factoryflow.services import (
    inventory_service,
    masterdata_service,
    outbound_service as outbound,
    query_service,
    putaway_service,
    receipt_settlement,
    reservation_service,
    shelf_life,
)
from factoryflow.services.document_review_service import _lock, _author

READ = ("inbound.read", "outbound.read", "stock.read")
BIND = (*READ, "outbound.allocate", "outbound.reserve")
UNDO = (*READ, "outbound.cancel")


def source(db, scope, data):
    wh, owner = data["warehouse_id"], data["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    row = db.scalar(
        query_service._visible_demands(scope).where(
            PutawayDemand.id == data["demand_id"],
            PutawayDemand.warehouse_id == wh,
            Receipt.owner_id == owner,
        )
    )
    if not row:
        raise ScopeViolation("收货份额不可用。")
    authorize_putaway_demand_rows(db, scope, [row])
    receipt, order = receipt_settlement.authorize(db, row.receipt_id, scope)
    if (
        receipt.kind != "supplier"
        or order.kind != "supplier"
        or row.state != "pending"
        or receipt.dock_location_id != row.location_id
        or db.get(Location, row.location_id).kind != "dock"
    ):
        raise ConflictError("请选取采购收货月台上尚未认领的待上架份额。")
    identity = db.get(InventoryIdentity, row.identity_id)
    if not all(
        item and item.active
        for item in (
            db.get(Warehouse, wh),
            db.get(Owner, owner),
            db.get(Location, row.location_id),
            db.get(Product, identity.product_id),
        )
    ):
        raise ConflictError("仓库、货主、月台或物料已停用。")
    return row


def available(db, row):
    item = inventory_service.available(
        db, location_id=row.location_id, identity_id=row.identity_id
    )
    if item.allocatable <= 0:
        raise ConflictError(
            "月台没有可承诺的库存，请核对分配策略、质量、冻结与已有占用。"
        )
    return item


def candidate(db, scope, order, line, row, amount):
    identity = db.get(InventoryIdentity, row.identity_id)
    if (
        line.product_id != identity.product_id
        or line.uom != row.uom
        or identity.owner_id != order.owner_id
        or row.warehouse_id != order.warehouse_id
        or row.qty != amount
        or row.state != "pending"
    ):
        raise ConflictError("越库来源和出库需求不一致。")
    authorize_putaway_demand_rows(db, scope, [row])
    validate_stock_quantity(db.get(Product, line.product_id), amount, line.uom)
    shelf_life.require_identity(db, identity.id, row.warehouse_id, demand=line)
    return available(db, row)


def options(db, scope, data):
    row = source(db, scope, data)
    item = available(db, row)
    identity = db.get(InventoryIdentity, row.identity_id)
    stmt = (
        query_service._outbound_filters(
            scope, row.warehouse_id, identity.owner_id, data.get("search")
        )
        .join(OutboundLine)
        .where(
            OutboundOrder.state.not_in(OUTBOUND_TERMINAL),
            OutboundOrder.staging_location_id.is_not(None),
            OutboundLine.product_id == identity.product_id,
            OutboundLine.uom == row.uom,
            OutboundLine.qty > OutboundLine.allocated_qty,
            OutboundLine.waived_qty == 0,
        )
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    limit, offset = data.get("limit", 25), data.get("offset", 0)
    rows = []
    for order, line in db.execute(
        stmt.add_columns(OutboundLine)
        .order_by(OutboundOrder.id, OutboundLine.id)
        .offset(offset)
        .limit(limit)
    ):
        remaining = line.qty - line.allocated_qty
        stage = db.get(Location, order.staging_location_id)
        if not stage or stage.warehouse_id != row.warehouse_id:
            raise ScopeViolation("暂存位不可用。")
        problem = shelf_life.for_identity(
            db,
            identity,
            row.warehouse_id,
            expected_code=line.lot_code,
            minimum=line.min_remaining_days,
            promised_at=order.promised_at,
        )
        rows.append(
            dict(
                order_id=order.id,
                order_no=order.order_no,
                line_no=line.line_no,
                stage=stage.code,
                staging_location_id=stage.id,
                remaining=str(remaining),
                lot_code=line.lot_code,
                reason=shelf_life.MESSAGES[problem] if problem else None,
                maximum=str(
                    0 if problem else min(row.qty, item.allocatable, remaining)
                ),
            )
        )
    return dict(total=total, offset=offset, limit=limit, rows=rows)


def write(db, scope, actor, data, *, undo):
    wh, owner = data["warehouse_id"], data["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    _lock(db, wh)
    for right in UNDO if undo else BIND:
        _author(db, actor, right, wh, owner)
    order = db.get(OutboundOrder, data["order_id"])
    if not order or (wh, owner) != (order.warehouse_id, order.owner_id):
        raise ScopeViolation("出库单不可用。")
    outbound._lock_order(db, order, scope)
    if order.state in OUTBOUND_TERMINAL:
        raise ConflictError("出库单已结束。")
    if undo:
        return unbind(db, order, actor, data)
    row = source(db, scope, data)
    from factoryflow.services.flow_receipts import check_work
    check_work(db, [row])
    line = next((l for l in order.lines if l.line_no == data["line_no"]), None)
    amount = Decimal(data["qty"])
    if (
        not line
        or line.waived_qty
        or amount <= 0
        or amount > min(line.qty - line.allocated_qty, row.qty)
    ):
        raise ConflictError("数量须在实收待上架量与未分配需求量之内。")
    if (
        row.identity_id != data["identity_id"]
        or order.staging_location_id != data["staging_location_id"]
    ):
        raise ConflictError("实物身份或指定暂存位已变化，请刷新。")
    stage = outbound._assert_staging_location(db, order.staging_location_id, wh)
    if (
        not stage.active
        or stage.id == row.location_id
        or masterdata_service.location_is_allocatable(db, stage)
    ):
        raise ConflictError("必须使用独立且不可分配的发运暂存位。")
    if outbound._unreserved_plans(db, order):
        raise ConflictError("请先预占或撤销本单已有的分配计划。")
    if amount < row.qty:
        putaway_service.split_pending(db, row, keep=amount, actor=actor)
    # Inner references belong to the transaction. Replays are served by the gateway.
    from uuid import uuid4

    ref = "dock-" + uuid4().hex
    result = outbound.allocate_order(
        db,
        order_id=order.id,
        scope=scope,
        actor=actor,
        command_ref=ref,
        lines=[line.line_no],
        dock=(row, amount),
    )
    if len(result["allocations"]) != 1:
        raise ConflictError("未能唯一绑定收货份额。")
    allocation = db.get(OutboundAllocation, result["allocations"][0]["id"])
    row.state = "claimed"
    db.flush()
    reserved = outbound.reserve_order(
        db, order_id=order.id, command_ref=ref, scope=scope, actor=actor
    )
    if (
        allocation.dock_demand_id != row.id
        or reserved["groups"] != [allocation.reservation_group_id]
        or allocation.qty != amount
        or Decimal(reserved["reserved"]) != amount
    ):
        raise ConflictError("越库预占不符，请核实库存。")
    return audit(db, actor, allocation, order, "bound")


def audit(db, actor, allocation, order, state, reason=None):
    result = dict(
        order_id=order.id,
        order_no=order.order_no,
        allocation_id=allocation.id,
        demand_id=allocation.dock_demand_id,
        qty=str(allocation.qty),
        state=state,
    )
    record_audit(
        db,
        action="crossdock." + state,
        entity_type="outbound_allocation",
        entity_id=allocation.id,
        actor_id=actor,
        metadata=dict(result, reason=reason),
    )
    return result


def unbind(db, order, actor, data):
    a = db.get(OutboundAllocation, data["allocation_id"])
    if (
        not a
        or not a.dock_demand_id
        or a.order_line_id not in {l.id for l in order.lines}
    ):
        raise ScopeViolation("本单无此越库分配。")
    if not data["reason"].strip():
        raise ValidationError("请填写解除原因。")
    if (
        a.state != "reserved"
        or a.picked_qty
        or a.shipped_qty
        or db.scalar(
            select(TaskLine.id)
            .join(WarehouseTask)
            .where(
                TaskLine.outbound_allocation_id == a.id,
                WarehouseTask.state.in_(TASK_OPEN),
            )
        )
    ):
        raise ConflictError("请先处理在办任务和已拣货物。已发部分请走原单余量处置。")
    group = reservation_service.release(
        db,
        group_id=a.reservation_group_id,
        command_ref=f"dock-release:{a.id}",
        reason=data["reason"],
        warehouse_id=order.warehouse_id,
    )
    if group.state != "released":
        raise ConflictError("原预占未能释放。")
    line = db.get(OutboundLine, a.order_line_id)
    a.state = "released"
    line.allocated_qty -= a.qty
    line.short_qty = line.qty - line.allocated_qty
    if not line.picked_qty:
        line.state = "partially_allocated" if line.allocated_qty else "open"
    if not any(l.picked_qty for l in order.lines):
        order.state = (
            "partially_allocated"
            if any(l.allocated_qty for l in order.lines)
            else "open"
        )
    reconcile_demand(db, a, actor)
    return audit(db, actor, a, order, "released", data["reason"])


def reconcile_demand(db, allocation, actor):
    """Preserve shipped evidence. Only the physically returned remainder becomes pending."""
    row = db.get(PutawayDemand, allocation.dock_demand_id)
    if (
        row is None
        or row.state not in ("claimed", "done")
        or row.qty != allocation.qty
        or row.identity_id != allocation.identity_id
        or row.location_id != allocation.location_id
        or row.hu_id != allocation.hu_id
        or row.uom != allocation.uom
    ):
        raise ConflictError("越库实物与原收货份额不符，停止操作。")
    if allocation.state == "released":
        if allocation.shipped_qty:
            if allocation.picked_qty != allocation.shipped_qty:
                raise ConflictError("请先办理未发部分退拣。")
            putaway_service.split_pending(
                db, row, keep=allocation.shipped_qty, actor=actor
            )
            row.state = "done"
        else:
            row.state = "pending"
    else:
        row.state = "done" if allocation.picked_qty == row.qty else "claimed"
    from factoryflow.services.flow_receipts import routed
    routed(db, row, actor, allocation)
    db.flush()


def require_origin(db, allocation, target):
    if not allocation or not allocation.dock_demand_id:
        raise ConflictError("退回月台须有原收货越库关联。")
    row = db.get(PutawayDemand, allocation.dock_demand_id)
    if (
        not row
        or allocation.state == "released"
        or row.state not in ("claimed", "done")
        or row.warehouse_id != target.warehouse_id
        or row.location_id != target.id
        or allocation.location_id != target.id
        or allocation.identity_id != row.identity_id
        or allocation.hu_id != row.hu_id
        or allocation.uom != row.uom
        or allocation.qty != row.qty
    ):
        raise ConflictError("原越库月台或实物份额不符，拒绝退回。")
