"""库存异常的调查、判定、隔离和现场处置。核销由原报废入口负责。"""
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import func, select

from factoryflow.audit import record_audit
from factoryflow.domain.incident import IncidentRepack, StockIncident as Case, IncidentAction as Event
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import InventoryIdentity as Identity, Location, Product, Warehouse
from factoryflow.domain.reservation import StockHold as Hold, StockHoldAllocation as Slice
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import authorize_hu
from factoryflow.services import document_review_service as review, reservation_service, return_service
from factoryflow.services.inventory_service import identity_labels as _facts

READ = ("incident.read", "stock.read")
WRITE = (*READ, "incident.write", "count.write")
DECIDE = (*READ, "incident.decide")
REPACK = (*WRITE, "hu.write")
PREFIX = "WMS-LOSS-"
NEXT = {
    "open": {"investigate": "investigated"},
    "investigated": {"restore": "restore", "scrap": "scrap", "repack": "repack", "reject": "open"},
    "restore": {"recover": "recovered", "reject": "open"},
    "scrap": {"reject": "open"},
    "repack": {"package": "repacked", "reject": "open"},
    "repacked": {"close": "closed"},
    "posted": {"dispose": "disposed"},
    "recovered": {"close": "closed"},
    "disposed": {"close": "closed"},
    "closed": {},
}


def _item(session, scope, wh, owner, location_id, identity_id):
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    item = session.get(Identity, identity_id)
    place = session.get(Location, location_id)
    if not item or item.owner_id != owner or not place or place.warehouse_id != wh:
        raise ScopeViolation("请核实异常实物的仓库、货主和库存身份。")
    return item, place


def _active_item(session, scope, case):
    item, place = _item(session, scope, case.warehouse_id, case.owner_id, case.location_id, case.identity_id)
    authorize_hu(session, scope, hu_id=item.hu_id, expected_owner=case.owner_id,
                 expected_warehouse=case.warehouse_id)
    return item


def _authorize(session, scope, actor, case, permissions):
    scope.assert_warehouse(case.warehouse_id)
    scope.assert_owner(case.owner_id)
    for permission in permissions:
        review._author(session, actor, permission, case.warehouse_id, case.owner_id)


def _scrap(case):
    return {"doc_no": case.scrap_no, "warehouse_id": case.warehouse_id,
            "reason": f"库存异常 {case.reference} 第{case.version}版报废", "post": True,
            "lines": [{"identity_id": case.identity_id, "location_id": case.location_id,
                       "qty": format(case.qty, ".4f")}]}


def _row(session, scope, case, details):
    item, place = _item(session, scope, case.warehouse_id, case.owner_id, case.location_id, case.identity_id)
    row = {"id": case.id, "reference": case.reference, "warehouse_id": case.warehouse_id,
           "warehouse": session.get(Warehouse, case.warehouse_id).code, "owner_id": case.owner_id,
           "owner": session.get(Owner, case.owner_id).code, "state": case.state, "version": case.version,
           "location": place.code, "sku": session.get(Product, item.product_id).sku,
           "qty": format(case.qty, ".4f"), "uom": case.uom, "responsible": case.responsible,
           "category": case.category, "stage": case.stage, "reporter": case.reporter,
           "created_at": case.created_at.isoformat()}
    if details:
        replacement = session.get(IncidentRepack, case.id)
        row["replacement"] = replacement.container if replacement else None
        events = list(session.scalars(select(Event).where(
            Event.incident_id == case.id, Event.version <= case.version).order_by(Event.version)))
        row.update(history=[{"action": e.action, "actor": e.actor, "version": e.version, "note": e.note,
                             "evidence": e.evidence, "at": e.at.isoformat(), "document": e.scrap_no}
                            for e in events], document=case.scrap_no, document_id=case.document_id,
                   scrap=_scrap(case) if case.state == "scrap" else None,
                   allowed=list(NEXT[case.state]), quality=item.quality_status, **case.facts)
    return row


def _resume(session, case, payload, context):
    from factoryflow.approvals import ApprovalRequest as Request, digest_scope
    from factoryflow.approvals.subject import authoritative_scope

    if (not context or context.delegation or context.principal.principal_type.value != "user"
            or context.principal.principal_id != case.responsible
            or not {*WRITE, "return.scrap"} <= set(context.permissions)):
        return None
    digest = digest_scope(authoritative_scope(session, capability_id="CAP-RET-004", payload=payload))
    return session.scalar(select(Request.approval_id).where(
        Request.capability_id == "CAP-RET-004", Request.scope_digest == digest,
        Request.warehouse_id == case.warehouse_id, Request.owner_id == case.owner_id,
        Request.requested_by == case.responsible, Request.approved_for == case.responsible,
        Request.requester_delegator.is_(None), Request.requester_delegation_id.is_(None),
        Request.status.in_(("requested", "approved")), Request.consumed_at.is_(None),
        Request.expires_at > func.now()).order_by(Request.id.desc()).limit(1))


