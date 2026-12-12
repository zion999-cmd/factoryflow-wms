"""Configuration change guard (P0007 foundation rules §4).

One place decides whether a change to a *physical* or *behaviour-carrying* configuration fact is
safe, and one place applies it. Before this module each entrance did its own thing: the Designer
had a digest and a lock, the structure update wrote `kind`/`capacity` directly, the physical
service validated numbers only, and the importer wrote product weights row by row. The result was
that the same unsafe change could be refused at one door and accepted at another.

The protocol is the one the design already uses for plans:

1. **Preview** (`preview`): evaluate the change against the facts standing there now — stock,
   containers, open tasks — and return blockers, warnings and a digest over
   (entity, id, changes, current facts).
2. **Apply** (`apply`): take the warehouse lock (exclusive, in id order for a shared object),
   refresh every object the evaluation reads, re-authorise, re-evaluate, recompute the digest and
   compare it with the one the operator approved. A changed digest, a changed version or an
   unknown influence is a refusal, never a silent write.
3. The write itself goes through the existing services; the audit row is written in the same
   transaction. No second capacity or stock algorithm is introduced here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.audit.security import audit_business
from factoryflow.domain.hu import HuType
from factoryflow.domain.masterdata import LocationType, Zone
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.errors import ConflictError, NotFoundError, ValidationError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services import (
    locks,
    masterdata_service,
    onboarding_rules,
    onboarding_service,
    resource_service,
)

#: Fields that can make existing stock, capacity or an open task illegal.
_UNTIL_PROTECTED: dict[str, frozenset[str]] = {
    "location": frozenset({"capacity", "capacity_uom", "max_weight", "max_volume_l",
                           "mixing", "access", "storage_mode", "location_type_id", "kind",
                           "allocatable_override"}),
    "zone": frozenset({"kind", "mixing"}),
    "product": frozenset({"unit_net_weight_kg", "unit_volume_l", "category"}),
    "hu_type": frozenset({"mixing_policy", "can_hold", "max_weight_kg", "capacity_l",
                          "tare_weight_kg", "max_bearing_weight_kg", "length_cm", "width_cm",
                          "height_cm", "allowed_carrier_types", "status"}),
    "location_type": frozenset({"kind", "allocatable", "status"}),
}
#: Editing these cannot change a rule, only a label, so they need no preview.
UNPROTECTED_FIELDS = frozenset({"name"})

#: Changes that the operator must have previewed.
PROTECTED_CHANGES: dict[str, frozenset[str]] = {
    entity: frozenset(fields - UNPROTECTED_FIELDS)
    for entity, fields in _UNTIL_PROTECTED.items()
}

#: Entity -> does a change require a global data scope? A shared fact applies to warehouses that
#: do not exist yet, so a warehouse-limited account cannot prove the influence it would have.
REQUIRES_GLOBAL_SCOPE: dict[str, bool] = {
    "location": False,
    "zone": False,
    "product": True,
    "hu_type": True,
    "location_type": True,
}


def protected_fields(entity: str, payload: dict) -> dict:
    """The subset of a payload that needs the preview/apply protocol."""
    allowed = PROTECTED_CHANGES.get(entity)
    if not allowed:
        return {}
    return {key: value for key, value in payload.items() if key in allowed}


def preview(session: Session, *, scope, entity: str, entity_id: int,
            changes: dict) -> dict:
    """Evaluate a change and return a digest over everything the decision depends on.

    The digest binds the target record, its configuration version, the requested changes and the
    facts that were read (stock, occupancy, open tasks, restrictions). It is therefore impossible
    to apply a preview against a different row, a different version or different stock.
    """
    row = _load(session, entity, entity_id)
    version = int(getattr(row, "version", 0) or 0)
    result = onboarding_rules.evaluate_change(
        session, scope=scope, entity=entity, entity_id=entity_id, changes=changes)
    current = result.pop("current")
    digest = onboarding_service.digest_of({
        "entity": entity, "id": int(entity_id), "version": version,
        "changes": changes, "current": current})
    return {**result, "digest": digest, "version": version, "current": current}


def _warehouse_set(session: Session, entity: str, row) -> list[int]:
    """Every warehouse whose facts this change can influence, in a stable order.

    A shared fact (product weight, HU type nesting, location-type kind) is used by warehouses
    that hold no stock today and by warehouses created tomorrow, so the whole current set is the
    influence range - not "wherever the product happens to sit".
    """
    if REQUIRES_GLOBAL_SCOPE.get(entity):
        return list(session.scalars(select(Warehouse.id).order_by(Warehouse.id)).all())
    warehouse_id = getattr(row, "warehouse_id", None)
    return [warehouse_id] if warehouse_id is not None else []


def _load(session: Session, entity: str, entity_id: int):
    model = {"location": Location, "zone": Zone, "product": Product,
             "hu_type": HuType, "location_type": LocationType}.get(entity)
    if model is None:
        raise ValidationError(f"configuration guard does not handle {entity!r}")
    row = session.get(model, int(entity_id))
    if row is None:
        raise NotFoundError(f"unknown {entity} {entity_id}")
    return row


def _authorise(session: Session, scope, entity: str, row) -> None:
    if scope is None or scope.is_global:
        return
    if entity in ("hu_type",):
        # Shared configuration is a global concern: a scoped caller may not change it.
        raise PermissionDenied("changing a shared container type needs a global scope")
    if entity == "product":
        owner_id = getattr(row, "owner_id", None)
        if owner_id is not None and owner_id not in scope.owner_ids:
            raise NotFoundError(f"unknown product {row.id}")
        return
    warehouse_id = getattr(row, "warehouse_id", None)
    if warehouse_id is not None:
        try:
            scope.assert_warehouse(int(warehouse_id))
        except ScopeViolation as error:
            raise NotFoundError(f"unknown {entity} {row.id}") from error


def apply_change(session: Session, *, scope, entity: str, entity_id: int, changes: dict,
                 expected_digest: str, actor: str, expected_version: int | None = None) -> dict:
    """Previewed write: lock, refresh, re-check, apply, audit — one transaction."""
    allowed = PROTECTED_CHANGES.get(entity)
    if allowed is None:
        raise ValidationError(f"configuration guard does not handle {entity!r}")
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise ValidationError(f"unsupported change field(s) for {entity}: {', '.join(unknown)}",
                              details={"allowed": sorted(allowed)})
    if not expected_digest:
        raise ValidationError(
            "a protected configuration change must carry the previewed digest",
            details={"reason": "impact_digest_required"})

    row = _load(session, entity, entity_id)
    _authorise(session, scope, entity, row)
    if REQUIRES_GLOBAL_SCOPE.get(entity) and not (scope is not None and scope.is_global):
        raise PermissionDenied(
            f"changing {entity} is a shared configuration fact: it needs a global data scope")

    # 1. Order of locks (P0007 §3.4): the configuration management lock first, then the
    #    influence range in warehouse-id order. Warehouse creation takes the same management
    #    lock, so a new warehouse can neither appear mid-check nor escape it.
    from factoryflow.services.locks import acquire_config_lock

    acquire_config_lock(session)
    warehouses = _warehouse_set(session, entity, row)
    for warehouse_id in warehouses:
        locks.acquire_scope_lock(session, warehouse_id)

    # 2. Refresh everything the evaluation reads: stock, containers, tasks, the object itself.
    session.expire_all()
    row = _load(session, entity, entity_id)
    _authorise(session, scope, entity, row)
    current_version = int(getattr(row, "version", 0) or 0)
    if current_version == 0:
        # A missing version is a defect in the model, not "version one".
        raise ValidationError(f"{entity} has no configuration version column")
    if expected_version is not None and current_version != int(expected_version):
        raise ConflictError(
            f"{entity} {entity_id} has changed since version {expected_version}",
            details={"current_version": current_version})

    # 3. Re-evaluate against the refreshed facts and compare the digest the operator saw.
    fresh = preview(session, scope=scope, entity=entity, entity_id=entity_id, changes=changes)
    if fresh["digest"] != expected_digest or fresh["version"] != current_version:
        raise ConflictError(
            "the configuration or the stock it affects changed since the preview",
            details={"reason": "impact_digest_changed", "current_digest": fresh["digest"]})
    if fresh["blockers"]:
        raise ValidationError(
            "the change is not safe against the current facts",
            details={"reason": "impact_blocked",
                     "blockers": [item["code"] for item in fresh["blockers"]]})

    # 4. Apply through the existing service, and audit in the same transaction.
    _write(session, entity=entity, row=row, changes=changes, actor=actor,
           scope=scope, digest=fresh["digest"], blockers=fresh["blockers"])
    return {"entity": entity, "id": int(entity_id), "digest": fresh["digest"],
            "warnings": fresh["warnings"], "applied": sorted(changes)}


def _write(session: Session, *, entity: str, row, changes: dict, actor: str, scope,
           digest: str, blockers: list) -> None:
    before: dict[str, Any] = {}
    for key in changes:
        value = getattr(row, key, None)
        before[key] = None if value is None else str(value) if not isinstance(
            value, (int, bool, list)) else value

    if entity == "location":
        resource_service.set_location_physical(
            session, location_id=row.id,
            storage_mode=changes.get("storage_mode"),
            capacity=changes.get("capacity"),
            capacity_uom=changes.get("capacity_uom"),
            max_weight=changes.get("max_weight"),
            max_volume_l=changes.get("max_volume_l"),
            mixing=changes.get("mixing"),
            access=changes.get("access"),
            location_type_id=changes.get("location_type_id"))
        if "kind" in changes:
            masterdata_service.assert_location_kind(str(changes["kind"]))
            row.kind = str(changes["kind"])
    elif entity == "zone":
        if "kind" in changes:
            row.kind = masterdata_service.assert_zone_kind(str(changes["kind"]))
        if "mixing" in changes:
            if str(changes["mixing"]) not in masterdata_service.MIXING_POLICIES:
                raise ValidationError(f"unknown mixing rule {changes['mixing']!r}")
            row.mixing = str(changes["mixing"])
        if "name" in changes:
            row.name = str(changes["name"]).strip() or row.name
    elif entity == "product":
        for key in ("unit_net_weight_kg", "unit_volume_l"):
            if key in changes:
                value = changes[key]
                if value in (None, ""):
                    setattr(row, key, None)      # "unknown", never zero
                else:
                    number = onboarding_rules.dec(value, field=key)
                    setattr(row, key, number)
        if "category" in changes:
            row.category = changes["category"]
    elif entity == "hu_type":
        if "mixing_policy" in changes:
            from factoryflow.services.equipment_service import POLICIES

            if str(changes["mixing_policy"]) not in POLICIES:
                raise ValidationError(f"unknown mixing policy {changes['mixing_policy']!r}")
            row.mixing_policy = str(changes["mixing_policy"])
        if "can_hold" in changes:
            row.can_hold = list(changes["can_hold"] or [])
        for key in ("max_weight_kg", "capacity_l"):
            if key in changes:
                value = changes[key]
                setattr(row, key, None if value in (None, "") else
                        onboarding_rules.dec(value, field=key))
    else:
        raise ValidationError(f"configuration guard cannot write {entity!r}")

    # The object's own version moves with the change; the next editor must present it.
    if hasattr(row, "version"):
        row.version = int(getattr(row, "version", 1) or 1) + 1
    session.flush()
    after = {}
    for key in changes:
        value = getattr(row, key, None)
        after[key] = None if value is None else str(value) if not isinstance(
            value, (int, bool, list)) else value
    audit_business(session, action="configuration.changed", entity=entity,
                   entity_id=row.id, actor=actor,
                   metadata={"before": before, "after": after, "digest": digest,
                             "blockers_checked": len(blockers)})


def assert_change_is_safe(session: Session, *, scope, entity: str, entity_id: int,
                          changes: dict, what: str) -> dict:
    """For callers that already carry their own digest and lock (Designer, import).

    It runs the *same* evaluation and refuses on blockers, so a path with a plan digest cannot
    accept what a direct edit would refuse. It does not invent a second digest protocol.
    """
    if not changes:
        return {"blockers": [], "warnings": []}
    result = onboarding_rules.evaluate_change(
        session, scope=scope, entity=entity, entity_id=entity_id, changes=changes)
    if result["blockers"]:
        raise ValidationError(
            f"{what} would make the current stock or tasks illegal",
            details={"blockers": [item["code"] for item in result["blockers"]]})
    return result
