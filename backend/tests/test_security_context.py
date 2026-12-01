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
from factoryflow.api.errors import install_error_handlers
from factoryflow.api.routes import router as routes_router
from factoryflow.capabilities import ContractError
from factoryflow.capabilities.client import CallContext, CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.security import (
    AuthorizationContext,
    DelegationRefused,
    PermissionDenied,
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
    install_error_handlers(app)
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


# W2-S02 — authenticated, but with no scope at all: still no data
def test_s02_authenticated_but_unscoped_stock_query_returns_no_data(db):
    """W3 opened the route for *scoped* principals only; an empty scope is still a refusal."""
    http = app_with(token({"principal_id": "u1", "permissions": ["stock.read"]}))
    response = http.get("/v1/stock/balances", headers={"Authorization": "Bearer tok-u1"})
    assert response.status_code == 404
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
    # The scope guard is what is under test; admission (W4-0) is a separate gate.
    with pytest.raises(ScopeViolation):
        client._check_scope({"warehouse_id": 2})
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

    verifier = token(
        {"principal_id": "u1", "permissions": ["stock.read"], "warehouse_ids": [1], "owner_ids": [10]}
    )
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
    verifier = token(
        {
            "principal_id": "u1",
            "permissions": ["stock.read"],
            "warehouse_ids": [1],
            "owner_ids": [10],
        }
    )
    client = CapabilityClient(db, context=verifier.verify("tok-u1"), registry=build_registry())
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-INV-014", {"location_id": 999, "identity_id": 999})

    rows = db.execute(
        text(
            "SELECT actor_id, reason_code, sanitized_metadata FROM audit_event "
            "WHERE action = 'CAP-INV-014.refused' ORDER BY id DESC LIMIT 1"
        )
    ).all()
    assert rows, "the refusal must be audited"
    actor_id, reason, metadata = rows[0]
    assert actor_id == "u1"
    assert reason == "SCOPE_VIOLATION"
    assert "tok-u1" not in str(metadata) and "Bearer" not in str(metadata)


# --- W2.1: forged contexts, ambiguity, identity source (W2-F01 / F02 / F03) ---
import types

from factoryflow.security import is_verified_context


def test_f01_object_with_permissions_is_rejected(db):
    class Lookalike:
        permissions = {"*"}
        warehouse_ids = frozenset({1})
        owner_ids = frozenset({1})
        principal = TrustedPrincipal(principal_id="attacker", principal_type=PrincipalType.USER)
        session_id = "forged"

    with pytest.raises(PermissionError, match="not a verified AuthorizationContext"):
        CapabilityClient(db, context=Lookalike(), registry=build_registry())


def test_f01_namespace_lookalike_is_rejected(db):
    fake = types.SimpleNamespace(
        permissions=frozenset({"*"}),
        warehouse_ids=frozenset({1}),
        owner_ids=frozenset({1}),
        session_id="forged",
        global_scope=True,
        principal=TrustedPrincipal(principal_id="attacker", principal_type=PrincipalType.USER),
        require_permissions=lambda *a, **k: None,
        narrow_warehouses=lambda *a, **k: frozenset({1}),
        narrow_owners=lambda *a, **k: frozenset({1}),
    )
    with pytest.raises(PermissionError, match="not a verified AuthorizationContext"):
        CapabilityClient(db, context=fake, registry=build_registry())


def test_f01_unsealed_same_class_instance_is_rejected(db):
    forged = object.__new__(AuthorizationContext)
    object.__setattr__(forged, "permissions", frozenset({"*"}))
    object.__setattr__(forged, "warehouse_ids", frozenset({1}))
    object.__setattr__(forged, "owner_ids", frozenset({1}))
    assert not is_verified_context(forged)
    with pytest.raises(PermissionError):
        CapabilityClient(db, context=forged, registry=build_registry())


def test_f01_subclass_is_rejected(db):
    class Sub(AuthorizationContext):  # type: ignore[misc]
        pass

    with pytest.raises(PermissionError):
        CapabilityClient(db, context=Sub, registry=build_registry())


def test_f01_context_and_granted_together_are_refused(db):
    verifier = token({"principal_id": "u1", "permissions": ["stock.read"]})
    ctx = verifier.verify("tok-u1")
    with pytest.raises(PermissionError, match="not both"):
        CapabilityClient(db, context=ctx, granted={"*"}, registry=build_registry())


def test_f01_verified_context_still_invokes(db, structure):
    verifier = token(
        {
            "principal_id": "u1",
            "permissions": ["stock.read"],
            "warehouse_ids": [structure.warehouse.id],
            "owner_ids": [structure.owner.id],
        }
    )
    client = CapabilityClient(
        db, context=verifier.verify("tok-u1"), registry=build_registry()
    )
    assert set(client.invoke("CAP-MD-001", {"product_id": structure.product.id})) == {"rows"}
    assert is_verified_context(client.context)


def test_f03_caller_conflicting_with_principal_is_refused(db):
    verifier = token({"principal_id": "u1", "permissions": ["stock.read"]})
    ctx = verifier.verify("tok-u1")
    with pytest.raises(PermissionError, match="conflicts"):
        CapabilityClient(
            db,
            context=ctx,
            caller=CallContext(user_id="admin", service_id="x", session_id="s"),
            registry=build_registry(),
        )


def test_f03_audit_identity_comes_from_context(db, structure):
    verifier = token(
        {
            "principal_id": "u1",
            "permissions": ["stock.read"],
            "warehouse_ids": [structure.warehouse.id],
            "owner_ids": [structure.owner.id],
        }
    )
    client = CapabilityClient(
        db,
        context=verifier.verify("tok-u1"),
        caller=CallContext(user_id="u1", service_id="copilot", session_id="s"),
        registry=build_registry(),
    )
    client.invoke("CAP-MD-001", {"product_id": structure.product.id})
    subject = client.audit_trail[-1]["caller"]
    assert subject["user_id"] == "u1", "the verified principal is authoritative"
    assert subject["verified"] is True
    assert subject["delegation"] is None


def test_f03_delegation_is_kept_in_audit(db):
    """With a trusted delegation record the chain is audited; without one it fails closed."""
    agent = {
        "principal_id": "agent-1",
        "principal_type": "agent",
        "permissions": ["stock.read"],
        "warehouse_ids": [1],
        "owner_ids": [10],
        "delegated_by": "u1",
    }
    # No trusted record for u1 -> no callable context at all (W2-F04).
    with pytest.raises(DelegationRefused):
        token(agent).verify("tok-agent-1")

    verifier = StaticTokenVerifier(
        {"tok-agent-1": agent},
        delegations={"u1": {"permissions": ["stock.read"], "warehouse_ids": [1], "owner_ids": [10]}},
    )
    ctx = verifier.verify("tok-agent-1")
    assert ctx.delegation is not None and ctx.delegation.delegator_id == "u1"

    client = CapabilityClient(db, context=ctx, registry=build_registry())
    subject = client._audit_subject()
    assert subject["verified"] is True and subject["user_id"] == "agent-1"
    assert subject["delegation"] == {"agent_id": "agent-1", "delegator_id": "u1"}


def test_f03_anonymous_request_leaves_denial_audit_without_token(db):
    http = app_with(token({"principal_id": "u1", "permissions": ["stock.read"]}))
    response = http.get("/v1/stock/balances")
    assert response.status_code == 401

    rows = db.execute(
        text(
            "SELECT actor_id, reason_code, sanitized_metadata FROM audit_event "
            "WHERE action = 'security.authentication_denied' ORDER BY id DESC LIMIT 1"
        )
    ).all()
    assert rows, "an anonymous refusal must be audited"
    assert rows[0][0] == "anonymous"
    assert rows[0][1] == "unauthenticated"
    assert "Bearer" not in str(rows[0][2])


# --- W2.2: delegation may never exceed the delegator (W2-F04) ---------------
def test_f04_declared_delegation_without_record_is_refused(db):
    """A `delegated_by` string alone is not proof of delegation."""
    verifier = token(
        {
            "principal_id": "agent-1",
            "principal_type": "agent",
            "permissions": ["stock.read"],
            "warehouse_ids": [1],
            "owner_ids": [10],
            "delegated_by": "u1",
        }
    )
    with pytest.raises(DelegationRefused) as refusal:
        verifier.verify("tok-agent-1")
    assert refusal.value.internal_message.startswith("delegation has no trusted")


def test_f04_agent_cannot_hold_what_the_delegator_lacks(db):
    verifier = StaticTokenVerifier(
        {
            "tok-agent-1": {
                "principal_id": "agent-1",
                "principal_type": "agent",
                "permissions": ["stock.read", "task.write"],
                "warehouse_ids": [1],
                "owner_ids": [10],
                "delegated_by": "u1",
            }
        },
        # u1 can only read tasks: the shared permission set is empty.
        delegations={"u1": {"permissions": ["task.write"], "warehouse_ids": [1], "owner_ids": [10]}},
    )
    ctx = verifier.verify("tok-agent-1")
    assert ctx.permissions == frozenset({"task.write"}), "effective rights are the intersection"
    with pytest.raises(PermissionDenied):
        ctx.require_permissions({"stock.read"})

    client = CapabilityClient(db, context=ctx, registry=build_registry())
    with pytest.raises(ContractError, match="missing permissions"):
        client.invoke("CAP-MD-001", {"product_id": 1})


def test_f04_agent_scope_cannot_exceed_the_delegator(db):
    verifier = StaticTokenVerifier(
        {
            "tok-agent-1": {
                "principal_id": "agent-1",
                "principal_type": "agent",
                "permissions": ["stock.read"],
                "warehouse_ids": [1, 2],
                "owner_ids": [10, 11],
                "delegated_by": "u1",
            }
        },
        delegations={"u1": {"permissions": ["stock.read"], "warehouse_ids": [1], "owner_ids": [10]}},
    )
    ctx = verifier.verify("tok-agent-1")
    assert ctx.warehouse_ids == frozenset({1}) and ctx.owner_ids == frozenset({10})
    with pytest.raises(ScopeViolation):
        ctx.narrow_warehouses({2})


def test_f04_disjoint_delegation_scope_is_refused(db):
    verifier = StaticTokenVerifier(
        {
            "tok-agent-1": {
                "principal_id": "agent-1",
                "principal_type": "agent",
                "permissions": ["stock.read"],
                "warehouse_ids": [3],
                "owner_ids": [10],
                "delegated_by": "u1",
            }
        },
        delegations={"u1": {"permissions": ["stock.read"], "warehouse_ids": [1], "owner_ids": [10]}},
    )
    with pytest.raises(ScopeViolation) as refusal:
        verifier.verify("tok-agent-1")
    assert refusal.value.internal_message.startswith("delegation shares no warehouse")


def test_f04_plain_service_account_is_unaffected(db):
    verifier = token(
        {
            "principal_id": "svc-1",
            "principal_type": "service",
            "permissions": ["stock.read"],
            "warehouse_ids": [1],
            "owner_ids": [10],
        }
    )
    ctx = verifier.verify("tok-svc-1")
    assert ctx.delegation is None
    assert ctx.permissions == frozenset({"stock.read"})


def test_f04_audit_outage_is_diagnosable_and_still_401(db, monkeypatch):
    """An audit outage must not hide the refusal nor leak the credential."""
    import factoryflow.api.deps as deps

    captured: list[tuple[str, dict]] = []

    class _Recorder:
        def warning(self, event, **fields):
            captured.append((event, fields))

    def boom(*_args, **_kwargs):
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(deps, "record_denial", boom)
    monkeypatch.setattr(deps, "get_logger", lambda component: _Recorder())

    http = app_with(token({"principal_id": "u1", "permissions": ["stock.read"]}))
    response = http.get(
        "/v1/stock/balances", headers={"Authorization": "Bearer token-that-is-not-known"}
    )
    assert response.status_code == 401, "an audit outage must not change the refusal"

    assert captured, "the audit failure must leave a diagnostic signal"
    event, fields = captured[0]
    assert event == "authentication_denial_audit_failed"
    assert fields["error_type"] == "RuntimeError"
    assert "token-that-is-not-known" not in str(fields) and "Bearer" not in str(fields)
    assert "location_id" not in response.text, "still no stock data"
