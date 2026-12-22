"""逆向单据的实绩关联、检验和分步退供。所有写入在当前事务内完成。"""
from decimal import Decimal as D
from hashlib import sha256
import json

from sqlalchemy import select, func, case
from factoryflow.audit.service import record_audit
from factoryflow.audit.models import AuditEvent
from factoryflow.domain.returns import (
    ReturnOrder, ReturnReceipt, ReturnLine, ReverseDocument, ReverseLine, ReverseStep as Step,
)
from factoryflow.domain.models import (
    StockBalance, StockLedger, PostingCommand, InventoryIdentity, Location, Product,
)
from factoryflow.domain.inbound import Receipt, ReceiptLine, ReceiptHuAllocation
from factoryflow.domain.outbound import Shipment, ShipmentLine, OutboundOrder
from factoryflow.domain.masterdata import Lot, Serial, QualityTransition
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.posting import PostingLine, post, compute_payload_hash
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import authorize_return_resources, authorize_reverse_document
from factoryflow.services import document_review_service as review, return_service as core
from factoryflow.services import reservation_service as reservations


def decimal_qty(session, product_id, value):
    amount = D(value)
    product = session.get(Product, product_id)
    if (not amount.is_finite() or amount <= 0 or amount >= 10**16 or amount != round(amount, 4)
            or (not product.decimals_allowed and amount != int(amount))
            or (product.serial_controlled and amount != 1)):
        raise ValidationError("请核实基本单位、数量精度和序列件件数。")
    return amount


def demand():
    return case(((ReturnOrder.state.in_(("closed", "cancelled"))) |
                 (ReturnLine.state.in_(("closed", "cancelled"))), ReturnLine.received_qty),
                else_=ReturnLine.expected_qty)


def budget(session, line_id):
    return session.scalar(select(func.coalesce(func.sum(demand()), 0)).join_from(
        ReturnLine, ReturnOrder, ReturnOrder.id == ReturnLine.order_id
    ).where(ReturnLine.shipment_line_id == line_id))


def source(session, order, line):
    original = session.get(ShipmentLine, line.shipment_line_id) if line.shipment_line_id else None
    shipment = session.get(Shipment, original.shipment_id) if original else None
    out = session.get(OutboundOrder, shipment.outbound_order_id) if shipment else None
    identity = session.get(InventoryIdentity, original.identity_id) if original else None
    if not (shipment and shipment.id == order.shipment_id and out and identity
            and original.state == shipment.state == "shipped"
            and out.warehouse_id == shipment.warehouse_id == order.warehouse_id
            and out.owner_id == identity.owner_id == order.owner_id
            and identity.product_id == line.product_id and line.uom == original.uom == identity.uom):
        raise core.ReturnError("原发运行、仓库、货主、物料或单位不符，禁止收货。")
    if budget(session, original.id) > original.qty:
        raise core.ReturnError("累计退货申请已超过原发运数量，请核实历史单据。")
    return identity


def confirm_source(session, order, line, qty, batch):
    identity = source(session, order, line)
    decimal_qty(session, line.product_id, qty)
    lot = session.get(Lot, identity.lot_id).code if identity.lot_id else None
    if batch != lot:
        raise core.ReturnError("请核对实物批次与原发运批次。")


def _ledger(session, ref, movement, qty):
    rows = session.scalars(select(StockLedger).join(PostingCommand,
        StockLedger.command_id == PostingCommand.id).where(PostingCommand.command_ref == ref,
        StockLedger.movement_type == movement, StockLedger.qty_change == qty)).all()
    if len(rows) != 1:
        raise ConflictError("找不到唯一的实绩流水，请核实原单。")
    return rows[0]


def intake(session, order, receipt, line, qty, ref, actor):
    row = _ledger(session, ref, "return_receipt", qty)
    if (row.location_id, row.owner_id, row.product_id, row.uom) != (
            receipt.location_id, order.owner_id, line.product_id, line.uom):
        raise ConflictError("收货流水与退货实物不符。")
    session.add(Step(order_id=order.id, receipt_id=receipt.id, line_no=line.line_no, ledger_id=row.id,
        action="receive", qty=qty, actor=actor, evidence=receipt.receipt_no,
        command_ref=f"receipt:{row.id}", digest=receipt.request_digest))
    session.flush()


