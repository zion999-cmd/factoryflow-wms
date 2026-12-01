"""RP-01 W2 — trusted context and controlled invocation (W2-S01..S09).

The properties under test are about *authority*, not about data: a hand-built
context is not a context, a permission string is not a scope, and the stock
endpoint serves nothing until W3 adds row-level authorisation.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from factoryflow.api.deps import build_verifier, get_context, get_verifier
from factoryflow.api.routes import router as routes_router
from factoryflow.capabilities import ContractError
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.security import (
    AuthorizationContext,
    PrincipalType,
    ScopeViolation,
    StaticTokenVerifier,
    TrustedPrincipal,
    Unauthenticated,
)


def token(spec: dict) -> StaticTokenVerifier:
    return StaticTokenVerifier({"tok-" + spec["principal_id"]: spec})


def client_for(verifier: StaticTokenVerifier, name: str, db) -> CapabilityClient:
    ctx = verifier.verify("tok-" + name)
    return CapabilityClient(db, context=ctx, registry=build_registry())


def app_with(verifier) -> TestClient:
    app = FastAPI()
    app.include_router(routes_router)
    app.state.credential_verifier = verifier
    app.dependency_overrides[get_verifier] = lambda: verifier
    return TestClient(app)


# W2-S01 — anonymous stock query
def test_s01_anonymous_stock_query_is_401(db):
    http = app_with(token({"principal_id": "u1", "permissions": ["stock.read"]}))
    response = http.get("/v1/stock/balances")
    assert response.status_code == 401
    assert "location_id" not in response.text


# W2-S02 — authenticated but W3 not done: still no data
def test_s02_authenticated_stock_query_returns_no_data(db):
    http = app_with(
        token(
            {
                "principal_id": "u1",
                "permissions": ["stock.read"],
                "warehouse_ids": [1],
                "owner_ids": [10],
            }
        )
    )
    response = http.get("/v1/stock/balances", headers={"Authorization": "Bearer tok-u1"})
    assert response.status_code == 404, "authenticated is not authorised until W3"
    assert "location_id" not in response.text


# W2-S03 — forged identity / permissions
def test_s03_hand_built_context_is_not_a_context():
    with pytest.raises(PermissionError):
        AuthorizationContext(
            principal=TrustedPrincipal(principal_id="attacker", principal_type=PrincipalType.USER),
            permissions=frozenset({"*"}),
            warehouse_ids=frozenset({1}),
            owner_ids=frozenset({1}),
            session_id="forged",
        )
    with pytest.raises(Unauthenticated):
        token({"principal_id": "u1", "permissions": []}).verify("wrong-token")


# W2-S04 — widening the warehouse/owner scope
def test_s04_scope_cannot_be_widened(db):
    verifier = token(
        {
            "principal_id": "u1",
            "permissions": ["task.read"],
            "warehouse_ids": [1],
            "owner_ids": [10],
        }
    )
    client = client_for(verifier, "u1", db)
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-PA-006", {"warehouse_id": 2})
    # owner scope is also enforced by the same guard, independent of the schema
    with pytest.raises(ScopeViolation):
        client._check_scope({"warehouse_id": 1, "owner_id": 99})


# W2-S05 — device cannot claim administrator rights
def test_s05_device_identity_cannot_escalate():
    verifier = token(
        {
            "principal_id": "agv-1",
            "principal_type": "device",
            "permissions": ["task.execute"],
            "warehouse_ids": [1],
            "owner_ids": [10],
        }
    )
    ctx = verifier.verify("tok-agv-1")
    assert ctx.principal.principal_type is PrincipalType.DEVICE
    assert "admin" not in ctx.permissions and "*" not in ctx.permissions
    with pytest.raises(ScopeViolation):
        ctx.narrow_owners({11})


# W2-S06 — in-process legacy client is not a production authority
def test_s06_legacy_granted_client_is_refused_in_production(db, monkeypatch):
    from factoryflow.config import Environment, settings

    verifier = token({"principal_id": "u1", "permissions": ["stock.read"]})
    # Sanctioned path still works.
    assert client_for(verifier, "u1", db).context is not None

    monkeypatch.setattr(settings, "environment", Environment.PRODUCTION, raising=False)
    with pytest.raises(PermissionError, match="not a production authority"):
        CapabilityClient(db, granted={"*"}, registry=build_registry())


# W2-S07 — the test wiring cannot leak into production entry points
def test_s07_test_assembly_is_isolated():
    import factoryflow.security as security

    assert not hasattr(security, "test_context"), "no test factory in the production export"
    # No verifier configured → nothing is trusted.
    monkeypatch_env = build_verifier()
    with pytest.raises(Unauthenticated):
        monkeypatch_env.verify("tok-anything")


# W2-S08 — a legitimate controlled call keeps business semantics
def test_s08_legitimate_call_keeps_behaviour(db, structure):
    verifier = token(
        {
            "principal_id": "u1",
            "permissions": ["stock.read"],
            "warehouse_ids": [structure.warehouse.id],
            "owner_ids": [structure.owner.id],
        }
    )
    client = client_for(verifier, "u1", db)
    result = client.invoke("CAP-MD-001", {"product_id": structure.product.id})
    assert set(result) == {"rows"}


# W2-S09 — refusals are audited without leaking credentials
def test_s09_refusal_is_audited(db):
    http = app_with(token({"principal_id": "u1", "permissions": ["stock.read"]}))
    http.get("/v1/stock/balances", headers={"Authorization": "Bearer tok-u1"})

    rows = db.execute(
        text(
            "SELECT actor_id, reason_code, sanitized_metadata FROM audit_event "
            "WHERE action = 'stock.query_denied' ORDER BY id DESC LIMIT 1"
        )
    ).all()
    assert rows, "the denial must be audited"
    actor_id, reason, metadata = rows[0]
    assert actor_id == "u1"
    assert reason == "row_level_authorization_pending_w3"
    assert "tok-u1" not in str(metadata) and "Bearer" not in str(metadata)