def page(session, scope, data, context):
    stmt = select(Case).where(*scope.predicates(Case))
    for key in ("warehouse_id", "owner_id", "state", "category"):
        if key in data:
            stmt = stmt.where(getattr(Case, key) == data[key])
    if "incident_id" in data:
        stmt = stmt.where(Case.id == data["incident_id"])
    if data.get("search", "").strip():
        text = data["search"].strip()
        stmt = stmt.join(Identity, Identity.id == Case.identity_id).join(
            Product, Product.id == Identity.product_id).where(
            Case.reference.icontains(text, autoescape=True) | Product.sku.icontains(text, autoescape=True)
            | Case.responsible.icontains(text, autoescape=True))
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = session.scalars(stmt.order_by(Case.id.desc()).offset(data.get("offset", 0)).limit(data.get("limit", 25)))
    result = []
    for case in rows:
        row = _row(session, scope, case, "incident_id" in data)
        if row.get("scrap"):
            row["resume_id"] = _resume(session, case, row["scrap"], context)
        result.append(row)
    return {"rows": result, "total": total}


def _record(session, case, actor, action, note, evidence):
    session.flush()
    session.add(Event(incident_id=case.id, actor=actor, action=action, note=note,
                      evidence=evidence, version=case.version, scrap_no=case.scrap_no))
    session.flush()
    metadata = {"state": case.state, "version": case.version, "hold_id": case.hold_id,
                "document_id": case.document_id, "reference": case.reference, "note": note,
                "evidence": evidence, "responsible": case.responsible, "qty": str(case.qty)}
    if action == "package":
        # Traceability of a repack: which container received the pieces and by which posting.
        link = session.get(IncidentRepack, case.id)
        if link is not None:
            metadata.update(replacement=link.container, replacement_identity_id=link.identity_id,
                            posting_command_id=link.command_id)
    record_audit(session, action="incident." + action, actor_type="user", actor_id=actor,
                 entity_type="stock_incident", entity_id=case.id, metadata=metadata)
    return {"id": case.id, "reference": case.reference, "version": case.version, "state": case.state}


