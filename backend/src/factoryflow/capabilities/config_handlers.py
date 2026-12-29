"""Product handlers for the foundation configuration surface (P0007 CAP-CFG-*).

These handlers are thin on purpose: they authorise, call the existing services and shape the
answer. The business rules live in `definition_service`, `partner_service` and
`onboarding_service`; nothing here re-implements stock, capacity or identity logic.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from factoryflow.audit.security import audit_business
from factoryflow.errors import ConflictError, NotFoundError, ValidationError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services import (
    definition_service,
    masterdata_service,
    onboarding_service,
    partner_service,
)

DEFAULT_LIMIT = 30
MAX_LIMIT = 100


def _actor_of(actor: str) -> str:
    return actor or "system"


def _version(payload: dict, key: str = "expected_version") -> int:
    value = payload.get(key)
    if value is None:
        raise ValidationError(f"{key} is required for this action")
    return int(value)


def _paging(payload: dict) -> tuple[int, int]:
    offset = int(payload.get("offset", 0) or 0)
    limit = int(payload.get("limit", DEFAULT_LIMIT) or DEFAULT_LIMIT)
    if offset < 0:
        raise ValidationError("offset must be >= 0")
    if limit < 1 or limit > MAX_LIMIT:
        raise ValidationError(f"limit must be between 1 and {MAX_LIMIT}")
    return offset, limit


# --------------------------------------------------------------------------- master data reads

def _structure_row(session: Session, entity: str, row) -> dict:
    """One shape for the pickers: id, code, name, plus what the screen needs to filter."""
    from factoryflow.domain.hu import Carrier, HuType
    from factoryflow.domain.masterdata import LocationType, Owner, Site, Uom, Zone
    from factoryflow.domain.models import Location, Product, Warehouse

    base = {"entity": entity, "id": row.id, "code": getattr(row, "code", None),
            "name": getattr(row, "name", None) or getattr(row, "sku", None),
            "active": bool(getattr(row, "active", True))}
    if isinstance(row, Product):
        base.update({"sku": row.sku, "uom": row.uom, "owner_id": row.owner_id,
                     "category": getattr(row, "category", None),
                     "batch_tracked": row.batch_tracked,
                     "serial_controlled": row.serial_controlled,
                     "unit_net_weight_kg": None if row.unit_net_weight_kg is None
                     else str(row.unit_net_weight_kg),
                     "unit_volume_l": None if row.unit_volume_l is None
                     else str(row.unit_volume_l)})
    elif isinstance(row, Warehouse):
        base.update({"site_id": row.site_id})
    elif isinstance(row, Zone):
        base.update({"warehouse_id": row.warehouse_id, "kind": row.kind,
                     "promisable": row.promisable})
    elif isinstance(row, Location):
        base.update({"warehouse_id": row.warehouse_id, "zone_id": row.zone_id,
                     "kind": row.kind, "mixing": row.mixing, "access": row.access,
                     "location_type_id": row.location_type_id,
                     "capacity": None if row.capacity is None else str(row.capacity),
                     "capacity_uom": row.capacity_uom,
                     "max_weight": None if row.max_weight is None else str(row.max_weight)})
    elif isinstance(row, LocationType):
        base.update({"kind": row.kind, "allocatable": row.allocatable})
    elif isinstance(row, Uom):
        base.update({"decimals_allowed": row.decimals_allowed})
    elif isinstance(row, Site):
        base.update({"timezone": row.timezone})
    elif isinstance(row, Owner):
        base.update({"code": row.code})
    elif isinstance(row, Carrier):
        base.update({"carrier_type": getattr(row, "carrier_type", None),
                     "owner_id": getattr(row, "owner_id", None)})
    elif isinstance(row, HuType):
        base.update({"mixing_policy": row.mixing_policy, "status": row.status,
                     "can_hold": row.can_hold})
    return base


#: Entities the read surface serves, with the permission each one needs beyond `masterdata.read`.
_ENTITIES: dict[str, str] = {
    "product": "masterdata.read", "owner": "masterdata.read", "uom": "masterdata.read",
    "site": "masterdata.read", "warehouse": "masterdata.read", "zone": "masterdata.read",
    "location": "masterdata.read", "location_type": "masterdata.read",
    "hu_type": "masterdata.read", "carrier": "masterdata.read", "partner": "masterdata.read",
}

#: Vocabulary with no owner or warehouse dimension at all: readable with `masterdata.read`.
#: Everything else is proved through a warehouse or an owner (rules §3).
_SHARED = frozenset({"uom", "location_type"})


def build_handlers(session: Session, *, scope, actor: str, permissions: set[str] | None = None, context=None):
    granted = set(permissions or set())
    actor_id = context.principal.principal_id if context else _actor_of(actor)

    def _require(permission: str) -> None:
        if permission not in granted:
            raise PermissionDenied(f"this operation requires the {permission} permission")

    def _require_global(what: str) -> None:
        if not scope.is_global:
            raise PermissionDenied(
                f"{what} changes configuration shared by every warehouse; "
                "it requires a global data scope")

    def _assert_warehouse(warehouse_id: int | None, what: str = "warehouse") -> None:
        if warehouse_id is None:
            raise ValidationError(f"{what} is required")
        try:
            scope.assert_warehouse(int(warehouse_id))
        except ScopeViolation as error:
            raise PermissionDenied(f"{what} outside the authorised scope") from error

    def _model_for(entity: str):
        from factoryflow.domain.hu import Carrier, HuType
        from factoryflow.domain.masterdata import LocationType, Owner, Site, Uom, Zone
        from factoryflow.domain.models import Location, Product, Warehouse

        return {"product": Product, "owner": Owner, "uom": Uom, "site": Site,
                "warehouse": Warehouse, "zone": Zone, "location": Location,
                "location_type": LocationType, "hu_type": HuType,
                "carrier": Carrier}.get(entity)

    # ---------------------------------------------------------------- CAP-CFG-001 definitions
    def definitions(payload: dict) -> dict:
        _require("masterdata.read")
        action = payload["action"]
        if action in ("list_items", "describe") and not payload.get("group"):
            raise ValidationError("请选择定义组")
        if payload.get("download"):
            if action != "list_items" or "offset" in payload or "limit" in payload:
                raise ValidationError("导出使用完整筛选，请不要传页码。")
            from factoryflow.services.master_workbook import dictionary_file

            rows = definition_service.export_items(
                session, group=payload["group"], search=payload.get("search"), active=payload.get("active"))
            return {"action": action, "group": payload["group"], **dictionary_file(rows)}
        if action == "my_uses":
            from factoryflow.capabilities.business_reasons import my_uses

            return my_uses(session, context, payload, *_paging(payload))
        if action == "list_groups":
            return {"action": action, "groups": definition_service.list_groups(session)}
        if action == "list_items":
            offset, limit = _paging(payload)
            result = definition_service.list_items(
                session, group=payload["group"], search=payload.get("search"),
                active=payload.get("active"), offset=offset, limit=limit)
            from factoryflow.capabilities.business_reasons import GROUPS, preview
            if payload["group"] in GROUPS:
                result["requirement"] = preview(session, payload["group"])
            return {"action": action, **result}
        if action == "describe":
            if not payload.get("code"):
                raise ValidationError("请选择定义")
            row = definition_service.describe(session, group=payload["group"],
                                              code=payload["code"])
            offset, limit = _paging(payload)
            details = definition_service.evidence(
                session, scope=scope, group=payload["group"], code=payload["code"],
                offset=offset, limit=limit,
            ) if row["editable"] else {}
            return {"action": action, "item": row, **details}
        raise ValidationError(f"unknown action {action!r}")

    # ---------------------------------------------------------------- CAP-CFG-002 definition writes
    def definition_admin(payload: dict) -> dict:
        _require("config.manage")
        action = payload["action"]
        group = payload["group"]
        meta = definition_service.GROUP_BY_CODE.get(group)
        if meta is None:
            raise ValidationError(f"unknown definition group {group!r}")
        # Every configurable group in this batch is installation-level: it is shared by all
        # warehouses, so changing it needs a scope that covers all of them.
        _require_global(f"definition group {group}")
        if context is not None:
            from factoryflow.services.locks import acquire_admin_lock, acquire_config_lock
            from factoryflow.services.locked_access import require_grants

            acquire_admin_lock(session)
            acquire_config_lock(session)
            session.expire_all()
            require_grants(session, context, {"config.manage", "*.global"}, set(), set())
        if action == "set_requirement":
            from factoryflow.capabilities.business_reasons import set_requirement
            return {"action": action, "item": set_requirement(session, context, payload)}
        if action == "create":
            if not payload.get("name"):
                raise ValidationError("请填写定义名称")
            row = definition_service.create_item(
                session, group=group, code=payload["code"], name=payload["name"],
                description=payload.get("description", ""),
                sort_order=int(payload.get("sort_order", 0) or 0), actor=actor_id)
            return {"action": action, "item": row}
        if action == "update":
            row = definition_service.update_item(
                session, group=group, code=payload["code"],
                expected_version=_version(payload), name=payload.get("name"),
                description=payload.get("description"),
                sort_order=None if payload.get("sort_order") is None
                else int(payload["sort_order"]), actor=actor_id)
            return {"action": action, "item": row}
        if action in ("disable", "enable"):
            row = definition_service.set_active(
                session, group=group, code=payload["code"],
                expected_version=_version(payload), active=action == "enable",
                actor=actor_id)
            return {"action": action, "item": row}
        raise ValidationError(f"unknown action {action!r}")

    # ---------------------------------------------------------------- CAP-CFG-003 master data reads
    def masterdata_read(payload: dict) -> dict:
        _require("masterdata.read")
        action = payload["action"]
        entity = payload["entity"]
        if entity not in _ENTITIES:
            raise ValidationError(f"unknown master data entity {entity!r}",
                                  details={"allowed": sorted(_ENTITIES)})
        if entity == "partner":
            if action == "list":
                offset, limit = _paging(payload)
                result = partner_service.list_partners(
                    session, scope=scope, search=payload.get("search"),
                    owner_id=payload.get("owner_id"), active=payload.get("active"),
                    roles=payload.get("roles"), offset=offset, limit=limit)
                return {"action": action, "entity": entity, **result}
            if action == "describe":
                row = partner_service.describe_partner(
                    session, scope=scope, partner_id=payload.get("id"),
                    code=payload.get("code"))
                return {"action": action, "entity": entity, "row": row}
            if action == "by_ids":
                ids = payload.get("ids")
                if not isinstance(ids, list) or not ids:
                    raise ValidationError("ids must be a non-empty list of records")
                wanted = [int(value) for value in ids]
                rows: list[dict] = []
                missing: list[int] = []
                for value in wanted:
                    try:
                        rows.append(partner_service.describe_partner(
                            session, scope=scope, partner_id=value, code=None))
                    except NotFoundError:
                        missing.append(value)
                return {"action": action, "entity": entity, "requested": len(wanted),
                        "rows": rows, "missing": sorted(missing)}
            raise ValidationError(f"unknown action {action!r}")

        model = _model_for(entity)
        if model is None:
            raise ValidationError(f"unknown master data entity {entity!r}")
        if action == "describe":
            row = None
            if payload.get("id") is not None:
                row = session.get(model, int(payload["id"]))
            elif payload.get("code"):
                code = str(payload["code"])
                stmt = select(model).where(model.code == code)
                if entity in ("zone", "location"):
                    # A code is unique per warehouse, not globally: without the warehouse the
                    # answer would be ambiguous, and guessing would edit another warehouse.
                    warehouse_id = payload.get("warehouse_id")
                    if warehouse_id is None:
                        matches = session.scalars(stmt.limit(2)).all()
                        if len(matches) > 1:
                            raise ValidationError(
                                f"{entity} code {code!r} exists in more than one warehouse; "
                                "name the warehouse")
                        row = matches[0] if matches else None
                    else:
                        stmt = stmt.where(model.warehouse_id == int(warehouse_id))
                        row = session.scalar(stmt)
                else:
                    row = session.scalar(stmt)
            if row is None:
                raise NotFoundError(f"unknown {entity}")
            _assert_row_visible(row, entity)
            return {"action": action, "entity": entity, "row": _structure_row(
                session, entity, row)}

        if action == "by_ids":
            # Read-back for a selection made across pages: the caller names the rows it picked by
            # their stable database id, and the server answers from the database, re-applying the
            # same scope predicate. A row that is gone, or that the caller may not see, is
            # reported by id instead of being silently dropped or rendered from a client cache.
            ids = payload.get("ids")
            if not isinstance(ids, list) or not ids:
                raise ValidationError("ids must be a non-empty list of records")
            wanted = [int(value) for value in ids]
            stmt = select(model).where(model.id.in_(wanted))
            stmt = _apply_scope(stmt, model, entity, payload)
            found = session.scalars(stmt).all()
            visible = [row for row in found if _row_visible(row, entity)]
            missing = sorted(set(wanted) - {row.id for row in visible})
            order = {row_id: index for index, row_id in enumerate(wanted)}
            visible.sort(key=lambda row: order.get(row.id, len(order)))
            return {"action": action, "entity": entity,
                    "requested": len(wanted), "rows": [
                        _structure_row(session, entity, row) for row in visible],
                    "missing": missing}

        if action != "list":
            raise ValidationError(f"unknown action {action!r}")
        offset, limit = _paging(payload)
        stmt = select(model)
        stmt = _apply_scope(stmt, model, entity, payload)
        if payload.get("search"):
            needle = f"%{str(payload['search']).strip()}%"
            # A product has no code column: its business identity is the SKU. Searching a
            # field the model does not have is an error, not an empty result.
            columns = [getattr(model, "code", None) or model.sku]
            if hasattr(model, "name"):
                columns.append(model.name)
            if entity == "product":
                columns.append(model.sku)
            stmt = stmt.where(or_(*[column.ilike(needle) for column in columns]))
        if payload.get("active") is not None and hasattr(model, "active"):
            stmt = stmt.where(model.active.is_(bool(payload["active"])))
        if payload.get("warehouse_id") is not None and entity in ("zone", "location"):
            _assert_warehouse(payload["warehouse_id"])
        if payload.get("parent_id") is not None:
            if entity == "location":
                stmt = stmt.where(model.zone_id == int(payload["parent_id"]))
            elif entity == "zone":
                stmt = stmt.where(model.warehouse_id == int(payload["parent_id"]))
        if entity == "product" and payload.get("owner_id") is not None:
            stmt = stmt.where(model.owner_id == int(payload["owner_id"]))
        total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        order = [model.id] if entity in ("location", "zone") else [
            getattr(model, "code", model.id), model.id]
        rows = session.scalars(stmt.order_by(*order).offset(offset).limit(limit)).all()
        return {"action": action, "entity": entity, "total": int(total),
                "offset": offset, "limit": limit,
                "rows": [_structure_row(session, entity, row) for row in rows]}

    def _row_visible(row, entity: str) -> bool:
        """Does the caller's scope cover this row? A single-row read refuses; a batch reports."""
        try:
            _assert_row_visible(row, entity)
        except NotFoundError:
            return False
        return True

    def _assert_row_visible(row, entity: str) -> None:
        if entity in _SHARED or scope.is_global:
            return
        if entity == "site":
            # A site is visible through the warehouses the caller is authorised for.
            warehouses = session.scalars(select(Warehouse).where(
                Warehouse.site_id == row.id,
                Warehouse.id.in_(sorted(scope.warehouse_ids) or [-1]))).first()
            if warehouses is None:
                raise NotFoundError("unknown site")
            return
        if entity == "owner":
            if row.id not in scope.owner_ids:
                raise NotFoundError("unknown owner")
            return
        if entity == "carrier":
            # A carrier is proved by its owner, or by the containers it is bound to.
            carrier_owner = getattr(row, "owner_id", None)
            if carrier_owner is not None:
                if carrier_owner not in scope.owner_ids:
                    raise NotFoundError("unknown carrier")
                return
            from factoryflow.domain.hu import HandlingUnit

            bound = session.scalar(select(HandlingUnit.id).where(
                HandlingUnit.carrier_id == row.id,
                HandlingUnit.warehouse_id.in_(sorted(scope.warehouse_ids) or [-1])))
            if bound is None:
                raise NotFoundError("unknown carrier")
            return
        if entity == "warehouse":
            if row.id not in scope.warehouse_ids:
                raise NotFoundError("unknown warehouse")
            return
        if entity in ("zone", "location"):
            if row.warehouse_id not in scope.warehouse_ids:
                raise NotFoundError(f"unknown {entity}")
            return
        if entity == "product":
            # A product with no owner is not "everybody's": a scoped caller cannot see it
            # (rules §3 - a null owner must not become a global record).
            if row.owner_id is None or row.owner_id not in scope.owner_ids:
                raise NotFoundError("unknown product")
            return

    def _apply_scope(stmt, model, entity: str, payload: dict):
        """Scope first, in SQL, before any counting or paging."""
        if entity in _SHARED:
            return stmt
        if scope.is_global:
            if payload.get("warehouse_id") is not None and entity in ("zone", "location"):
                stmt = stmt.where(model.warehouse_id == int(payload["warehouse_id"]))
            return stmt
        if entity == "warehouse":
            return stmt.where(model.id.in_(sorted(scope.warehouse_ids) or [-1]))
        if entity == "site":
            from factoryflow.domain.models import Warehouse as _Warehouse

            return stmt.where(model.id.in_(
                select(_Warehouse.site_id).where(
                    _Warehouse.id.in_(sorted(scope.warehouse_ids) or [-1]))))
        if entity == "owner":
            return stmt.where(model.id.in_(sorted(scope.owner_ids) or [-1]))
        if entity == "carrier":
            from factoryflow.domain.hu import HandlingUnit as _HU

            return stmt.where(or_(
                model.owner_id.in_(sorted(scope.owner_ids) or [-1]),
                model.id.in_(select(_HU.carrier_id).where(
                    _HU.warehouse_id.in_(sorted(scope.warehouse_ids) or [-1]),
                    _HU.carrier_id.is_not(None)))))
        if entity in ("zone", "location"):
            warehouses = sorted(scope.warehouse_ids) or [-1]
            stmt = stmt.where(model.warehouse_id.in_(warehouses))
            if payload.get("warehouse_id") is not None:
                stmt = stmt.where(model.warehouse_id == int(payload["warehouse_id"]))
            return stmt
        if entity == "product":
            owners = sorted(scope.owner_ids) or [-1]
            stmt = stmt.where(model.owner_id.in_(owners))
            if payload.get("owner_id") is not None:
                stmt = stmt.where(model.owner_id == int(payload["owner_id"]))
            return stmt
        # hu_type / carrier are shared configuration: reading them needs only the read
        # permission, while writing them is guarded separately.
        return stmt

    # ---------------------------------------------------------------- CAP-CFG-004 impact preview
    def impact_preview(payload: dict) -> dict:
        entity = payload["entity"]
        # The preview needs the same authority as the write it protects, and no more: an
        # operator who may edit a container type through CAP-HU-008 (hu.write) must be able to
        # preview that edit, while a read-only account cannot.
        permission = {"location": "masterdata.write", "zone": "masterdata.write",
                      "location_type": "masterdata.write", "product": "masterdata.write",
                      "hu_type": "hu.write"}.get(entity)
        if permission is None:
            raise ValidationError(f"impact preview is not defined for {entity!r}")
        _require(permission)
        return {"action": "preview",
                **onboarding_service.preview_change(
                    session, scope=scope, entity=entity, entity_id=int(payload["id"]),
                    changes=payload.get("changes") or {})}

    # ---------------------------------------------------------------- CAP-CFG-005 templates
    def templates(payload: dict) -> dict:
        _require("masterdata.read")
        action = payload["action"]
        if action == "list_templates":
            return {"action": action,
                    "templates": onboarding_service.list_templates()}
        if action == "preview":
            _assert_warehouse(payload.get("warehouse_id"))
            return {"action": action, **onboarding_service.preview_template(
                session, scope=scope, template_code=payload["template_code"],
                warehouse_id=int(payload["warehouse_id"]),
                owner_id=payload.get("owner_id"),
                area_codes=payload.get("area_codes"), profile=payload.get("profile"))}
        if action == "check":
            _assert_warehouse(payload.get("warehouse_id"))
            return {"action": action, **onboarding_service.check_warehouse(
                session, scope=scope, warehouse_id=int(payload["warehouse_id"]),
                offset=payload.get("offset", 0), limit=payload.get("limit", 10),
                owner_id=payload.get("owner_id"))}
        raise ValidationError(f"unknown action {action!r}")

    # ---------------------------------------------------------------- CAP-CFG-006 template apply
    def template_apply(payload: dict) -> dict:
        _require("config.manage")
        _require("masterdata.write")
        _require_global("applying an initialisation template")
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("应用结构模板须由获授权的配置人员确认。")
        return {"action": "apply", **onboarding_service.apply_template(
            session, scope=scope, template_code=payload["template_code"],
            warehouse_id=int(payload["warehouse_id"]),
            expected_digest=str(payload["expected_digest"]),
            area_codes=payload.get("area_codes"), actor=actor_id, context=context,
            profile=payload.get("profile"))}

    # ---------------------------------------------------------------- CAP-CFG-007 partners
    def partners(payload: dict) -> dict:
        """Partner maintenance only; reading a partner goes through CAP-CFG-003."""
        action = payload["action"]
        _require("masterdata.write")
        extra = {}
        rights = {"masterdata.write"}
        if "classification" in payload:
            if action not in {"create", "update"}:
                raise ValidationError("仅新建和修改伙伴时可选择分类。")
            rights.add("masterdata.read")
            _require("masterdata.read")
        partner_service.lock_changes(session, context, rights)
        if "classification" in payload:
            extra["classification"] = partner_service.classify(session, payload["classification"])
        if action == "create":
            return {"action": action, "row": partner_service.create_partner(
                session, code=payload["code"], name=payload["name"],
                roles=payload.get("roles") or [],
                owner_ids=payload.get("linked_owner_ids") or [],
                actor=actor_id, scope=scope, **extra)}
        if action == "update":
            return {"action": action, "row": partner_service.update_partner(
                session, scope=scope, partner_id=int(payload["id"]),
                expected_version=_version(payload), name=payload.get("name"),
                roles=payload.get("roles"), actor=actor_id, **extra)}
        if action in ("enable", "disable"):
            return {"action": action, "row": partner_service.set_partner_active(
                session, scope=scope, partner_id=int(payload["id"]),
                expected_version=_version(payload), active=action == "enable",
                actor=actor_id)}
        if action == "attach_owner":
            return {"action": action, "row": partner_service.attach_owner(
                session, scope=scope, partner_id=int(payload["id"]),
                owner_id=int(payload["linked_owner_id"]),
                expected_version=_version(payload),
                actor=actor_id)}
        if action == "detach_owner":
            return {"action": action, "row": partner_service.detach_owner(
                session, scope=scope, partner_id=int(payload["id"]),
                owner_id=int(payload["linked_owner_id"]),
                expected_version=_version(payload),
                actor=actor_id)}
        raise ValidationError(f"unknown action {action!r}")

    # ---------------------------------------------------------------- CAP-CFG-008/009 imports
    def import_preview(payload: dict) -> dict:
        _require("masterdata.write")
        from factoryflow.services import master_workbook
        dataset = payload["dataset"]
        if payload.get("template"):
            return {"action": "template", "dataset": dataset, "workbook": master_workbook.template(dataset)}
        rows = (master_workbook.parse(dataset, payload["workbook"], payload.get("owner_id"))
                if "workbook" in payload else payload["rows"])
        result = onboarding_service.preview_import(
            session, scope=scope, dataset=dataset, rows=rows, actor=actor_id, permissions=granted)
        return {"action": "preview", "input_rows": rows, **result}

    def import_apply(payload: dict) -> dict:
        _require("masterdata.write")
        if payload["dataset"] == "partner":
            partner_service.lock_changes(session, context, {"masterdata.write"})
        if payload["dataset"] in onboarding_service.SHARED_DATASETS and context is not None:
            from factoryflow.services.locks import acquire_admin_lock, acquire_config_lock
            from factoryflow.services.locked_access import require_grants

            acquire_admin_lock(session)
            acquire_config_lock(session)
            session.expire_all()
            require_grants(session, context, {"config.manage", "masterdata.write", "*.global"},
                           set(), set())
        return {"action": "apply", **onboarding_service.apply_import(
            session, scope=scope, dataset=payload["dataset"], rows=payload["rows"],
            expected_digest=str(payload["expected_digest"]), actor=actor_id,
            permissions=granted)}

    return {
        "CAP-CFG-001": definitions,
        "CAP-CFG-002": definition_admin,
        "CAP-CFG-003": masterdata_read,
        "CAP-CFG-004": impact_preview,
        "CAP-CFG-005": templates,
        "CAP-CFG-006": template_apply,
        "CAP-CFG-007": partners,
        "CAP-CFG-008": import_preview,
        "CAP-CFG-009": import_apply,
    }