def _outstanding(session, balance):
    # Different receipts can share one quarantine balance. Sum only the slices still there.
    net = func.sum(case((Step.action == "receive", Step.qty), else_=-Step.qty))
    return session.execute(select(Step.ledger_id, net).join(StockLedger,
        StockLedger.id == Step.ledger_id).where(Step.action.in_(("receive", "release", "block")),
        StockLedger.identity_id == balance.identity_id, StockLedger.location_id == balance.location_id
    ).group_by(Step.ledger_id).having(net > 0)).all()


def protect(session, balance, amount, *, exclude=None):
    pending = sum(qty for key, qty in _outstanding(session, balance) if key != exclude)
    unresolved = session.scalars(select(Step.qty).join(QualityTransition,
        QualityTransition.command_ref == Step.quality_ref).where(
            Step.action == "block", QualityTransition.to_identity_id == balance.identity_id,
            QualityTransition.location_id == balance.location_id,
            ~Step.id.in_(select(Step.block_id).where(Step.block_id.is_not(None))))).all()
    if balance.on_hand - pending - sum(unresolved) < amount:
        raise ConflictError("该数量属于客户退回待检实物，请从原退货单检验处置。")


def compatible_inspection(session, balance, amount, actor, approve, command, reason):
    """旧质检入口必须明确判定，且只允许唯一可证明的归属。"""
    entries = _outstanding(session, balance)
    if not entries:
        return
    if len(entries) != 1 or balance.on_hand != entries[0][1]:
        raise ConflictError("同一位置存在多种待检来源，请选择原实收凭证。")
    key, left = entries[0]
    intake = session.scalar(select(Step).where(Step.ledger_id == key, Step.action == "receive"))
    order = session.get(ReturnOrder, intake.order_id)
    _check_intake(session, order, intake)
    if order.state in ("closed", "cancelled") or amount > left:
        raise ConflictError("原实收余量或状态不符。")
    log = [s for s in steps(session, order) if s.ledger_id == key]
    if log[-1].action in ("pass", "fail"):
        raise ConflictError("请在退货单上执行原检验结论。")
    for action in (("pass", "release") if approve else ("fail", "block")):
        ref = sha256(f"inspection:{action}:{command}".encode()).hexdigest()
        _write(session, order, actor, dict(action=action, command_ref=ref, evidence=reason or command),
               line_no=intake.line_no, qty=amount, receipt_id=intake.receipt_id, ledger_id=key,
               quality_ref=command if action in ("release", "block") else None)
    return key


def steps(session, order):
    key = Step.order_id if isinstance(order, ReturnOrder) else Step.document_id
    return session.scalars(select(Step).where(key == order.id).order_by(Step.id)).all()


def _sum(events, action):
    return sum((event.qty for event in events if event.action == action), D(0))


def _write(session, obj, actor, data, **kwargs):
    event = Step(**({"order_id": obj.id} if isinstance(obj, ReturnOrder) else {"document_id": obj.id}),
                 actor=actor, action=data["action"], command_ref=data["command_ref"],
                 digest=_digest(data, actor), evidence=data["evidence"], **kwargs)
    session.add(event)
    session.flush()
    record_audit(session, action="reverse." + event.action, entity_type="reverse_step",
                 entity_id=event.id, actor_id=actor, metadata={
                     "order": event.order_id, "document": event.document_id, "line": event.line_no,
                     "qty": str(event.qty), "evidence": event.evidence, "ledger": event.ledger_id,
                     "command": event.command_ref, "allocation": event.allocation_id})
    return event


def _digest(data, actor):
    return sha256(json.dumps([actor, data], sort_keys=True).encode()).hexdigest()


def _check_intake(session, order, step):
    receipt = session.get(ReturnReceipt, step.receipt_id)
    line = next((x for x in order.lines if x.line_no == step.line_no), None)
    if not line or not receipt or receipt.return_order_id != order.id:
        raise ConflictError("请核实原退货行。")
    identity = source(session, order, line)
    ref = f"return:{receipt.receipt_no}:{line.line_no}"
    row = _ledger(session, ref if len(ref) <= 64 else sha256(ref.encode()).hexdigest(),
                  "return_receipt", step.qty)
    actual = session.get(InventoryIdentity, row.identity_id)
    if not (row.id == step.ledger_id and row.location_id == receipt.location_id
            and row.warehouse_id == order.warehouse_id and row.owner_id == order.owner_id
            and actual.quality_status == "QUARANTINE" and actual.owner_id == identity.owner_id
            and actual.product_id == identity.product_id and actual.uom == identity.uom
            and actual.lot_id == identity.lot_id and actual.serial_id == identity.serial_id):
        raise ConflictError("原发运和实收凭据不一致，请核实。")
    return row


