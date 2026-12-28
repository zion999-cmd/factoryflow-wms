"""开仓不能借用其他仓或货主的人员和停用设施。"""

from test_p00051_capability_http_matrix import scene, operator, call, http


def report(db, scene, reader):
    r = call(
        http(db),
        reader,
        "CAP-CFG-005",
        dict(action="check", warehouse_id=scene["wh"].id, owner_id=scene["ox"].id),
    )
    assert r.status_code == 200, r.text
    return {row["code"]: row for row in r.json()["result"]["checks"]}


def test_no_cross_owner_staffing(db, scene):
    reader = operator(db, scene, permissions=["masterdata.read"])
    operator(
        db,
        scene,
        owner=scene["oy"].id,
        permissions=[
            "inbound.receive",
            "inbound.write",
            "inbound.read",
            "task.post",
            "task.execute",
            "task.read",
        ],
    )
    result = report(db, scene, reader)
    assert result["post.receiving"]["status"] == "blocker"
    assert result["post.putaway"]["status"] == "blocker"


def test_roles_must_cover_actual_task(db, scene):
    reader = operator(db, scene, permissions=["masterdata.read"])
    operator(db, scene, permissions=["inbound.write", "task.execute", "task.read"])
    result = report(db, scene, reader)
    assert result["post.receiving"]["status"] == "blocker"
    assert result["post.putaway"]["status"] == "blocker"


def test_retired_resources(db, scene):
    reader = operator(db, scene, permissions=["masterdata.read"])
    scene["dock"].active = False
    scene["product"].active = False
    db.commit()
    result = report(db, scene, reader)
    assert result["flow.receiving"]["status"] == "blocker"
    assert result["flow.shipping"]["status"] == "blocker"
    assert result["masterdata.product"]["status"] == "blocker"


def test_independent_short_receipt_and_restore(db, scene):
    from factoryflow.identity import AppPrincipal
    from sqlalchemy import select

    reader = operator(db, scene, permissions=["masterdata.read"])
    operator(
        db,
        scene,
        permissions=[
            "inbound.read",
            "inbound.receive",
            "approval.read",
            "approval.decide",
            "task.read",
            "task.post",
            "task.execute",
        ],
    )
    rows = report(db, scene, reader)
    assert rows["post.receiving"]["status"] == rows["post.putaway"]["status"] == "pass"
    assert rows["post.approval"]["status"] == "blocker"
    operator(db, scene, permissions=["approval.read", "approval.decide"])
    account = db.scalar(select(AppPrincipal).order_by(AppPrincipal.id.desc()).limit(1))
    rows = report(db, scene, reader)
    assert rows["post.approval"]["status"] == "pass"
    assert account.code not in str(rows)
    account.status = "disabled"
    db.commit()
    assert report(db, scene, reader)["post.approval"]["status"] == "blocker"
    account.status = "active"
    db.commit()
    assert report(db, scene, reader)["post.approval"]["status"] == "pass"


def test_coverage_is_per_owner_per_warehouse(db, scene):
    from factoryflow.domain.models import Warehouse
    from test_p00051_capability_http_matrix import uniq

    reader = operator(
        db, scene, permissions=["masterdata.read"], extra_owners=[scene["oy"].id]
    )
    wh = Warehouse(code=uniq("other"), name="Other")
    db.add(wh)
    db.commit()
    rights = ["inbound.read", "inbound.receive"]
    operator(db, {**scene, "wh": wh}, permissions=rights)
    operator(db, scene, permissions=rights, owner=scene["oy"].id)
    assert report(db, scene, reader)["post.receiving"]["status"] == "blocker"

    def check():
        r = call(
            http(db),
            reader,
            "CAP-CFG-005",
            dict(action="check", warehouse_id=scene["wh"].id),
        )
        return next(
            m for m in r.json()["result"]["checks"] if m["code"] == "post.receiving"
        )

    assert "1/2" in check()["detail"]
    operator(db, scene, permissions=rights)
    assert check()["status"] == "pass" and "2/2" in check()["detail"]


def test_partial_template_never_drops_unmatched_area(db, scene):
    from factoryflow.services.onboarding_service import preview_template
    from factoryflow.security.authorization import DataScope
    import pytest
    from factoryflow.errors import ValidationError

    for codes in [["PICK", "NOT-A-ZONE"], ["PICK", "PICK"], []]:
        with pytest.raises(ValidationError):
            preview_template(
                db,
                scope=DataScope.unrestricted_for(),
                warehouse_id=scene["wh"].id,
                template_code="rack-warehouse",
                area_codes=codes,
            )


def prepared(db, scene):
    from factoryflow.identity import AppPrincipal
    from sqlalchemy import select

    user = operator(
        db,
        scene,
        permissions=[
            "*.global",
            "config.manage",
            "masterdata.write",
            "masterdata.read",
        ],
    )
    person = db.scalar(select(AppPrincipal).order_by(AppPrincipal.id.desc()).limit(1))
    data = dict(
        warehouse_id=scene["wh"].id,
        template_code="rack-warehouse",
        area_codes=["PICK", "STORAGE"],
    )
    c = http(db)
    r = call(c, user, "CAP-CFG-005", dict(action="preview", **data))
    assert r.status_code == 200, r.text
    return (
        c,
        user,
        person.code,
        dict(expected_digest=r.json()["result"]["digest"], **data),
    )


def test_real_template_actor_and_exact_areas(db, scene):
    from factoryflow.audit.models import AuditEvent
    from sqlalchemy import select

    c, user, code, data = prepared(db, scene)
    r = call(c, user, "CAP-CFG-006", data)
    assert r.status_code == 200, r.text
    assert {row["code"] for row in r.json()["result"]["created"]} == {"PICK", "STORAGE"}
    assert call(c, user, "CAP-CFG-006", data).status_code == 409
    rows = db.scalars(
        select(AuditEvent.actor_id).filter_by(
            action="onboarding.template_applied", entity_id=str(scene["wh"].id)
        )
    ).all()
    assert rows == [code]


def test_template_conflict_after_real_lock(engine, db, scene):
    from factoryflow.services.onboarding_service import apply_template
    from factoryflow.security.authorization import DataScope
    from test_p0007_putaway import after_wait
    from factoryflow.domain.masterdata import Zone
    from factoryflow.audit.models import AuditEvent
    from sqlalchemy import select

    c, user, code, data = prepared(db, scene)
    apply_template(db, scope=DataScope.unrestricted_for(), actor=code, **data)
    after_wait(engine, db, lambda: call(c, user, "CAP-CFG-006", data))
    db.expire_all()
    assert sorted(
        db.scalars(
            select(Zone.code)
            .filter_by(warehouse_id=scene["wh"].id)
            .where(Zone.code.in_(data["area_codes"]))
        )
    ) == ["PICK", "STORAGE"]
    assert db.scalars(
        select(AuditEvent.actor_id).filter_by(
            action="onboarding.template_applied", entity_id=str(scene["wh"].id)
        )
    ).all() == [code]
