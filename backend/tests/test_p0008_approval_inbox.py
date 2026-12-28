import pytest
from sqlalchemy import select
from factoryflow.identity import set_status
from factoryflow.services.overview_service import _approval_visibility
from factoryflow.security.authorization import DataScope
from test_p00051_approval_authorization import _stocked, _scrap_payload
from test_p00051_capability_http_matrix import http, operator, scene


@pytest.fixture
def management_accounts(db, scene):
    # 这些全局账号也能覆盖后续工厂。用例退出时收回本夹具创建的授权。
    principals = []

    def account(client, rights):
        user = operator(db, scene, permissions=rights)
        code = client.get("/v1/auth/me", headers=user).json()["principal_id"]
        principals.append(code)
        return user, code

    try:
        yield account
    finally:
        db.rollback()
        for code in principals:
            set_status(db, code=code, status="disabled")
        db.commit()


def test_management_scope_is_not_an_approval_job(db, scene, management_accounts):
    c = http(db)
    requester = operator(db, scene)
    identity = _stocked(db, c, requester, scene, 4)
    endpoint = "/v1/approvals"
    key = c.post(
        endpoint,
        headers=requester,
        json=dict(capability_id="CAP-RET-004", payload=_scrap_payload(scene, identity)),
    ).json()["approval_id"]
    path = endpoint + "/" + key
    admin = {"admin.identity", "*.global", "masterdata.read"}
    reviewer = {"approval.read", "approval.decide"}
    for rights, visible in [
        (admin, False),
        (admin | {"approval.read"}, False),
        (admin | reviewer, True),
    ]:
        user, code = management_accounts(c, rights)
        row, pred = _approval_visibility(
            db,
            principal=code,
            permissions=rights,
            scope=DataScope.unrestricted_for(),
            warehouses=[],
            owners=[],
        )
        assert (
            bool(db.scalar(select(row.id).where(pred, row.approval_id == key)))
            == visible
        )
        listing = c.get(endpoint, params={"view": "pending", "limit": 1}, headers=user)
        assert listing.status_code == 200
        assert bool(listing.json()["total"]) == visible
        assert c.get(path, headers=user).status_code == (200 if visible else 404)
        assert c.post(path + "/revoke", headers=user).status_code == (
            403 if visible else 404
        )
    assert c.post(path + "/revoke", headers=requester).json()["status"] == "revoked"
    assert c.get(path, headers=user).status_code == 404
