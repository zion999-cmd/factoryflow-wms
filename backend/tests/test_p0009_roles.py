from factoryflow.identity import (
    create_principal,
    create_role,
    grant_role,
    revoke_delegation,
    set_scopes,
)
from factoryflow.identity.permissions import ROLE_TEMPLATES, known_permissions
from factoryflow.security import ADMITTED_CAPABILITIES
from test_p00051_lifecycle_api import admin, headers_of, scene, uniq, PASSWORD
from test_p00051_third_review import _delegated_agent
from test_p0008_access import officer


def test_directory_matches_registry_and_real_access(db, admin):
    c, h, _ = admin
    url = "/v1/admin/permissions"
    assert c.get(url, headers=officer(db)).status_code == 403
    data = c.get(url, headers=h).json()
    assert {r["code"] for r in data["templates"]} == {t.code for t in ROLE_TEMPLATES}
    assert {r["code"] for r in data["permissions"]} == known_permissions()
    assert all(r["name"] != r["code"] for r in data["permissions"])
    assert {r["key"] for r in data["actions"]} == set(ADMITTED_CAPABILITIES)
    assert len(data["actions"]) == 509
    actions = {(r["key"], r["action"]): r for r in data["actions"]}
    # Some contracts have multiple schema branches for one verb.
    assert sum(r["action"] in {"preview_change", "set_requirement"} for r in data["actions"]) == 2
    assert set(actions["CAP-CFG-002", "set_requirement"]["extra"]["企业原因必选要求"]) == {"*.global", "masterdata.read"}
    assert ("CAP-RES-013", "preview_change") in actions
    report = {x["action"]: x["extra"] for x in data["actions"] if x["key"]=="CAP-RPT-023"}
    assert set(report)=={"catalog","query"} and not report["catalog"]
    assert report["query"]["收货实绩"]==["inbound.read"]
    assert {r["action"] for r in data["actions"]
            if r["extra"].get("企业流程定义") == ["*.global"]} == {
        "flow_read", "flow_choices", "flow_preview", "flow_simulate", "flow_save",
        "flow_publish", "flow_retire"}
    assert {r["action"]: r["extra"]["关联业务明细"] for r in data["actions"]
            if r["key"] == "CAP-RES-013" and "关联业务明细" in r["extra"]} == {
                "putaway_references": ["task.read"], "allocation_references": ["outbound.read"]}
    assert any(r["key"] == "CAP-CFG-001" and r["action"] == "my_uses"
               and r["extra"]["库存冻结"] == ["count.write"] for r in data["actions"])
    assert all(r["entries"] for r in data["actions"])
    assert all(r["entries"] == ["服务接口"] for r in data["actions"] if r["key"] == "CAP-SCH-003")
    assert any("PDA" in r["entries"] for r in data["actions"])
    assert any(
        r["key"] == "CAP-SCH-001"
        and r["action"] == "preview"
        and "strategy.manage" in r["extra"]["本人replenish"]
        for r in data["actions"]
    )


def test_role_sources_versions_and_revocation(db, admin, scene):
    c, h, actor = admin
    user = uniq("worker")
    create_principal(db, code=user, password=PASSWORD)
    set_scopes(
        db, code=user, warehouse_ids={scene["wh"].id}, owner_ids={scene["owner"].id}
    )
    db.commit()
    roles = "/v1/admin/roles"
    account = "/v1/admin/principals/" + user
    a, b = uniq("copy"), uniq("ops")
    for code, permissions in [(a, ["stock.read", "count.read"]), (b, ["stock.read"])]:
        assert (
            c.post(
                roles,
                headers=h,
                json=dict(code=code, name="岗", permissions=permissions),
            ).status_code
            == 200
        )
        assert (
            c.post(account + "/roles", headers=h, json=dict(role_code=code)).status_code
            == 200
        )
    worker = headers_of(db, user)

    def effective():
        e = c.get(account, headers=h).json()["effective"]
        assert e["permissions"] == sorted(
            c.get("/v1/auth/me", headers=worker).json()["permissions"]
        )
        return e

    assert set(effective()["origins"]["stock.read"]) == {a, b}
    url = roles + "/" + a
    patch = dict(permissions=["count.read"], expected_version=1, name="复盘")
    assert c.put(url, headers=h, json=patch).status_code == 200
    assert c.put(url, headers=h, json=patch).status_code == 409
    assert effective()["origins"]["stock.read"] == [b]
    assert (
        c.post(
            url + "/state", headers=h, json=dict(active=False, expected_version=2)
        ).status_code
        == 200
    )
    assert effective()["permissions"] == ["stock.read"]
    impact = c.get(url + "/impact", headers=h).json()
    assert impact["principal_count"] == 1
    assert [(x["version"], x["actor"]) for x in impact["history"]] == [
        (3, actor),
        (2, actor),
        (1, actor),
    ]
    assert impact["assigned"] == {"warehouses": 1, "owners": 1}
    assert impact["history"][1]["permissions"] == ["count.read"]
    assert c.get(url + "/impact", headers=worker).status_code == 403


def test_own_role_cannot_be_edited_even_by_reduction(db, admin):
    c, h, actor = admin
    code = uniq("self")
    create_role(db, code=code, permissions={"stock.read"})
    grant_role(db, code=actor, role_code=code)
    db.commit()
    url = "/v1/admin/roles/" + code
    assert (
        c.put(url, headers=h, json=dict(permissions=[], expected_version=1)).status_code
        == 403
    )
    assert (
        c.post(
            url + "/state", headers=h, json=dict(active=False, expected_version=1)
        ).status_code
        == 403
    )
    assert c.get(url + "/impact", headers=h).json()["version"] == 1


def test_inspection_intersects_delegation(db, admin, scene):
    c, h, actor = admin
    create_role(db, code=actor, permissions={"stock.read"})
    grant_role(db, code=actor, role_code=actor)
    set_scopes(
        db, code=actor, warehouse_ids={scene["wh"].id}, owner_ids={scene["owner"].id}
    )
    db.commit()
    agent, auth = _delegated_agent(
        db,
        dict(scene, ox=scene["owner"]),
        user_code=actor,
        permissions={"stock.read", "task.read"},
    )
    url = "/v1/admin/principals/" + agent
    e = c.get(url, headers=h).json()["effective"]
    assert e["permissions"] == ["stock.read"] and e["delegator"] == actor
    assert e["warehouse_ids"] == [scene["wh"].id] and e["owner_ids"] == [
        scene["owner"].id
    ]
    assert c.get(url, headers=auth).status_code == 403
    revoke_delegation(db, agent_code=agent, delegator_code=actor)
    db.commit()
    assert not c.get(url, headers=h).json()["effective"]["permissions"]


def test_role_fields_rejected_before_persistence(admin):
    c, h, _ = admin
    url = "/v1/admin/roles"
    code = uniq("length")
    for bad in ["", ".", "..", " ", "role/child", "x?#", "x%2Fother"]:
        result = c.post(url, headers=h, json=dict(code=bad, name="岗位"))
        assert result.status_code == 422
    result = c.post(url, headers=h, json=dict(code=code, name="岗" * 121))
    assert result.status_code == 422
    assert c.get(url + "/" + code + "/impact", headers=h).status_code == 404
    assert c.post(url, headers=h, json=dict(code=code, name="岗" * 120)).status_code == 200
    result = c.put(url + "/" + code, headers=h,
                   json=dict(expected_version=1, permissions=[], name="岗" * 121))
    assert result.status_code == 422
    assert c.get(url + "/" + code + "/impact", headers=h).json()["version"] == 1