def _open(session, scope, actor, body):
    wh, owner = body["warehouse_id"], body["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    review._lock(session, wh)
    case = Case(warehouse_id=wh, owner_id=owner, reference=body["reference"].strip(), stage=body["stage"],
                category=body["category"], location_id=body["location_id"], identity_id=body["identity_id"],
                reporter=actor, responsible=actor, version=1, state="open", qty=Decimal(body["qty"]))
    _authorize(session, scope, actor, case, WRITE)
    item = _active_item(session, scope, case)
    case.facts = _facts(session, item)
    case.uom = item.uom
    product = session.get(Product, item.product_id)
    if (not case.reference or case.qty <= 0 or (not product.decimals_allowed and case.qty % 1)
            or ((product.serial_controlled or item.serial_id) and case.qty != 1)):
        raise ValidationError("请核实发现单号与基本单位数量，序列件必须逐件登记。")
    if session.scalar(select(Case.id).where(Case.warehouse_id == wh, Case.owner_id == owner,
                                            Case.reference == case.reference)):
        raise ConflictError("该发现单号已存在，请查看原案。")
    free, reason = return_service._reverse_available(session, location_id=case.location_id,
                                                     identity_id=case.identity_id)
    if reason != "ok" or free < case.qty:
        raise ConflictError("可保护实物不足，请先核实原业务占用、冻结、在途或盘点。")
    hold = reservation_service.create_hold(session, scope="identity", location_id=case.location_id,
        identity_id=item.id, scope_ref=f"{item.id}@{case.location_id}", qty=case.qty, uom=item.uom,
        responsible=actor, reason_code="stock_incident")
    case.hold_id = hold.id
    session.add(case)
    return case


def _release(session, scope, case):
    item = _active_item(session, scope, case)
    if case.state == "restore":
        from factoryflow.domain.counting import CountScope
        if session.scalar(select(CountScope.id).where(
                CountScope.location_id == case.location_id, CountScope.state == "active")):
            raise ConflictError("该库位仍在盘点，请完成或取消盘点后再处理。")
    hold = session.scalar(select(Hold).where(Hold.id == case.hold_id).with_for_update())
    slices = list(session.scalars(select(Slice).where(Slice.hold_id == case.hold_id).with_for_update()))
    if (not hold or hold.state != "open" or hold.scope != "identity" or hold.allocated_qty != case.qty
            or hold.count_scope_id is not None or item.uom != case.uom or len(slices) != 1
            or any((row.location_id, row.identity_id, row.qty, row.uom) != (
                case.location_id, case.identity_id, case.qty, case.uom) for row in (hold, *slices))):
        raise ConflictError("异常保护与原始实物不符，请核查冻结明细。")
    reservation_service.release_hold(session, hold_id=hold.id)


def _locked(session, scope, predicate, warehouse=None):
    query = select(Case).where(*scope.predicates(Case), predicate)
    case = session.scalar(query)
    if case is None or (warehouse is not None and case.warehouse_id != warehouse):
        raise ScopeViolation("未找到可处理的异常单，请刷新。")
    wh = case.warehouse_id
    review._lock(session, wh)
    case = session.scalar(query.where(Case.warehouse_id == wh).with_for_update())
    if case is None:
        raise ConflictError("原案已经变化，请重新查询。")
    return case


def change(session, scope, actor, body):
    action = body["action"]
    note, evidence = body["note"].strip(), body["evidence"].strip()
    if not note or not evidence:
        raise ValidationError("请填写处理说明与凭据。")
    if action == "report":
        case = _open(session, scope, actor, body)
        if "demand_id" in body:
            from factoryflow.services.flow_receipts import report
            session.flush()
            report(session, scope, body, actor, case)
    else:
        case = _locked(session, scope, Case.id == body["incident_id"])
        decision = action in ("restore", "scrap", "reject", "repack")
        permissions = REPACK if action == "package" else DECIDE if decision else WRITE
        _authorize(session, scope, actor, case, permissions)
        if case.version != body["version"] or case.state == "closed":
            raise ConflictError("原案已更新或关闭，请刷新后核实。")
        if action == "take":
            if actor == case.responsible or case.state in ("restore", "scrap", "repack"):
                raise ConflictError("请勿重复接手。已判定待执行的异常须先退回重查。")
            case.responsible = actor
        else:
            target = NEXT[case.state].get(action)
            if not target:
                raise ConflictError("当前阶段不允许此操作，请先核实前序事实。")
            if decision:
                if actor in (case.reporter, case.responsible) or session.scalar(select(Event.id).where(
                        Event.incident_id == case.id, Event.actor == actor, Event.action == "investigate")):
                    raise PermissionDenied("判定须由登记人、责任人和调查人以外的人员执行。")
            elif case.responsible != actor:
                raise PermissionDenied("请由当前责任人处理，交接时须先接手。")
            if action == "recover":
                _release(session, scope, case)
            elif action == "package":
                from factoryflow.services import incident_repack
                incident_repack.execute(session, scope, case, body, actor)
            elif action == "scrap":
                case.scrap_no = f"{PREFIX}{case.version + 1}-{uuid4().hex}"
            elif action == "reject":
                case.scrap_no = None
            if action == "close":
                from factoryflow.services.flow_receipts import closed
                closed(session, case, actor, case.state)
            case.state = target
        case.version += 1
    return _record(session, case, actor, action, note, evidence)


def begin_scrap(session, scope, context, kind, body):
    if not body["doc_no"].startswith(PREFIX):
        return None
    if kind != "scrap" or not context or context.delegation or context.principal.principal_type.value != "user":
        raise PermissionDenied("库存异常核销须由责任人本人从原案发起。")
    actor = context.principal.principal_id
    case = _locked(session, scope, Case.scrap_no == body["doc_no"], body["warehouse_id"])
    _authorize(session, scope, actor, case, (*WRITE, "return.scrap"))
    if case.responsible != actor:
        raise PermissionDenied("请由本案责任人核销。")
    if case.state != "scrap" or any(body.get(k) != v for k, v in _scrap(case).items()):
        raise ConflictError("核销内容须与原案本次判定完全一致，请重新申请。")
    _release(session, scope, case)
    return case


def finish_scrap(session, case, document):
    if document.state != "posted" or document.doc_no != case.scrap_no:
        raise ConflictError("未完成核销过账，保留原案保护。")
    case.state = "posted"
    case.version += 1
    case.document_id = document.id
    _record(session, case, case.responsible, "post", "核销已过账，仍须确认实物去向。", document.doc_no)
