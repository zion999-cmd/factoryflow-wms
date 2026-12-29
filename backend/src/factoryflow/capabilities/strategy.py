"""按仓、货主授权的上架评分及 ABC 分类。查询与正式配置严格分离。"""

from datetime import date

from sqlalchemy import select

from factoryflow.audit.security import audit_business
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import AbcClass, Owner, Lot
from factoryflow.domain.models import (
    InventoryIdentity, Product, Warehouse, StockBalance, Location,
)
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import AppPrincipal, principal_permissions, principal_scopes
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services import abc_service as abc, slotting_service as slot, warehouse_route, strategy_evidence as evidence
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

ID = {"type": "integer", "minimum": 1, "maximum": 2147483647}
BASIS = {"enum": list(abc.BASES)}
WRITE = ("stock.read", "strategy.manage")


def _action(name, fields=None, required=()):
    return {
        "type": "object",
        "required": ["action", "warehouse_id", "owner_id", *required],
        "additionalProperties": False,
        "properties": {"action": {"const": name}, "warehouse_id": ID,
                       "owner_id": ID, **(fields or {})},
    }


def register(registry):
    from factoryflow.services.strategy_review import BIND

    def add(key, name, variants, output, events=()):
        registry.register(CapabilityContract(
            capability_id=key, name=name, description=name + "，按仓库与货主核实权限。" + (
                "先用策略查询预览。启用仓储策略流程后，须提交一致的版本、摘要及已批准凭证。"
                if key == "CAP-RES-015" else ""),
            contract_version="1.0.0" if events else "2.0.0",
            input_schema={"type": "object", "oneOf": variants},
            output_schema={"type": "object", "required": ["action"],
                           "properties": {"action": {"type": "string"}, **output}},
            preconditions=(("本人操作，命令号必填，按当前版本核对范围。" if events
                            else "只读操作，指定仓库及货主。"),),
            approval_scope_fields=BIND if key == "CAP-RES-015" else (),
            permissions=WRITE if events else ("stock.read",),
            effects=("write:masterdata",) if events else (),
            side_effect_level=SideEffect.WRITE if events else SideEffect.READ,
            idempotency="按授权主体、命令号和请求摘要重放" if events else "只读",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "PERMISSION_DENIED"),
            audit_events=events,
            documentation_ref=("help/capabilities/cap-ana-001-abc.md" if "ANA" in key
                               else "help/capabilities/cap-res-013-slotting.md")))

    strategy = {"strategy": {"type": "object"}}
    listing = {"rows": {"type": "array"}}
    get = _action("get_config")
    # Existing warehouse-only snapshots remain readable. Never apply them to an owner.
    get["required"].remove("owner_id")
    recommend = _action("recommend", {
        "product_id": ID, "identity_id": ID, "lot_id": ID,
        "qty": {"type": "string", "pattern": r"^[0-9]{1,16}(\.[0-9]{1,4})?$"},
        "uom": {"type": "string", "minLength": 1, "maxLength": 16},
        "hu_code": {"type": "string", "minLength": 1, "maxLength": 64},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200}},
        ["product_id"])
    recommend["anyOf"] = [{"required": ["qty", "uom"]}, {"required": ["hu_code"]}]
    route = _action("route", {"product_id": ID}, ["product_id"])
    stations = _action("stations", {
        "location_id": ID, "search": {"type": "string", "maxLength": 32},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        "offset": {"type": "integer", "minimum": 0, "maximum": 1000000}})
    paging = {"limit": {"type": "integer", "minimum": 1, "maximum": 50},
              "offset": {"type": "integer", "minimum": 0, "maximum": 1000000}}
    histories = [_action("score_history", paging)] + [
        _action(key, {**paging, "product_id": ID}, ["product_id"])
        for key in evidence.EVENTS if key != "score_history"
    ]
    update = _action("set_config", {
        "expected_version": {"type": "integer", "minimum": 0},
        "weights": {"type": "object", "minProperties": 1, "additionalProperties": False,
                    "properties": {k: {"type": "number", "minimum": 0, "maximum": 1000000}
                                   for k in slot.DEFAULT_WEIGHTS}},
        "enabled": {"type": "boolean"}}, ["expected_version"])
    update["anyOf"] = [{"required": ["enabled"]}, {"required": ["weights"]}]
    set_route = _action("set_route", {
        "product_id": ID, "putaway_zone": ID, "pick_zone": ID, "enabled": {"type": "boolean"},
        "expected_version": {"type": "integer", "minimum": 0}},
        ["product_id", "enabled", "expected_version"])
    from copy import deepcopy
    preview = _action("preview_change", {"change": {"oneOf": deepcopy([update, set_route])}}, ["change"])
    add("CAP-RES-013", "查询上架策略、路由、版本、业务引用、工位及推荐合法库位",
        [get, recommend, route, stations, preview, *histories], {
        "impact": {"type": "object"}, "impact_digest": {"type": "string"}, "rule_version": {"type": "integer"},
        "route": {"type": "object"}, **listing, "total": {"type": "integer"},
        **strategy, "recommended": {"type": ["object", "null"]}, "candidates": {"type": "array"}})
    for form in (update, set_route):
        form["properties"].update(rule_version={"type": "integer", "minimum": 0},
                                   impact_digest={"type": "string", "pattern": "^[0-9a-f]{64}$"})
        form["dependentRequired"] = {"rule_version": ["impact_digest"], "impact_digest": ["rule_version"]}
    add("CAP-RES-015", "按版本修改上架评分和库区路由", [update, set_route],
        {**strategy, "route": {"type": "object"}}, ("slotting.config_set", "warehouse.route_changed"))
    add("CAP-ANA-001", "查询 ABC 分类与周转依据", [
        _action("list", {"basis": BASIS}),
        _action("class_of", {"product_id": ID}, ["product_id"])],
        {**listing, "classification": {"type": "object"}})
    period = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
    add("CAP-ANA-002", "计算 ABC 分类或维护人工分级", [
        _action("compute", {"period_start": period, "period_end": period,
            "basis": BASIS, "params": {"type": "object", "additionalProperties": False,
                "properties": {k: {"type": "number", "exclusiveMinimum": 0, "maximum": 1}
                               for k in abc.DEFAULT_PARAMS}}}, ["period_start", "period_end"]),
        _action("set_manual_class", {"abc_id": ID, "manual_class": {"enum": [*abc.CLASSES, None]},
                "expected_manual_class": {"enum": [*abc.CLASSES, None]}},
                ["abc_id", "manual_class", "expected_manual_class"])],
        listing, ("abc.computed", "abc.manual_class_set"))