def customer(session, scope, order, events, actor, data):
    action = data["action"]
    if order.state in ("closed", "cancelled"):
        raise ConflictError("退货单已结束。")
    if action in ("close", "cancel", "reject"):
        if action == "reject" and any(line.received_qty for line in order.lines):
            raise ConflictError("已有实收，请先处理实物，再取消余量。")
        if any(s.action == "block" and not any(x.block_id == s.id for x in events) for s in events):
            raise ConflictError("不合格退货须先确认返工交接或完成审批报废。")
        for line in order.lines:
            rows = [s for s in events if s.line_no == line.line_no]
            if line.received_qty != _sum(rows, "receive"):
                raise ConflictError("存量实收证据不完整，不得结清。")
            if action == "close" and line.expected_qty != line.received_qty:
                raise ConflictError("尚有未收实物，请继续收货或注明差异取消余量。")
            for step in rows:
                if step.action == "receive":
                    _check_intake(session, order, step)
                    outcomes = [e for e in rows if e.ledger_id == step.ledger_id and
                                e.action in ("release", "block")]
                    if sum(e.qty for e in outcomes) != step.qty:
                        raise ConflictError("请先逐笔检验并处置实收数量。")
        for line in order.lines:
            line.state = "closed" if line.received_qty else "cancelled"
        order.state = "closed" if action == "close" else "cancelled"
        return _write(session, order, actor, data)

    if action == "rework":
        blocked = pending_block(session, order, data["block_id"])
        return disposition(session, order, actor, blocked, data)
    intake = next((s for s in events if s.id == data.get("intake_id") and s.action == "receive"), None)
    if not intake:
        raise ConflictError("请选择本单的实收凭证。")
    row = _check_intake(session, order, intake)
    log = [s for s in events if s.ledger_id == row.id]
    remaining = intake.qty - _sum(log, "release") - _sum(log, "block")
    if remaining <= 0:
        raise ConflictError("本次实收已完全处置。")
    actions = {"receive"} | ({log[-1].action} if log[-1].action in ("pass", "fail") else set())
    if action in ("pass", "fail"):
        if actions != {"receive"}:
            raise ConflictError("已有检验结论，请勿重复判定。")
    elif action in ("release", "block"):
        passed = action == "release"
        if actions != {"receive", "pass" if passed else "fail"}:
            raise ConflictError("应按原检验结论处理，不得提前放行或重复处置。")
        core.release_quarantine(session, location_id=row.location_id, identity_id=row.identity_id,
            qty=remaining, command_ref=f"ret-qa:{row.id}", approve=passed, actor=actor,
            reason=data["evidence"], scope=scope, actor_type="user", return_ledger=row.id)
    else:
        raise ValidationError("未知检验动作。")
    return _write(session, order, actor, data, ledger_id=row.id, qty=remaining,
                  quality_ref=f"ret-qa:{row.id}" if action in ("release", "block") else None,
                  line_no=intake.line_no, receipt_id=intake.receipt_id)


def mode(session, doc):
    approval = session.scalar(select(AuditEvent).where(
        AuditEvent.action == "reverse.approved", AuditEvent.entity_type == "reverse_document",
        AuditEvent.entity_id == str(doc.id)).order_by(AuditEvent.id.desc()))
    return (approval.sanitized_metadata or {}).get("mode") if approval else None


def _piece(session, doc, line, rows):
    reserve = next((x for x in rows if x.action == "reserve"), None)
    if not reserve:
        return None
    piece = session.get(ReservationAllocation, reserve.allocation_id)
    if not piece or (piece.group.source_type, piece.group.source_id, piece.group.source_line,
                     piece.identity_id, piece.location_id, piece.remaining) != (
            "supplier_return", str(doc.id), str(line.id), line.identity_id, line.location_id,
            line.qty - _sum(rows, "ship")):
        raise ConflictError("原退供占用不符，拒绝动用其他占用。")
    return piece


