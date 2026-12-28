"""Test template permissions as actual, independently authenticated accounts."""

import pytest

from factoryflow.api.capability_api import _registry
from factoryflow.api.tool_policy import mode
from factoryflow.identity import (
    create_service_principal,
    create_role,
    grant_role,
    login,
    set_scopes,
)
from factoryflow.identity.permissions import ROLE_TEMPLATES, known_permissions
from factoryflow.security import ADMITTED_CAPABILITIES
from test_p00051_capability_http_matrix import http, operator, scene, uniq


def test_coverage():
    assert known_permissions() == set().union(*(r.permissions for r in ROLE_TEMPLATES))
    assert len(ROLE_TEMPLATES) == len({r.code for r in ROLE_TEMPLATES})
    assert {r.code for r in ROLE_TEMPLATES if "*.global" in r.permissions} == {
        "platform-admin"
    }
    assert all(("*.global" in r.permissions) == r.global_scope for r in ROLE_TEMPLATES)


@pytest.mark.parametrize("role", ROLE_TEMPLATES, ids=lambda r: r.code)
def test_authorized_catalog(db, scene, role):
    client = http(db)
    perms = set(role.permissions)
    if role.code == "integration-exchange":
        code, label = uniq("erp"), uniq("route")
        _, secret = create_service_principal(db, code=code)
        create_role(db, code=label, permissions=perms)
        grant_role(db, code=code, role_code=label)
        set_scopes(
            db, code=code, warehouse_ids={scene["wh"].id}, owner_ids={scene["ox"].id}
        )
        token = login(db, code=code, password=secret)["access_token"]
        db.commit()
        headers = {"Authorization": f"Bearer {token}"}
    else:
        headers = operator(db, scene, permissions=perms)
    me = client.get("/v1/auth/me", headers=headers).json()
    assert set(me["permissions"]) == perms
    assert me["global_scope"] == role.global_scope
    if not role.global_scope:
        empty = role.code == "access-reviewer"
        assert me["warehouse_ids"] == ([] if empty else [scene["wh"].id])
        assert me["owner_ids"] == ([] if empty else [scene["ox"].id])

    contracts = {
        c.capability_id: c
        for c in _registry().all()
        if c.capability_id in ADMITTED_CAPABILITIES
    }
    expected = {k: c for k, c in contracts.items() if perms.issuperset(c.permissions)}
    seen = {}
    while True:
        response = client.get(
            "/v1/capabilities",
            params={"limit": 20, "offset": len(seen)},
            headers=headers,
        ).json()
        assert response["total"] == len(expected)
        for item in response["capabilities"]:
            key = item["capability_id"]
            assert key not in seen
            c = expected[key]
            assert item["model_policy"] == mode(c)
            assert set(item["permissions"]) == set(c.permissions)
            assert item["approval_required"] == bool(c.approval_scope_fields)
            seen[key] = item
        if len(seen) == len(expected):
            break
        assert response["count"] > 0
    assert seen.keys() == expected.keys()
    denied = min(contracts.keys() - seen.keys())
    assert client.get("/v1/capabilities/" + denied, headers=headers).status_code == 404
