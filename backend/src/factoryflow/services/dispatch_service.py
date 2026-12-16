"""按真实发运行核对现场实物，装卸不代替发运过账。"""
from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import digest_scope
from factoryflow.audit import record_audit
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Lot, Serial
from factoryflow.domain.models import Product
from factoryflow.domain.outbound import OUTBOUND_TERMINAL, OutboundOrder, PackingUnit, Shipment, ShipmentCheck
from factoryflow.security import ScopeViolation
from factoryflow.services import outbound_service, packing_unit_service
from factoryflow.services.document_review_service import _author
from factoryflow.services.locks import acquire_admin_lock


def latest(session, shipment):
    return session.scalar(select(ShipmentCheck).where(ShipmentCheck.shipment_id == shipment.id)
                          .order_by(ShipmentCheck.revision.desc()).limit(1))


def _contents(session, shipment, plan):
    expected, sources = {}, []
    for item in plan:
        line, b, identity = item["line"], item["binding"], item["identity"]
        if line.state != "draft" or identity.id != line.identity_id:
            raise ConflictError("发运行状态或库存身份不一致，请核实发运草稿。")
        fields = {"sku": session.get(Product, identity.product_id).sku,
                  "qty": format(line.qty, ".4f"), "line_no": line.line_no}
        if b.hu_id:
            fields["hu_code"] = session.get(HandlingUnit, b.hu_id).code
        if b.packing_unit_id:
            unit = session.get(PackingUnit, b.packing_unit_id)
            if not unit or unit.shipment_id != shipment.id or unit.hu_id != b.hu_id or unit.state != "sealed":
                raise ConflictError("请先核实封箱及发运关联。")
            fields["packing_code"] = unit.code
        if identity.lot_id:
            fields["lot_code"] = session.get(Lot, identity.lot_id).code
        if identity.serial_id:
            fields["serial_no"] = session.get(Serial, identity.serial_id).serial_no
        expected[line.line_no] = fields
        sources.append([line.id, b.id, b.staging_location_id, b.allocation_id, identity.id,
                        b.packing_unit_id, b.hu_id, line.uom, fields])
    return expected, digest_scope({"shipment": shipment.id, "order": shipment.outbound_order_id,
                                  "warehouse": shipment.warehouse_id, "lines": sources})


def require_revision(session, shipment, revision):
    event = latest(session, shipment)
    if revision != (event.revision if event else 0):
        raise ConflictError("装卸记录版本已变化或未提供，请核对当前车次后重新提交。")
    return event


def assert_loaded(session, shipment, plan, revision):
    event = require_revision(session, shipment, revision)
    if not event or event.action != "load":
        raise ConflictError("本单要求现场逐行复核并确认装车后才能发运。")
    if event.digest != _contents(session, shipment, plan)[1]:
        raise ConflictError("装车依据已变化，请先卸车，再重新复核。")


def _verify(expected, observed):
    if len(expected) != len(observed) or set(expected) != {item["line_no"] for item in observed}:
        raise ConflictError("请逐行核对本次全部发运实物，不可缺行或重复。")
    for row in observed:
        number = row["line_no"]
        wanted = expected[number]
        if Decimal(row["qty"]) != Decimal(wanted["qty"]) or {**row, "qty": wanted["qty"]} != wanted:
            raise ConflictError(f"第 {number} 行物料、数量、箱号、载具、批次或序列不符，请核对实物。")


def execute(session, scope, actor, body):
    shipment = session.get(Shipment, body["shipment_id"])
    if not shipment:
        raise ScopeViolation("发运单不可用。")
    scope.assert_warehouse(shipment.warehouse_id)
    order = session.get(OutboundOrder, shipment.outbound_order_id)
    scope.assert_owner(order.owner_id)
    acquire_admin_lock(session)
    outbound_service._lock_order(session, order, scope)
    for permission in ("outbound.read", "outbound.ship"):
        _author(session, actor, permission, order.warehouse_id, order.owner_id)
    if shipment.outbound_order_id != order.id or shipment.warehouse_id != order.warehouse_id:
        raise ScopeViolation("发运单归属发生变化。")
    outbound_service._authorize_shipment_scope(session, scope, shipment)
    if order.dispatch_mode != "checked" or order.state in OUTBOUND_TERMINAL or shipment.state != "draft":
        raise ConflictError("仅需现场复核且未结束的发运草稿允许此操作。")
    last = require_revision(session, shipment, body["revision"])
    action = body["action"]
    previous = last.action if last else None
    allowed = {None: "verify", "unload": "verify", "verify": "load", "load": "unload"}
    if action != allowed[previous]:
        raise ConflictError("请按现场复核、装车和必要时卸车的顺序操作。")
    observed = body.get("observed")
    ref = body.get("transport_ref", "").strip()
    note = body.get("note", "").strip() or None
    if action == "verify" and (not observed or "transport_ref" in body):
        raise ValidationError("复核时请逐行输入实物信息，装车时再填写交接标识。")
    if action != "verify" and ("observed" in body or not ref):
        raise ValidationError("装卸需填写实际运输交接标识，不能替换原复核明细。")
    if action == "unload":
        # 已装货物即使因批次冻结等无法发运，也必须允许在原授权下如实登记卸车。
        if ref != last.transport_ref or not note:
            raise ValidationError("卸车请核对原交接标识并记录原因。")
        digest = last.digest
    else:
        packing_unit_service.assert_shipment_packaging_consistent(session, shipment=shipment)
        plan = outbound_service._prepare_shipment(session, shipment=shipment, order=order)
        expected, digest = _contents(session, shipment, plan)
        if action == "verify":
            _verify(expected, observed)
        elif last.digest != digest:
            raise ConflictError("复核后内容发生变化，请撤销草稿并按实际情况重新复核。")
    event = ShipmentCheck(shipment_id=shipment.id, revision=body["revision"] + 1, action=action,
                          actor=actor, digest=digest, observed=observed, transport_ref=ref or None, note=note)
    session.add(event)
    session.flush()
    result = {"shipment_no": shipment.shipment_no, "revision": event.revision, "action": action,
              "actor": actor, "at": event.at.isoformat()}
    record_audit(session, action="shipment." + action, entity_type="shipment", entity_id=shipment.id,
                 actor_id=actor, actor_type="user", metadata={**result, "order_no": order.order_no,
                                                             "digest": digest, "event_id": event.id})
    return result
