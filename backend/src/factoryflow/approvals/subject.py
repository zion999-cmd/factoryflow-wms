"""Server-side resolution of an approval subject (P0005.1 rework §1).

The client must never be the one that says *what* is being approved: otherwise a caller
can omit or forge the scope fields and the grant binds nothing meaningful. This module
derives the subject from the request payload plus the persisted business facts, and it is
used by both the approval API and the execution path, so "what was approved" and "what is
executed" are computed by the same code.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from factoryflow.errors import ValidationError


def resolve_approval_scope(
    session: Session, *, capability_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """The binding facts of `capability_id` for this payload (server-derived)."""
    if not isinstance(payload, dict) or not payload:
        raise ValidationError("a high-risk capability needs its business payload")
    if capability_id == "CAP-RES-015":
        from factoryflow.services.strategy_review import subject
        return subject(session, payload)
    if capability_id == "CAP-OPEN-002":
        from factoryflow.services.opening import subject
        return subject(payload)
    if capability_id == "CAP-KIT-002":
        from factoryflow.services.kitting import subject
        return subject(payload)
    if capability_id == "CAP-IN-012":
        from factoryflow.services.receipt_settlement import subject

        return subject(session, payload)
    # Volatile request plumbing is not part of the business subject: binding it would
    # make every retry a different approval (and `post` is already carried by `mode`).
    volatile = {"command_ref", "request_id", "post"}
    scope: dict[str, Any] = {
        key: value for key, value in payload.items() if key not in volatile
    }
    # Historical rebuild aliases: an existing grant keeps working.
    scope.update(
        {
            "run_id": payload.get("approved_run_id"),
            "digest": payload.get("approved_digest"),
            "mismatch_count": payload.get("approved_mismatch_count"),
        }
    )

    if capability_id == "CAP-IN-011" and payload.get("variance_id") is not None:
        from factoryflow.domain.inbound import ReceiptVariance

        variance = session.get(ReceiptVariance, payload["variance_id"])
        if variance is not None:
            scope["receipt_line_id"] = variance.receipt_line_id
            scope["qty"] = str(variance.qty)
            scope["action"] = "accept"

    if capability_id == "CAP-MV-002" and payload.get("task_id") is not None:
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.services import transfer_service

        task = session.get(WarehouseTask, payload["task_id"])
        if task is not None:
            scope.update(transfer_service.compensation_scope(session, task))

    if capability_id in ("CAP-RET-002", "CAP-RET-004"):
        from decimal import Decimal

        from factoryflow.services import return_service

        kind = "supplier_return" if capability_id == "CAP-RET-002" else "scrap"
        facts = return_service.reverse_document_facts(
            kind=kind,
            warehouse_id=payload["warehouse_id"],
            receipt_id=payload.get("receipt_id"),
            source_ref=payload.get("source_ref"),
            reason=payload.get("reason"),
            lines=[
                {
                    "identity_id": item["identity_id"],
                    "location_id": item["location_id"],
                    "qty": Decimal(item["qty"]),
                }
                for item in payload["lines"]
            ],
            session=session,
        )
        scope.update(
            return_service.reverse_document_scope(
                doc_no=payload["doc_no"], action=kind, facts=facts
            )
        )
        scope["mode"] = ("dispatch" if capability_id == "CAP-RET-002" and payload.get("staged")
                         else "post" if payload.get("post", True) else "approve")

    if capability_id == "CAP-IE-003":
        # Bind the *facts* of the conversion: which stock, where, how much, from and to.
        from factoryflow.domain.models import InventoryIdentity, StockBalance

        identity_id = payload.get("identity_id")
        location_id = payload.get("location_id")
        scope["qty"] = str(payload.get("qty"))
        scope["to_status"] = payload.get("to_status")
        identity = (session.get(InventoryIdentity, int(identity_id))
                    if identity_id is not None else None)
        if identity is not None:
            scope["from_status"] = identity.quality_status
            scope["owner_id"] = identity.owner_id
            scope["product_id"] = identity.product_id
            scope["lot_id"] = identity.lot_id
            scope["serial_id"] = identity.serial_id
            scope["hu_id"] = identity.hu_id
        if location_id is not None:
            from factoryflow.domain.models import Location

            location = session.get(Location, int(location_id))
            if location is not None:
                scope["warehouse_id"] = location.warehouse_id
                balance = session.scalar(
                    __import__("sqlalchemy").select(StockBalance).where(
                        StockBalance.identity_id == int(identity_id),
                        StockBalance.location_id == location.id))
                if balance is not None:
                    scope["uom"] = balance.uom

    if capability_id == "CAP-TASK-005" and payload.get("task_id") is not None:
        from factoryflow.domain.task import WarehouseTask

        task = session.get(WarehouseTask, payload["task_id"])
        if task is not None:
            scope["task_id"] = task.id
            scope["task_no"] = task.task_no
            # The action is part of the subject: an approval to *suspect* a loss must not be
            # usable to *write it off*.
            scope["action"] = payload.get("action") or "write_off_loss"
            scope["warehouse_id"] = task.warehouse_id
            from factoryflow.services import transfer_service as _transfer

            facts = _transfer.loss_scope(session, task, include_pending=scope["action"] == "mark_lost")
            scope["loss_digest"] = facts["loss_digest"]
            scope["loss_facts"] = facts["loss_facts"]
            if scope["action"] == "restore_loss":
                # Restoring binds *written-off* facts: the loss commands, the written and
                # already-restored quantities, this restoration's quantity and location.
                subject = _transfer.restore_scope(
                    session, task,
                    location_id=int(payload.get("location_id") or 0),
                    qty=payload.get("qty"))
                scope.update({"restore_digest": subject["restore_digest"],
                              "restore_qty": subject["restore_qty"],
                              "location_id": subject["location_id"]})

    if capability_id == "CAP-CNT-009" and payload.get("variance_id") is not None:
        from factoryflow.domain.counting import CountVariance

        variance = session.get(CountVariance, payload["variance_id"])
        if variance is not None:
            scope["delta"] = str(variance.delta)
            scope["action"] = "adjust"
            scope["plan_id"] = variance.plan_id

    return scope


def scope_warehouse_owner(
    session: Session, *, capability_id: str, scope: dict[str, Any]
) -> tuple[int | None, int | None]:
    """The warehouse/owner the subject actually touches, resolved from facts."""
    warehouse_id = scope.get("warehouse_id")
    owner_id = scope.get("owner_id")

    if capability_id in ("CAP-MV-002", "CAP-TASK-005") and scope.get("task_id") is not None:
        from factoryflow.domain.task import WarehouseTask

        task = session.get(WarehouseTask, int(scope["task_id"]))
        if task is not None and warehouse_id is None:
            warehouse_id = task.warehouse_id
    if capability_id in ("CAP-RET-002", "CAP-RET-004") and scope.get("doc_no"):
        # The document may not exist yet: the warehouse comes from the request facts,
        # and the owner from the stock identities it names.
        identities = [line.get("identity_id") for line in scope.get("lines", [])]
        from factoryflow.domain.models import InventoryIdentity

        owners = {
            identity.owner_id
            for identity in (
                session.get(InventoryIdentity, int(i)) for i in identities if i
            )
            if identity is not None
        }
        if len(owners) == 1 and owner_id is None:
            owner_id = owners.pop()
    return (int(warehouse_id) if warehouse_id is not None else None,
            int(owner_id) if owner_id is not None else None)


#: The fields each service re-derives and compares against the grant. The approval row
#: stores exactly these, so a full-payload request and a narrow service check agree.
AUTHORITATIVE_FIELDS = {
    "CAP-IN-011": ("variance_id", "receipt_line_id", "qty", "action"),
    "CAP-CNT-009": ("variance_id", "delta", "action"),
    "CAP-MV-002": ("task_id", "task_no", "action", "digest"),
    "CAP-RET-002": ("doc_no", "action", "digest", "mode"),
    "CAP-RET-004": ("doc_no", "action", "digest", "mode"),
    "CAP-INV-016": ("warehouse_id", "run_id", "digest", "mismatch_count"),
    # The executing service compares exactly these facts against the grant.
    "CAP-IE-003": ("identity_id", "location_id", "qty", "from_status", "to_status"),
    "CAP-TASK-005": ("task_id", "task_no", "action", "loss_digest",
                     "restore_digest", "restore_qty", "location_id"),
}


def authoritative_scope(
    session: Session, *, capability_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """The narrow subject the executing service will compare, resolved server-side."""
    resolved = resolve_approval_scope(
        session, capability_id=capability_id, payload=payload
    )
    fields = AUTHORITATIVE_FIELDS.get(capability_id)
    if fields is None:
        return resolved
    return {key: resolved.get(key) for key in fields}
