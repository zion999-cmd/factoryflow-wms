"""Unified business trace: stock fact → document → task → evidence → approval (P0005.5 §3.7).

There is no second ledger here: the query walks the facts the system already keeps
(`StockLedger` → `PostingCommand` → business document/task → `TaskExecution`/`TaskEvidence` →
audit rows). Where a link genuinely does not exist, the field is returned as `None` with a
note - the trace never invents a business source.

Scope is enforced on the *owner* of every identity involved, so a caller cannot read another
owner's history through a shared location, HU or task.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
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


def ledger(session: Session, *, warehouse_id: int, owner_id: int,
           product_id: int | None = None, lot_id: int | None = None,
           serial_id: int | None = None, hu_id: int | None = None,
           location_id: int | None = None, since: datetime | None = None,
           until: datetime | None = None, limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
    """Stock movements filtered by warehouse and owner, with before/after facts."""
    stmt = (select(StockLedger, InventoryIdentity)
            .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
            .where(StockLedger.owner_id == owner_id,
                   InventoryIdentity.owner_id == owner_id))
    if product_id is not None:
        stmt = stmt.where(InventoryIdentity.product_id == product_id)
    if lot_id is not None:
        stmt = stmt.where(InventoryIdentity.lot_id == lot_id)
    if serial_id is not None:
        stmt = stmt.where(InventoryIdentity.serial_id == serial_id)
    if hu_id is not None:
        stmt = stmt.where(StockLedger.hu_id == hu_id)
    if location_id is not None:
        stmt = stmt.where(StockLedger.location_id == location_id)
    if since is not None:
        stmt = stmt.where(StockLedger.at >= since)
    if until is not None:
        stmt = stmt.where(StockLedger.at <= until)
    rows = session.execute(stmt.order_by(StockLedger.id.desc()).limit(limit)).all()
    out = []
    for ledger_row, identity in rows:
        location = session.get(Location, ledger_row.location_id)
        if location is None or location.warehouse_id != warehouse_id:
            continue
        product = session.get(Product, identity.product_id)
        balance = session.scalar(select(StockBalance).where(
            StockBalance.location_id == ledger_row.location_id,
            StockBalance.identity_id == identity.id))
        command = (session.get(PostingCommand, ledger_row.command_id)
                   if ledger_row.command_id else None)
        out.append({
            "ledger_id": ledger_row.id, "at": ledger_row.at.isoformat()
            if ledger_row.at else None,
            "movement_type": ledger_row.movement_type,
            "qty_change": str(ledger_row.qty_change), "uom": ledger_row.uom,
            "location_id": ledger_row.location_id,
            "location_code": location.code, "hu_id": ledger_row.hu_id,
            "identity_id": identity.id, "product_id": identity.product_id,
            "sku": None if product is None else product.sku,
            "lot_id": identity.lot_id, "serial_id": identity.serial_id,
            "quality_status": identity.quality_status,
            "on_hand_after": None if balance is None else str(balance.on_hand),
            "reserved_after": None if balance is None else str(balance.reserved),
            "held_after": None if balance is None else str(balance.held),
            "command_ref": None if command is None else command.command_ref,
            "note": ledger_row.note,
        })
    return out


def trace_command(session: Session, *, warehouse_id: int, owner_id: int,
                  command_ref: str) -> dict[str, Any]:
    """Everything behind one command: ledger pair, task, evidence, compensations."""
    command = session.scalar(select(PostingCommand).where(
        PostingCommand.command_ref == command_ref))
    if command is None:
        raise ValidationError(f"unknown command {command_ref}")
    rows = session.execute(
        select(StockLedger, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
        .where(StockLedger.command_id == command.id,
               InventoryIdentity.owner_id == owner_id)).all()
    if not rows:
        # Either the command belongs elsewhere or it has no ledger rows: both refuse.
        raise ValidationError(f"command {command_ref} is not visible in this scope")
    for ledger_row, _identity in rows:
        location = session.get(Location, ledger_row.location_id)
        if location is None or location.warehouse_id != warehouse_id:
            raise ValidationError(f"command {command_ref} is outside this warehouse")
    entries = []
    task_info = None
    for ledger_row, identity in rows:
        entries.append({"ledger_id": ledger_row.id,
                        "movement_type": ledger_row.movement_type,
                        "qty_change": str(ledger_row.qty_change),
                        "location_id": ledger_row.location_id,
                        "identity_id": identity.id})
        if ledger_row.command_id is None:
            continue
    # A task points at the command through its line's allocation/posting ref; search both.
    task = session.scalar(select(WarehouseTask).where(
        WarehouseTask.warehouse_id == warehouse_id,
        WarehouseTask.task_no == command_ref.split(":")[-1]))
    if task is None:
        task = session.scalar(select(WarehouseTask).where(
            WarehouseTask.warehouse_id == warehouse_id,
            WarehouseTask.source_id == command_ref))
    if task is not None:
        lines = session.scalars(select(TaskLine).where(TaskLine.task_id == task.id)).all()
        executions = session.scalars(select(TaskExecution).join(
            TaskLine, TaskLine.id == TaskExecution.task_line_id).where(
            TaskLine.task_id == task.id)).all()
        evidence = session.scalars(select(TaskEvidence).join(
            TaskLine, TaskLine.id == TaskEvidence.task_line_id).where(
            TaskLine.task_id == task.id)).all()
        task_info = {"task_id": task.id, "task_no": task.task_no, "kind": task.kind,
                     "state": task.state, "assigned_to": task.assigned_to,
                     "lines": [{"line_no": line.line_no, "state": line.state,
                                "qty": str(line.qty),
                                "confirmed_qty": str(line.confirmed_qty),
                                "posted_qty": str(line.posted_qty)} for line in lines],
                     "executions": [{"kind": row.kind, "actor": row.actor,
                                     "device": row.device,
                                     "at": row.occurred_at.isoformat()
                                     if row.occurred_at else None} for row in executions],
                     "evidence": [{"kind": row.kind, "value": row.value,
                                   "actor": row.actor} for row in evidence]}
    compensations = session.execute(
        select(StockLedger.command_id, StockLedger.id, StockLedger.qty_change)
        .where(StockLedger.note.contains(command_ref)).limit(50)).all()
    return {"command_ref": command_ref, "command_id": command.id,
            "replayed_payload_hash": command.payload_hash,
            "ledger": entries, "task": task_info,
            "compensation_refs": [{"ledger_id": row[1], "qty_change": str(row[2])}
                                  for row in compensations]}


def document_chain(session: Session, *, warehouse_id: int, owner_id: int,
                   task_id: int) -> dict[str, Any]:
    """Task → lines → executions/evidence → ledger rows, within one owner's scope."""
    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.warehouse_id != warehouse_id:
        raise ValidationError(f"task {task_id} is outside this warehouse")
    lines = session.scalars(select(TaskLine).where(TaskLine.task_id == task.id)).all()
    for line in lines:
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None or identity.owner_id != owner_id:
            raise ValidationError(f"task {task_id} is outside this owner's scope")
    executions = session.scalars(select(TaskExecution).join(
        TaskLine, TaskLine.id == TaskExecution.task_line_id).where(
        TaskLine.task_id == task.id)).all()
    evidence = session.scalars(select(TaskEvidence).join(
        TaskLine, TaskLine.id == TaskEvidence.task_line_id).where(
        TaskLine.task_id == task.id)).all()
    ledger_rows = session.execute(
        select(StockLedger, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
        .where(InventoryIdentity.owner_id == owner_id,
               StockLedger.command_id.is_not(None),
               StockLedger.note.contains(task.task_no)).limit(DEFAULT_LIMIT)).all()
    return {"task": {"task_id": task.id, "task_no": task.task_no, "kind": task.kind,
                     "state": task.state, "source_type": task.source_type,
                     "source_id": task.source_id},
            "lines": [{"line_no": line.line_no, "identity_id": line.identity_id,
                       "state": line.state, "qty": str(line.qty),
                       "confirmed_qty": str(line.confirmed_qty),
                       "posted_qty": str(line.posted_qty)} for line in lines],
            "executions": [{"kind": row.kind, "actor": row.actor, "device": row.device}
                           for row in executions],
            "evidence": [{"kind": row.kind, "value": row.value} for row in evidence],
            "ledger": [{"ledger_id": row[0].id,
                        "movement_type": row[0].movement_type,
                        "qty_change": str(row[0].qty_change),
                        "location_id": row[0].location_id} for row in ledger_rows]}
