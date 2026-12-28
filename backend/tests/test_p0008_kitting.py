"""真实采购和上架、独立审批，按原组合核对拆回和损耗。"""

import pytest
from sqlalchemy import select, func
from factoryflow.approvals import ApprovalRequest
from factoryflow.domain.models import StockBalance, Product, StockLedger, PostingCommand
from factoryflow.services import inventory_service
from factoryflow.services.kitting import KEY
from test_p00051_capability_http_matrix import (
    approve_via_http,
    call,
    http,
    operator,
    scene,
    uniq,
)
from test_p00051_http_outbound import _stocked


def setup_kit(db, scene, *, tracked=False):
    c = http(db)
    receiver = operator(db, scene)
    auth = operator(
        db,
        scene,
        permissions=["kit.execute", "masterdata.read", "stock.read", "approval.read"],
    )
    first = scene["product"]
    second = Product(sku=uniq("P"), name="配件", owner_id=scene["ox"].id, uom="EA")
    product = Product(
        sku=uniq("SET"),
        name="套装",
        owner_id=scene["ox"].id,
        batch_tracked=True,
        uom="EA",
    )
    db.add_all([second, product])
    db.commit()

    def entry(p, l, qty):
        return dict(
            sku=p.sku,
            uom=p.uom,
            version=p.version,
            qty=str(qty),
            location_id=l.id,
            location=l.code,
        )

    parts = []
    for p, q in ((first, 6), (second, 3)):
        lot_code = ""
        if tracked and p is first:
            from test_p0007_shelf_life import stocked

            _, _, batch, item = stocked(db, scene)
            lot_code = batch.code
        else:
            item = _stocked(db, c, receiver, dict(scene, product=p), 10)
        parts.append(
            dict(entry(p, scene["bin"], q), identity_id=item.id, lot=lot_code, loss="0")
        )
    plan = dict(
        warehouse_id=scene["wh"].id,
        owner_id=scene["ox"].id,
        action="assemble",
        basis="组合单 A1",
        kit=dict(
            entry(product, scene["bin2"], 3), lot=uniq("LOT"), product_id=product.id
        ),
        components=parts,
    )
    return c, auth, plan


def approve(db, c, scene, auth, data):
    return approve_via_http(db, c, scene, auth, KEY, data)[0]


def execute(c, auth, data, grant, ref=None, observed="按单完成并核实"):
    return c.post(
        "/v1/capabilities/" + KEY,
        headers=auth,
        json=dict(
            command_ref=ref or uniq("kit"),
            approval_token=grant,
            payload=dict(data, observed=observed),
        ),
    )


def balances(db, data):
    db.expire_all()
    return [
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0))
            .join(Product)
            .where(Product.sku == r["sku"])
        )
        for r in [*data["components"], data["kit"]]
    ]


def done(c, auth, data, grant, ref=None):
    response = execute(c, auth, data, grant, ref)
    assert response.status_code == 200, response.text
    return response.json()["result"]["posting_id"]


def reverse(plan, key, loss=0):
    return dict(
        plan,
        action="disassemble" if loss else "reverse",
        kit=dict(plan["kit"], source=key),
        components=[dict(plan["components"][0], loss=str(loss)), plan["components"][1]],
        basis="核对拆回，缺损件按实记录",
    )


@pytest.mark.parametrize("loss", [0, 1])
def test_complete_kit(db, scene, loss):
    c, auth, data = setup_kit(db, scene)
    grant = approve(db, c, scene, auth, data)
    assert balances(db, data) == [10, 10, 0]
    assert execute(c, auth, data, grant, observed=" ").status_code == 422
    ref = uniq("build")
    key = done(c, auth, data, grant, ref)
    assert execute(c, auth, data, grant, ref).json()["replayed"]
    assert balances(db, data) == [4, 7, 3]
    undo = reverse(data, key, loss)
    returned = done(c, auth, undo, approve(db, c, scene, auth, undo))
    assert balances(db, data) == [10 - loss, 10, 0]
    assert db.get(PostingCommand, returned).compensates_command_id == (
        None if loss else key
    )
    assert (
        c.post(
            "/v1/approvals", headers=auth, json=dict(capability_id=KEY, payload=undo)
        ).status_code
        == 409
    )
    query = {k: data[k] for k in ("warehouse_id", "owner_id")}
    response = call(c, auth, "CAP-KIT-001", dict(query, lot=data["kit"]["lot"]))
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["total"] == 2 and result["rows"][1]["returned"]
    assert result["rows"][0]["plan"] == undo
    assert not inventory_service.invariant_violations(
        db, warehouse_id=data["warehouse_id"]
    )


