"""P0005.1 — every admitted capability is reachable and well described over HTTP.

This is the *contract completeness* half of the 45-capability evidence: each admitted
capability must be discoverable, describe itself with a usable schema, and answer a
malformed request with a defined status instead of a 500. Business-level positive
evidence per capability still lives with its own domain tests.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from uuid import uuid4

from factoryflow.capabilities.contracts import build_registry
from factoryflow.config import settings
from factoryflow.identity import DatabaseCredentialVerifier, create_principal, create_role, grant_role, login
from factoryflow.security import ADMITTED_CAPABILITIES

PASSWORD = "correct horse battery staple"
ADMITTED = sorted(ADMITTED_CAPABILITIES)
ALL_PERMISSIONS = sorted({p for c in build_registry().all() for p in c.permissions})


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


@pytest.fixture()
def client_and_headers(db):
    from factoryflow.main import create_app

    code = uniq("m")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("r")
    create_role(db, code=role, permissions=set(ALL_PERMISSIONS))
    grant_role(db, code=code, role_code=role)
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    engine = create_engine(settings.database_url)
    app = create_app()
    app.state.credential_verifier = DatabaseCredentialVerifier(
        sessionmaker(bind=engine, expire_on_commit=False)
    )
    return TestClient(app, raise_server_exceptions=False), {
        "Authorization": f"Bearer {token}"
    }


def test_registry_equals_admission(client_and_headers):
    registry = build_registry()
    registered = {c.capability_id for c in registry.all()}
    assert registered == set(ADMITTED_CAPABILITIES)
    assert len(ADMITTED) == len(registered), "admission must track the registry"


@pytest.mark.parametrize("capability_id", ADMITTED)
def test_capability_is_discoverable_and_described(client_and_headers, capability_id):
    client, headers = client_and_headers
    listed = client.get("/v1/capabilities", headers=headers)
    assert listed.status_code == 200
    ids = {item["capability_id"] for item in listed.json()["capabilities"]}
    assert capability_id in ids, "an admitted capability must be discoverable"

    described = client.get(f"/v1/capabilities/{capability_id}", headers=headers)
    assert described.status_code == 200, described.text
    body = described.json()
    assert body["input_schema"]["type"] == "object"
    assert "properties" in body["input_schema"]
    assert body["side_effect_level"]
    assert isinstance(body["permissions"], list)
    assert isinstance(body["error_codes"], list)
    assert "approval_required" in body


@pytest.mark.parametrize("capability_id", ADMITTED)
def test_malformed_payload_is_a_defined_refusal_not_a_500(
    client_and_headers, capability_id
):
    client, headers = client_and_headers
    response = client.post(
        f"/v1/capabilities/{capability_id}",
        headers=headers,
        json={"payload": {"__definitely_not_a_field__": 1}},
    )
    assert response.status_code != 500, response.text
    assert response.status_code in (400, 404, 409, 422), response.text
    assert "Traceback" not in response.text
    assert "sqlalchemy" not in response.text.lower()


@pytest.mark.parametrize("capability_id", ADMITTED)
def test_reserved_fields_are_refused_for_every_capability(
    client_and_headers, capability_id
):
    client, headers = client_and_headers
    response = client.post(
        f"/v1/capabilities/{capability_id}",
        headers=headers,
        json={"payload": {"actor_id": "someone-else"}},
    )
    assert response.status_code == 422, (capability_id, response.text)