def _physical(session, line):
    from factoryflow.services.outbound_service import _assert_pick_reachable
    item = session.get(InventoryIdentity, line.identity_id)
    decimal_qty(session, item.product_id, line.qty)
    if not session.get(Location, line.location_id).active:
        raise ConflictError("原退供位置已停用。")
    if line.hu_id:
        hu = session.get(HandlingUnit, line.hu_id)
        if not hu or hu.parent_hu_id or hu.location_id != line.location_id:
            raise ConflictError("容器已移动或存在嵌套，请核实。")
        from factoryflow.services import hu_service, packing_unit_service
        if hu_service.descendants(session, hu) or packing_unit_service.live_unit_state(session, hu):
            raise ConflictError("请先解除嵌套或处理既有发运包装。")
        _assert_pick_reachable(session, line)
    _, reason = core._reverse_available(session, location_id=line.location_id, identity_id=item.id)
    if reason != "ok":
        raise ConflictError("退供实物已受保护或库位不可作业。")
    return item


def supplier(session, doc, events, actor, data):
    action = data["action"]
    if doc.kind != "supplier_return" or any(e.action in ("close", "cancel") for e in events):
        raise ConflictError("单据不属于待处理的供应商退货。")
    core._assert_persisted_lines_match_identities(session, doc)
    core._assert_approved_facts_unchanged(session, doc)
    if action == "close":
        if doc.state != "posted":
            raise ConflictError("实际发运尚未完成，请核实剩余数量。")
        return _write(session, doc, actor, data)
    if doc.state != "approved":
        raise ConflictError("请核实单据是否已经批准或已发运。")
    if action == "cancel":
        for line in doc.lines:
            rows = [x for x in events if x.line_no == line.line_no]
            if _sum(rows, "pick") - _sum(rows, "unpick") != _sum(rows, "ship"):
                raise ConflictError("存在未交接的已拣实物，请先退拣。")
            piece = _piece(session, doc, line, rows)
            if piece and piece.remaining:
                reservations.release(session, group_id=piece.group_id, warehouse_id=doc.warehouse_id,
                    command_ref=f"rma-cancel:{line.id}", reason=data["evidence"])
            line.state = "posted" if _sum(rows, "ship") else "cancelled"
        doc.state = "cancelled"
        return _write(session, doc, actor, data)
    if mode(session, doc) != "dispatch":
        raise ConflictError("仅审批凭据不能授权发运，须取消未执行单并重新申请分步退供。")
    core._assert_receipt_provenance(session, warehouse_id=doc.warehouse_id, receipt_id=doc.receipt_id,
        lines=[dict(location_id=l.location_id, identity_id=l.identity_id, qty=l.qty) for l in doc.lines],
        exclude_document_id=doc.id)
    line = next((l for l in doc.lines if l.line_no == data.get("line_no")), None)
    if not line:
        raise ValidationError("请选择本单明细行。")
    rows = [e for e in events if e.line_no == line.line_no]
    piece = _piece(session, doc, line, rows)
    item = _physical(session, line)
    qty = decimal_qty(session, item.product_id, data["qty"])
    picked = _sum(rows, "pick") - _sum(rows, "unpick")
    shipped = _sum(rows, "ship")
    ledger = None
    if action == "reserve":
        if piece or qty != line.qty:
            raise ConflictError("只能按本行批准量预占一次。")
        group = reservations.create_reservation(session, warehouse_id=doc.warehouse_id,
            source_type="supplier_return", source_id=str(doc.id), source_line=str(line.id),
            owner_id=item.owner_id, product_id=item.product_id, uom=line.uom, qty=qty,
            pins=[(line.location_id, item.id, qty)], command_ref=f"rma-reserve:{line.id}")
        piece, = group.allocations
        if piece.remaining != qty or (piece.identity_id, piece.location_id) != (item.id, line.location_id):
            raise ConflictError("无法足额预占原单实物。")
    elif not piece or piece.state != "open" or qty > piece.remaining:
        raise ConflictError("请核对退供预占及剩余量。")
    elif action == "pick":
        if picked + qty > line.qty:
            raise ConflictError("超出未拣余量。")
    elif action in ("unpick", "ship"):
        if qty > picked - shipped:
            raise ConflictError("超出已拣未发数量。")
        if action == "ship":
            step = _write(session, doc, actor, data, qty=qty, line_no=line.line_no, allocation_id=piece.id)
            ref = f"rma-ship:{step.id}"
            entries = [PostingLine(location_id=line.location_id, product_id=item.product_id,
                identity_id=item.id, owner_id=item.owner_id, hu_id=item.hu_id, qty_change=-qty,
                uom=line.uom, movement_type="supplier_return", actor=actor,
                note=f"supplier_return {doc.doc_no}")]
            reservations.fulfil(session, allocation_id=piece.id, qty=qty, warehouse_id=doc.warehouse_id)
            post(session, command_ref=ref, payload_hash=compute_payload_hash(entries), lines=entries)
            ledger = _ledger(session, ref, "supplier_return", -qty)
            step.ledger_id = ledger.id
            if shipped + qty == line.qty:
                line.state = "posted"
            if all(l.state == "posted" for l in doc.lines):
                doc.state, doc.posted_at = "posted", core._now()
            session.flush()
            return step
    else:
        raise ValidationError("退供动作无效。")
    return _write(session, doc, actor, data, qty=qty, line_no=line.line_no, allocation_id=piece.id)