def test_failed_conversion_preserves_stock_lot_and_grant(db, scene, monkeypatch):
    from factoryflow.services import kitting
    from factoryflow.domain.masterdata import Lot
    from factoryflow.errors import ConflictError

    c, auth, data = setup_kit(db, scene)
    grant = approve(db, c, scene, auth, data)
    ref = uniq("retry")

    def refuse(*args, **kwargs):
        raise ConflictError("核对末步回滚")

    with monkeypatch.context() as patch:
        patch.setattr(kitting, "record_audit", refuse)
        assert execute(c, auth, data, grant, ref).status_code == 409
    assert balances(db, data) == [10, 10, 0]
    assert (
        db.scalar(select(ApprovalRequest.status).filter_by(approval_id=grant))
        == "approved"
    )
    assert not db.scalar(select(Lot.id).filter_by(code=data["kit"]["lot"]))
    assert not db.scalar(
        select(StockLedger.id).filter_by(
            movement_type="kit_assemble", warehouse_id=data["warehouse_id"]
        )
    )
    assert done(c, auth, data, grant, ref)
    assert balances(db, data) == [4, 7, 3]


def test_no_guessing_or_unsafe_authority(db, scene):
    c, auth, data = setup_kit(db, scene)
    outside = operator(db, scene, owner=scene["oy"].id)
    proposal = dict(capability_id=KEY, payload=data)
    assert c.post("/v1/approvals", headers=outside, json=proposal).status_code == 404
    assert (
        c.post(
            "/v1/approvals",
            headers=auth,
            json=dict(proposal, payload=dict(data, observed="提前代签")),
        ).status_code
        == 422
    )
    grant = approve(db, c, scene, auth, data)
    changed = execute(c, auth, dict(data, basis="改换依据"), grant)
    assert (
        changed.status_code == 400
        and changed.headers["x-error-code"] == "APPROVAL_INVALID"
    )
    assert balances(db, data) == [10, 10, 0]
    scene["product"].version += 1
    db.commit()
    assert execute(c, auth, data, grant).status_code == 409
    assert balances(db, data) == [10, 10, 0]


def test_competing_dismantle_one_real_return(engine, db, scene, monkeypatch):
    from factoryflow.services import kitting
    from test_p0007_review_concurrency import _start, _pid_of
    import threading
    from time import monotonic
    from sqlalchemy import text

    c, auth, data = setup_kit(db, scene)
    undo = reverse(data, done(c, auth, data, approve(db, c, scene, auth, data)))
    one, two = [approve(db, c, scene, auth, undo) for _ in range(2)]
    entered, release = threading.Event(), threading.Event()
    holder = []
    original = kitting.post

    def pause(session, **kwargs):
        result = original(session, **kwargs)
        holder.append(_pid_of(session))
        entered.set()
        assert release.wait(30)
        return result

    monkeypatch.setattr(kitting, "post", pause)
    worker, first = _start(lambda: execute(c, auth, undo, one))
    try:
        assert entered.wait(15), first
        other, second = _start(lambda: execute(http(db), auth, undo, two))
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(
                text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() and wait_event_type='Lock' and :holder=any(pg_blocking_pids(pid)))"
                ),
                dict(holder=holder[0]),
            ):
                observer.rollback()
                assert monotonic() < deadline, second
    finally:
        release.set()
    for thread, res, code in [(worker, first, 200), (other, second, 409)]:
        thread.join(timeout=20)
        assert res.get("result") == "ok", res
        assert res["value"].status_code == code, res["value"].text
    assert len(holder) == 1 and balances(db, data) == [10, 10, 0]
    assert (
        db.scalar(select(ApprovalRequest.status).filter_by(approval_id=two))
        == "approved"
    )


