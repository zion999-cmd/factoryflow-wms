"""敏感授权必须由独立岗位复核，授权事实变化后重新提出。"""
import pytest
from sqlalchemy import select

from factoryflow.approvals import ApprovalRequest
from factoryflow.identity import (
    AppPrincipal, create_principal, create_role, grant_role, principal_permissions,
    replace_role_permissions, revoke_role, set_role_active,
)
from test_p00051_lifecycle_api import PASSWORD, admin, headers_of, scene, uniq


def officer(db):
    code = uniq("review")
    create_principal(db, code=code, password=PASSWORD)
    create_role(db, code=code, permissions={"admin.authorize"})
    grant_role(db, code=code, role_code=code)
    db.commit()
    return headers_of(db, code)


def pending(client, auth, code, action):
    result = client.get("/v1/admin/access-reviews", headers=auth)
    assert result.status_code == 200, result.text
    row, = [r for r in result.json()["items"] if r["change"]["target"] == code
            and r["change"]["action"] == action and r["status"] == "requested"]
    return row["id"]


def decide(client, reviewer, key, approve=True):
    return client.post(f"/v1/admin/access-reviews/{key}/decide", headers=reviewer,
                       json={"approve": approve, "note": "岗位与范围已复核"})


def issue(db, client, auth, code, role):
    url = f"/v1/admin/principals/{code}/roles"
    def apply():
        return client.post(url, headers=auth, json={"role_code": role})

    assert apply().status_code == 409
    key = pending(client, auth, code, "grant")
    assert decide(client, officer(db), key).status_code == 200
    assert apply().status_code == 200


@pytest.fixture()
def jobs(db, admin):
    client, auth, actor = admin
    user, role = uniq("clerk"), uniq("ship")
    person = create_principal(db, code=user, password=PASSWORD)
    create_role(db, code=role, permissions={"outbound.ship"})
    db.commit()
    return client, auth, actor, officer(db), person, role


def test_independent_review_and_single_consumption(db, jobs):
    client, auth, actor, reviewer, user, role = jobs
    def assign(code):
        return client.post(f"/v1/admin/principals/{code}/roles", headers=auth, json={"role_code": role})

    me = client.get("/v1/auth/me", headers=reviewer).json()
    assert me["permissions"] == ["admin.authorize"] and not me["global_scope"]
    assert not me["warehouses"] and not me["owners"]
    assert client.get("/v1/admin/roles", headers=reviewer).status_code == 403
    assert assign(actor).status_code == 403
    assert assign(user.code).status_code == 409
    assert assign(user.code).status_code == 409
    key = pending(client, auth, user.code, "grant")
    assert not principal_permissions(db, user)
    assert client.get("/v1/approvals/" + key, headers=auth).status_code == 404
    from factoryflow.security.authorization import DataScope
    from factoryflow.services.query_service import report
    from factoryflow.services.overview_service import _approval_visibility

    business = report(db, scope=DataScope.unrestricted_for(), kind="approvals",
                      viewer=(actor, {"admin.identity"}))
    assert key not in str(business)
    row_type, pred = _approval_visibility(db, principal=actor, permissions={"admin.identity"},
                                         scope=DataScope.unrestricted_for(), warehouses=[], owners=[])
    assert not db.scalar(select(row_type.id).where(pred, row_type.approval_id == key))
    assert decide(client, auth, key).status_code == 403
    assert decide(client, reviewer, key).status_code == 200
    assert decide(client, reviewer, key).status_code == 409
    assert not principal_permissions(db, user)
    assert assign(user.code).status_code == 200
    assert assign(user.code).status_code == 200
    assert principal_permissions(db, user) == {"outbound.ship"}
    row = db.scalar(select(ApprovalRequest).where(ApprovalRequest.approval_id == key))
    assert row.status == "consumed" and row.consumed_by == actor and row.decided_by != actor
    assert client.delete(f"/v1/admin/principals/{user.code}/roles/{role}", headers=auth).status_code == 200
    assert assign(user.code).status_code == 409
    assert not principal_permissions(db, user)


def test_stale_subject_and_independent_rejection(db, jobs, scene):
    client, auth, actor, reviewer, user, role = jobs
    url = f"/v1/admin/principals/{user.code}/roles"
    assert client.post(url, headers=auth, json={"role_code": role}).status_code == 409
    key = pending(client, auth, user.code, "grant")
    replace_role_permissions(db, code=role, expected_version=1, permissions={"stock.read", "count.post"})
    db.commit()
    assert decide(client, reviewer, key).status_code == 409
    assert decide(client, reviewer, key, False).status_code == 200
    assert client.post(url, headers=auth, json={"role_code": role}).status_code == 409
    key = pending(client, auth, user.code, "grant")
    assert decide(client, reviewer, key).status_code == 200
    assert client.post(url[:-5] + "scopes", headers=auth,
                       json={"warehouse_ids": [scene["wh"].id]}).status_code == 200
    assert client.post(url, headers=auth, json={"role_code": role}).status_code == 409
    assert not principal_permissions(db, user)


