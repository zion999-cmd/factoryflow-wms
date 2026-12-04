"""Security audit events (P0005.1 §5).

Two different transaction semantics, on purpose:

* **business event** (`audit_business`) rides the caller's session: it commits with the
  business facts and disappears with them, so it can never claim success that did not
  happen;
* **refusal event** (`audit_refusal`) uses its own short transaction: a refused login or
  a denied capability must leave evidence even though the request rolls back.

Neither ever receives a password, a token, a service secret or an approval credential -
callers pass identifiers only.
"""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from factoryflow.audit.service import record_audit

#: Anything that looks like a credential is scrubbed even if a caller slips up.
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(password|passwd|secret|token|authorization|credential)\b\s*[:=]\s*\S+"),
    re.compile(r"\$argon2id\$\S+"),
)


def scrub(value: object) -> str:
    text = str(value)
    for index, pattern in enumerate(_SECRET_PATTERNS):
        replacement = r"\1=<redacted>" if index == 0 else "<redacted>"
        text = pattern.sub(replacement, text)
    return text[:200]


def audit_business(
    session: Session,
    *,
    action: str,
    entity: str,
    entity_id: str | int,
    actor: str,
    reason_code: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Record an event in the business transaction (commits or rolls back with it)."""
    safe = {key: scrub(value) for key, value in (metadata or {}).items()}
    record_audit(
        session,
        action=action,
        entity_type=entity,
        entity_id=str(entity_id),
        actor_id=actor,
        reason_code=reason_code,
        metadata=safe,
    )


def audit_refusal(
    *,
    action: str,
    entity: str,
    entity_id: str | int,
    actor: str,
    reason_code: str,
    metadata: dict | None = None,
) -> None:
    """Record a refusal in its own transaction; never raises into the caller."""
    from factoryflow.db import get_engine
    from sqlalchemy.orm import sessionmaker

    safe = {key: scrub(value) for key, value in (metadata or {}).items()}
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        record_audit(
            session,
            action=action,
            entity_type=entity,
            entity_id=str(entity_id),
            actor_id=actor,
            reason_code=reason_code,
            metadata=safe,
        )
        session.commit()
    except Exception:  # pragma: no cover - audit must never mask the answer
        session.rollback()
    finally:
        session.close()
