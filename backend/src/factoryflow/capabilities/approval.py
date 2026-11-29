"""Server-side approval for high-risk capabilities (P0004.1.1 §四).

The rule this module enforces: **a caller must never be able to assert its own
authorisation**. `authorized_by="admin"` in a payload is *evidence about a claim*,
not proof, so it is not accepted. Instead the client must present an
`ApprovalToken` that a verifier resolves to a server-side grant.

Without a registered verifier, high-risk capabilities stay unreachable from the
capability surface (`CapabilityClient.invoke` refuses them).
"""

from __future__ import annotations

import hmac
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol, runtime_checkable


class ApprovalError(Exception):
    """An approval token is missing, unknown, expired, or does not cover the call."""


@dataclass(frozen=True, slots=True)
class ApprovalGrant:
    """What a verified approval actually permits. Issued server-side only."""

    grant_id: str
    capability_id: str
    approver: str
    #: The exact rebuild run / snapshot the human reviewed, when applicable.
    scope: dict[str, Any] = field(default_factory=dict)
    issued_at: datetime | None = None
    expires_at: datetime | None = None

    def covers(self, capability_id: str, scope: dict[str, Any]) -> bool:
        if self.capability_id != capability_id:
            return False
        if self.expires_at is not None and self.expires_at < datetime.now(timezone.utc):
            return False
        for key, expected in self.scope.items():
            if scope.get(key) != expected:
                return False
        return True


@dataclass(frozen=True, slots=True)
class ApprovalToken:
    """An opaque handle the caller presents. Carries no trust by itself."""

    token: str
    signature: str


@runtime_checkable
class ApprovalVerifier(Protocol):
    """Resolves a token to a grant. Implemented by the deployment, not the core."""

    def verify(self, token: ApprovalToken) -> ApprovalGrant: ...


class InMemoryApprovalRegistry:
    """A deliberately small verifier for tests and single-node deployments.

    Tokens are HMAC-signed and stored server-side; a caller cannot mint one
    without the server key, and reusing one after it is consumed is refused.
    """

    def __init__(self, *, secret: bytes, ttl: timedelta = timedelta(minutes=15)):
        if len(secret) < 16:
            raise ValueError("approval secret must be at least 16 bytes")
        self._secret = secret
        self._ttl = ttl
        self._grants: dict[str, ApprovalGrant] = {}
        self._consumed: set[str] = set()

    # -- issuing (server side only) ---------------------------------------
    def issue(
        self, *, capability_id: str, approver: str, scope: dict[str, Any] | None = None
    ) -> ApprovalToken:
        now = datetime.now(timezone.utc)
        grant_id = hashlib.sha256(
            f"{capability_id}|{approver}|{now.isoformat()}".encode()
        ).hexdigest()[:32]
        grant = ApprovalGrant(
            grant_id=grant_id,
            capability_id=capability_id,
            approver=approver,
            scope=scope or {},
            issued_at=now,
            expires_at=now + self._ttl,
        )
        self._grants[grant_id] = grant
        signature = hmac.new(self._secret, grant_id.encode(), hashlib.sha256).hexdigest()
        return ApprovalToken(token=grant_id, signature=signature)

    # -- verification ------------------------------------------------------
    def verify(self, token: ApprovalToken) -> ApprovalGrant:
        expected = hmac.new(
            self._secret, token.token.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, token.signature):
            raise ApprovalError("approval token signature is invalid")
        grant = self._grants.get(token.token)
        if grant is None:
            raise ApprovalError("unknown approval token")
        if grant.expires_at is not None and grant.expires_at < datetime.now(timezone.utc):
            raise ApprovalError("approval token has expired")
        if grant.grant_id in self._consumed:
            raise ApprovalError("approval token has already been used")
        return grant

    def consume(self, grant: ApprovalGrant) -> None:
        self._consumed.add(grant.grant_id)


class RejectingVerifier:
    """Default verifier: every approval is refused (no approval infrastructure)."""

    def verify(self, token: ApprovalToken) -> ApprovalGrant:  # noqa: ARG002
        raise ApprovalError(
            "no approval infrastructure is configured; high-risk capabilities are unavailable"
        )