def change(session, scope, actor, data, permission):
    if not data["evidence"].strip() or not data["command_ref"].strip():
        raise ValidationError("请填写现场依据和业务凭证号。")
    buying = permission == "return.supplier"
    def load():
        if buying:
            return authorize_reverse_document(session, scope, document_id=data["document_id"])
        return authorize_return_resources(session, scope, order_id=data["order_id"])
    wh = load().warehouse_id
    review._lock(session, wh)
    obj = load()
    if obj.warehouse_id != wh:
        raise ConflictError("仓库已经改变。")
    owner = session.get(Receipt, obj.receipt_id).owner_id if buying and obj.receipt_id else getattr(obj, "owner_id", None)
    if not owner:
        raise ScopeViolation("请核实来源货主。")
    review._author(session, actor, permission, wh, owner)
    old = session.scalar(select(Step).where(Step.command_ref == data["command_ref"]))
    if old:
        if old.digest != _digest(data, actor):
            raise ConflictError("凭证已用于不同命令。")
        return {"step_id": old.id, "state": obj.state, "replayed": True}
    events = steps(session, obj)
    if data["version"] != len(events) + 1:
        raise ConflictError("单据实绩已变更，请刷新后核实。")
    step = (supplier(session, obj, events, actor, data) if buying else
            customer(session, scope, obj, events, actor, data))
    return {"step_id": step.id, "state": obj.state, "replayed": False}


def _identity(session, item):
    def name(model, key, attr="code"):
        return getattr(session.get(model, key), attr) if key else None
    return {"sku": name(Product, item.product_id, "sku"), "product_id": item.product_id,
            "identity_id": item.id, "lot": name(Lot, item.lot_id),
            "serial": name(Serial, item.serial_id, "serial_no"), "hu": name(HandlingUnit, item.hu_id),
            "quality": item.quality_status, "uom": item.uom}