def test_self_expansion_reactivation_and_reset(db, jobs, scene):
    client, auth, actor, reviewer, user, role = jobs
    grant_role(db, code=user.code, role_code=role)
    extra = uniq("reader")
    create_role(db, code=extra, permissions={"stock.read"})
    grant_role(db, code=actor, role_code=extra)
    db.commit()
    assert client.put("/v1/admin/roles/" + extra, headers=auth, json={
        "permissions": ["stock.read", "count.post"], "expected_version": 1}).status_code == 403
    set_role_active(db, code=extra, active=False, expected_version=1)
    db.commit()
    assert client.post(f"/v1/admin/roles/{extra}/state", headers=auth,
                       json={"active": True, "expected_version": 2}).status_code == 403
    assert client.post(f"/v1/admin/principals/{actor}/scopes", headers=auth,
                       json={"owner_ids": [scene["owner"].id]}).status_code == 403
    old = headers_of(db, user.code)
    url = f"/v1/admin/principals/{user.code}/password"
    change = {"password": uniq("replacement")}
    assert client.post(url, headers=auth, json=change).status_code == 409
    assert client.get("/v1/capabilities", headers=old).status_code == 200
    key = pending(client, auth, user.code, "reset")
    assert change["password"] not in client.get("/v1/admin/access-reviews", headers=reviewer).text
    assert decide(client, reviewer, key).status_code == 200
    assert client.post(url, headers=auth, json=change).status_code == 200
    assert client.get("/v1/capabilities", headers=old).status_code == 401


def test_waiting_admin_loses_authority_under_lock(engine, db, jobs):
    from factoryflow.identity import AppPrincipalRole, AppRole
    from factoryflow.services.locks import ADMIN_LOCK_NS, acquire_admin_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, auth, actor, _, user, role = jobs
    target = user.code
    grant = db.scalar(select(AppRole.code).join(AppPrincipalRole)
                      .join(AppPrincipal).where(AppPrincipal.code == actor))
    acquire_admin_lock(db)
    pid = _pid_of(db)
    worker, result = _start(lambda: client.post(f"/v1/admin/principals/{target}/roles",
                            headers=auth, json={"role_code": role}))
    try:
        _wait_for_lock_wait(engine, namespace=ADMIN_LOCK_NS, key=0, holder_pid=pid)
        revoke_role(db, code=actor, role_code=grant)
        db.commit()
    finally:
        db.rollback()
        worker.join(timeout=15)
    assert result.get("result") == "ok" and result["value"].status_code == 403, result
    assert not principal_permissions(db, user)
    assert not db.scalar(select(ApprovalRequest).where(ApprovalRequest.requested_by == actor))


def test_failing_grant_does_not_consume_review(db, jobs, monkeypatch):
    from factoryflow.api import capability_api
    from factoryflow.errors import ConflictError

    client, auth, actor, reviewer, user, role = jobs
    path = f"/v1/admin/principals/{user.code}/roles"

    def apply():
        return client.post(path, headers=auth, json={"role_code": role})

    def fail(*args, **kwargs):
        grant_role(*args, **kwargs)
        raise ConflictError("事后注入失败")

    assert apply().status_code == 409
    key = pending(client, auth, user.code, "grant")
    assert decide(client, reviewer, key).status_code == 200
    with monkeypatch.context() as m:
        m.setattr(capability_api, "grant_role", fail)
        assert apply().status_code == 409
    assert not principal_permissions(db, user)
    assert db.scalar(select(ApprovalRequest.status).where(ApprovalRequest.approval_id == key)) == "approved"
    assert apply().status_code == 200
    assert db.scalar(select(ApprovalRequest.status).where(ApprovalRequest.approval_id == key)) == "consumed"


def test_unscoped_approver_can_manage_profile_but_has_no_business_data(db,scene):
    from factoryflow.identity import set_scopes
    from test_p00051_lifecycle_api import client_for

    client=client_for(db)
    code=uniq("first")
    create_principal(db,code=code,password=PASSWORD)
    rights={"approval.read","approval.decide","masterdata.read"}
    create_role(db,code=code,permissions=rights)
    grant_role(db,code=code,role_code=code)
    db.commit()
    user=headers_of(db,code)
    def profile():
        reply=client.get("/v1/auth/me", headers=user)
        assert reply.status_code==200
        data=reply.json()
        assert data["principal_id"]==code and set(data["permissions"])==rights
        assert not data["global_scope"]
        return data
    def empty():
        data=profile()
        assert all(data[k]==[] for k in ("warehouses","owners","warehouse_ids","owner_ids"))
        assert client.get("/v1/approvals",headers=user).status_code==404
        denied=client.post("/v1/capabilities/CAP-CFG-003",headers=user,json={"payload":{"action":"list","entity":"warehouse"}})
        assert denied.status_code==404
    empty()
    set_scopes(db,code=code,warehouse_ids={scene["wh"].id},owner_ids={scene["owner"].id})
    db.commit()
    assert profile()["warehouse_ids"]==[scene["wh"].id]
    assert client.get("/v1/approvals",headers=user).status_code==200
    set_scopes(db,code=code,warehouse_ids=set(),owner_ids=set())
    db.commit()
    empty()
