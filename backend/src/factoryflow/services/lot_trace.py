"""按真实物料、批次及仓货主追踪。名单包含余额已清零的历史批次。"""
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, func, or_, select, true

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import InboundOrder, Receipt, ReceiptConfirmation, ReceiptLine
from factoryflow.domain.masterdata import Lot, Serial
from factoryflow.domain.models import InventoryIdentity as Identity, Location, PostingCommand, Product
from factoryflow.domain.models import StockBalance as Balance, StockLedger as Ledger
from factoryflow.domain.outbound import OutboundLine, OutboundOrder, Shipment, ShipmentLine, StagingBinding
from factoryflow.domain.production import ProductionOrder, ProductionLine, ProductionEvent as Event
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.services.production_reservation import claims as production_claims
from factoryflow.domain.reservation import ReservationAllocation as Piece, ReservationGroup as Group
from factoryflow.errors import ValidationError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services.fulfilment_service import _claims


def _page(session, query, limit, offset):
    if not 1 <= limit <= 200 or offset < 0:
        raise ValidationError("每页应为 1 到 200 条，起点不能为负。")
    # 同一条语句取得授权范围的计数与本页，空页也保留总数。
    source = query.cte("qualified")
    size = select(func.count().label("total")).select_from(source).subquery()
    page = select(source).order_by(source.c.id.desc()).offset(offset).limit(limit).subquery()
    records = session.execute(select(size.c.total, page).select_from(size.outerjoin(page, true()))
                              .order_by(page.c.id.desc())).mappings().all()
    total = records[0]["total"]
    rows = [{k: (str(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else v)
             for k, v in row.items() if k != "total"} for row in records if row["id"] is not None]
    return {"action": "lot_trace", "rows": rows,
            "result": {"total": total, "limit": limit, "offset": offset, "has_more": offset + len(rows) < total}}


def _lots(wh, owner):
    # 不以当前余额、物料的默认货主或主数据存在性证明收货。
    actual = (select(Identity.lot_id)
              .join(Ledger, Ledger.identity_id == Identity.id)
              .where(Ledger.warehouse_id == wh, Ledger.owner_id == owner, Identity.owner_id == owner,
                     Ledger.product_id == Identity.product_id, Identity.product_id == Lot.product_id,
                     Identity.lot_id == Lot.id).exists())
    return (select(Lot.id, Lot.code.label("lot_code"), Lot.supplier_lot, Lot.expiry_date,
                   Lot.product_id, Product.sku, Lot.batch_blocked)
            .join(Product, Product.id == Lot.product_id).where(actual))


def _units(stmt, wh, owner):
    return (stmt.outerjoin(Serial, and_(Serial.id == Identity.serial_id, Serial.product_id == Identity.product_id))
            .outerjoin(HandlingUnit, and_(HandlingUnit.id == Identity.hu_id, HandlingUnit.owner_id == owner,
                                          HandlingUnit.warehouse_id == wh))
            .add_columns(Serial.serial_no, HandlingUnit.code.label("hu_code")))


def _positions(wh):
    return (select(Balance.id, Location.code.label("location"), Identity.quality_status, Identity.uom,
                   Balance.on_hand.label("qty"), Balance.reserved, Balance.held)
            .select_from(Balance).join(Identity, Identity.id == Balance.identity_id)
            .join(Location, Location.id == Balance.location_id)
            .where(Balance.warehouse_id == wh, Location.warehouse_id == wh, Balance.on_hand > 0,
                   Balance.product_id == Identity.product_id, Balance.uom == Identity.uom))


def _movements(wh, owner, receipts):
    stmt = (select(Ledger.id, Ledger.at, Location.code.label("location"), Ledger.movement_type,
                   Ledger.qty_change.label("qty"), Ledger.uom, Identity.quality_status)
            .select_from(Ledger).join(Identity, Identity.id == Ledger.identity_id)
            .join(Location, Location.id == Ledger.location_id)
            .where(Ledger.warehouse_id == wh, Location.warehouse_id == wh, Ledger.owner_id == owner,
                   Ledger.product_id == Identity.product_id, Ledger.uom == Identity.uom))
    if not receipts:
        return stmt
    return (stmt.join(PostingCommand, PostingCommand.id == Ledger.command_id)
            .join(ReceiptConfirmation, ReceiptConfirmation.command_ref == PostingCommand.command_ref)
            .join(ReceiptLine, ReceiptLine.id == ReceiptConfirmation.receipt_line_id)
            .join(Receipt, Receipt.id == ReceiptLine.receipt_id)
            .join(InboundOrder, InboundOrder.id == Receipt.inbound_order_id)
            .where(Ledger.movement_type == "receipt", Ledger.qty_change > 0,
                   ReceiptLine.product_id == Identity.product_id, Receipt.owner_id == owner,
                   Receipt.warehouse_id == wh, InboundOrder.warehouse_id == wh, InboundOrder.owner_id == owner)
            .add_columns(InboundOrder.id.label("order_id"), InboundOrder.order_no, Receipt.receipt_no,
                         func.coalesce(Receipt.supplier_ref, InboundOrder.supplier_ref).label("supplier_ref")))


def _reserved(wh, owner):
    return (_claims().with_only_columns(Piece.id, Group.created_at.label("at"), Location.code.label("location"),
                                        OutboundOrder.id.label("order_id"), OutboundOrder.order_no, OutboundOrder.customer_ref, Identity.uom,
                                        (Piece.qty - Piece.fulfilled_qty).label("qty"))
            .where(OutboundOrder.warehouse_id == wh, OutboundOrder.owner_id == owner))


def _usage(wh, owner):
    # 只有真实生产任务对应的身份可以作为生产去向。制造系统反馈不再推导一笔库存出账。
    return (select(Event.id, Event.at, Event.action, Event.event_no, Event.qty, Event.issued_qty, Identity.uom,
                   ProductionOrder.id.label("order_id"), ProductionOrder.order_no, Location.code.label("location"))
            .select_from(Event).join(ProductionLine, ProductionLine.id == Event.line_id)
            .join(ProductionOrder, ProductionOrder.id == ProductionLine.order_id)
            .join(WarehouseTask, WarehouseTask.id == Event.task_id)
            .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
            .join(Identity, Identity.id == TaskLine.identity_id)
            .join(Location, Location.id == ProductionOrder.location_id)
            .where(Event.warehouse_id == wh, Event.owner_id == owner,
                   Event.action.in_(("deliver", "handover", "consume", "return")),
                   ProductionOrder.owner_id == owner, ProductionOrder.warehouse_id == wh,
                   WarehouseTask.warehouse_id == wh, WarehouseTask.kind == "production",
                   TaskLine.state == "posted", TaskLine.actual_to_location_id == Location.id,
                   TaskLine.line_no == 1, Location.warehouse_id == wh, TaskLine.product_id == Identity.product_id,
                   ProductionLine.product_id == Identity.product_id, ProductionLine.uom == Identity.uom))


def _shipped(wh, owner):
    return (select(ShipmentLine.id, Shipment.shipped_at.label("at"), Shipment.shipment_no,
                   OutboundOrder.id.label("order_id"), OutboundOrder.order_no, OutboundOrder.customer_ref,
                   ShipmentLine.qty, ShipmentLine.uom)
            .select_from(ShipmentLine).join(Identity, Identity.id == ShipmentLine.identity_id)
            .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
            .join(OutboundOrder, OutboundOrder.id == Shipment.outbound_order_id)
            .join(StagingBinding, StagingBinding.id == ShipmentLine.binding_id)
            .join(OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id)
            .where(Shipment.state == "shipped", ShipmentLine.state == "shipped", Shipment.warehouse_id == wh,
                   OutboundOrder.warehouse_id == wh, OutboundOrder.owner_id == owner,
                   OutboundLine.order_id == OutboundOrder.id, OutboundLine.product_id == Identity.product_id,
                   ShipmentLine.uom == Identity.uom))


def query(session, scope, context, payload):
    owner, wh = payload.get("owner_id"), payload.get("warehouse_id")
    if not owner or not wh:
        raise ValidationError("请明确选择仓库和货主。")
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    view = payload.get("view", "lots")
    permission = {"usage": "production.read", "production": "production.read", "receipts": "inbound.read", "reserved": "outbound.read", "shipped": "outbound.read"}.get(view)
    if permission:
        if not context:
            raise PermissionDenied("查看相关单据需要相应的业务权限。")
        context.require_permissions({permission})
    allowed = {"warehouse_id", "owner_id", "action", "view", "lot_id", "product_id", "limit", "offset"}
    if view == "lots":
        allowed.add("search")
    if set(payload) - allowed:
        raise ValidationError("当前批次追溯不支持所选条件，请按仓库、货主和批次查询。")
    options = (payload.get("limit", 25), payload.get("offset", 0))
    lots = _lots(wh, owner)
    if "product_id" in payload:
        lots = lots.where(Lot.product_id == payload["product_id"])
    if "lot_id" in payload:
        lots = lots.where(Lot.id == payload["lot_id"])
    if view == "lots":
        term = payload.get("search", "").strip()
        if term:
            lots = lots.where(or_(*(col.icontains(term, autoescape=True)
                                    for col in (Product.sku, Lot.code, Lot.supplier_lot))))
        return _page(session, lots, *options)
    if not payload.get("lot_id"):
        raise ValidationError("请先从本仓货主的批次中选择。")
    selected = session.execute(lots).mappings().one_or_none()
    if not selected:
        raise ScopeViolation("未找到可追溯的批次。")
    if view == "positions":
        stmt = _positions(wh)
    elif view == "usage":
        stmt = _usage(wh, owner)
    elif view == "production":
        stmt = (production_claims(wh, owner).where(
            Location.warehouse_id == wh, ProductionLine.product_id == Identity.product_id,
            ProductionLine.uom == Identity.uom, Group.uom == Identity.uom)
            .with_only_columns(Piece.id, Group.created_at.label("at"), Location.code.label("location"),
                               ProductionOrder.id.label("order_id"), ProductionOrder.order_no, Identity.uom,
                               (Piece.qty - Piece.fulfilled_qty).label("qty")))
    elif view == "reserved":
        stmt = _reserved(wh, owner)
    elif view == "shipped":
        stmt = _shipped(wh, owner)
    elif view in ("movements", "receipts"):
        stmt = _movements(wh, owner, view == "receipts")
    else:
        raise ValidationError("请选择有效的追溯视角。")
    stmt = _units(stmt, wh, owner).where(Identity.owner_id == owner, Identity.lot_id == selected["id"],
                                         Identity.product_id == selected["product_id"])
    answer = _page(session, stmt, *options)
    answer["result"].update(sku=selected["sku"], lot_code=selected["lot_code"], view=view)
    return answer