def handlers(session, scope, context, authorize_hu):
    def check(data, write=False):
        wh, owner = data["warehouse_id"], data.get("owner_id")
        if not scope:
            raise PermissionDenied("请先核实操作范围。")
        scope.assert_warehouse(wh)
        if owner is not None:
            scope.assert_owner(owner)
        if write:
            if not context or context.delegation or context.principal.principal_type.value != "user":
                raise PermissionDenied("策略变更须由本人操作。")
            acquire_admin_lock(session)
            acquire_scope_lock(session, wh)
            session.flush()
            session.expire_all()
            user = session.scalar(select(AppPrincipal).where(
                AppPrincipal.code == context.principal.principal_id, AppPrincipal.status == "active"))
            perms = principal_permissions(session, user) if user else set()
            if not set(WRITE).issubset(perms):
                raise PermissionDenied("策略管理权限已变化。")
            warehouses, owners = principal_scopes(session, user)
            if "*.global" not in perms and (wh not in warehouses or owner not in owners):
                raise ScopeViolation("仓库或货主授权已变化。")
        warehouse = session.get(Warehouse, wh)
        partner = session.get(Owner, owner) if owner else None
        if not warehouse or (owner and not partner):
            raise ScopeViolation("请核实仓库与货主。")
        if write and (not warehouse.active or not partner.active):
            raise ConflictError("仓库或货主已停用。")
        if "product_id" in data:
            product = session.get(Product, data["product_id"])
            if not product or product.owner_id not in (None, owner):
                raise ScopeViolation("请核实物料归属。")
        return {"warehouse_id": wh, "owner_id": owner}

    def slotting(data):
        ids = check(data)
        if data["action"] == "preview_change":
            from factoryflow.services import strategy_review

            change = data["change"]
            if any(change[k] != v for k, v in ids.items()):
                raise ScopeViolation("预览范围与策略对象不一致。")
            return dict(action="preview_change", **ids, **strategy_review.preview(
                session, change, strategy_review.active_version(session)))
        if data["action"] in evidence.EVENTS:
            return evidence.read(session, context, scope, data, ids)
        if data["action"] == "route":
            return {"action": "route", "route": warehouse_route.view(session, ids, data["product_id"])}
        if data["action"] == "stations":
            return {"action": "stations", **warehouse_route.stations(session, ids["warehouse_id"], data)}
        if data["action"] == "get_config":
            return {"action": data["action"], "strategy": slot.config_of(session, **ids), **ids}
        product = data["product_id"]
        lot_id = data.get("lot_id")
        if "identity_id" in data:
            item = session.scalar(select(InventoryIdentity).join(
                StockBalance, StockBalance.identity_id == InventoryIdentity.id
            ).join(Location, Location.id == StockBalance.location_id).where(
                Location.warehouse_id == ids["warehouse_id"], StockBalance.on_hand > 0,
                InventoryIdentity.id == data["identity_id"], InventoryIdentity.product_id == product,
                InventoryIdentity.owner_id == ids["owner_id"]))
            if not item or item.uom != data.get("uom") or (lot_id and lot_id != item.lot_id):
                raise ScopeViolation("请重新选择本仓、本货主的物料库存。")
            lot_id = item.lot_id
        if lot_id:
            lot = session.get(Lot, lot_id)
            if not lot or lot.product_id != product:
                raise ScopeViolation("批次与物料或货主不符。")
        hu = None
        if "hu_code" in data:
            hu = session.scalar(select(HandlingUnit).where(HandlingUnit.code == data["hu_code"]))
            if not hu or hu.owner_id != ids["owner_id"] or hu.warehouse_id != ids["warehouse_id"]:
                raise ScopeViolation("请核实容器所在仓库。")
            authorize_hu(hu)
        if "identity_id" in data and hu and item.hu_id != hu.id:
            raise ScopeViolation("容器与所选库存不符。")
        result = slot.recommend(session, **ids, product_id=product, qty=data.get("qty"),
                                uom=data.get("uom"), hu=hu, lot_id=lot_id, limit=data.get("limit", 5))
        return {"action": data["action"], **result}

    def configure(data):
        ids = check(data, True)
        from factoryflow.services.strategy_review import active_version
        grant = data.get("_approval_grant")
        if not grant and (data.get("rule_version") or active_version(session)):
            raise ConflictError("请先完成仓储策略审批。")
        proof = (dict(approval=grant.grant_id, impact_digest=grant.scope["impact_digest"],
                      rule_version=grant.scope["rule_version"]) if grant else {})
        if data["action"] == "set_route":
            return {"action": "set_route", "route": warehouse_route.configure(
                session, ids, context.principal.principal_id, data, proof=proof)}
        before = slot.config_of(session, **ids)
        if (before["version"] or 0) != data["expected_version"]:
            raise ConflictError("上架策略已变化，请重新读取后提交。")
        row = slot.set_config(session, **ids, weights=data.get("weights"),
                              enabled=data.get("enabled", before["enabled"] if before["version"] else True))
        audit_business(session, action="slotting.config_set", entity="strategy_config",
                       entity_id=str(row.id), actor=context.principal.principal_id,
                       metadata={**ids, **proof, "previous_version": before["version"], "version": row.version,
                                 "enabled": row.enabled, "weights": row.params["weights"]})
        after = slot.config_of(session, **ids)
        evidence.record(session, "score_history", ids, context.principal.principal_id,
                        {"previous": before, **proof}, after)
        return {"action": data["action"], "strategy": after}

    def classes(data):
        ids = check(data)
        if data["action"] == "list":
            rows = abc.list_classes(session, **ids, basis=data.get("basis"))
            return {"action": "list", "rows": rows}
        return {"action": "class_of", "classification": abc.class_of(
            session, **ids, product_id=data["product_id"])}

    def classify(data):
        ids = check(data, True)
        actor = context.principal.principal_id
        if data["action"] == "compute":
            try:
                dates = {k: date.fromisoformat(data[k]) for k in ("period_start", "period_end")}
            except ValueError as exc:
                raise ValidationError("请使用有效的起止日期。") from exc
            basis = data.get("basis", "shipped_qty")
            rows = abc.compute(session, **ids, **dates, basis=basis, params=data.get("params"))
            audit_business(session, action="abc.computed", entity="abc_class",
                           entity_id=str(ids["warehouse_id"]), actor=actor,
                           metadata={**ids, "rows": len(rows), "basis": basis,
                                     "start": data["period_start"], "end": data["period_end"]})
        else:
            row = session.get(AbcClass, data["abc_id"])
            if not row or any(getattr(row, k) != v for k, v in ids.items()):
                raise ScopeViolation("请核实分类记录归属。")
            if row.manual_class != data["expected_manual_class"]:
                raise ConflictError("人工分类已变更，请刷新再核对。")
            rows = [abc.set_manual_class(session, abc_id=row.id, manual_class=data["manual_class"],
                                         actor=actor)]
            audit_business(session, action="abc.manual_class_set", entity="abc_class",
                           entity_id=str(row.id), actor=actor,
                           metadata={**ids, "previous": data["expected_manual_class"],
                                     "manual_class": row.manual_class})
        return {"action": data["action"], "rows": rows}

    return {"CAP-RES-013": slotting, "CAP-RES-015": configure,
            "CAP-ANA-001": classes, "CAP-ANA-002": classify}
