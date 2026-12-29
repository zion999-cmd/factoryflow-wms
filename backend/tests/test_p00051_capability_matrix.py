"""P0005.1 — every admitted capability is reachable and well described over HTTP.

This is the *contract completeness* half of the 45-capability evidence: each admitted
capability must be discoverable, describe itself with a usable schema, and answer a
malformed request with a defined status instead of a 500. Business-level positive
evidence per capability still lives with its own domain tests.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from uuid import uuid4

from factoryflow.capabilities.contracts import build_registry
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
    # Hundreds of parameterized calls need separate authentication sessions,
    # not a new connection pool for every capability and payload.
    engine = db.get_bind().engine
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


def _input_shapes(schema: dict) -> list[dict]:
    """The object shapes a capability accepts: itself, or every `oneOf` branch.

    Two kinds of `oneOf` exist. A *union* declares complete object branches and no top-level
    fields (create / revise / cancel …): the fields live per branch, so a top-level
    `properties` is neither present nor meaningful. A *flat* object keeps its fields at the top
    and narrows only which of them must be sent — that is `_requirement_alternatives`.
    """
    assert schema.get("type") == "object", "a capability input is an object schema"
    branches = schema.get("oneOf")
    if branches is None or "properties" in schema:
        return [schema]
    assert isinstance(branches, list) and branches, "oneOf must declare its branches"
    return branches


def _requirement_alternatives(schema: dict) -> list[list[str]]:
    """`oneOf` entries on a flat object: each names the fields it requires."""
    branches = schema.get("oneOf") or []
    if "properties" not in schema or not branches:
        return []
    assert all(set(branch) == {"required"} and branch["required"] for branch in branches), \
        "a flat object's oneOf may only narrow which fields are required"
    return [list(branch["required"]) for branch in branches]


def _branch_actions(shape: dict) -> set[str]:
    action = shape["properties"].get("action") or {}
    if "const" in action:
        return {action["const"]}
    return set(action.get("enum") or [])


@pytest.mark.parametrize("capability_id", ADMITTED)
def test_capability_is_discoverable_and_described(client_and_headers, capability_id):
    client, headers = client_and_headers
    listed = client.get("/v1/capabilities", headers=headers)
    assert listed.status_code == 200
    page = listed.json()
    assert page["total"] == len(ADMITTED)
    ids = set()
    while True:
        assert page["offset"] == len(ids)
        assert page["count"] == len(page["capabilities"]) > 0
        assert page["count"] <= page["limit"] <= 200
        assert page["total"] == len(ADMITTED)
        for item in page["capabilities"]:
            assert item["capability_id"] not in ids
            ids.add(item["capability_id"])
        if len(ids) >= page["total"]:
            break
        more = client.get("/v1/capabilities", params={"offset": len(ids)}, headers=headers)
        assert more.status_code == 200
        page = more.json()
    assert ids == set(ADMITTED)
    assert capability_id in ids, "an admitted capability must be discoverable"

    described = client.get(f"/v1/capabilities/{capability_id}", headers=headers)
    assert described.status_code == 200, described.text
    body = described.json()
    schema = body["input_schema"]
    shapes = _input_shapes(schema)
    for shape in shapes:
        properties = shape.get("properties")
        assert isinstance(properties, dict) and properties, "every accepted shape names its fields"
        # required fields must really be declared; nothing is required that cannot be sent
        assert set(shape.get("required", ())) <= set(properties), \
            f"{capability_id}: required names an undeclared field"
    # A flat object's `oneOf` says "send one of these": every alternative must name real
    # fields, and the alternatives must be different from each other.
    alternatives = _requirement_alternatives(schema)
    for names in alternatives:
        assert set(names) <= set(schema["properties"]), \
            f"{capability_id}: an alternative requires an undeclared field"
    if alternatives:
        assert len({frozenset(names) for names in alternatives}) == len(alternatives), \
            f"{capability_id}: two required-field alternatives are identical"
    if len(shapes) > 1:
        # A union of payloads must be a closed set of distinguishable shapes: each branch
        # refuses unknown fields, and no two branches claim the same action or the same
        # required combination.
        for shape in shapes:
            assert shape.get("additionalProperties") is False, \
                f"{capability_id}: a union branch must refuse unknown fields"
        signatures = []
        claimed: dict[str, int] = {}
        for index, shape in enumerate(shapes):
            actions = _branch_actions(shape)
            for value in actions:
                assert value not in claimed, \
                    f"{capability_id}: action {value!r} appears in two branches"
                claimed[value] = index
            signatures.append((frozenset(shape.get("required", ())), frozenset(actions)))
        assert len(set(signatures)) == len(signatures), \
            f"{capability_id}: two union branches describe the same payload"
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