def test_quarantine_and_original_composition(db, scene):
    c, auth, data = setup_kit(db, scene)
    product = db.get(Product, data["kit"]["product_id"])
    product.inspection_required = True
    db.commit()
    key = done(c, auth, data, approve(db, c, scene, auth, data))
    undo = reverse(data, key)
    for change in [
        undo,
        dict(
            undo,
            components=[dict(undo["components"][0], qty="8"), undo["components"][1]],
        ),
    ]:
        r = c.post(
            "/v1/approvals", headers=auth, json=dict(capability_id=KEY, payload=change)
        )
        assert r.status_code == 409
    row = db.scalar(select(StockBalance).filter_by(product_id=product.id))
    assert (
        inventory_service.available(
            db, location_id=row.location_id, identity_id=row.identity_id
        ).allocatable
        == 0
    )
    assert balances(db, data) == [4, 7, 3]


def test_new_review_after_master_revision_preserves_historical_versions(db, scene):
    c, auth, data = setup_kit(db, scene)
    key = done(c, auth, data, approve(db, c, scene, auth, data))
    old = reverse(data, key)
    grant = approve(db, c, scene, auth, old)
    scene["product"].version += 1
    db.commit()
    assert execute(c, auth, old, grant).status_code == 409
    query = {k: data[k] for k in ("warehouse_id", "owner_id")}
    response = call(c, auth, "CAP-KIT-001", query)
    assert response.status_code == 200, response.text
    (row,) = response.json()["result"]["rows"]
    assert row["plan"] == data
    fresh = reverse(row["current"], key)
    assert fresh["components"][0]["version"] == scene["product"].version
    done(c, auth, fresh, approve(db, c, scene, auth, fresh))
    assert balances(db, data) == [10, 10, 0]


def test_capacity_change_after_approval_and_aggregate_return(db, scene):
    c, auth, data = setup_kit(db, scene)
    key = done(c, auth, data, approve(db, c, scene, auth, data))
    undo = reverse(data, key)
    grant = approve(db, c, scene, auth, undo)
    scene["bin"].capacity = 18
    scene["bin"].capacity_uom = "EA"
    db.commit()
    response = execute(c, auth, undo, grant)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PLACEMENT_VIOLATION"
    assert balances(db, data) == [4, 7, 3]
    assert (
        db.scalar(select(ApprovalRequest.status).filter_by(approval_id=grant))
        == "approved"
    )


def test_original_lot_recovered_and_expiry_cannot_be_extended(db, scene):
    from factoryflow.domain.masterdata import Lot

    c, auth, plan = setup_kit(db, scene, tracked=True)
    key = done(c, auth, plan, approve(db, c, scene, auth, plan))
    child = plan["components"][0]

    def expiry(row):
        return db.scalar(select(Lot.expiry_date).filter_by(code=row["lot"]))

    assert expiry(child) and expiry(child) == expiry(plan["kit"])
    undo = reverse(plan, key, loss=2)
    done(c, auth, undo, approve(db, c, scene, auth, undo))
    assert (
        db.scalar(
            select(StockBalance.on_hand).filter_by(
                location_id=child["location_id"], identity_id=child["identity_id"]
            )
        )
        == 8
    )
    result = call(
        c,
        auth,
        "CAP-KIT-001",
        dict(
            warehouse_id=plan["warehouse_id"],
            owner_id=plan["owner_id"],
            lot=child["lot"],
        ),
    ).json()["result"]
    assert result["total"] == 2
    assert result["rows"][1]["plan"] == plan
    assert result["rows"][0]["plan"] == undo
