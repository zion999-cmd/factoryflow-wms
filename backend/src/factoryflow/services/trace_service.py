"""Unified business trace of stock facts (P0005.5 §3.7).

There is no second ledger here. The trace walks the facts the system already keeps:

    business document → WarehouseTask → TaskLine → TaskExecution/TaskEvidence
                      → PostingCommand → StockLedger → StockBalance

Two rules make this trustworthy rather than decorative:

* **a link must be a stored fact.** A command is tied to a task through
  `stock_ledger.task_ref`, a command to its approval through
  `posting_command.approval_ref`, a compensation to what it reverses through
  `posting_command.compensates_command_id`. Where no such fact exists the field is returned as
  `None` and the block carries `"link": "unknown"` - the trace never guesses a document from the
  shape of a command reference.
* **scope is checked on facts, not on the ids the caller passed.** Every ledger row, task,
  document and approval must belong to the requested warehouse *and* owner, so a caller cannot
  read another owner's history by naming a location, HU, serial or task id.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ValidationError
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
)
from factoryflow.domain.task import TaskEvidence, TaskExecution, TaskLine, WarehouseTask

DEFAULT_LIMIT = 200
MAX_LIMIT = 500


def _limit(limit: int | None) -> int:
    value = DEFAULT_LIMIT if limit is None else int(limit)
    if value < 1:
        raise ValidationError("limit must be positive")
    return min(value, MAX_LIMIT)


def _warehouse_of(session: Session, location_id: int | None) -> int | None:
    if location_id is None:
        return None
    location = session.get(Location, location_id)
    return None if location is None else location.warehouse_id


def _command(session: Session, command_id: int | None) -> PostingCommand | None:
    return None if command_id is None else session.get(PostingCommand, command_id)


def _task_for_ref(session: Session, *, warehouse_id: int, task_ref: str | None):
    if not task_ref:
        return None
    return session.scalar(select(WarehouseTask).where(
        WarehouseTask.warehouse_id == warehouse_id,
        WarehouseTask.task_no == task_ref,
    ))


def _document_for_task(session: Session, task: WarehouseTask | None) -> dict[str, Any] | None:
    """The business document a task came from, when its source is a stored fact."""
    if task is None or task.source_type is None or task.source_id is None:
        return None
    return {"type": task.source_type, "id": task.source_id}


def _approval_view(session: Session, command: PostingCommand | None) -> dict[str, Any] | None:
    if command is None or not command.approval_ref:
        return None
    from factoryflow.approvals import ApprovalRequest

    row = session.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == command.approval_ref))
    if row is None:
        return None
    return {"approval_id": row.approval_id, "capability_id": row.capability_id,
            "status": row.status, "requested_by": row.requested_by,
            "decided_by": row.decided_by,
            "consumed_at": None if row.consumed_at is None else row.consumed_at.isoformat()}


def _current_balance(session: Session, ledger_row: StockLedger) -> dict[str, Any] | None:
    """The balance as it stands *now* - explicitly labelled, never sold as history."""
    if ledger_row.identity_id is None:
        return None
    row = session.scalar(select(StockBalance).where(
        StockBalance.location_id == ledger_row.location_id,
        StockBalance.identity_id == ledger_row.identity_id,
    ))
    if row is None:
        return None
    return {"on_hand": str(row.on_hand), "reserved": str(row.reserved),
            "held": str(row.held)}


def _balance_after(session: Session, ledger_row: StockLedger) -> str | None:
    """On-hand immediately after that movement, summed from the append-only ledger.

    The current `StockBalance` says nothing about the past: after receiving 10 and
    shipping 4 it reads 6, and reporting 6 as "the balance after the receipt" would be a
    lie. The ledger is the history, so the historical figure is recomputed from it; when
    the row cannot be located there, the value is reported as unknown instead of guessed.
    """
    if ledger_row.identity_id is None:
        return None
    total = session.scalar(
        select(func.coalesce(func.sum(StockLedger.qty_change), 0)).where(
            StockLedger.identity_id == ledger_row.identity_id,
            StockLedger.location_id == ledger_row.location_id,
            StockLedger.id <= ledger_row.id,
        ))
    return None if total is None else str(total)


def ledger(session: Session, *, warehouse_id: int, owner_id: int,
           product_id: int | None = None, lot_id: int | None = None,
           serial_id: int | None = None, serial_no: str | None = None,
           hu_id: int | None = None, location_id: int | None = None,
           since: datetime | None = None, until: datetime | None = None,
           limit: int | None = None, offset: int = 0,
           include_documents: bool = True) -> dict[str, Any]:
    """Stock movements filtered by warehouse and owner, with their business source."""
    size = _limit(limit)
    if offset < 0:
        raise ValidationError("offset must not be negative")

    if serial_no is not None:
        from factoryflow.domain.masterdata import Serial

        candidates = (select(Serial.id)
                      .join(InventoryIdentity, InventoryIdentity.serial_id == Serial.id)
                      .join(StockLedger, StockLedger.identity_id == InventoryIdentity.id)
                      .where(Serial.serial_no == serial_no,
                             InventoryIdentity.product_id == Serial.product_id,
                             StockLedger.warehouse_id == warehouse_id,
                             StockLedger.owner_id == InventoryIdentity.owner_id))
        if owner_id is not None:
            candidates = candidates.where(InventoryIdentity.owner_id == owner_id)
        if product_id is not None:
            candidates = candidates.where(Serial.product_id == product_id)
        if serial_id is not None:
            candidates = candidates.where(Serial.id == serial_id)
        rows = session.scalars(candidates.distinct().limit(2)).all()
        if not rows:
            raise ValidationError("当前仓库、货主及物料范围内没有此序列号的流水。")
        if len(rows) > 1:
            raise ValidationError("多个物料使用此序列号，请同时选择物料。")
        serial_id = rows[0]

    stmt = (select(StockLedger)
            .where(StockLedger.warehouse_id == warehouse_id,
                   StockLedger.owner_id == owner_id))
    if product_id is not None:
        stmt = stmt.where(StockLedger.product_id == product_id)
    if location_id is not None:
        stmt = stmt.where(StockLedger.location_id == location_id)
    if hu_id is not None:
        stmt = stmt.where(StockLedger.hu_id == hu_id)
    if lot_id is not None or serial_id is not None:
        identity_stmt = select(InventoryIdentity.id).where(
            InventoryIdentity.owner_id == owner_id)
        if lot_id is not None:
            identity_stmt = identity_stmt.where(InventoryIdentity.lot_id == lot_id)
        if serial_id is not None:
            identity_stmt = identity_stmt.where(InventoryIdentity.serial_id == serial_id)
        stmt = stmt.where(StockLedger.identity_id.in_(identity_stmt))
    if since is not None:
        stmt = stmt.where(StockLedger.at >= since)
    if until is not None:
        stmt = stmt.where(StockLedger.at <= until)

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.order_by(StockLedger.id.desc()).limit(size).offset(offset)).all()

    out: list[dict[str, Any]] = []
    task_cache: dict[str, WarehouseTask | None] = {}
    for row in rows:
        location = session.get(Location, row.location_id)
        if location is None or location.warehouse_id != warehouse_id:
            # The ledger row itself says which warehouse it belongs to; a location that
            # disagrees means the data is inconsistent, so it is not shown as fact.
            raise ValidationError(
                f"ledger row {row.id} is outside warehouse {warehouse_id}")
        identity = (session.get(InventoryIdentity, row.identity_id)
                    if row.identity_id else None)
        product = session.get(Product, row.product_id)
        command = _command(session, row.command_id)
        if row.task_ref not in task_cache:
            task_cache[row.task_ref] = _task_for_ref(
                session, warehouse_id=warehouse_id, task_ref=row.task_ref)
        task = task_cache[row.task_ref]
        entry = {
            "ledger_id": row.id,
            "at": None if row.at is None else row.at.isoformat(),
            "movement_type": row.movement_type,
            "qty_change": str(row.qty_change),
            "uom": row.uom,
            "warehouse_id": row.warehouse_id,
            "location_id": row.location_id,
            "location_code": location.code,
            "product_id": row.product_id,
            "sku": None if product is None else product.sku,
            "identity_id": row.identity_id,
            "lot_id": None if identity is None else identity.lot_id,
            "serial_id": None if identity is None else identity.serial_id,
            "hu_id": row.hu_id,
            "owner_id": row.owner_id,
            "quality_status": None if identity is None else identity.quality_status,
            "actor": row.actor,
            "note": row.note,
            "current_balance": _current_balance(session, row),
            "balance_after": _balance_after(session, row),
            "command": None if command is None else {
                "command_id": command.id, "command_ref": command.command_ref,
                "compensates_command_id": command.compensates_command_id,
                "approval_ref": command.approval_ref,
            },
            "task": None if task is None else {
                "task_id": task.id, "task_no": task.task_no, "kind": task.kind,
                "state": task.state,
            },
        }
        if include_documents:
            entry["document"] = _document_for_task(session, task)
            entry["link"] = "task" if task is not None else "unknown"
        out.append(entry)
    return {"rows": out, "total": int(total), "limit": size, "offset": offset,
            "has_more": offset + len(out) < int(total)}


def command(session: Session, *, warehouse_id: int, owner_id: int,
            command_ref: str, scope=None) -> dict[str, Any]:
    """Everything behind one command: ledger rows, task, evidence, approval, compensations."""
    row = session.scalar(select(PostingCommand).where(
        PostingCommand.command_ref == command_ref))
    if row is None:
        raise ValidationError(f"unknown command {command_ref}")
    ledger_rows = session.scalars(select(StockLedger).where(
        StockLedger.command_id == row.id,
        StockLedger.owner_id == owner_id).order_by(StockLedger.id)).all()
    if not ledger_rows:
        # Either another owner's command or one with no stock effect: both are invisible.
        raise ValidationError(f"command {command_ref} is not visible in this scope")
    for ledger_row in ledger_rows:
        if ledger_row.warehouse_id != warehouse_id:
            raise ValidationError(f"command {command_ref} is outside this warehouse")

    if scope is not None:
        from factoryflow.security.authorization import authorize_object

        scope.assert_warehouse(warehouse_id)
        scope.assert_owner(owner_id)
        for ledger_row in ledger_rows:
            identity = (session.get(InventoryIdentity, ledger_row.identity_id)
                        if ledger_row.identity_id else None)
            if identity is None:
                raise ValidationError(
                    f"command {command_ref} has a ledger row without an identity")
            authorize_object(session, scope, identity)
            location = session.get(Location, ledger_row.location_id)
            if location is None:
                raise ValidationError(
                    f"command {command_ref} has a ledger row without a location")
            authorize_object(session, scope, location)

    task_refs = {ledger_row.task_ref for ledger_row in ledger_rows if ledger_row.task_ref}
    tasks = [task for task in (_task_for_ref(session, warehouse_id=warehouse_id,
                                             task_ref=ref) for ref in task_refs)
             if task is not None]
    only_task = tasks[0] if len(tasks) == 1 else None

    return {
        "command_id": row.id,
        "command_ref": row.command_ref,
        "payload_hash": row.payload_hash,
        "created_at": None if row.created_at is None else row.created_at.isoformat(),
        "approval": _approval_view(session, row),
        "compensates": _compensates_view(session, row.compensates_command_id),
        "compensated_by": [{"command_ref": other.command_ref, "command_id": other.id}
                           for other in session.scalars(select(PostingCommand).where(
                               PostingCommand.compensates_command_id == row.id)
                               .order_by(PostingCommand.id)).all()],
        "ledger": [{"ledger_id": ledger_row.id,
                    "movement_type": ledger_row.movement_type,
                    "qty_change": str(ledger_row.qty_change),
                    "location_id": ledger_row.location_id,
                    "identity_id": ledger_row.identity_id,
                    "at": None if ledger_row.at is None else ledger_row.at.isoformat()}
                   for ledger_row in ledger_rows],
        "task": None if only_task is None else {
            "task_id": only_task.id, "task_no": only_task.task_no,
            "kind": only_task.kind, "state": only_task.state,
            "document": _document_for_task(session, only_task),
        },
        "document": _document_for_task(session, only_task),
    }


def _compensates_view(session: Session, command_id: int | None) -> dict[str, Any] | None:
    if command_id is None:
        return None
    other = session.get(PostingCommand, command_id)
    if other is None:
        return None
    return {"command_id": other.id, "command_ref": other.command_ref}


def task_chain(session: Session, *, warehouse_id: int, owner_id: int,
               task_id: int, limit: int | None = None,
               scope=None) -> dict[str, Any]:
    """Task → lines → executions/evidence → commands → ledger rows, within one scope."""
    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.warehouse_id != warehouse_id:
        raise ValidationError(f"task {task_id} is outside this warehouse")
    lines = session.scalars(select(TaskLine).where(
        TaskLine.task_id == task.id).order_by(TaskLine.line_no)).all()
    if not lines:
        raise ValidationError(f"task {task_id} has no lines: its scope cannot be proven")
    owners = set()
    for line in lines:
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise ValidationError(f"task {task_id} has a line without an identity")
        owners.add(identity.owner_id)
    if owner_id not in owners:
        raise ValidationError(f"task {task_id} is outside this owner's scope")
    if scope is not None:
        # A task with lines for two owners is readable only by someone holding both:
        # one owner's permission must not expose the other's stock.
        from factoryflow.security.authorization import authorize_task

        authorize_task(session, scope, task)
        for owner in owners:
            scope.assert_owner(owner)

    executions = session.scalars(select(TaskExecution).where(
        TaskExecution.task_line_id.in_([line.id for line in lines])).order_by(
            TaskExecution.id)).all() if lines else []
    evidence = session.scalars(select(TaskEvidence).where(
        TaskEvidence.execution_id.in_([row.id for row in executions])).order_by(
            TaskEvidence.id)).all() if executions else []

    size = _limit(limit)
    ledger_rows = session.scalars(
        select(StockLedger)
        .where(StockLedger.task_ref == task.task_no,
               StockLedger.warehouse_id == warehouse_id,
               StockLedger.owner_id == owner_id)
        .order_by(StockLedger.id).limit(size)).all()
    commands: dict[str, dict[str, Any]] = {}
    for ledger_row in ledger_rows:
        command = _command(session, ledger_row.command_id)
        if command is not None:
            commands[command.command_ref] = {
                "command_id": command.id, "command_ref": command.command_ref,
                "approval_ref": command.approval_ref,
                "compensates_command_id": command.compensates_command_id,
            }
    return {
        "task": {"task_id": task.id, "task_no": task.task_no, "kind": task.kind,
                 "state": task.state, "source_type": task.source_type,
                 "source_id": task.source_id,
                 "created_at": None if task.created_at is None else task.created_at.isoformat(),
                 "assigned_to": task.assigned_to, "device": task.device,
                 "confirmed_at": None if task.confirmed_at is None
                 else task.confirmed_at.isoformat(),
                 "posted_at": None if task.posted_at is None
                 else task.posted_at.isoformat()},
        "document": _document_for_task(session, task),
        "lines": [{"line_no": line.line_no, "identity_id": line.identity_id,
                   "hu_id": line.hu_id, "state": line.state, "qty": str(line.qty),
                   "confirmed_qty": str(line.confirmed_qty),
                   "posted_qty": str(line.posted_qty),
                   "from_location_id": line.from_location_id,
                   "to_location_id": line.actual_to_location_id
                   or line.suggested_location_id} for line in lines],
        "executions": [{"execution_id": row.id, "task_line_id": row.task_line_id,
                        "kind": row.kind, "actor": row.actor, "device": row.device,
                        "qty": None if row.qty is None else str(row.qty),
                        "from_location_id": row.from_location_id,
                        "to_location_id": row.to_location_id,
                        "at": None if row.at is None else row.at.isoformat()}
                       for row in executions],
        "evidence": [{"evidence_id": row.id, "execution_id": row.execution_id,
                      "kind": row.kind, "value": row.value} for row in evidence],
        "commands": list(commands.values()),
        "ledger": [{"ledger_id": row.id, "movement_type": row.movement_type,
                    "qty_change": str(row.qty_change), "location_id": row.location_id,
                    "identity_id": row.identity_id, "hu_id": row.hu_id,
                    "at": None if row.at is None else row.at.isoformat()}
                   for row in ledger_rows],
        "link": "task_ref" if ledger_rows else "unknown",
    }
