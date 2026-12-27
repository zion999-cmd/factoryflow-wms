from test_p00051_third_review import _delegated_agent
from test_p00051_capability_http_matrix import http, scene, uniq, PASSWORD
from factoryflow.identity import create_principal, create_role, grant_role, set_scopes, revoke_delegation


def test_agent_identity_and_execution_gate(db, scene):
    c = http(db)
    user, role = uniq("account"), uniq("role")
    rights = {"masterdata.write", "stock.read", "admin.identity", "task.write"}
    create_principal(db, code=user, kind="user", password=PASSWORD)
    create_role(db, code=role, permissions=rights)
    grant_role(db, code=user, role_code=role)
    set_scopes(db, code=user, warehouse_ids={scene["wh"].id}, owner_ids={scene["ox"].id})
    db.commit()
    agent, headers = _delegated_agent(db, scene, user_code=user, permissions=rights)
    info = c.get("/v1/auth/me", headers=headers).json()
    assert (info["principal_type"], info["delegated_by"]) == ("agent", user)
    keys = {x["capability_id"]: x for x in c.get("/v1/capabilities", headers=headers).json()["capabilities"]}
    assert keys["CAP-WEB-003"]["model_policy"] == "query"
    assert keys["CAP-WEB-003"]["contract_version"] == "1.0.0"
    assert "CAP-MD-012" not in keys
    route = "/v1/capabilities/CAP-MD-012"
    assert c.get(route, headers=headers).status_code == 404
    assert c.post(route, headers=headers, json={"payload": {}}).status_code == 404
    assert c.get("/v1/admin/roles", headers=headers).status_code == 403
    revoke_delegation(db, agent_code=agent, delegator_code=user)
    db.commit()
    assert c.get("/v1/capabilities", headers=headers).status_code == 401