def page(session, scope, data):
    if "order_id" in data or "document_id" in data:
        buying = "document_id" in data
        obj = (authorize_reverse_document(session, scope, document_id=data["document_id"]) if buying
               else authorize_return_resources(session, scope, order_id=data["order_id"]))
        if buying and obj.kind != "supplier_return":
            raise ValidationError("请选择供应商退货。")
        events = steps(session, obj)
        rows, history = [], []
        if buying:
            source_no = session.get(Receipt, obj.receipt_id).receipt_no
        else:
            source_no = session.get(Shipment, obj.shipment_id).shipment_no if obj.shipment_id else None
        for line in obj.lines:
            log = [s for s in events if s.line_no == line.line_no]
            row = {"line_no": line.line_no, "state": line.state}
            if buying:
                item = session.get(InventoryIdentity, line.identity_id)
                row.update(qty=str(line.qty), location=session.get(Location, line.location_id).code,
                    reserved=str(_sum(log, "reserve")), picked=str(_sum(log, "pick")-_sum(log, "unpick")),
                    shipped=str(_sum(log, "ship") if mode(session, obj) == "dispatch" else
                                line.qty if obj.state == "posted" else D(0)))
            else:
                item = source(session, obj, line) if line.shipment_line_id else None
                row.update(qty=str(line.expected_qty), received=str(line.received_qty),
                           source_line=line.shipment_line_id)
            if item:
                row.update(_identity(session, item))
            rows.append(row)
        for e in events:
            record = dict(id=e.id, line_no=e.line_no, action=e.action, actor=e.actor,
                          evidence=e.evidence, at=e.created_at.isoformat(), qty=str(e.qty) if e.qty else None)
            if e.ledger_id:
                entry = session.get(StockLedger, e.ledger_id)
                if entry.warehouse_id != obj.warehouse_id:
                    raise ScopeViolation("流水仓库不符。")
                scope.assert_owner(entry.owner_id)
                record.update(location=session.get(Location, entry.location_id).code,
                    posting=session.get(PostingCommand, entry.command_id).command_ref,
                    receipt=session.get(ReturnReceipt, e.receipt_id).receipt_no if e.receipt_id else None)
                if e.action in ("release", "block"):
                    record["conversion"] = e.quality_ref
                if e.action == "block" and not any(x.block_id == e.id for x in events):
                    record["pending"] = True
                    record["scrap"] = scrap_payload(session, obj, e)
            history.append(record)
        return {"rows": rows, "total": len(rows), "events": history, "version": 1+len(events),
                "source": source_no, "state": obj.state, "mode": mode(session, obj) if buying else None,
                "approver": obj.approved_by if buying else None}
    wh, owner = data.get("warehouse_id"), data.get("owner_id")
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    term = data.get("search", "").strip()
    if data.get("kind") == "receipt":
        stmt = (select(Receipt, InventoryIdentity, Location, StockBalance)
            .join(ReceiptLine, ReceiptLine.receipt_id == Receipt.id)
            .join(ReceiptHuAllocation, ReceiptHuAllocation.receipt_line_id == ReceiptLine.id)
            .join(InventoryIdentity, InventoryIdentity.id == ReceiptHuAllocation.identity_id)
            .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
            .join(Location, Location.id == StockBalance.location_id)
            .where(Receipt.owner_id == owner, Receipt.warehouse_id == wh,
                StockBalance.warehouse_id == wh, InventoryIdentity.owner_id == owner,
                Location.warehouse_id == wh, StockBalance.on_hand > 0,
                Receipt.receipt_no.icontains(term, autoescape=True))
            .distinct().order_by(Receipt.id.desc(), InventoryIdentity.id, Location.id))
    else:
        stmt = (select(Shipment, ShipmentLine, InventoryIdentity)
            .join(OutboundOrder, OutboundOrder.id == Shipment.outbound_order_id)
            .join(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)
            .join(InventoryIdentity, ShipmentLine.identity_id == InventoryIdentity.id)
            .where(OutboundOrder.owner_id == owner, OutboundOrder.warehouse_id == wh,
                Shipment.warehouse_id == wh, Shipment.state == "shipped",
                ShipmentLine.state == "shipped", InventoryIdentity.owner_id == owner,
                Shipment.shipment_no.icontains(term, autoescape=True))
            .order_by(Shipment.id.desc(), ShipmentLine.line_no))
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = []
    for row in session.execute(stmt.offset(data.get("offset", 0)).limit(data.get("limit", 20))):
        if data.get("kind") == "receipt":
            receipt, item, loc, balance = row
            amount = sum(a.qty for a in core._receipt_allocations(session, receipt.id, item.id))
            used = core._already_returned(session, receipt_id=receipt.id,
                                          identity_id=item.id, exclude_document_id=None)
            rows.append(dict(_identity(session, item), source_id=receipt.id, number=receipt.receipt_no,
                location_id=loc.id, location=loc.code, qty=str(amount), used=str(used),
                remaining=str(amount-used), on_hand=str(balance.on_hand), partner=receipt.supplier_ref))
        else:
            shipment, line, item = row
            used = budget(session, line.id)
            rows.append(dict(_identity(session, item), source_id=shipment.id, number=shipment.shipment_no,
                shipment_line_id=line.id, line_no=line.line_no, qty=str(line.qty),
                used=str(used), remaining=str(line.qty-used)))
    return {"rows": rows, "total": total}



