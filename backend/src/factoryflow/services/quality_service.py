"""Quality-status management with conserving conversions (P0005.5 §3.5).

Quality is an identity attribute, so changing it is a *conserving posting* (`-q @ old
identity / +q @ new identity`), never an UPDATE of the existing row. The vocabulary is the
one already in the domain (`AVAILABLE`, `QUARANTINE`, `BLOCKED`, …); this module adds the
business rules around it: which transitions are legal, who may perform them, when an approval
is required, and the history that makes a conversion traceable.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import QualityTransition
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
)
from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.services import reservation_service

D = Decimal

#: Legal target states per source state. `AVAILABLE` may be quarantined (a new inspection),
#: and anything may be blocked; releasing back to `AVAILABLE` is the "pass" path.
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "AVAILABLE": ("QUARANTINE", "BLOCKED"),
    "QUARANTINE": ("AVAILABLE", "BLOCKED"),
    "BLOCKED": ("AVAILABLE", "QUARANTINE"),
}

#: Transitions that need a high-risk approval: releasing stock into sellable/usable state and
#: blocking stock are both consequential.
APPROVAL_REQUIRED = {
    ("QUARANTINE", "AVAILABLE"),
    ("BLOCKED", "AVAILABLE"),
    ("AVAILABLE", "BLOCKED"),
}


RULE_CODE = "quality_rules"


def rules_of(session: Session, *, warehouse_id: int) -> dict[str, Any]:
    """The configured transition table, or the built-in one when nothing is configured."""
    from factoryflow.domain.masterdata import StrategyConfig

    row = session.scalar(select(StrategyConfig).where(
        StrategyConfig.code == RULE_CODE,
        StrategyConfig.warehouse_id == warehouse_id))
    transitions = dict(TRANSITIONS)
    if row is not None:
        configured = (row.params or {}).get("transitions") or {}
        for source, targets in configured.items():
            # A configuration may narrow the legal set, never widen it.
            allowed = set(TRANSITIONS.get(source, ()))
            transitions[source] = tuple(target for target in targets
                                       if target in allowed)
    return {"transitions": transitions,
            "approval_required": [list(pair) for pair in APPROVAL_REQUIRED],
            "configured": row is not None,
            "version": None if row is None else row.version}


def set_rules(session: Session, *, warehouse_id: int,
              transitions: dict[str, list[str]]) -> dict[str, Any]:
    """Persist a narrowed transition table; approval requirements stay as coded."""
    from factoryflow.domain.masterdata import StrategyConfig

    from factoryflow.services.locks import acquire_scope_lock

    acquire_scope_lock(session, warehouse_id)
    cleaned: dict[str, list[str]] = {}
    for source, targets in (transitions or {}).items():
        if source not in TRANSITIONS:
            raise ValidationError(f"unknown quality status {source!r}")
        allowed = set(TRANSITIONS[source])
        for target in targets:
            if target not in allowed:
                raise ValidationError(
                    f"transition {source} -> {target} is not legal; configuration may "
                    "only narrow the built-in rules"
            )
        cleaned[source] = sorted(set(targets))
    row = session.scalar(select(StrategyConfig).where(
        StrategyConfig.code == RULE_CODE, StrategyConfig.warehouse_id == warehouse_id))
    if row is None:
        row = StrategyConfig(code=RULE_CODE, warehouse_id=warehouse_id, owner_id=None,
                             params={"transitions": cleaned}, enabled=True)
        session.add(row)
    else:
        row.params = {**(row.params or {}), "transitions": cleaned}
        row.version = row.version + 1
    session.flush()
    return rules_of(session, warehouse_id=warehouse_id)


def assert_transition(from_status: str, to_status: str,
                      transitions: dict[str, tuple[str, ...]] | None = None) -> None:
    table = transitions or TRANSITIONS
    allowed = table.get(from_status)
    if allowed is None:
        raise ValidationError(f"unknown quality status {from_status!r}")
    if to_status not in allowed:
        raise ConflictError(
            f"quality transition {from_status} -> {to_status} is not defined",
        )
    if from_status == to_status:
        raise ValidationError("a quality transition must change the status")


def needs_approval(from_status: str, to_status: str) -> bool:
    return (from_status, to_status) in APPROVAL_REQUIRED


def convert(
    session: Session,
    *,
    identity: InventoryIdentity,
    location_id: int,
    qty: Decimal | str,
    to_status: str,
    command_ref: str,
    actor: str = "system",
    approval=None,
    reason: str | None = None,
    approval_verifier=None,
    scope=None,
) -> dict[str, Any]:
    """Convert part of an identity's stock to another quality status, conserving quantity."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    try:
        quantity = D(str(qty))
    except InvalidOperation as exc:
        raise ValidationError("请填写有效的质量转换数量。") from exc
    if not quantity.is_finite() or quantity <= 0:
        raise ValidationError("a quality conversion needs a positive quantity")
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    from factoryflow.services.locks import acquire_scope_lock
    from factoryflow.services.putaway_service import apply_quality, quality_plan
    from factoryflow.security.authorization import authorize_object

    warehouse_id = location.warehouse_id
    identity_id = identity.id
    acquire_scope_lock(session, warehouse_id)
    session.flush()
    session.expire_all()
    location = session.get(Location, location_id)
    identity = session.get(InventoryIdentity, identity_id)
    if location is None or location.warehouse_id != warehouse_id or identity is None:
        raise ConflictError("检验库存或库位已变化，请重新查询。")
    if scope is not None:
        authorize_object(session, scope, identity)
        authorize_object(session, scope, location)
    validate_stock_quantity(session.get(Product, identity.product_id), quantity, identity.uom)
    configured = rules_of(session, warehouse_id=location.warehouse_id)
    assert_transition(identity.quality_status, to_status,
                      configured["transitions"])
    if needs_approval(identity.quality_status, to_status) and approval is None:
        raise ConflictError(
            f"{identity.quality_status} -> {to_status} requires an approval grant"
        )
    if approval is not None and approval_verifier is not None:
        # Only used when a caller passes an explicit verifier (internal flows/test seams).
        approval_verifier.verify(approval, executor=actor)

    balance = session.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location.id))
    if balance is None or D(balance.on_hand) < quantity:
        raise ConflictError(
            f"only {None if balance is None else balance.on_hand} of identity {identity.id} "
            f"is at location {location.code}; cannot convert {quantity}"
        )
    if identity.quality_status in ("QUARANTINE", "BLOCKED"):
        from factoryflow.services.reverse_execution import protect
        protect(session, balance, quantity)
    if D(balance.reserved) > 0 or D(balance.held) > 0:
        raise ConflictError(
            "reserved or frozen stock cannot change quality status; release it first"
        )

    if to_status == "AVAILABLE":
        from factoryflow.services import shelf_life
        shelf_life.require_identity(session, identity.id, warehouse_id)
    plan = quality_plan(session, balance, quantity, quarantine=to_status == "QUARANTINE")
    lot = (session.get(__import__("factoryflow.domain.masterdata",
                                 fromlist=["Lot"]).Lot, identity.lot_id).code
           if identity.lot_id else None)
    serial_no = (session.get(__import__("factoryflow.domain.masterdata",
                                       fromlist=["Serial"]).Serial,
                             identity.serial_id).serial_no
                 if identity.serial_id else None)
    common = dict(product_id=identity.product_id, uom=balance.uom,
                  movement_type="quality", actor=actor, owner_id=identity.owner_id,
                  batch=lot, hu_id=identity.hu_id,
                  serial_no=serial_no, note=reason or f"quality {to_status}")
    lines = [
        PostingLine(location_id=location.id, qty_change=-quantity,
                    quality_status=identity.quality_status, **common),
        PostingLine(location_id=location.id, qty_change=quantity,
                    quality_status=to_status, **common),
    ]
    result = post(session, command_ref=command_ref,
                  payload_hash=compute_payload_hash(lines), lines=lines,
                  conserving=True)
    to_identity_id = apply_quality(session, plan, result, actor)
    record = QualityTransition(
        warehouse_id=location.warehouse_id, owner_id=identity.owner_id,
        product_id=identity.product_id, from_identity_id=identity.id,
        to_identity_id=to_identity_id, location_id=location.id,
        from_status=identity.quality_status, to_status=to_status,
        qty=quantity, uom=balance.uom, approval_id=approval, command_ref=command_ref,
        reason=reason, actor=actor,
    )
    session.add(record)
    session.flush()
    from factoryflow.services.quality_policy import record_use
    record_use(session, record, configured)
    return {"from_identity_id": identity.id, "to_identity_id": to_identity_id,
            "from_status": identity.quality_status, "to_status": to_status,
            "qty": str(quantity), "uom": balance.uom,
            "command_id": result.command_id, "transition_id": record.id,
            "approval_used": approval}


