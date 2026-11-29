"""Audit writing service.

Key rule (P0003.2 §七.3): for audit events that must be strongly consistent
with a stock posting, the audit row is written on the *same* session/transaction
as the posting. If the audit write fails, the caller's transaction rolls back
and no stock is committed — there is no "stock committed but audit missing".

Ordinary technical failures stay in the logs; they are not audited here.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.audit.models import AuditEvent
from factoryflow.observability.context import current_context
from factoryflow.observability.redaction import sanitize

VALID_ACTOR_TYPES = frozenset({"user", "service", "system"})
VALID_OUTCOMES = frozenset({"success", "failure", "denied"})


class AuditError(RuntimeError):
    """The audit record could not be written."""


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return str(value)[:limit]


def record_audit(
    session: Session,
    *,
    action: str,
    entity_type: str,
    entity_id: str | int,
    actor_type: str = "service",
    actor_id: str = "factoryflow",
    outcome: str = "success",
    reason_code: str | None = None,
    correlation_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> AuditEvent:
    """Append one audit row in the caller's transaction (no commit here)."""
    if actor_type not in VALID_ACTOR_TYPES:
        raise AuditError(f"invalid actor_type {actor_type!r}")
    if outcome not in VALID_OUTCOMES:
        raise AuditError(f"invalid outcome {outcome!r}")
    if not action or not entity_type:
        raise AuditError("action and entity_type are required")

    ctx = current_context()
    event = AuditEvent(
        event_id=str(uuid.uuid4()),
        occurred_at=occurred_at or datetime.now(timezone.utc),
        actor_type=actor_type,
        actor_id=_clip(actor_id, 64) or "unknown",
        action=_clip(action, 64),
        entity_type=_clip(entity_type, 64),
        entity_id=_clip(str(entity_id), 64),
        correlation_id=_clip(correlation_id or ctx.correlation_id, 64),
        outcome=outcome,
        reason_code=_clip(reason_code, 64),
        # Sanitized here so no caller can leak a credential into the audit table.
        sanitized_metadata=sanitize(metadata or {}),
    )
    session.add(event)
    session.flush()
    return event


def audit_trail(
    session: Session, *, entity_type: str, entity_id: str | int
) -> Iterable[AuditEvent]:
    """Read the audit trail for one entity, newest last."""
    return session.execute(
        select(AuditEvent)
        .where(
            AuditEvent.entity_type == entity_type,
            AuditEvent.entity_id == str(entity_id),
        )
        .order_by(AuditEvent.id)
    ).scalars()
