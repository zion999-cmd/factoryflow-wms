"""HTTP credential adapter (RP-01 W2).

The only place where an HTTP request becomes a *verified* AuthorizationContext.
Nothing else in the request (headers, body, query) is treated as identity.
"""

from __future__ import annotations

import json
import os

from fastapi import Depends, Header, HTTPException, Request

from factoryflow.security import (
    AuthorizationContext,
    CredentialVerifier,
    RejectingVerifier,
    StaticTokenVerifier,
)


def build_verifier() -> CredentialVerifier:
    """Verifier from runtime configuration; nothing configured means nothing trusted."""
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
        raise HTTPException(status_code=401, detail="unauthenticated") from exc
