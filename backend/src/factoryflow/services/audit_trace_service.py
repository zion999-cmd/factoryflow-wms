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


def _scope_of_task(session: Session, task: WarehouseTask) -> tuple[int, set[int]]:
    lines = session.scalars(select(TaskLine).where(TaskLine.task_id == task.id)).all()
    owners = set()
    for line in lines:
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise ValidationError(f"task {task.task_no} has a line without an identity")
        owners.add(identity.owner_id)
    return task.warehouse_id, owners


def _assert_task_scope(session: Session, *, task_id: int, warehouse_id: int,
                       owner_id: int) -> WarehouseTask:
    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    task_warehouse, owners = _scope_of_task(session, task)
    if task_warehouse != warehouse_id or owner_id not in owners:
        raise ValidationError(f"task {task_id} is outside this scope")
    return task


def task_history(session: Session, *, warehouse_id: int, owner_id: int,
                 task_id: int) -> dict[str, Any]:
    """The life of one task: state timestamps, executions, takeovers and the audit trail."""
    task = _assert_task_scope(session, task_id=task_id, warehouse_id=warehouse_id,
                              owner_id=owner_id)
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
                     identity_id: int) -> dict[str, Any]:
    """Status history of one inventory identity (quality, freeze, adjustment)."""
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None or identity.owner_id != owner_id:
        raise ValidationError(f"identity {identity_id} is outside this scope")
    holds_scope = session.scalar(select(Location.warehouse_id).where(
        Location.id.in_(select(StockLedger.location_id).where(
            StockLedger.identity_id == identity.id,
            StockLedger.warehouse_id == warehouse_id))).limit(1))
    if holds_scope is None:
        raise ValidationError(f"identity {identity_id} is outside this warehouse")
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


def document_history(session: Session, *, warehouse_id: int, owner_id: int,
                     document_type: str, document_id: str | int) -> dict[str, Any]:
    """Audit history of a business document named by type and id.

    Supported types are the ones the system really keys audit rows by; anything else is
    refused instead of guessed.
    """
    supported = {"inbound_order", "receipt", "outbound_order", "transfer",
                 "reverse_document", "count_plan", "wave", "packing_unit"}
    if document_type not in supported:
        raise ValidationError(
            f"unknown document type {document_type!r}",
            details={"supported": sorted(supported)})
    rows = _audit_rows(session, entity_type=document_type, entity_id=document_id)
    return {"document": {"type": document_type, "id": str(document_id)},
            "warehouse_id": warehouse_id, "owner_id": owner_id,
            "audit": rows,
            "link": "audit_event" if rows else "unknown"}


def command_pair(session: Session, *, warehouse_id: int, owner_id: int,
                 command_ref: str) -> dict[str, Any]:
    """One command and the other side of the reversal, in both directions."""
    from factoryflow.services import trace_service

    view = trace_service.command(session, warehouse_id=warehouse_id,
                                 owner_id=owner_id, command_ref=command_ref)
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
                       task_id: int) -> dict[str, Any]:
    """Every compensation posted for a task, with the command it reversed."""
    task = _assert_task_scope(session, task_id=task_id, warehouse_id=warehouse_id,
                              owner_id=owner_id)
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
