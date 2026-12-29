"""§5.20 授权内的标签与单据。机器标识仅用于定位，不是授权凭据。"""
from urllib.parse import quote, unquote

from sqlalchemy import func, select

from factoryflow.approvals import digest_scope
from factoryflow.audit.models import AuditEvent
from factoryflow.audit.service import record_audit
from factoryflow.domain.counting import CountPlan
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.hu import Carrier, HandlingUnit
from factoryflow.domain.inbound import Receipt
from factoryflow.domain.masterdata import Lot, Serial
from factoryflow.domain.models import InventoryIdentity, Location, Product, Warehouse
from factoryflow.domain.outbound import OutboundOrder, PackingUnit, Shipment
from factoryflow.domain.task import WarehouseTask
from factoryflow.identity import AppPrincipal, principal_permissions, principal_scopes
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import (
    DataScope, authorize_count_plan, authorize_hu, authorize_outbound_resources,
    authorize_task, authorize_task_outbound_resources,
)
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

SOURCES = {
    "location": (Location, Location.code, "masterdata.read"),
    "product": (Product, Product.sku, "masterdata.read"),
    "hu": (HandlingUnit, HandlingUnit.code, "stock.read"),
    "carrier": (Carrier, Carrier.code, "stock.read"),
    "package": (PackingUnit, PackingUnit.code, "outbound.read"),
    "receipt": (Receipt, Receipt.receipt_no, "inbound.read"),
    "shipment": (Shipment, Shipment.shipment_no, "outbound.read"),
    "task": (WarehouseTask, WarehouseTask.task_no, "task.read"),
    "count": (CountPlan, CountPlan.plan_no, "count.read"),
}
EVENT = "operations.print_requested"


def _source(scope, kind, wh):
    model = SOURCES[kind][0]
    q = select(model)
    if model is Carrier:
        # Unattached equipment has no warehouse. Only an explicitly global grant
        # can enumerate shared appliances. Attached units must match this site.
        assigned = select(HandlingUnit.id).where(
            HandlingUnit.warehouse_id == wh, *scope.predicates(HandlingUnit),
            HandlingUnit.carrier_id == Carrier.id,
            (Carrier.owner_id.is_(None) | (HandlingUnit.owner_id == Carrier.owner_id)))
        if not scope.is_global:
            q = q.where(Carrier.owner_id.in_(scope.owner_ids))
        return q.where(Carrier.current_hu_id.is_(None) | Carrier.current_hu_id.in_(assigned))
    if model is PackingUnit:
        q = q.join(HandlingUnit, HandlingUnit.id == PackingUnit.hu_id).where(
            *scope.predicates(HandlingUnit), HandlingUnit.warehouse_id == wh)
    elif model is Shipment:
        q = q.join(OutboundOrder, OutboundOrder.id == Shipment.outbound_order_id).where(
            *scope.predicates(OutboundOrder), OutboundOrder.warehouse_id == wh)
    else:
        q = q.where(*scope.predicates(model))
    return q if model is Product else q.where(model.warehouse_id == wh)


def _lines(db, scope, obj):
    def product(pid, owner=None):
        item = db.get(Product, pid)
        scope.assert_owner(item.owner_id)
        if owner and item.owner_id not in (None, owner):
            raise ScopeViolation("物料货主与单据不符。")
        return item.sku

    def location(lid):
        if not lid:
            return ""
        loc = db.get(Location, lid)
        scope.assert_warehouse(loc.warehouse_id)
        return loc.code

    def identity(iid, owner=None):
        item = db.get(InventoryIdentity, iid)
        scope.assert_owner(item.owner_id)
        if owner and owner != item.owner_id:
            raise ScopeViolation("发运行货主与单据不符。")
        parts = [product(item.product_id, item.owner_id)]
        for field, model, attr, name in (
            (item.lot_id, Lot, "code", "批次"), (item.serial_id, Serial, "serial_no", "序列号"),
        ):
            if field:
                value = db.get(model, field)
                if value.product_id != item.product_id:
                    raise ScopeViolation("批次或序列与物料不符。")
                parts.append(name + " " + getattr(value, attr))
        return " · ".join(parts)

    def hu(hid, owner=None):
        if not hid:
            return ""
        authorize_hu(db, scope, hu_id=hid, expected_owner=owner,
                     expected_warehouse=obj.warehouse_id)
        return db.get(HandlingUnit, hid).code

    if isinstance(obj, Product):
        return [[obj.name, obj.uom]]
    if isinstance(obj, Location):
        return [[obj.name, obj.barcode or ""]]
    if isinstance(obj, HandlingUnit):
        return [[obj.sscc or "", location(obj.location_id)]]
    if isinstance(obj, Carrier):
        return [[obj.model or "", str(obj.tare_weight_kg) + " kg" if obj.tare_weight_kg is not None else ""]]
    if isinstance(obj, PackingUnit):
        return [["装载单元", hu(obj.hu_id)]]
    if isinstance(obj, CountPlan):
        authorize_count_plan(db, scope, obj.id)
        # No stock balances, variances, earlier results or even item states.
        if not obj.items or obj.recovery_issue:
            raise ConflictError("应盘范围待核实，请先核查原计划。")
        return [[location(i.location_id), identity(i.identity_id) if i.identity_id else
                 product(i.product_id) if i.product_id else "现场核实", "实盘 __________"]
                for i in sorted(obj.items, key=lambda i: i.id)]
    if isinstance(obj, Receipt):
        return [[str(i.line_no), product(i.product_id, obj.owner_id), i.lot_code or "",
                 f"预计 {i.expected_qty} {i.uom}", f"实收 {i.accepted_qty} {i.uom}"]
                for i in sorted(obj.lines, key=lambda i: i.line_no)]
    if isinstance(obj, Shipment):
        authorize_outbound_resources(db, scope, order_id=obj.outbound_order_id)
        owner = db.get(OutboundOrder, obj.outbound_order_id).owner_id
        return [[str(i.line_no), identity(i.identity_id, owner), hu(i.hu_id, owner),
                 f"{i.qty} {i.uom}"] for i in sorted(obj.lines, key=lambda i: i.line_no)]
    authorize_task(db, scope, obj)
    if obj.source_type in ("outbound_order", "wave_zone"):
        authorize_task_outbound_resources(db, scope, obj)
    return [[str(i.line_no), identity(i.identity_id), hu(i.hu_id),
             location(i.from_location_id), location(i.actual_to_location_id or i.suggested_location_id),
             f"{i.qty} {i.uom}"] for i in sorted(obj.lines, key=lambda i: i.line_no)]


