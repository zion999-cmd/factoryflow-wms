"""P0005.1 — HTTP contract surface: bounds, size limit, OpenAPI snapshot, audit.

The OpenAPI snapshot is a deliberate change detector: a new route, a removed route or a
changed method shows up as a diff here, so the API cannot drift silently.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from factoryflow.audit.models import AuditEvent
from factoryflow.config import settings
from factoryflow.identity import DatabaseCredentialVerifier, login

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    approve_via_http,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

SNAPSHOT = Path(__file__).parent / "data" / "openapi_snapshot.json"


def _shape(schema: dict) -> dict:
    """Route + method + full contract: parameters, body schema, responses, security."""
    shape: dict = {}
    for path, ops in sorted(schema["paths"].items()):
        entry = {}
        for method, op in ops.items():
            if method == "parameters":
                continue
            body = (op.get("requestBody") or {}).get("content", {}).get("application/json", {})
            entry[method.upper()] = {
                "parameters": sorted(
                    (p.get("name"), json.dumps(p.get("schema", {}), sort_keys=True))
                    for p in op.get("parameters", []) if p.get("in") == "query"
                ),
                "request_schema": json.dumps(body.get("schema", {}), sort_keys=True),
                "responses": {
                    code: json.dumps(
                        (resp.get("content") or {}).get("application/json", {})
                        .get("schema", {}), sort_keys=True)
                    for code, resp in sorted(op.get("responses", {}).items())
                },
                "security": json.dumps(op.get("security")
                                       or schema.get("security") or [], sort_keys=True),
            }
        shape[path] = entry
    return {"paths": shape,
            "components": json.dumps(schema.get("components", {}), sort_keys=True)}


def _legacy_shape(schema: dict) -> dict:
    """Route + method + query params + body media types + response codes.

    Coarse enough to be stable, specific enough to catch an unintended contract change.
    """
    shape: dict = {}
    for path, ops in sorted(schema["paths"].items()):
        entry = {}
        for method, op in ops.items():
            if method == "parameters":
                continue
            entry[method.upper()] = {
                "parameters": sorted(
                    p.get("name") for p in op.get("parameters", [])
                    if p.get("in") == "query"
                ),
                "request_body": sorted(
                    (op.get("requestBody") or {}).get("content", {}).keys()
                ),
                "responses": sorted(op.get("responses", {}).keys()),
                "security": bool(op.get("security")) or "security" in schema,
            }
        shape[path] = entry
    return shape


def test_openapi_surface_matches_the_committed_snapshot():
    from factoryflow.main import create_app

    app = create_app()
    schema = app.openapi()
    current = json.loads(json.dumps(_shape(schema)))   # same normalisation as the file
    expected = json.loads(SNAPSHOT.read_text())
    for path, methods in expected["paths"].items():
        assert path in current["paths"], f"route {path} disappeared"
        for method, contract in methods.items():
            assert method in current["paths"][path], f"{method} {path} disappeared"
            assert current["paths"][path][method] == contract, (
                f"{method} {path} contract changed: "
                f"{current['paths'][path][method]} != {contract}"
            )
    # A complete comparison: a *new* route or method must also be reviewed, not only a
    # changed or removed one.
    current_endpoints = {(path, method) for path, ops in current["paths"].items()
                         for method in ops}
    expected_endpoints = {(path, method) for path, ops in expected["paths"].items()
                          for method in ops}
    assert current_endpoints == expected_endpoints, (
        f"added: {sorted(current_endpoints - expected_endpoints)}; "
        f"removed: {sorted(expected_endpoints - current_endpoints)}"
    )
    assert current["components"] == expected["components"], "component schemas changed"



def test_request_body_size_is_bounded(db, scene):
    client, headers = http(db), operator(db, scene)
    # Declared oversize is refused before parsing.
    oversized = "x" * (1_048_576 + 10)
    response = client.post(
        "/v1/capabilities/CAP-INV-014", headers=headers,
        json={"payload": {"location_id": 1, "identity_id": 1, "noise": oversized}})
    assert response.status_code == 413, response.text[:200]
    assert "payload_too_large" in response.text

    # A chunked body without Content-Length is also counted.
    def chunked():
        for _ in range(3):
            yield b"x" * 600_000

    response = client.post(
        "/v1/capabilities/CAP-INV-014", headers={**headers,
                                                 "Content-Type": "application/json"},
        content=chunked())
    assert response.status_code == 413, response.text[:200]


def test_pagination_bounds_are_enforced(db, scene):
    client, headers = http(db), operator(db, scene)
    ok = client.get("/v1/capabilities?limit=5&offset=0", headers=headers)
    assert ok.status_code == 200
    body = ok.json()
    assert body["limit"] == 5 and len(body["capabilities"]) <= 5
    assert body["total"] >= body["count"]

    assert client.get("/v1/capabilities?limit=0", headers=headers).status_code == 422
    assert client.get("/v1/capabilities?limit=1000", headers=headers).status_code == 422
    assert client.get("/v1/capabilities?offset=-1", headers=headers).status_code == 422


def test_legacy_balances_route_still_filters_by_scope(db, scene):
    client, headers = http(db), operator(db, scene, owner=scene["oy"].id)
    response = client.get("/v1/stock/balances", headers=headers)
    assert response.status_code == 200
    assert response.json() == [], "a foreign owner sees no rows"
    assert client.get("/v1/stock/balances").status_code == 401


def test_audit_trail_covers_the_security_events(db, scene):
    client, headers = http(db), operator(db, scene)
    # A successful read (a real order, created through the API) and a refusal on the
    # same surface.
    order = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": "1"}]})
    assert order.status_code == 200, order.text
    order_id = order.json()["result"]["inbound_order_id"]
    assert call(client, headers, "CAP-IN-005",
                {"inbound_order_id": order_id}).status_code == 200
    # Missing identifier is a request error, not an internal error.
    assert call(client, headers, "CAP-IN-005", {}).status_code == 422
    # Refused by the contract before any business code runs (400 contract violation).
    assert call(client, headers, "CAP-INV-014",
                {"location_id": 1, "identity_id": 1,
                 "bogus": True}).status_code in (400, 422)
    assert client.post("/v1/auth/login",
                       json={"code": "nobody", "password": "wrong-pass"}).status_code == 401
    client.post("/v1/auth/logout", headers=headers)

    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert "capability.invoked" in actions
    assert "capability.refused" in actions
    assert "auth.login_failed" in actions
    assert "auth.logout" in actions

    # No secret ever lands in the audit trail.
    for row in db.scalars(select(AuditEvent)).all():
        text = f"{row.sanitized_metadata} {row.reason_code}"
        assert "correct horse" not in text
        assert "Bearer " not in text
        assert "$argon2id$" not in text


def test_approval_lifecycle_is_audited(db, scene):
    """Requesting and approving a real subject leaves both events in the trail."""
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import TaskLine

    client, headers = http(db), operator(db, scene)
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": "6"}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                         "qty": "6", "command_ref": uniq("arr")})
    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                           "to_location_id": scene["bin"].id})
    call(client, headers, "CAP-PA-005", {"task_id": task_id})
    db.expire_all()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))

    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-RET-004", {
        "doc_no": uniq("SCR"), "warehouse_id": scene["wh"].id, "reason": "broken",
        "lines": [{"identity_id": identity.id, "location_id": scene["bin"].id,
                   "qty": "1"}]})
    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert "approval.requested" in actions
    assert "approval.approved" in actions
    assert approval_id
