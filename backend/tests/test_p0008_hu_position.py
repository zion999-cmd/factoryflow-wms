"""嵌套、实物换装和位置守恒。"""

from sqlalchemy import select, func
from factoryflow.domain.models import InventoryIdentity, StockBalance, StockLedger
from factoryflow.domain.hu import HandlingUnit, HuRelation
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq  # noqa: F401
from test_p0007_document_review import ok
from test_p00051_http_outbound import _stocked

CAP = "CAP-WEB-016"


def test_nest_proves_one_position_and_departs_without_stock_change(db, scene):  # noqa: F811
    c, u = http(db), operator(db, scene, extra_owners=[scene["oy"].id])
    item = _stocked(db, c, u, scene, 6)
    area = dict(owner_id=scene["ox"].id, warehouse_id=scene["wh"].id)

    def box(typ, **extra):
        body = dict(area, action="create", code=uniq("box"), hu_type=typ, **extra)
        return db.get(HandlingUnit, ok(c, u, CAP, body)["hu_id"])

    child, parent = box("carton"), box("pallet")
    loc = scene["bin"].id
    ok(
        c,
        u,
        CAP,
        dict(
            action="load",
            hu_id=child.id,
            identity_id=item.id,
            location_id=loc,
            qty="4",
            command_ref=uniq("ld"),
        ),
    )
    before = db.scalar(select(func.count(StockLedger.id)))

    def nest(p):
        return dict(
            action="nest", hu_id=child.id, parent_hu_id=p.id, command_ref=uniq("nest")
        )

    ok(c, u, CAP, nest(parent))
    db.expire_all()
    assert child.location_id == parent.location_id == loc
    assert child.parent_hu_id == parent.id and parent.status == "loading"
    import pytest
    from factoryflow.errors import ConflictError
    from factoryflow.domain.posting import move

    k = db.scalars(select(InventoryIdentity.id).filter_by(hu_id=child.id)).one()
    with pytest.raises(ConflictError, match="嵌套容器"):
        move(
            db,
            command_ref=uniq("child"),
            from_location_id=loc,
            to_location_id=scene["bin2"].id,
            product_id=item.product_id,
            qty="4",
            uom="EA",
            identity_id=k,
            hu_id=child.id,
            owner_id=item.owner_id,
        )
        db.commit()
    db.rollback()
    assert (
        child.location_id == loc
        and db.scalar(select(func.count(StockLedger.id))) == before
    )
    assert call(c, u, CAP, nest(box("pallet"))).status_code == 409
    ok(c, u, CAP, dict(action="unnest", hu_id=child.id, command_ref=uniq("out")))
    db.expire_all()
    assert child.parent_hu_id is None and parent.status == "empty"
    assert child.location_id == parent.location_id == loc
    wrong = box("pallet", owner_id=scene["oy"].id)
    denied = call(c, u, CAP, nest(wrong))
    assert denied.status_code == 409
    assert denied.json()["error"] == {
        "code": "CONFLICT",
        "message": "请使用同一货主的容器。",
        "retryable": False,
    }
    db.expire_all()
    assert child.parent_hu_id is None and wrong.status == "empty"
    assert db.scalar(select(func.count(StockLedger.id))) == before
    other = box("pallet")
    other.location_id = scene["bin2"].id
    db.commit()
    assert call(c, u, CAP, nest(other)).status_code == 409
    db.expire_all()
    assert (
        not child.parent_hu_id
        and child.location_id == loc
        and other.location_id == scene["bin2"].id
    )
    assert db.scalar(select(func.count(StockLedger.id))) == before
    assert (
        db.scalar(
            select(func.count(HuRelation.id)).filter_by(
                from_hu_id=child.id, kind="nest"
            )
        )
        == 1
    )


def test_actual_repack_state_and_identity_binding(db, scene):  # noqa: F811
    c, u = http(db), operator(db, scene)
    item = _stocked(db, c, u, scene, 6)
    loc = scene["bin"].id

    def box():
        k = ok(
            c,
            u,
            CAP,
            dict(
                action="create",
                code=uniq("HU"),
                owner_id=scene["ox"].id,
                warehouse_id=scene["wh"].id,
            ),
        )
        return db.get(HandlingUnit, k["hu_id"])

    a, b, other = box(), box(), box()
    ok(
        c,
        u,
        CAP,
        dict(
            action="load",
            location_id=loc,
            identity_id=item.id,
            hu_id=a.id,
            qty="4",
            command_ref=uniq("load"),
        ),
    )
    key = db.scalars(select(InventoryIdentity.id).filter_by(hu_id=a.id)).one()
    cmd = dict(
        action="repack",
        hu_id=a.id,
        to_hu_id=b.id,
        identity_id=key,
        qty="4",
        command_ref=uniq("split"),
    )
    ok(c, u, CAP, cmd)
    db.expire_all()
    assert (a.status, b.status, b.location_id) == ("empty", "loading", loc)
    key = db.scalars(select(InventoryIdentity.id).filter_by(hu_id=b.id)).one()
    before = db.scalar(select(func.count(StockLedger.id)))
    assert (
        call(
            c,
            u,
            CAP,
            dict(cmd, to_hu_id=other.id, identity_id=key, command_ref=uniq("wrong")),
        ).status_code
        == 409
    )
    assert db.scalar(select(func.count(StockLedger.id))) == before
    assert (
        db.scalar(
            select(StockBalance.on_hand).filter_by(location_id=loc, identity_id=key)
        )
        == 4
    )


def test_nest_after_warehouse_wait(db, engine, scene):  # noqa: F811
    from test_p0007_putaway import after_wait
    from factoryflow.services.locks import acquire_scope_lock
    from test_p00053_physical_limits import _hu

    c, u = http(db), operator(db, scene)
    child = _hu(db, scene, hu_type="carton", qty=3)
    pallet = _hu(db, scene, qty=0)
    key = dict(
        action="nest", hu_id=child.id, parent_hu_id=pallet.id, command_ref=uniq("nest")
    )
    acquire_scope_lock(db, scene["wh"].id)
    pallet.location_id = scene["bin2"].id
    db.flush()
    after_wait(engine, db, lambda: call(c, u, CAP, key))
    db.expire_all()
    assert child.parent_hu_id is None and child.location_id == scene["bin"].id
    assert pallet.location_id == scene["bin2"].id
    assert not db.scalar(
        select(HuRelation.id).filter_by(from_hu_id=child.id, kind="nest")
    )