def _label(warehouse, kind, code):
    # Location codes are unique only within a warehouse.
    site = quote(warehouse, safe="") if kind == "location" else ""
    return f"FF1:{kind}:{site}:{quote(code, safe='')}"


def decode_label(site, kind, search):
    raw = unquote(search.split(":", 3)[-1])
    if not raw or search != _label(site, kind, raw):
        raise ValidationError("标签类型或仓库不匹配，请重新选择。")
    return raw


def _access(db, context, wh, permission, write):
    if not context or context.delegation or context.principal.principal_type.value != "user":
        raise PermissionDenied("打印及预览仅限岗位人员本人。")
    actor = context.principal.principal_id
    person = db.scalar(select(AppPrincipal).where(
        AppPrincipal.code == actor, AppPrincipal.kind == "user", AppPrincipal.status == "active"
    ).execution_options(populate_existing=True))
    required = {"task.read", permission}
    if write:
        required.add("task.print")
    if not person or not required <= set(context.permissions) & set(principal_permissions(db, person)):
        raise PermissionDenied("缺少来源单据读取权限或打印授权。")
    w, o = principal_scopes(db, person)
    fresh = DataScope(frozenset(w), frozenset(o), "*.global" in principal_permissions(db, person))
    original = DataScope.from_context(context)
    if not original.is_global and not fresh.is_global:
        fresh = DataScope(fresh.warehouse_ids & original.warehouse_ids, fresh.owner_ids & original.owner_ids)
    elif fresh.is_global:
        fresh = original
    fresh.assert_warehouse(wh)
    return actor, fresh


def execute(db, context, data, *, write=False):
    kind, wh = data["kind"], data["warehouse_id"]
    model, code, permission = SOURCES[kind]
    if write:
        acquire_admin_lock(db)
        acquire_scope_lock(db, wh)
        db.expire_all()
    actor, scope = _access(db, context, wh, permission, write)
    warehouse = db.get(Warehouse, wh)
    if not warehouse:
        raise ScopeViolation("请重新选择仓库。")
    site = warehouse.code
    q = _source(scope, kind, wh)
    if "object_id" not in data:
        search = data.get("search", "").strip()
        if search.startswith("FF1:"):
            raw = decode_label(site, kind, search)
            q = q.where(code == raw)
        elif search:
            found = code.icontains(search, autoescape=True)
            if model is Location:
                found |= Location.barcode == search
            elif model is HandlingUnit:
                found |= HandlingUnit.sscc == search
            q = q.where(found)
        total = db.scalar(select(func.count()).select_from(q.subquery()))
        page = q.order_by(code, model.id).offset(data.get("offset", 0)).limit(data.get("limit", 20))
        return {"total": total, "rows": [{"id": row.id, "code": getattr(row, code.key),
                "name": getattr(row, "name", None)} for row in db.scalars(page)]}

    obj = db.scalar(q.where(model.id == data["object_id"]).execution_options(populate_existing=True))
    if not obj:
        raise ScopeViolation("对象不存在或不在授权范围内，请刷新。")
    key = "print_" + kind
    previous = db.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.action == EVENT, AuditEvent.entity_type == key, AuditEvent.entity_id == str(obj.id)))
    number = getattr(obj, code.key)
    row = {"id": obj.id, "code": number, "warehouse": site, "kind": kind,
           "scan": _label(site, kind, number), "lines": _lines(db, scope, obj),
           "state": getattr(obj, "state", None) or getattr(obj, "status", None),
           "previous": previous}
    digest = digest_scope(row)
    if not write:
        return {"total": 1, "rows": [dict(row, digest=digest)]}
    if data["digest"] != digest:
        raise ConflictError("内容或打印次数已变化，请刷新预览后核对。")
    reason = data["reason"].strip()
    if not reason:
        raise ValidationError("请填写本次打印或补打原因。")
    record_audit(db, action=EVENT, actor_type="user", actor_id=actor, entity_type=key,
                 entity_id=obj.id, metadata={"reason": reason, "digest": digest,
                 "ordinal": previous + 1, "warehouse_id": wh, "code": number})
    return {"requested": True, "ordinal": previous + 1, "digest": digest}