def available_quantity(session: Session, *, identity: InventoryIdentity) -> Decimal:
    """Free, untransformed quantity of one identity (used by allocation guards)."""
    rows = session.execute(select(StockBalance.on_hand, StockBalance.reserved,
                                  StockBalance.held).where(
        StockBalance.identity_id == identity.id)).all()
    return sum((max(D(0), D(on) - D(res) - D(held)) for on, res, held in rows), D(0))


def history(session: Session, *, warehouse_id: int, product_id: int | None = None,
            owner_id: int | None = None, limit: int = 200,
            offset: int = 0) -> list[dict[str, Any]]:
    from factoryflow.domain.models import Location, Product

    stmt = (select(QualityTransition, Product.sku, Location.code)
            .join_from(QualityTransition, Product, Product.id == QualityTransition.product_id)
            .join_from(QualityTransition, Location, (Location.id == QualityTransition.location_id)
                       & (Location.warehouse_id == warehouse_id))
            .where(QualityTransition.warehouse_id == warehouse_id))
    if product_id is not None:
        stmt = stmt.where(QualityTransition.product_id == product_id)
    if owner_id is not None:
        stmt = stmt.where(QualityTransition.owner_id == owner_id)
    rows = session.execute(stmt.order_by(QualityTransition.id.desc()).offset(offset).limit(limit)).all()
    from factoryflow.domain.masterdata import StrategyRun
    from factoryflow.services.quality_policy import USE

    key = StrategyRun.result["transition"].as_integer()
    versions = dict(session.execute(
        select(key, StrategyRun.params["version"].as_integer())
        .join_from(StrategyRun, QualityTransition, QualityTransition.id == key)
        .where(StrategyRun.code == USE, StrategyRun.warehouse_id == warehouse_id,
               StrategyRun.owner_id == QualityTransition.owner_id,
               QualityTransition.id.in_([r.id for r, _, _ in rows]))
    ).all()) if rows else {}
    return [{"id": row.id, "product_id": row.product_id, "owner_id": row.owner_id,
             "policy_version": versions.get(row.id), "sku": sku, "location": location,
             "inspection": row.inspection,
             "from": row.from_status, "to": row.to_status, "qty": str(row.qty),
             "uom": row.uom, "location_id": row.location_id,
             "from_identity_id": row.from_identity_id,
             "to_identity_id": row.to_identity_id, "command_ref": row.command_ref,
             "approval_id": row.approval_id, "reason": row.reason, "actor": row.actor,
             "at": row.created_at.isoformat() if row.created_at else None}
            for row, sku, location in rows]


def assert_usable(session: Session, *, identity_id: int, qty: Decimal) -> None:
    """Refuse moves out of non-AVAILABLE stock (allocation/replenishment guard)."""
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ValidationError(f"unknown identity {identity_id}")
    if identity.quality_status != "AVAILABLE":
        raise ConflictError(
            f"identity {identity_id} is {identity.quality_status}; it is not usable stock"
        )
