"""Business status and execution history, and original ↔ compensating command trace.

CAP-AUD-003 answers "what happened to this business object, in what order, by whose hand",
and CAP-AUD-004 answers "which command did this, and which command undid it".

Both read the facts that already exist - `audit_event` (append-only, written in the same
transaction as the business change), the task tables and `posting_command` - and neither
maintains a parallel history. Scope is decided on the *resolved* object (its warehouse and
owner), never on the id the caller passed: naming a task or document you cannot see is a
refusal, not a redacted answer.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.audit.models import AuditEvent
from factoryflow.domain.errors import ValidationError
from factoryflow.domain.models import InventoryIdentity, Location, PostingCommand, StockLedger
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.security.authorization import authorize_task

MAX_ROWS = 500


def _audit_rows(session: Session, *, entity_type: str, entity_id: str | int,
                limit: int = MAX_ROWS) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(AuditEvent)
        .where(AuditEvent.entity_type == entity_type,
               AuditEvent.entity_id == str(entity_id))
        .order_by(AuditEvent.id).limit(min(limit, MAX_ROWS))).all()
    return [{"event_id": row.event_id,
             "occurred_at": None if row.occurred_at is None else row.occurred_at.isoformat(),
             "actor_type": row.actor_type, "actor_id": row.actor_id,
             "action": row.action, "outcome": row.outcome,
             "reason_code": row.reason_code,
             "correlation_id": row.correlation_id,
             "metadata": row.sanitized_metadata or {}} for row in rows]


def _assert_task_scope(session: Session, *, task_id: int, warehouse_id: int,
                       owner_id: int, scope=None) -> WarehouseTask:
    """A task is visible only when the whole task is authorised, not one part of it.

    A task can carry lines for several owners (a wave, a cross-owner transfer). Being
    allowed to see *one* of those owners is not permission to read the whole task: that
    would leak the other owner's stock, locations and quantities. The existing
    `authorize_task` walks every line, identity, HU and source/target location, and the
    caller's explicit `owner_id` must be one of the task's owners.
    """
    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.warehouse_id != warehouse_id:
        raise ValidationError(f"task {task_id} is outside this warehouse")
    lines = session.scalars(select(TaskLine).where(TaskLine.task_id == task.id)).all()
    if not lines:
        raise ValidationError(f"task {task_id} has no lines: its scope cannot be proven")
    owners = set()
    for line in lines:
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise ValidationError(f"task {task.task_no} has a line without an identity")
        owners.add(identity.owner_id)
    if owner_id not in owners:
        raise ValidationError(f"task {task_id} is outside this owner's scope")
    if scope is not None:
        # Every owner the task touches must be inside the caller's authority.
        authorize_task(session, scope, task)
        for owner in owners:
            scope.assert_owner(owner)
    return task


def task_history(session: Session, *, warehouse_id: int, owner_id: int,
                 task_id: int, scope=None) -> dict[str, Any]:
    """The life of one task: state timestamps, executions, takeovers and the audit trail."""
    task = _assert_task_scope(session, task_id=task_id, warehouse_id=warehouse_id,
                              owner_id=owner_id, scope=scope)
    lines = session.scalars(select(TaskLine).where(
        TaskLine.task_id == task.id).order_by(TaskLine.line_no)).all()
    executions = session.scalars(select(TaskExecution).where(
        TaskExecution.task_line_id.in_([line.id for line in lines])).order_by(
            TaskExecution.id)).all() if lines else []

    states = [{"state": state, "at": value.isoformat() if value else None}
              for state, value in (
                  ("created", task.created_at),
                  ("assigned", task.assigned_at),
                  ("started", task.started_at),
                  ("confirmed", task.confirmed_at),
                  ("posted", task.posted_at),
                  ("closed", task.closed_at),
                  ("cancelled", task.cancelled_at),
              ) if value is not None]
    states.append({"state": task.state, "at": None})

    takeovers = [{"execution_id": row.id, "task_line_id": row.task_line_id,
                  "kind": row.kind, "actor": row.actor,
                  "note": row.note,
                  "at": None if row.at is None else row.at.isoformat()}
                 for row in executions if row.kind in ("assign", "start")
                 or (row.note or "").startswith("manual_override")]

    return {
        "task": {"task_id": task.id, "task_no": task.task_no, "kind": task.kind,
                 "state": task.state, "assigned_to": task.assigned_to,
                 "device": task.device, "cancel_reason": task.cancel_reason,
                 "cancelled_from_state": task.cancelled_from_state},
        "states": states,
        "executions": [{"execution_id": row.id, "task_line_id": row.task_line_id,
                        "kind": row.kind, "actor": row.actor, "device": row.device,
                        "qty": None if row.qty is None else str(row.qty),
                        "note": row.note,
                        "at": None if row.at is None else row.at.isoformat()}
                       for row in executions],
        "takeovers": takeovers,
        "audit": _audit_rows(session, entity_type="warehouse_task", entity_id=task.id),
        "link": "audit_event" if task else "unknown",
    }


def identity_history(session: Session, *, warehouse_id: int, owner_id: int,
                     identity_id: int, scope=None) -> dict[str, Any]:
    """Status history of one inventory identity (quality, freeze, adjustment)."""
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None or identity.owner_id != owner_id:
        raise ValidationError(f"identity {identity_id} is outside this scope")
    in_warehouse = session.scalar(select(StockLedger.warehouse_id).where(
        StockLedger.identity_id == identity.id,
        StockLedger.warehouse_id == warehouse_id).limit(1))
    if in_warehouse is None:
        raise ValidationError(f"identity {identity_id} is outside this warehouse")
    if scope is not None:
        from factoryflow.security.authorization import authorize_object

        authorize_object(session, scope, identity)
    return {
        "identity": {"identity_id": identity.id, "owner_id": identity.owner_id,
                     "product_id": identity.product_id, "uom": identity.uom,
                     "lot_id": identity.lot_id, "serial_id": identity.serial_id,
                     "hu_id": identity.hu_id,
                     "quality_status": identity.quality_status},
        "audit": _audit_rows(session, entity_type="inventory_identity",
                             entity_id=identity.id),
        "link": "audit_event",
    }


def _resolve_document(session: Session, document_type: str, document_id: str | int):
    """The authoritative row behind a document reference, with its real scope.

    Nothing here trusts the caller: the warehouse and owners come from the stored
    document and its lines, so naming a foreign document id is a refusal rather than a
    view of somebody else's audit trail.
    """
    from factoryflow.domain.counting import CountPlan
    from factoryflow.domain.inbound import InboundOrder, Receipt
    from factoryflow.domain.masterdata import Wave
    from factoryflow.domain.outbound import OutboundOrder, PackingUnit
    from factoryflow.domain.returns import ReverseDocument, ReverseLine
    from factoryflow.domain.transfer import TransferLine, TransferOrder

    def _as_int() -> int:
        try:
            return int(document_id)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                f"document {document_type} needs a numeric id, got {document_id!r}") from exc

    if document_type in ("inbound_order", "receipt", "outbound_order", "transfer",
                         "reverse_document", "count_plan", "wave"):
        model = {"inbound_order": InboundOrder, "receipt": Receipt,
                 "outbound_order": OutboundOrder, "transfer": TransferOrder,
                 "reverse_document": ReverseDocument, "count_plan": CountPlan,
                 "wave": Wave}[document_type]
        row = session.get(model, _as_int())
        if row is None:
            raise ValidationError(f"unknown {document_type} {document_id}")
        owners: set[int] = set()
        if getattr(row, "owner_id", None) is not None:
            owners.add(row.owner_id)
        if document_type == "transfer":
            for line in session.scalars(select(TransferLine).where(
                    TransferLine.order_id == row.id)).all():
                identity = session.get(InventoryIdentity, line.identity_id)
                if identity is None:
                    raise ValidationError(
                        f"transfer {row.order_no} has a line without an identity")
                owners.add(identity.owner_id)
        if document_type == "reverse_document":
            for line in session.scalars(select(ReverseLine).where(
                    ReverseLine.document_id == row.id)).all():
                identity = session.get(InventoryIdentity, line.identity_id)
                if identity is None:
                    raise ValidationError(
                        f"document {row.doc_no} has a line without an identity")
                owners.add(identity.owner_id)
        return row, row.warehouse_id, owners

    if document_type == "packing_unit":
        unit = session.get(PackingUnit, _as_int())
        if unit is None:
            raise ValidationError(f"unknown packing unit {document_id}")
        from factoryflow.domain.hu import HandlingUnit

        hu = session.get(HandlingUnit, unit.hu_id) if unit.hu_id else None
        if hu is None:
            raise ValidationError(f"packing unit {document_id} has no handling unit")
        return unit, hu.warehouse_id, {hu.owner_id}

    raise ValidationError(
        f"unknown document type {document_type!r}",
        details={"supported": sorted(DOCUMENT_TYPES)})


#: Document types this capability can resolve to a stored row (and therefore authorise).
DOCUMENT_TYPES = frozenset({"inbound_order", "receipt", "outbound_order", "transfer",
                            "reverse_document", "count_plan", "wave", "packing_unit"})


def document_history(session: Session, *, warehouse_id: int, owner_id: int,
                     document_type: str, document_id: str | int,
                     scope=None) -> dict[str, Any]:
    """Audit history of a stored business document, authorised on the document itself.

    The caller's `warehouse_id`/`owner_id` are *requests*, not authority: they must agree
    with the document, and every owner the document touches must be inside the caller's
    scope. A document that carries two owners is refused unless the caller holds both.
    """
    row, doc_warehouse, owners = _resolve_document(session, document_type, document_id)
    if doc_warehouse != warehouse_id:
        raise ValidationError(
            f"{document_type} {document_id} is outside this warehouse")
    if owner_id not in owners:
        raise ValidationError(
            f"{document_type} {document_id} is outside this owner's scope")
    if scope is not None:
        scope.assert_warehouse(doc_warehouse)
        for owner in owners:
            scope.assert_owner(owner)

    rows = _audit_rows(session, entity_type=document_type, entity_id=str(row.id))
    return {"document": {"type": document_type, "id": str(row.id)},
            "warehouse_id": doc_warehouse, "owner_ids": sorted(owners),
            "audit": rows,
            "link": "audit_event" if rows else "unknown"}


def command_pair(session: Session, *, warehouse_id: int, owner_id: int,
                 command_ref: str, scope=None) -> dict[str, Any]:
    """One command and the other side of the reversal, in both directions."""
    from factoryflow.services import trace_service

    view = trace_service.command(session, warehouse_id=warehouse_id,
                                 owner_id=owner_id, command_ref=command_ref,
                                 scope=scope)
    return {
        "command_ref": view["command_ref"],
        "command_id": view["command_id"],
        "approval": view["approval"],
        "original": view["compensates"],
        "reversals": view["compensated_by"],
        "is_compensation": view["compensates"] is not None,
        "task": view["task"],
        "document": view["document"],
        "ledger_count": len(view["ledger"]),
    }


def task_compensations(session: Session, *, warehouse_id: int, owner_id: int,
                       task_id: int, scope=None) -> dict[str, Any]:
    """Every compensation posted for a task, with the command it reversed."""
    task = _assert_task_scope(session, task_id=task_id, warehouse_id=warehouse_id,
                              owner_id=owner_id, scope=scope)
    rows = session.scalars(select(PostingCommand).join(
        StockLedger, StockLedger.command_id == PostingCommand.id).where(
        StockLedger.task_ref == task.task_no,
        StockLedger.warehouse_id == warehouse_id,
        StockLedger.owner_id == owner_id,
        PostingCommand.compensates_command_id.is_not(None)).distinct().order_by(
            PostingCommand.id)).all()
    out = []
    for row in rows:
        original = session.get(PostingCommand, row.compensates_command_id)
        out.append({"command_ref": row.command_ref,
                    "command_id": row.id,
                    "approval_ref": row.approval_ref,
                    "original": None if original is None else {
                        "command_ref": original.command_ref,
                        "command_id": original.id}})
    return {"task": {"task_id": task.id, "task_no": task.task_no, "state": task.state},
            "compensations": out,
            "link": "posting_command.compensates_command_id" if out else "unknown"}
