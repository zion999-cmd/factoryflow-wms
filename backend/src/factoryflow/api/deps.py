"""HTTP credential adapter (RP-01 W2).

The only place where an HTTP request becomes a *verified* AuthorizationContext.
Nothing else in the request (headers, body, query) is treated as identity.
"""

from __future__ import annotations

import json
import os

from fastapi import Depends, Header, HTTPException, Request

from factoryflow.db import get_engine
from factoryflow.observability.logging import get_logger
from factoryflow.security import (
    AuthorizationContext,
    CredentialVerifier,
    RejectingVerifier,
    StaticTokenVerifier,
    record_denial,
)


def build_verifier() -> CredentialVerifier:
    """Verifier from runtime configuration; nothing configured means nothing trusted.

    `FFWMS_AUTH=database` selects the persisted identity tables (P0005.1). The
    static-token verifier stays for controlled single-node deployments and tests and
    is never selected implicitly.
    """
    if os.environ.get("FFWMS_AUTH") == "database":
        from sqlalchemy.orm import sessionmaker

        from factoryflow.db import get_engine
        from factoryflow.identity import DatabaseCredentialVerifier

        return DatabaseCredentialVerifier(
            sessionmaker(bind=get_engine(), expire_on_commit=False)
        )
    raw = os.environ.get("FFWMS_CREDENTIALS")
    if not raw:
        return RejectingVerifier()
    try:
        accounts = json.loads(raw)
    except json.JSONDecodeError:  # pragma: no cover - configuration error
        return RejectingVerifier()
    return StaticTokenVerifier(accounts)


def get_verifier(request: Request) -> CredentialVerifier:
    return getattr(request.app.state, "credential_verifier", None) or build_verifier()


def get_context(
    authorization: str | None = Header(default=None),
    verifier: CredentialVerifier = Depends(get_verifier),
) -> AuthorizationContext:
    """Resolve the caller into a verified context, or 401."""
    credential = None
    if authorization and authorization.lower().startswith("bearer "):
        credential = authorization[7:].strip()
    try:
        return verifier.verify(credential)
    except Exception as exc:  # Unauthenticated and configuration errors alike
        _audit_authentication_failure(credential)
        raise HTTPException(status_code=401, detail="unauthenticated") from exc


def _audit_authentication_failure(credential: str | None) -> None:
    """Record an authentication refusal in its own transaction.

    The refusal must leave evidence, and it must not ride on the request's session:
    an auth exception should never commit or roll back unrelated business work. The
    audit write is therefore a separate short transaction, and it stores only
    whether a credential was presented - never the token itself or a digest of it.
    """
    from sqlalchemy.orm import sessionmaker

    try:
        factory = sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)
        with factory() as audit_session:
            record_denial(
                audit_session,
                context=None,
                action="security.authentication_denied",
                entity="http_entry",
                reason="unauthenticated",
            )
            audit_session.commit()
    except Exception as exc:  # auditing must never turn a 401 into a 500
        # Not silent: an audit outage must be discoverable, while the log stays
        # free of the credential and of any stock content.
        get_logger("security").warning(
            "authentication_denial_audit_failed",
            error_type=type(exc).__name__,
            outcome="audit_unavailable",
        )
        return
