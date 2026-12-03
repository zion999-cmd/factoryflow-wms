"""Reverse logistics: customer returns, quarantine release, supplier returns, scrap.

Nothing here rewrites history. A return creates a new receipt into quarantine; a
quality release is a conserving identity transition; a supplier return or scrap is
a new outbound document whose posting is a new ledger row.
"""

from __future__ import annotations

from decimal import Decimal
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
    *, return_order_id: int, location_id: int, lines: list[tuple[int, Decimal, str | None]]
) -> str:
    """Canonical digest of one receive request (F02)."""
    import hashlib
    import json

    payload = {
        "return_order_id": return_order_id,
        "location_id": location_id,
        "lines": sorted(
            [[int(line_no), str(Decimal(str(qty)).normalize()), lot] for line_no, qty, lot in lines]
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
    # Every live return demand counts against the same budget; cancelled return
    # orders release theirs explicitly (their lines are marked cancelled), so the
    # rule is "sum of lines that are still a demand".
    already = _dec(
        session.scalar(
            select(func.coalesce(func.sum(ReturnLine.expected_qty), 0))
            .join(ReturnOrder, ReturnOrder.id == ReturnLine.order_id)
            .where(
                ReturnLine.shipment_line_id == shipment_line_id,
                ReturnLine.state != "cancelled",
                ReturnOrder.state != "cancelled",
            )
        )
        or 0
    )
    if already + qty > _dec(line.qty):
        raise ReturnError(
            f"return line {line_no} asks for {qty} but only "
            f"{_dec(line.qty) - already} of shipment line {shipment_line_id} remains "
            "returnable"
        )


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
        lines=[(item["line_no"], item["qty"], item["lot_code"]) for item in items],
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
        posting = [
            PostingLine(
                location_id=location_id,
                product_id=line.product_id,
                qty_change=qty,
                uom=line.uom,
                movement_type="return_receipt",
                actor=actor,
                batch=item["lot_code"],
                owner_id=order.owner_id,
                # Returned goods are not sellable until someone says they are.
                quality_status="QUARANTINE",
                note=f"customer return {order.order_no}",
            )
        ]
        post(
            session,
            command_ref=f"return:{receipt_no}:{line.line_no}",
            payload_hash=compute_payload_hash(posting),
            lines=posting,
        )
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
    balance = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    acquire_scope_lock(session, _warehouse_of(session, location_id))

    if scope is not None:
        from factoryflow.security.authorization import authorize_quality_release

        session.expire_all()
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            raise ValidationError(f"unknown identity {identity_id}")
        if identity.quality_status != "QUARANTINE":
            raise ReturnError(
                f"identity {identity_id} is {identity.quality_status}, not QUARANTINE"
            )
        # Quantity, held and reserved are re-read inside the lock: a freeze or a
        # reservation created while we waited must stop the transition (W4-4.1 final).
        balance = session.scalar(
            select(StockBalance).where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity_id,
            )
        )
        if balance is None or _dec(balance.on_hand) < amount:
            raise ReturnError(
                f"identity {identity_id} holds "
                f"{_dec(balance.on_hand) if balance else 0} at this location; "
                f"cannot release {amount}"
            )
        if _dec(balance.held) > 0 or _dec(balance.reserved) > 0:
            from factoryflow.services.inventory_service import ScopeGate  # noqa: F401

            raise ReturnError(
                "stock at this location is held or reserved; a quality change would "
                "break the claim"
            )
        authorize_quality_release(session, scope, identity_id=identity_id,
                                  location_id=location_id)
    target_quality = "AVAILABLE" if approve else "BLOCKED"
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
    new_identity_id = next(
        (row.identity_id for row in result.ledger_rows if _dec(row.qty_change) > 0), None
    )
    record_audit(
        session,
        action="return.quality_released" if approve else "return.quality_blocked",
        entity_type="inventory_identity",
        entity_id=identity.id,
        actor_id=actor,
        metadata={
            "qty": str(amount),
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
    }


def _warehouse_of(session: Session, location_id: int) -> int:
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    return location.warehouse_id


# ---------------------------------------------------------------------------
# supplier return / scrap
# ---------------------------------------------------------------------------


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
) -> ReverseDocument:
    if kind not in ("supplier_return", "scrap", "compensation"):
        raise ValidationError(f"unknown reverse kind {kind!r}")
    if session.scalar(select(ReverseDocument).where(ReverseDocument.doc_no == doc_no)):
        raise ConflictError(f"reverse document {doc_no!r} already exists")
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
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
    for item in lines:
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
) -> ReverseDocument:
    """Scrap and supplier returns leaving stock need verified authority."""
    document = session.get(ReverseDocument, document_id)
    if document is None:
        raise ValidationError(f"unknown reverse document {document_id}")
    if document.state == "approved":
        return document
    if document.state != "draft":
        raise ReturnError(f"document {document.doc_no} is {document.state}")
    capability = SCRAP_CAPABILITY if document.kind == "scrap" else SUPPLIER_RETURN_CAPABILITY
    if grant is None:
        raise ReturnError(
            f"{document.kind} needs a verified approval grant"
        )
    scope = {"document_id": document.id, "action": document.kind}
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
        metadata={"doc_no": document.doc_no, "kind": document.kind, "grant": grant.grant_id},
    )
    return document


def post_reverse_document(
    session: Session, document_id: int, *, actor: str = "system"
) -> dict[str, Any]:
    """Write the negative movement. History gains rows; nothing is erased."""
    document = session.get(ReverseDocument, document_id)
    if document is None:
        raise ValidationError(f"unknown reverse document {document_id}")
    if document.state == "posted":
        return {"document_id": document.id, "state": "posted", "replayed": True}
    if document.state != "approved":
        raise ReturnError(
            f"document {document.doc_no} is {document.state}; approval is required first"
        )
    acquire_scope_lock(session, document.warehouse_id)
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
