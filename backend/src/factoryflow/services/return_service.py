"""Reverse logistics: customer returns, quarantine release, supplier returns, scrap.

Nothing here rewrites history. A return creates a new receipt into quarantine; a
quality release is a conserving identity transition; a supplier return or scrap is
a new outbound document whose posting is a new ledger row.
"""

from __future__ import annotations

import json
from decimal import Decimal
from hashlib import sha256
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.audit.service import record_audit
from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.errors import ConflictError, DomainError, ValidationError
from factoryflow.domain.masterdata import Lot
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.outbound import (
    OutboundLine,
    OutboundOrder,
    Shipment,
    ShipmentLine,
    StagingBinding,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.returns import (
    ReturnLine,
    ReturnOrder,
    ReturnReceipt,
    ReturnVariance,
    ReverseDocument,
    ReverseLine,
)
from factoryflow.services.locks import acquire_scope_lock
from factoryflow.services.task_service import _now

SCRAP_CAPABILITY = "CAP-RET-004"
SUPPLIER_RETURN_CAPABILITY = "CAP-RET-002"


class ReturnError(DomainError):
    """A reverse-logistics rule refused the operation."""

    code = "RETURN_RULE_VIOLATION"


def _request_digest(
    *, return_order_id: int, location_id: int,
    lines: list[tuple[int, Decimal, str | None, str | None]]
) -> str:
    """Canonical digest of one receive request (F02)."""
    import hashlib
    import json

    payload = {
        "return_order_id": return_order_id,
        "location_id": location_id,
        "lines": sorted(
            [[int(line_no), str(Decimal(str(qty)).normalize()), lot, serial]
             for line_no, qty, lot, serial in lines]
        ),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


# ---------------------------------------------------------------------------
# customer returns
# ---------------------------------------------------------------------------


def create_return_order(
    session: Session,
    *,
    order_no: str,
    warehouse_id: int,
    owner_id: int,
    lines: Iterable[dict[str, Any]],
    shipment_id: int | None = None,
    customer_ref: str | None = None,
    note: str | None = None,
    actor: str = "system",
) -> ReturnOrder:
    if not order_no or len(order_no) > 64:
        raise ValidationError("order_no is required")
    if session.scalar(select(ReturnOrder).where(ReturnOrder.order_no == order_no)):
        raise ConflictError(f"return order {order_no!r} already exists")
    shipment = None
    if shipment_id is not None:
        shipment = session.get(Shipment, shipment_id)
        if shipment is None:
            raise ValidationError(f"unknown shipment {shipment_id}")
        if shipment.state != "shipped":
            raise ReturnError(
                f"shipment {shipment.shipment_no} is {shipment.state}; only a shipped "
                "consignment can be returned"
            )
        # F04: a return may not cross warehouses or owners through a document.
        origin = session.get(OutboundOrder, shipment.outbound_order_id)
        if origin is None:  # pragma: no cover - FK guarantees it
            raise ReturnError("shipment has no outbound order")
        if origin.warehouse_id != warehouse_id:
            raise ReturnError(
                f"shipment {shipment.shipment_no} was dispatched from warehouse "
                f"{origin.warehouse_id}, not {warehouse_id}"
            )
        if origin.owner_id != owner_id:
            raise ReturnError(
                f"shipment {shipment.shipment_no} belongs to owner {origin.owner_id}, "
                f"not {owner_id}"
            )
        # Serialise concurrent returns of the same consignment (F01).
        acquire_scope_lock(session, warehouse_id)
    order = ReturnOrder(
        order_no=order_no,
        warehouse_id=warehouse_id,
        owner_id=owner_id,
        shipment_id=shipment_id,
        customer_ref=customer_ref,
        state="open",
        note=note,
    )
    session.add(order)
    session.flush()
    seq = 0
    for item in lines:
        seq += 1
        line_no = item.get("line_no") or seq
        product = session.get(Product, item["product_id"])
        if product is None:
            raise ValidationError(f"unknown product {item['product_id']}")
        qty = _dec(item["qty"])
        if qty <= 0:
            raise ValidationError("return quantity must be positive")
        shipment_line_id = item.get("shipment_line_id")
        if shipment_id and not shipment_line_id:
            raise ReturnError("每一条退货申请都须选择对应的发运行。")
        if shipment_line_id is not None:
            if shipment_id is None:
                raise ReturnError(
                    "a return line that references a shipment line must belong to a "
                    "return order that names the shipment (F04)"
                )
            _assert_returnable(
                session, shipment_line_id=shipment_line_id, shipment_id=shipment_id,
                product_id=item["product_id"], qty=qty, line_no=line_no,
            )
            from factoryflow.services.reverse_execution import decimal_qty
            decimal_qty(session, product.id, qty)
            origin_line = session.get(ShipmentLine, shipment_line_id)
            if origin_line.state != "shipped" or (item.get("uom") or product.uom) != origin_line.uom:
                raise ReturnError("发运行状态或退货单位不符。")
        session.add(
            ReturnLine(
                order_id=order.id,
                line_no=line_no,
                product_id=item["product_id"],
                shipment_line_id=shipment_line_id,
                expected_qty=qty,
                received_qty=Decimal(0),
                uom=item.get("uom") or product.uom,
                state="open",
            )
        )
    session.flush()
    record_audit(
        session,
        action="return.created",
        entity_type="return_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order_no, "shipment_id": shipment_id, "lines": seq},
    )
    return order


def _assert_returnable(
    session: Session,
    *,
    shipment_line_id: int,
    shipment_id: int | None,
    product_id: int,
    qty: Decimal,
    line_no: int,
) -> None:
    """A return may not exceed what was actually shipped (S-12).

    Called **inside** the lock taken by `create_return_order`: the remainder is
    recomputed there, so two concurrent requests cannot both fit into the same
    unreturned quantity (F01).
    """
    # The row lock serialises both the check and the eventual insert.
    line = session.execute(
        select(ShipmentLine).where(ShipmentLine.id == shipment_line_id).with_for_update()
    ).scalar_one_or_none()
    if line is None:
        raise ValidationError(f"unknown shipment line {shipment_line_id}")
    shipment = session.get(Shipment, line.shipment_id)
    if shipment_id is not None and shipment.id != shipment_id:
        raise ReturnError(
            f"shipment line {shipment_line_id} belongs to another shipment"
        )
    if shipment.state != "shipped":
        raise ReturnError(f"shipment {shipment.shipment_no} has not shipped")
    binding = session.get(
        __import__("factoryflow.domain.outbound", fromlist=["StagingBinding"]).StagingBinding,
        line.binding_id,
    )
    out_line = session.get(OutboundLine, binding.outbound_line_id)
    if out_line.product_id != product_id:
        raise ReturnError(
            f"shipment line {shipment_line_id} shipped product {out_line.product_id}, "
            f"not {product_id}"
        )
    from factoryflow.services.reverse_execution import budget
    session.flush()
    already = budget(session, line.id)
    if already + qty > _dec(line.qty):
        raise ReturnError(
            f"return line {line_no} asks for {qty} but only "
            f"{_dec(line.qty) - already} of shipment line {shipment_line_id} remains "
            "returnable"
        )


def _assert_return_serial(session: Session, *, order, line, serial_no: str | None,
                          qty: Decimal) -> str | None:
    """A serialised return must name the piece that was really shipped.

    Accepting whatever serial the caller sends would let a "return" import a unit that
    never left the building, and accepting none would dissolve the piece into anonymous
    stock. So the serial is required for a serialised product, it must be one piece, and it
    must appear on the shipment this return refers to.
    """
    from factoryflow.domain.masterdata import Serial
    from factoryflow.domain.outbound import ShipmentLine

    product = session.get(Product, line.product_id)
    if product is None:
        raise ValidationError(f"unknown product {line.product_id}")
    if not product.serial_controlled:
        if serial_no:
            raise ReturnError(
                f"{product.sku} is not serial controlled; it has no serial to return")
        return None
    if not serial_no:
        raise ReturnError(
            f"{product.sku} is serial controlled; name the serial being returned")
    if qty != 1:
        raise ReturnError(
            f"one returned serial is one piece; {qty} pieces cannot share {serial_no!r}")
    if order.shipment_id is None:
        raise ReturnError(
            "a serialised return needs the shipment it reverses; without it the piece "
            "cannot be proven to have left the warehouse")

    # Only what was *actually shipped on this consignment* counts. The shipment line holds
    # the identity that left the building; widening this to every allocation of the same
    # outbound line would let an unshipped sibling be "returned" through somebody else's
    # consignment.
    shipment_lines = session.scalars(select(ShipmentLine).where(
        ShipmentLine.shipment_id == order.shipment_id)).all()
    if line.shipment_line_id is not None:
        shipment_lines = [row for row in shipment_lines
                          if row.id == line.shipment_line_id]
        if not shipment_lines:
            raise ReturnError(
                f"shipment line {line.shipment_line_id} is not part of this consignment")
    else:
        shipment_lines = [
            row for row in shipment_lines
            if (session.get(InventoryIdentity, row.identity_id) is not None
                and session.get(InventoryIdentity, row.identity_id).product_id
                == line.product_id)
        ]
    shipped: set[int] = set()
    for row in shipment_lines:
        if row.state not in ("shipped", "delivered"):
            continue
        identity = session.get(InventoryIdentity, row.identity_id)
        if identity is not None and identity.serial_id is not None:
            shipped.add(identity.serial_id)
    serial = session.scalar(select(Serial).where(
        Serial.serial_no == serial_no, Serial.product_id == line.product_id))
    if serial is None or serial.id not in shipped:
        raise ReturnError(
            f"serial {serial_no!r} was not shipped on this consignment; a return cannot "
            "invent a piece")
    return serial_no


def receive_return(
    session: Session,
    *,
    return_order_id: int,
    receipt_no: str,
    location_id: int,
    lines: Iterable[dict[str, Any]],
    command_ref: str,
    actor: str = "system",
    lot_code: str | None = None,
    evidence_ref: str | None = None,
    scope=None,
) -> dict[str, Any]:
    """Receive returned goods **into quarantine** — never straight to AVAILABLE.

    `lines` is materialised exactly once: the same normalised list feeds the
    idempotency digest and the posting loop. A one-shot iterator must behave
    identically to a list, and the digest must describe what will actually be
    posted — including the *effective* lot of each line (P0004.2-F F02 final).
    """
    items = [
        {
            "line_no": item["line_no"],
            "qty": _dec(item["qty"]),
            "lot_code": item.get("lot_code") or lot_code,
            "serial_no": item.get("serial_no"),
        }
        for item in lines
    ]
    order = session.get(ReturnOrder, return_order_id)
    if order is None:
        raise ValidationError(f"unknown return order {return_order_id}")
    if order.state in ("closed", "cancelled"):
        raise ReturnError(f"return order {order.order_no} is {order.state}")
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    if location.warehouse_id != order.warehouse_id:
        raise ReturnError("the return location is in another warehouse")

    digest = _request_digest(
        return_order_id=return_order_id,
        location_id=location_id,
        lines=[(item["line_no"], item["qty"], item["lot_code"], item["serial_no"])
               for item in items],
    )
    # Lock, refresh and authorise **before** the idempotent return: a replay is still a
    # request from some principal and must not succeed without object authority
    # (RP-01 W4-4.1 final).
    acquire_scope_lock(session, order.warehouse_id)
    session.expire_all()
    order = session.get(ReturnOrder, return_order_id)
    if order.state in ("closed", "cancelled"):
        raise ReturnError(
            f"return order {order.order_no} is {order.state}; nothing may be received"
        )
    if scope is not None:
        from factoryflow.security.authorization import authorize_return_receipt_resources

        authorize_return_receipt_resources(
            session, scope, order_id=return_order_id, lines=items, location_id=location_id
        )

    if not items or len({x["line_no"] for x in items}) != len(items):
        raise ValidationError("请逐行收货，同一收货单不得重复行号。")
    existing = session.scalar(
        select(ReturnReceipt).where(ReturnReceipt.receipt_no == receipt_no)
    )
    if existing is not None:
        # F02: a replay must be the same request. A different order, location,
        # line numbers or quantities under one receipt number is a conflict.
        if existing.request_digest is None:
            raise ReturnError(
                f"return receipt {receipt_no!r} predates request tracking; cannot verify "
                "that this is the same request — use a new receipt_no"
            )
        if existing.request_digest != digest:
            raise ReturnError(
                f"return receipt {receipt_no!r} was already used with a different "
                "request (order, location, lines or quantities)"
            )
        return {"receipt_id": existing.id, "replayed": True, "lines": []}

    receipt = ReturnReceipt(
        receipt_no=receipt_no,
        return_order_id=order.id,
        warehouse_id=order.warehouse_id,
        location_id=location_id,
        state="received",
        request_digest=digest,
    )
    session.add(receipt)
    session.flush()

    posted: list[dict[str, Any]] = []
    for item in items:
        line = session.scalar(
            select(ReturnLine).where(
                ReturnLine.order_id == order.id, ReturnLine.line_no == item["line_no"]
            )
        )
        if line is None:
            raise ValidationError(f"return order has no line {item['line_no']}")
        qty = item["qty"]
        if qty <= 0:
            raise ValidationError("received quantity must be positive")
        remaining = _dec(line.expected_qty) - _dec(line.received_qty)
        if qty > remaining:
            # Over-return is a recorded difference, and the excess is not stocked.
            raise ReturnError(
                f"return line {line.line_no} expects {remaining} more; {qty} exceeds it"
            )
        from factoryflow.services import reverse_execution
        reverse_execution.confirm_source(session, order, line, qty, item["lot_code"])
        serial_no = _assert_return_serial(
            session, order=order, line=line, serial_no=item["serial_no"], qty=qty)
        reverse_execution.check_dock(session, order, line, location, qty, item["lot_code"], serial_no)
        posting = [
            PostingLine(
                location_id=location_id,
                product_id=line.product_id,
                qty_change=qty,
                uom=line.uom,
                movement_type="return_receipt",
                actor=actor,
                batch=item["lot_code"],
                serial_no=serial_no,
                owner_id=order.owner_id,
                # Returned goods are not sellable until someone says they are.
                quality_status="QUARANTINE",
                note=f"customer return {order.order_no}",
            )
        ]
        ref = f"return:{receipt_no}:{line.line_no}"
        if len(ref) > 64:
            ref = sha256(ref.encode()).hexdigest()
        post(
            session,
            command_ref=ref,
            payload_hash=compute_payload_hash(posting),
            lines=posting,
        )
        if line.shipment_line_id:
            reverse_execution.intake(session, order, receipt, line, qty,
                                     ref, actor)
        line.received_qty = _dec(line.received_qty) + qty
        line.state = "received" if _dec(line.received_qty) >= _dec(line.expected_qty) else "partially_received"
        posted.append({"line_no": line.line_no, "qty": str(qty), "identity": "QUARANTINE"})

    if all(_dec(ln.received_qty) >= _dec(ln.expected_qty) for ln in order.lines):
        order.state = "received"
    else:
        order.state = "receiving"
    session.flush()
    record_audit(
        session,
        action="return.received",
        entity_type="return_receipt",
        entity_id=receipt.id,
        actor_id=actor,
        metadata={
            "receipt_no": receipt_no,
            "order_no": order.order_no,
            "location_id": location_id,
            "lines": posted,
            "evidence": evidence_ref,
        },
    )
    return {"receipt_id": receipt.id, "replayed": False, "lines": posted}


def record_return_variance(
    session: Session,
    *,
    receipt_id: int,
    line_no: int,
    kind: str,
    qty: Decimal | str,
    evidence_ref: str | None = None,
    actor: str = "system",
) -> ReturnVariance:
    """Damage / wrong item / over-return: evidence, no stock effect."""
    receipt = session.get(ReturnReceipt, receipt_id)
    if receipt is None:
        raise ValidationError(f"unknown return receipt {receipt_id}")
    line = session.scalar(
        select(ReturnLine).where(
            ReturnLine.order_id == receipt.return_order_id, ReturnLine.line_no == line_no
        )
    )
    if line is None:
        raise ValidationError(f"return order has no line {line_no}")
    variance = ReturnVariance(
        return_receipt_id=receipt.id,
        return_line_id=line.id,
        kind=kind,
        qty=_dec(qty),
        uom=line.uom,
        evidence_ref=evidence_ref,
        state="open",
    )
    session.add(variance)
    session.flush()
    record_audit(
        session,
        action="return.variance",
        entity_type="return_variance",
        entity_id=variance.id,
        actor_id=actor,
        reason_code=kind,
        metadata={"qty": str(variance.qty), "evidence": evidence_ref},
    )
    return variance


# ---------------------------------------------------------------------------
# quality decision: quarantine → available / blocked, conserving
# ---------------------------------------------------------------------------


def _serial_code(session: Session, identity) -> str | None:
    if getattr(identity, "serial_id", None) is None:
        return None
    from factoryflow.domain.masterdata import Serial

    row = session.get(Serial, identity.serial_id)
    return None if row is None else row.serial_no


def release_quarantine(
    session: Session,
    *,
    location_id: int,
    identity_id: int,
    qty: Decimal | str,
    command_ref: str,
    approve: bool = True,
    actor: str = "system",
    reason: str | None = None,
    scope=None,
    inspection: dict | None = None,
    actor_type: str = "service",
    return_ledger: int | None = None,
    explicit_decision: bool = True,
) -> dict[str, Any]:
    """Move stock out of quarantine as a conserving identity transition.

    The old identity's rows stay; a paired `-q`/`+q` at the same location with a
    different quality status is exactly how D0007 changes an identity without
    editing history.
    """
    amount = _dec(qty)
    if amount <= 0:
        raise ValidationError("quantity must be positive")
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ValidationError(f"unknown identity {identity_id}")
    # F03: this transition exists for goods under inspection. It must not be used
    # to move sellable stock around (AVAILABLE → anything) nor to launder a
    # blocked item back into saleable stock through the inspection door.
    if identity.quality_status != "QUARANTINE":
        raise ReturnError(
            f"quality decision only applies to QUARANTINE stock; identity "
            f"{identity.id} is {identity.quality_status}"
        )
    # The lock, the refresh and the re-read are unconditional: internal callers that
    # pass no scope still get the same transaction coordination (W4-4.1 final).
    from factoryflow.services import quality_service
    from factoryflow.services.inspection import evidence
    from factoryflow.services.locks import acquire_admin_lock

    warehouse_id = _warehouse_of(session, location_id)
    if inspection is not None:
        acquire_admin_lock(session)
    acquire_scope_lock(session, warehouse_id)
    session.expire_all()
    if _warehouse_of(session, location_id) != warehouse_id:
        raise ConflictError("检验库位已变化，请重新查询。")
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ValidationError(f"unknown identity {identity_id}")
    if identity.quality_status != "QUARANTINE":
        raise ReturnError(
            f"quality decision only applies to QUARANTINE stock; identity "
            f"{identity.id} is {identity.quality_status}"
        )

    if scope is not None:
        from factoryflow.security.authorization import authorize_quality_release

        authorize_quality_release(session, scope, identity_id=identity_id,
                                  location_id=location_id)

    if inspection is not None:
        from factoryflow.services.document_review_service import _author

        _author(session, actor, "return.quality", warehouse_id, identity.owner_id)
    target_quality = "AVAILABLE" if approve else "BLOCKED"
    applicable = quality_service.rules_of(session, warehouse_id=warehouse_id)
    quality_service.assert_transition("QUARANTINE", target_quality, applicable["transitions"])
    facts = evidence(inspection, amount=amount, approve=approve, reason=reason,
                     whole=bool(identity.serial_id) or not session.get(Product, identity.product_id).decimals_allowed)

    # Quantity, held and reserved are re-read inside the lock: a freeze or a
    # reservation created while we waited must stop the transition.
    balance = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    if inspection is not None and (balance is None or _dec(balance.on_hand) < amount):
        raise ConflictError("本次受检量超过剩余待检量，请刷新后核实。")
    if balance is None or _dec(balance.on_hand) < amount:
        raise ReturnError(
            f"identity {identity_id} holds "
            f"{_dec(balance.on_hand) if balance else 0} at this location; "
            f"cannot release {amount}"
        )
    if _dec(balance.held) > 0 or _dec(balance.reserved) > 0:
        raise ReturnError(
            "stock at this location is held or reserved; a quality change would "
            "break the claim"
        )
    from factoryflow.services.reverse_execution import protect, compatible_inspection
    if return_ledger is None and explicit_decision:
        return_ledger = compatible_inspection(session, balance, amount, actor, approve, command_ref, reason)
    protect(session, balance, amount, exclude=return_ledger)
    from factoryflow.services.putaway_service import apply_quality, quality_plan
    plan = quality_plan(session, balance, amount)
    if approve:
        from factoryflow.services import shelf_life
        shelf_life.require_identity(session, identity.id, balance.warehouse_id)
    lines = [
        PostingLine(
            location_id=location_id,
            product_id=identity.product_id,
            qty_change=-amount,
            uom=identity.uom,
            movement_type="quality_release",
            actor=actor,
            identity_id=identity.id,
            owner_id=identity.owner_id,
            note=reason or "quality decision",
        ),
        PostingLine(
            location_id=location_id,
            product_id=identity.product_id,
            qty_change=amount,
            uom=identity.uom,
            movement_type="quality_release",
            actor=actor,
            batch=session.get(Lot, identity.lot_id).code if identity.lot_id else None,
            # The piece keeps its serial through the inspection door: a released unit is
            # still *that* unit, not "an unidentified piece of the same SKU".
            serial_no=_serial_code(session, identity),
            hu_id=identity.hu_id,
            owner_id=identity.owner_id,
            quality_status=target_quality,
            note=reason or "quality decision",
        ),
    ]
    result = post(
        session,
        command_ref=command_ref,
        payload_hash=compute_payload_hash(lines),
        lines=lines,
        conserving=True,
    )
    new_identity_id = apply_quality(session, plan, result, actor)
    # The quality history is the business record of this decision, not just an audit line: without
    # it the release cannot be traced from the stock balance back to the inspection. `convert`
    # already writes this row for the same kind of transition; this path must not be the exception.
    from factoryflow.domain.masterdata import QualityTransition

    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    conversion = QualityTransition(
        warehouse_id=location.warehouse_id, owner_id=identity.owner_id,
        product_id=identity.product_id, from_identity_id=identity.id,
        to_identity_id=new_identity_id, location_id=location_id,
        from_status="QUARANTINE", to_status=target_quality,
        qty=amount, uom=identity.uom, approval_id=None, command_ref=command_ref,
        reason=reason, actor=actor, inspection=facts,
    )
    session.add(conversion)
    session.flush()
    from factoryflow.services.quality_policy import record_use
    record_use(session, conversion, applicable)
    record_audit(
        session,
        action="return.quality_released" if approve else "return.quality_blocked",
        actor_type=actor_type,
        entity_type="inventory_identity",
        entity_id=identity.id,
        actor_id=actor,
        metadata={
            "qty": str(amount),
            "inspection": facts,
            "from_quality": identity.quality_status,
            "to_quality": target_quality,
            "new_identity_id": new_identity_id,
            "location_id": location_id,
        },
    )
    return {
        "from_identity_id": identity.id,
        "to_identity_id": new_identity_id,
        "qty": str(amount),
        "quality_status": target_quality,
        "inspection": facts,
    }


def _warehouse_of(session: Session, location_id: int) -> int:
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    return location.warehouse_id


# ---------------------------------------------------------------------------
# supplier return / scrap
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# reverse documents: the business facts an approval binds (RP-01 W4-5 batch 2)
# ---------------------------------------------------------------------------
REVERSE_CAPABILITY = {
    "supplier_return": "CAP-RET-002",
    "scrap": "CAP-RET-004",
}


def reverse_document_facts(
    *,
    kind: str,
    warehouse_id: int,
    lines: Iterable[dict[str, Any]],
    receipt_id: int | None = None,
    source_ref: str | None = None,
    reason: str | None = None,
    session=None,
) -> dict[str, Any]:
    """The subject of a reverse-document approval, from facts and never from ids.

    A reverse document is created by the call that needs approval, so the database id
    cannot be known when the approval is requested. The subject is therefore the
    document number plus every business fact that decides which stock leaves the
    warehouse; the same function is used before creation and again under the lock, so
    an approval for one set of facts cannot post another (W4-5 batch 2 §3).
    """
    def _line(item: dict[str, Any]) -> dict[str, Any]:
        identity_id = int(item["identity_id"])
        uom = item.get("uom")
        hu_id = item.get("hu_id")
        if session is not None:
            # UOM and HU are facts of the *stock*, not of the request: they are read
            # from the identity on both sides of the approval, so a changed identity
            # invalidates the grant and a caller cannot assert them away.
            from factoryflow.domain.models import InventoryIdentity

            identity = session.get(InventoryIdentity, identity_id)
            if identity is not None:
                uom = identity.uom
                hu_id = identity.hu_id
        return {
            "identity_id": identity_id,
            "location_id": int(item["location_id"]),
            # Normalised so the same quantity hashes the same before and after the
            # database round-trip (Numeric(20,4) returns "20.0000" for "20").
            "qty": format(_dec(item["qty"]).normalize(), "f"),
            "uom": uom,
            "hu_id": None if hu_id is None else int(hu_id),
        }

    ordered = sorted(
        (_line(item) for item in lines),
        key=lambda row: (row["identity_id"], row["location_id"]),
    )
    return {
        "kind": kind,
        "warehouse_id": int(warehouse_id),
        "receipt_id": None if receipt_id is None else int(receipt_id),
        "source_ref": source_ref,
        "reason": reason,
        "lines": ordered,
    }


def reverse_document_digest(facts: dict[str, Any]) -> str:
    payload = json.dumps(facts, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def reverse_document_scope(
    *,
    doc_no: str,
    action: str,
    facts: dict[str, Any],
) -> dict[str, Any]:
    """The approval scope for CAP-RET-002 / CAP-RET-004."""
    return {
        "doc_no": doc_no,
        "action": action,
        "digest": reverse_document_digest(facts),
        "warehouse_id": facts["warehouse_id"],
        "line_count": len(facts["lines"]),
        "total_qty": str(sum((Decimal(row["qty"]) for row in facts["lines"]), Decimal(0))),
    }


def _document_facts(session: Session, document: ReverseDocument) -> dict[str, Any]:
    """The facts of a *persisted* reverse document, in the approval's shape.

    The persisted `ReverseLine` carries the UOM and HU that were approved, so they are
    read from the line and **not** re-derived from the current identity: an identity
    edited afterwards must not silently rewrite the approved subject (W4-5 §3).
    """
    _assert_persisted_lines_match_identities(session, document)
    return reverse_document_facts(
        session=None,
        kind=document.kind,
        warehouse_id=document.warehouse_id,
        receipt_id=document.receipt_id,
        source_ref=document.source_ref,
        reason=document.reason,
        lines=[
            {
                "identity_id": line.identity_id,
                "location_id": line.location_id,
                "qty": line.qty,
                "uom": line.uom,
                "hu_id": line.hu_id,
            }
            for line in document.lines
        ],
    )


def _assert_persisted_lines_match_identities(
    session: Session, document: ReverseDocument
) -> None:
    """The stock a document names must still be the stock it will deduct.

    A persisted line is the approved fact; the identity is the live reality. When they
    disagree (UOM or HU changed under the document), posting would deduct a different
    object than the one that was authorised, so it is refused.
    """
    from factoryflow.domain.models import InventoryIdentity

    for line in sorted(document.lines, key=lambda ln: ln.line_no):
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise ReturnError(
                f"line {line.line_no}: identity {line.identity_id} no longer exists"
            )
        if line.uom != identity.uom:
            raise ReturnError(
                f"line {line.line_no}: persisted UOM {line.uom!r} disagrees with the "
                f"stock's {identity.uom!r}"
            )
        if line.hu_id != identity.hu_id:
            raise ReturnError(
                f"line {line.line_no}: persisted HU {line.hu_id!r} disagrees with the "
                f"stock's {identity.hu_id!r}"
            )


def _assert_approved_facts_unchanged(session: Session, document: ReverseDocument) -> None:
    """Posting is bound by the facts that were approved, not merely by `approved`.

    The digest is not a column, so approval records it in the audit trail; a document
    whose lines, locations, quantities or reason changed after approval no longer
    matches and is refused (W4-5 batch 2 §3).
    """
    from factoryflow.audit.models import AuditEvent

    row = session.scalar(
        select(AuditEvent)
        .where(
            AuditEvent.action == "reverse.approved",
            AuditEvent.entity_type == "reverse_document",
            AuditEvent.entity_id == str(document.id),
        )
        .order_by(AuditEvent.id.desc())
    )
    if row is None:
        raise ReturnError(
            f"document {document.doc_no} is approved but no approval fact is recorded"
        )
    metadata = row.sanitized_metadata or {}
    recorded = metadata.get("digest")
    if recorded is None:
        raise ReturnError(
            f"document {document.doc_no} was approved without bound facts"
        )
    # The audit row has to describe *this* document and *this* approval, not another.
    if metadata.get("doc_no") != document.doc_no:
        raise ReturnError(
            f"approval audit names document {metadata.get('doc_no')!r}, not "
            f"{document.doc_no}"
        )
    if metadata.get("mode") is None:
        raise ReturnError(
            f"document {document.doc_no} was approved without recording its mode"
        )
    if metadata.get("action") != document.kind:
        raise ReturnError(
            f"approval audit names action {metadata.get('action')!r}, not "
            f"{document.kind}"
        )
    if document.approval_grant_id is None:
        raise ReturnError(
            f"document {document.doc_no} is approved but names no approval grant"
        )
    if metadata.get("grant") != document.approval_grant_id:
        raise ReturnError(
            f"document {document.doc_no} names grant {document.approval_grant_id} but "
            f"was approved by {metadata.get('grant')!r}"
        )
    if document.kind == "scrap" and document.approval_grant_id is None:  # pragma: no cover
        raise ReturnError("scrap without a grant is not postable")
    current = reverse_document_digest(_document_facts(session, document))
    if recorded != current:
        raise ReturnError(
            f"document {document.doc_no} changed after approval "
            f"({recorded[:12]}... != {current[:12]}...); post refused"
        )


def _authorize_reverse_lines(
    session: Session,
    data_scope,
    *,
    kind: str,
    warehouse_id: int,
    receipt_id: int | None,
    source_ref: str | None,
    lines: Iterable[dict[str, Any]],
) -> None:
    """Authorise the whole document before anything is written (fail closed).

    Every line is checked - identity owner, location warehouse, HU consistency,
    quantity and UOM - and the document is refused as a whole if any line is out of
    scope. A supplier return must also prove where the stock came from: an arbitrary
    receipt id or a free-text reference is not provenance.
    """
    from factoryflow.domain.inbound import Receipt, ReceiptLine
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.security import ScopeViolation
    from factoryflow.security.authorization import authorize_hu

    data_scope.assert_warehouse(warehouse_id)
    if kind == "supplier_return":
        if receipt_id is None:
            raise ReturnError(
                "a supplier return must name the receipt the stock arrived on"
            )
        receipt = session.get(Receipt, receipt_id)
        if receipt is None:
            raise ScopeViolation("originating receipt is not available")
        if receipt.warehouse_id != warehouse_id:
            raise ScopeViolation("originating receipt belongs to another warehouse")
        data_scope.assert_owner(receipt.owner_id)
        receipt_lines = session.scalars(
            select(ReceiptLine).where(ReceiptLine.receipt_id == receipt.id)
        ).all()
        if not receipt_lines:
            raise ScopeViolation("originating receipt has no lines: provenance unprovable")
        receipt_products = {line.product_id for line in receipt_lines}
    elif source_ref is not None:
        raise ScopeViolation(
            "a source reference alone does not prove provenance for this document kind"
        )
    else:
        receipt_products = None

    seen: set[tuple[int, int]] = set()
    for item in lines:
        identity_id = int(item["identity_id"])
        location_id = int(item["location_id"])
        qty = _dec(item["qty"])
        if (identity_id, location_id) in seen:
            raise ValidationError("the same identity/location appears twice")
        seen.add((identity_id, location_id))
        if qty <= 0:
            raise ValidationError("quantity must be positive")
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            raise ScopeViolation("inventory identity is not available")
        data_scope.assert_owner(identity.owner_id)
        location = session.get(Location, location_id)
        if location is None:
            raise ScopeViolation("location is not available")
        if location.warehouse_id != warehouse_id:
            raise ScopeViolation("location belongs to another warehouse")
        data_scope.assert_warehouse(location.warehouse_id)
        if identity.uom != item.get("uom", identity.uom):
            raise ReturnError(
                f"line UOM {item.get('uom')} disagrees with identity {identity.uom}"
            )
        if identity.hu_id is not None:
            authorize_hu(
                session,
                data_scope,
                hu_id=identity.hu_id,
                expected_owner=identity.owner_id,
                expected_warehouse=warehouse_id,
            )
        if receipt_products is not None and identity.product_id not in receipt_products:
            raise ScopeViolation(
                f"identity {identity.id} was not on the receipt this return names"
            )



def _assert_line_shape(session: Session, *, warehouse_id: int,
                       lines: Iterable[dict[str, Any]]) -> None:
    """Business integrity that holds whether or not a caller supplies a data scope."""
    from factoryflow.domain.models import InventoryIdentity, Location

    for item in lines:
        identity = session.get(InventoryIdentity, item["identity_id"])
        if identity is None:
            raise ValidationError(f"unknown identity {item['identity_id']}")
        if _dec(item["qty"]) <= 0:
            raise ValidationError("quantity must be positive")
        location = session.get(Location, item["location_id"])
        if location is None:
            raise ValidationError(f"unknown location {item['location_id']}")
        if location.warehouse_id != warehouse_id:
            raise ReturnError(
                f"location {location.code} belongs to warehouse "
                f"{location.warehouse_id}, not {warehouse_id}"
            )


def _receipt_allocations(session, receipt_id: int, identity_id: int):
    """The accepted-stock rows that prove where this identity came from."""
    from factoryflow.domain.inbound import ReceiptHuAllocation, ReceiptLine

    return session.scalars(
        select(ReceiptHuAllocation)
        .join(ReceiptLine, ReceiptLine.id == ReceiptHuAllocation.receipt_line_id)
        .where(
            ReceiptLine.receipt_id == receipt_id,
            ReceiptHuAllocation.identity_id == identity_id,
        )
    ).all()


def _already_returned(session, *, receipt_id: int, identity_id: int,
                      exclude_document_id: int | None) -> Decimal:
    """Supplier-return quantity already claimed against this receipt identity."""
    from factoryflow.domain.returns import ReverseDocument, ReverseLine

    stmt = (
        select(func.coalesce(func.sum(ReverseLine.qty), 0))
        .join(ReverseDocument, ReverseDocument.id == ReverseLine.document_id)
        .where(
            ReverseDocument.receipt_id == receipt_id,
            ReverseDocument.kind == "supplier_return",
            ReverseDocument.state.in_(("approved", "posted")),
            ReverseLine.identity_id == identity_id,
        )
    )
    if exclude_document_id is not None:
        stmt = stmt.where(ReverseDocument.id != exclude_document_id)
    # A terminated partially delivered return only consumes the shipped slices.
    from factoryflow.domain.returns import ReverseStep
    cancelled = select(func.coalesce(func.sum(ReverseStep.qty), 0)).join(
        ReverseDocument, ReverseDocument.id == ReverseStep.document_id).join(
        ReverseLine, (ReverseLine.document_id == ReverseDocument.id) &
        (ReverseLine.line_no == ReverseStep.line_no)).where(
        ReverseDocument.receipt_id == receipt_id, ReverseDocument.state == "cancelled",
        ReverseLine.identity_id == identity_id, ReverseStep.action == "ship")
    return _dec(session.scalar(stmt)) + _dec(session.scalar(cancelled))


def _assert_receipt_provenance(
    session: Session,
    *,
    receipt_id: int | None,
    warehouse_id: int,
    lines: Iterable[dict[str, Any]],
    exclude_document_id: int | None = None,
) -> None:
    """Prove a supplier return really comes from the receipt it names.

    The chain is Receipt -> ReceiptLine -> ReceiptHuAllocation: the allocation row
    carries the identity, the HU and the UOM of the stock that was actually accepted,
    so a mere product match is not provenance. Broken-down or re-identified stock has
    no allocation row to point at, which is refused explicitly rather than guessed.
    """
    from factoryflow.domain.inbound import Receipt
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.security import ScopeViolation

    if receipt_id is None:
        raise ReturnError(
            "a supplier return must name the receipt the stock arrived on"
        )
    receipt = session.get(Receipt, receipt_id)
    if receipt is None:
        raise ScopeViolation("originating receipt is not available")
    if receipt.warehouse_id != warehouse_id:
        raise ScopeViolation("originating receipt belongs to another warehouse")

    # The whole document is judged per identity: two lines of the same identity at two
    # locations must not each pass a per-line test and together exceed the receipt.
    requested: dict[int, Decimal] = {}
    seen_keys: set[tuple[int, int]] = set()
    for item in lines:
        identity_id = int(item["identity_id"])
        location_id = int(item["location_id"])
        if (identity_id, location_id) in seen_keys:
            raise ValidationError(
                f"identity {identity_id} at location {location_id} appears twice; "
                "the document quantity would be ambiguous"
            )
        seen_keys.add((identity_id, location_id))
        requested[identity_id] = requested.get(identity_id, Decimal(0)) + _dec(item["qty"])

    for identity_id, wanted in requested.items():
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            raise ScopeViolation("inventory identity is not available")
        if identity.owner_id != receipt.owner_id:
            raise ScopeViolation(
                "the identity's owner is not the owner of the originating receipt"
            )
        allocations = _receipt_allocations(session, receipt.id, identity_id)
        if not allocations:
            raise ScopeViolation(
                f"identity {identity_id} has no accepted allocation on receipt "
                f"{receipt.receipt_no}; its origin cannot be proven (unpacked, "
                "re-identified or never received here)"
            )
        accepted = sum((_dec(a.qty) for a in allocations), Decimal(0))
        for allocation in allocations:
            # Strict, including the loose-stock case: NULL must match NULL.
            if allocation.hu_id != identity.hu_id:
                raise ScopeViolation(
                    f"the accepted allocation's HU {allocation.hu_id!r} is not the "
                    f"identity's {identity.hu_id!r}"
                )
            if allocation.uom != identity.uom:
                raise ScopeViolation(
                    "the accepted allocation's UOM disagrees with the identity"
                )
        already = _already_returned(
            session, receipt_id=receipt.id, identity_id=identity_id,
            exclude_document_id=exclude_document_id,
        )
        if wanted + already > accepted:
            raise ReturnError(
                f"identity {identity_id} can only return {accepted - already} more from "
                f"receipt {receipt.receipt_no} (accepted {accepted}, already returned "
                f"{already}, requested {wanted})"
            )


def _reverse_available(
    session: Session, *, location_id: int, identity_id: int
) -> tuple[Decimal, str]:
    """Free stock a reverse document may take, and why it may not.

    Posting Core protects the ledger's own invariants; the protections that decide
    whether *this* document may proceed live here: reservations, holds and the
    derived in-transit protection, plus a frozen counting scope. The quality gate is
    deliberately not applied - scrapping blocked or quarantined stock is the point -
    while the counting gate is, because those units are being counted right now.
    """
    from factoryflow.domain.models import StockBalance
    from factoryflow.services.inventory_service import protected_free_of, scope_gate

    balance = session.execute(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    ).scalar_one_or_none()
    if balance is None:
        return Decimal(0), "no_balance"
    from factoryflow.domain.counting import CountScope
    from factoryflow.domain.reservation import StockHold

    # A counting plan freezes the location it counts. `scope_gate()` only sees holds
    # that can be resolved to this balance key, and a cycle-count freeze is scoped to
    # the counted location (or to its count scope), so it is resolved here as the same
    # business fact rather than through the balance-key path (§3).
    frozen = session.scalar(
        select(StockHold.id)
        .where(
            StockHold.state == "open",
            StockHold.reason_code == "count_freeze",
            (StockHold.location_id == location_id)
            | StockHold.count_scope_id.in_(
                select(CountScope.id).where(CountScope.location_id == location_id)
            ),
        )
        .limit(1)
    )
    if frozen is not None:
        return Decimal(0), "count_freeze"
    # 有其他部分冻结或已过账一行时，盘点范围仍有效，但本库位可能没有盘点冻结行。
    if session.scalar(select(CountScope.id).where(
            CountScope.location_id == location_id, CountScope.state == "active")):
        return Decimal(0), "active_count"
    gate = scope_gate(session, location_id=location_id, identity_id=identity_id)
    if gate.blocked:
        return Decimal(0), gate.reason or "count_freeze"
    free = (
        _dec(balance.on_hand)
        - _dec(balance.reserved)
        - _dec(balance.held)
        - protected_free_of(session, location_id=location_id, identity_id=identity_id)
    )
    if free < 0:
        from factoryflow.domain.errors import DataIntegrityError

        raise DataIntegrityError(
            "available quantity is negative",
            details={"location_id": location_id, "identity_id": identity_id,
                     "free": str(free)},
        )
    return free, "ok"


def _assert_lines_postable(session: Session, document: ReverseDocument) -> None:
    """Whole-document preflight: every line must be free, or nothing is posted."""
    from factoryflow.domain.errors import InsufficientStock
    from factoryflow.domain.models import InventoryIdentity

    for line in sorted(document.lines, key=lambda ln: ln.line_no):
        free, reason = _reverse_available(
            session, location_id=line.location_id, identity_id=line.identity_id
        )
        identity = session.get(InventoryIdentity, line.identity_id)
        product_id = identity.product_id if identity is not None else 0
        if reason == "active_count":
            raise ConflictError("该库位仍在盘点，请完成或取消盘点后再处理。")
        if reason != "ok" and reason != "no_balance":
            raise ReturnError(
                f"line {line.line_no}: stock at this location is protected ({reason}); "
                "the document cannot be posted while it is frozen for counting"
            )
        if free < _dec(line.qty):
            raise InsufficientStock(
                line.location_id, product_id, None, free, _dec(line.qty)
            )

def create_reverse_document(
    session: Session,
    *,
    doc_no: str,
    kind: str,
    warehouse_id: int,
    lines: Iterable[dict[str, Any]],
    receipt_id: int | None = None,
    source_ref: str | None = None,
    reason: str | None = None,
    actor: str = "system",
    data_scope=None,
) -> ReverseDocument:
    if kind not in ("supplier_return", "scrap", "compensation"):
        raise ValidationError(f"unknown reverse kind {kind!r}")
    if session.scalar(select(ReverseDocument).where(ReverseDocument.doc_no == doc_no)):
        raise ConflictError(f"reverse document {doc_no!r} already exists")
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    items = list(lines)
    if not items:
        raise ValidationError("a reverse document needs at least one line")
    if data_scope is not None:
        _authorize_reverse_lines(
            session,
            data_scope,
            kind=kind,
            warehouse_id=warehouse_id,
            receipt_id=receipt_id,
            source_ref=source_ref,
            lines=items,
        )
    # Same transaction protection as approve and post: the lock is taken before the
    # facts are judged, so the document is created against a stable view (§2).
    acquire_scope_lock(session, warehouse_id)
    session.expire_all()
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    if data_scope is not None:
        # Re-authorise the *actual* objects after the lock: the pre-lock check may have
        # seen a different owner, balance or location (W5 §2).
        _authorize_reverse_lines(
            session,
            data_scope,
            kind=kind,
            warehouse_id=warehouse_id,
            receipt_id=receipt_id,
            source_ref=source_ref,
            lines=items,
        )
    _assert_line_shape(session, warehouse_id=warehouse_id, lines=items)
    if kind == "supplier_return":
        # Shape first (a location in another warehouse is a business error), then the
        # provenance chain: one definition, reused by approve and post (§1).
        _assert_receipt_provenance(
            session, receipt_id=receipt_id, warehouse_id=warehouse_id, lines=items
        )
    document = ReverseDocument(
        doc_no=doc_no,
        kind=kind,
        warehouse_id=warehouse_id,
        receipt_id=receipt_id,
        source_ref=source_ref,
        state="draft",
        reason=reason,
    )
    session.add(document)
    session.flush()
    seq = 0
    for item in items:
        seq += 1
        identity = session.get(InventoryIdentity, item["identity_id"])
        if identity is None:
            raise ValidationError(f"unknown identity {item['identity_id']}")
        qty = _dec(item["qty"])
        if qty <= 0:
            raise ValidationError("quantity must be positive")
        location = session.get(Location, item["location_id"])
        if location is None:
            raise ValidationError(f"unknown location {item['location_id']}")
        # F04: a reverse document may not reach into another warehouse.
        if location.warehouse_id != warehouse_id:
            raise ReturnError(
                f"location {location.code} belongs to warehouse "
                f"{location.warehouse_id}, not {warehouse_id}"
            )
        balance = session.scalar(
            select(StockBalance).where(
                StockBalance.location_id == location.id,
                StockBalance.identity_id == identity.id,
            )
        )
        if balance is None or _dec(balance.on_hand) < qty:
            raise ReturnError(
                f"identity {identity.id} holds {_dec(balance.on_hand) if balance else 0} "
                f"at location {item['location_id']}, not {qty}"
            )
        session.add(
            ReverseLine(
                document_id=document.id,
                line_no=seq,
                identity_id=identity.id,
                location_id=item["location_id"],
                hu_id=identity.hu_id,
                qty=qty,
                uom=identity.uom,
                state="draft",
            )
        )
    session.flush()
    record_audit(
        session,
        action="reverse.created",
        entity_type="reverse_document",
        entity_id=document.id,
        actor_id=actor,
        metadata={"doc_no": doc_no, "kind": kind, "lines": seq, "receipt_id": receipt_id},
    )
    return document


def approve_reverse_document(
    session: Session,
    document_id: int,
    *,
    grant: ApprovalGrant | None,
    actor: str = "system",
    data_scope=None,
    mode: str = "approve",
) -> ReverseDocument:
    """Scrap and supplier returns leaving stock need verified authority."""
    document = session.get(ReverseDocument, document_id)
    if document is None:
        raise ValidationError(f"unknown reverse document {document_id}")
    if document.state != "draft" and document.state != "approved":
        raise ReturnError(f"document {document.doc_no} is {document.state}")
    # No pre-lock shortcut for an already approved document: the answer must come from
    # the locked, re-authorised view below (W4-5 §2).
    # The lock protects the facts the approval is about: without it another
    # transaction could change the lines between the digest check and the flush.
    acquire_scope_lock(session, document.warehouse_id)
    session.execute(
        select(ReverseDocument).where(ReverseDocument.id == document_id).with_for_update()
    )
    session.expire_all()
    document = session.get(ReverseDocument, document_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_reverse_document

        authorize_reverse_document(session, data_scope, document_id=document_id)
    if document.state == "approved":
        # A legitimate replay, answered only after object authorisation and after the
        # facts it would bind have been re-validated - including the persisted approval
        # snapshot, so a document edited after approval is refused here too (W5 §3).
        _assert_persisted_lines_match_identities(session, document)
        _assert_approved_facts_unchanged(session, document)
        return document
    if document.state != "draft":
        raise ReturnError(f"document {document.doc_no} is {document.state}")
    if document.kind == "supplier_return":
        _assert_receipt_provenance(
            session,
            receipt_id=document.receipt_id,
            warehouse_id=document.warehouse_id,
            lines=[
                {"identity_id": line.identity_id, "location_id": line.location_id,
                 "qty": line.qty}
                for line in document.lines
            ],
            exclude_document_id=document.id,
        )
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_reverse_document

        authorize_reverse_document(session, data_scope, document_id=document_id)
    capability = SCRAP_CAPABILITY if document.kind == "scrap" else SUPPLIER_RETURN_CAPABILITY
    if grant is None:
        raise ReturnError(
            f"{document.kind} needs a verified approval grant"
        )
    # The approval binds the document number and the facts, never a database id that
    # did not exist when it was requested (W4-5 batch 2 §3).
    facts = _document_facts(session, document)
    scope = reverse_document_scope(
        doc_no=document.doc_no, action=document.kind, facts=facts
    )
    scope["mode"] = mode
    # The voucher names how the caller intends to execute: creating-and-approving only,
    # or creating, approving and posting in one call. An approve-only grant can never
    # authorise the second (W4-5 batch 2 §4).
    if mode not in ("approve", "post") and not (mode == "dispatch" and document.kind == "supplier_return"):
        raise ValidationError(f"unknown execution mode {mode!r}")
    if grant.scope.get("mode") != mode:
        raise ReturnError(
            f"approval grant {grant.grant_id} binds mode "
            f"{grant.scope.get('mode')!r}, but this call executes {mode!r}"
        )
    for field in ("doc_no", "action", "digest"):
        if grant.scope.get(field) != scope[field]:
            raise ReturnError(
                f"approval grant {grant.grant_id} does not bind {field} of "
                f"{document.kind} {document.doc_no}"
            )
    if not grant.covers(capability, scope):
        raise ReturnError(
            f"approval grant {grant.grant_id} does not cover {document.kind} "
            f"{document.doc_no}"
        )
    document.state = "approved"
    document.approval_grant_id = grant.grant_id
    document.approved_by = grant.approver
    for line in document.lines:
        line.state = "approved"
    session.flush()
    record_audit(
        session,
        action="reverse.approved",
        entity_type="reverse_document",
        entity_id=document.id,
        actor_id=actor,
        metadata={
            "doc_no": document.doc_no,
            "kind": document.kind,
            "grant": grant.grant_id,
            # Stored so posting can prove the facts have not changed since approval
            # (there is no column for it, and adding one is out of scope).
            "digest": scope["digest"],
            "action": scope["action"],
            # The execution mode the approval was issued for (approve vs post).
            "mode": mode,
        },
    )
    return document


def post_reverse_document(
    session: Session, document_id: int, *, actor: str = "system", data_scope=None
) -> dict[str, Any]:
    """Write the negative movement. History gains rows; nothing is erased."""
    document = session.get(ReverseDocument, document_id)
    if document is None:
        raise ValidationError(f"unknown reverse document {document_id}")
    # Order matters: lock, refresh, re-authorise, and only then answer a replay. A
    # caller without access learns nothing, and an object that changed while we waited
    # is judged on its current facts, never on a pre-lock view (W4-5 batch 2 §2).
    acquire_scope_lock(session, document.warehouse_id)
    session.execute(
        select(ReverseDocument).where(ReverseDocument.id == document_id).with_for_update()
    )
    session.expire_all()
    document = session.get(ReverseDocument, document_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_reverse_document

        authorize_reverse_document(session, data_scope, document_id=document_id)
    if document.state == "posted":
        return {"document_id": document.id, "state": "posted", "replayed": True}
    if document.state != "approved":
        raise ReturnError(
            f"document {document.doc_no} is {document.state}; approval is required first"
        )
    if document.kind == "supplier_return":
        from factoryflow.services.reverse_execution import mode
        if mode(session, document) == "dispatch":
            raise ReturnError("分步发运须通过退供拣货和实际交接。")
        _assert_receipt_provenance(
            session,
            receipt_id=document.receipt_id,
            warehouse_id=document.warehouse_id,
            lines=[
                {"identity_id": line.identity_id, "location_id": line.location_id,
                 "qty": line.qty}
                for line in document.lines
            ],
            exclude_document_id=document.id,
        )
    _assert_approved_facts_unchanged(session, document)
    _assert_lines_postable(session, document)
    from factoryflow.services.reverse_execution import check_disposal
    check_disposal(session, document, actor, data_scope)
    movement = "scrap" if document.kind == "scrap" else "supplier_return"
    posted: list[dict[str, Any]] = []
    for line in document.lines:
        identity = session.get(InventoryIdentity, line.identity_id)
        posting = [
            PostingLine(
                location_id=line.location_id,
                product_id=identity.product_id,
                qty_change=-_dec(line.qty),
                uom=line.uom,
                movement_type=movement,
                actor=actor,
                identity_id=identity.id,
                owner_id=identity.owner_id,
                note=f"{document.kind} {document.doc_no}",
            )
        ]
        post(
            session,
            command_ref=f"reverse:{document.doc_no}:{line.line_no}",
            payload_hash=compute_payload_hash(posting),
            lines=posting,
        )
        line.state = "posted"
        posted.append(
            {"line_no": line.line_no, "qty": str(line.qty), "location_id": line.location_id}
        )
    document.state = "posted"
    document.posted_at = _now()
    document.command_ref = document.command_ref or f"reverse:{document.doc_no}"
    session.flush()
    record_audit(
        session,
        action="reverse.posted",
        entity_type="reverse_document",
        entity_id=document.id,
        actor_id=actor,
        metadata={
            "doc_no": document.doc_no,
            "kind": document.kind,
            "lines": posted,
            "receipt_id": document.receipt_id,
            "source_ref": document.source_ref,
        },
    )
    return {"document_id": document.id, "state": document.state, "lines": posted}


# ---------------------------------------------------------------------------
# read side / invariants
# ---------------------------------------------------------------------------


def return_view(session: Session, order_id: int) -> dict[str, Any]:
    order = session.get(ReturnOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown return order {order_id}")
    receipts = session.scalars(
        select(ReturnReceipt).where(ReturnReceipt.return_order_id == order.id)
    ).all()
    variances = session.scalars(
        select(ReturnVariance)
        .join(ReturnReceipt, ReturnReceipt.id == ReturnVariance.return_receipt_id)
        .where(ReturnReceipt.return_order_id == order.id)
    ).all()
    return {
        "id": order.id,
        "order_no": order.order_no,
        "state": order.state,
        "shipment_id": order.shipment_id,
        "lines": [
            {
                "line_no": ln.line_no,
                "product_id": ln.product_id,
                "shipment_line_id": ln.shipment_line_id,
                "expected_qty": str(ln.expected_qty),
                "received_qty": str(ln.received_qty),
                "state": ln.state,
            }
            for ln in order.lines
        ],
        "receipts": [
            {
                "id": r.id,
                "receipt_no": r.receipt_no,
                "location_id": r.location_id,
                "state": r.state,
            }
            for r in receipts
        ],
        "variances": [
            {
                "id": v.id,
                "kind": v.kind,
                "qty": str(v.qty),
                "evidence_ref": v.evidence_ref,
                "state": v.state,
            }
            for v in variances
        ],
    }


def reverse_invariant_violations(session: Session) -> list[dict[str, Any]]:
    """F invariants (I-F1..I-F4). Empty list = healthy."""
    problems: list[dict[str, Any]] = []

    # I-F1: a return never receives more than it expects, nor more than shipped.
    for line in session.scalars(select(ReturnLine)).all():
        if _dec(line.received_qty) > _dec(line.expected_qty):
            problems.append(
                {
                    "invariant": "I-F1-over-received-return",
                    "return_line_id": line.id,
                    "expected": str(line.expected_qty),
                    "received": str(line.received_qty),
                }
            )
        if line.shipment_line_id is not None:
            shipped = session.get(ShipmentLine, line.shipment_line_id)
            if shipped is not None and _dec(line.expected_qty) > _dec(shipped.qty):
                problems.append(
                    {
                        "invariant": "I-F1-return-exceeds-shipment",
                        "return_line_id": line.id,
                        "expected": str(line.expected_qty),
                        "shipped": str(shipped.qty),
                    }
                )

    # I-F2: scrap must carry an approval grant, and only posted scrap moved stock.
    for document in session.scalars(select(ReverseDocument)).all():
        if (
            document.kind == "scrap"
            and document.state in ("approved", "posted")
            and not document.approval_grant_id
        ):
            problems.append(
                {"invariant": "I-F2-scrap-without-grant", "reverse_document_id": document.id}
            )
        if document.state == "posted":
            moved = session.scalar(
                select(func.coalesce(func.sum(StockLedger.qty_change), 0)).where(
                    StockLedger.command_id.in_(
                        select(StockLedger.command_id).where(
                            StockLedger.note.like(f"%{document.doc_no}%")
                        )
                    )
                )
            )
            if _dec(moved) >= 0:
                problems.append(
                    {
                        "invariant": "I-F2-posted-without-negative-movement",
                        "reverse_document_id": document.id,
                        "ledger_net": str(moved),
                    }
                )

    # I-F3: returned goods are never AVAILABLE before a quality decision.
    for receipt in session.scalars(select(ReturnReceipt)).all():
        rows = session.execute(
            select(StockLedger, InventoryIdentity)
            .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
            .where(
                StockLedger.location_id == receipt.location_id,
                StockLedger.movement_type == "return_receipt",
                StockLedger.qty_change > 0,
            )
        ).all()
        for ledger, identity in rows:
            if identity.quality_status == "AVAILABLE":
                problems.append(
                    {
                        "invariant": "I-F3-return-landed-available",
                        "return_receipt_id": receipt.id,
                        "identity_id": identity.id,
                    }
                )

    # I-F4: every posted reverse document keeps a link to what it reverses.
    for document in session.scalars(
        select(ReverseDocument).where(ReverseDocument.state == "posted")
    ).all():
        if document.kind in ("supplier_return", "compensation") and not (
            document.receipt_id or document.source_ref
        ):
            problems.append(
                {
                    "invariant": "I-F4-reverse-without-source",
                    "reverse_document_id": document.id,
                    "kind": document.kind,
                }
            )
    return problems