def check_dock(session, order, line, location, qty, lot, serial):
    from factoryflow.domain.counting import CountScope
    from factoryflow.domain.posting import resolve_identity
    from factoryflow.services import task_service as tasks, inventory_service, resource_service

    if (not location.active or location.warehouse_id != order.warehouse_id
            or resource_service.stack_of(session, location_id=location.id)
            or session.scalar(select(CountScope.id).where(
                CountScope.location_id == location.id, CountScope.state == "active"))):
        raise ConflictError("请选择本仓已启用、未盘点、非堆叠的隔离收货位。")
    identity = resolve_identity(session, owner_id=order.owner_id, product_id=line.product_id,
        uom=line.uom, lot_code=lot, serial_no=serial, quality_status="QUARANTINE", hu_id=None)
    if (inventory_service.scope_gate(session, location_id=location.id, identity_id=identity.id).blocked
            or not tasks._capacity_allows(session, location=location, qty=qty)[0]
            or not tasks._mixing_allows(session, location=location, identities=identity)):
        raise ConflictError("退货位置受保护、容量不足或不允许混放。")
    tasks._validate_physical(session, location=location, hu_id=None, identity=identity, qty=qty, uom=line.uom)


def scrap_payload(session, order, block):
    entry = session.get(StockLedger, block.ledger_id)
    conversion = session.execute(select(QualityTransition).where(
        QualityTransition.command_ref == block.quality_ref, QualityTransition.to_status == "BLOCKED",
        QualityTransition.owner_id == order.owner_id, QualityTransition.warehouse_id == order.warehouse_id,
        QualityTransition.location_id == entry.location_id, QualityTransition.from_identity_id == entry.identity_id,
        QualityTransition.qty == block.qty)).scalars().all()
    if len(conversion) != 1:
        raise ConflictError("不合格转换依据不完整，请先核实原始检验。")
    change = conversion[0]
    return dict(doc_no=f"RT-SCRAP-{block.id}",
        warehouse_id=order.warehouse_id, post=True, reason=f"客户退货 {order.order_no} 检验不合格报废",
        lines=[dict(location_id=change.location_id, identity_id=change.to_identity_id, qty=str(block.qty))])


def pending_block(session, order, key):
    events = steps(session, order)
    block = next((e for e in events if e.id == key and e.action == "block"), None)
    if not block or order.state in ("closed", "cancelled") or any(e.block_id == key for e in events):
        raise ConflictError("该不合格凭证已处理或不属于本单。")
    intake = next((e for e in events if e.action == "receive" and e.ledger_id == block.ledger_id), None)
    if not intake:
        raise ConflictError("退货实收凭证缺失。")
    _check_intake(session, order, intake)
    line, = scrap_payload(session, order, block)["lines"]
    free, reason = core._reverse_available(session, location_id=line["location_id"], identity_id=line["identity_id"])
    if reason != "ok" or free < block.qty:
        raise ConflictError("实物不足或已冻结，请核实退货待处理量。")
    return block


def disposition(session, order, actor, block, data):
    return _write(session, order, actor, data, ledger_id=block.ledger_id, qty=block.qty,
                  block_id=block.id, receipt_id=block.receipt_id, line_no=block.line_no)


def check_disposal(session, doc, actor, scope):
    if doc.kind == "scrap" and doc.doc_no.startswith("RT-SCRAP-"):
        key = doc.doc_no.removeprefix("RT-SCRAP-")
        block = session.get(Step, int(key)) if key.isdecimal() and len(key) <= 10 else None
        if not scope or not block or not block.order_id or len(doc.lines) != 1:
            raise ScopeViolation("请核实原退货单。")
        order = authorize_return_resources(session, scope, order_id=block.order_id)
        pending_block(session, order, block.id)
        expected = scrap_payload(session, order, block)
        line, = doc.lines
        item, = expected["lines"]
        if (doc.warehouse_id != order.warehouse_id or not doc.approval_grant_id
                or doc.doc_no != expected["doc_no"] or doc.reason != expected["reason"]
                or (line.location_id, line.identity_id, line.qty) != (
                    item["location_id"], item["identity_id"], block.qty)):
            raise ConflictError("报废批准须覆盖本次不合格实物、原位和全部数量。")
        disposition(session, order, actor, block, dict(action="scrap",
            evidence=f"{doc.doc_no} · 批准人 {doc.approved_by}", command_ref=f"ret-scrap:{doc.id}"))
    totals = {}
    for line in doc.lines:
        key = (line.location_id, line.identity_id)
        totals[key] = totals.get(key, D(0)) + line.qty
    for (location, identity), amount in totals.items():
        balance = session.scalar(select(StockBalance).where(
            StockBalance.location_id == location, StockBalance.identity_id == identity))
        protect(session, balance, amount)
