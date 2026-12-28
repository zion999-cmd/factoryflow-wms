"""截止明细、独立控制数、审批、过账及未结责任接续。"""

from copy import deepcopy
from decimal import Decimal as D
import test_p00051_capability_http_matrix as matrix
from sqlalchemy import select
from factoryflow.approvals import ApprovalRequest
from factoryflow.domain.masterdata import Uom, Lot
from factoryflow.domain.models import StockBalance, StockLedger, Product
from factoryflow.services.opening import PREVIEW, KEY, TRACE, WRITE
from test_p00051_capability_http_matrix import (
    operator,
    http,
    call,
    approve_via_http,
    uniq,
)

RIGHTS = (
    *WRITE,
    "approval.read",
    "count.write",
    "outbound.read",
    "outbound.allocate",
    "outbound.reserve",
)


scene = matrix.scene


def setup(db, scene):
    unit = db.scalar(select(Uom).where(Uom.code == "EA"))
    if not unit:
        db.add(Uom(code="EA", name="件"))
    p = scene["product"]
    row = dict(
        line="1",
        sku=p.sku,
        location=scene["bin"].code,
        uom="EA",
        qty="12",
        held="2",
        reserved="0",
        hu="",
        lot=uniq("LOT"),
        expiry="2099-08-15",
        serial="",
        quality="AVAILABLE",
        quality_ref="QA-1",
        reason="核查",
        responsible="甲班",
        freeze_ref="F01",
        order_no="",
        order_line="",
    )
    data = dict(
        warehouse_id=scene["wh"].id,
        owner_id=scene["ox"].id,
        warehouse=scene["wh"].code,
        owner=scene["ox"].code,
        cutoff="2025-12-01T10:30:00+08:00",
        source="旧账",
        snapshot=uniq("snap"),
        stop_proof="旧账截止1",
        restore_proof="恢复演练2",
        handover="交接单3",
        other_open=0,
        rows=[row],
        controls=[{k: row[k] for k in ("sku", "uom", "qty", "held", "reserved")}],
    )
    db.commit()
    return http(db), operator(db, scene, permissions=RIGHTS), data


def ok(r):
    assert r.status_code == 200, r.text[:500]
    return r.json()["result"]


def prepare(db, scene, c, user, data):
    digest = ok(call(c, user, PREVIEW, data))["digest"]
    plan = dict(data, digest=digest)
    grant = approve_via_http(db, c, scene, user, KEY, plan)[0]
    return plan, grant


def execute(c, user, plan, grant, ref=None):
    return c.post(
        "/v1/capabilities/" + KEY,
        headers=user,
        json=dict(
            command_ref=ref or uniq("open"),
            approval_token=grant,
            payload=dict(plan, observed="最终停写核对"),
        ),
    )


def query(c, user, data):
    return call(
        c,
        user,
        TRACE,
        dict(warehouse_id=data["warehouse_id"], owner_id=data["owner_id"]),
    )


def ledger(db, data):
    db.expire_all()
    return db.scalars(
        select(StockLedger).filter_by(warehouse_id=data["warehouse_id"])
    ).all()


def test_cutoff(db, scene):
    c, user, data = setup(db, scene)
    plan, grant = prepare(db, scene, c, user, data)
    assert not ledger(db, data)
    assert not db.scalar(select(Lot.id).filter_by(product_id=scene["product"].id))
    assert not ok(query(c, user, data))["posted"]
    ref = uniq("open")
    result = ok(execute(c, user, plan, grant, ref))
    assert result["count"] == 1
    assert ok(execute(c, user, plan, grant, ref)) == result
    (line,) = ledger(db, data)
    assert (
        line.qty_change == 12
        and line.movement_type == "opening"
        and line.received_at is None
    )
    balance = db.scalar(select(StockBalance).filter_by(identity_id=line.identity_id))
    assert balance.held == 2 and not balance.reserved
    receipt = ok(query(c, user, data))["receipt"]
    assert receipt["rows"] == data["rows"]
    assert (
        receipt["operator"] != receipt["approved_by"]
        and receipt["ledger"][0]["ledger_id"] == line.id
    )
    assert call(c, user, PREVIEW, dict(data, snapshot="替换凭证")).status_code == 409


def with_order(db, scene, c, user, data):
    code = uniq("sale")
    ok(
        call(
            c,
            user,
            "CAP-OUT-001",
            dict(
                warehouse_id=data["warehouse_id"],
                owner_id=data["owner_id"],
                order_no=code,
                lines=[dict(product_id=scene["product"].id, qty="4")],
            ),
        )
    )
    data["rows"][0].update(order_no=code, order_line="1", reserved="4")
    data["controls"][0]["reserved"] = "4"
    return code


def test_carry_and_cancel(db, scene):
    from factoryflow.domain.outbound import OutboundOrder
    from factoryflow.services.outbound_service import cancel_outbound_order

    c, user, data = setup(db, scene)
    code = with_order(db, scene, c, operator(db, scene), data)
    assert (
        call(c, operator(db, scene, permissions=WRITE), PREVIEW, data).status_code
        == 403
    )
    plan, grant = prepare(db, scene, c, user, data)
    ok(execute(c, user, plan, grant))
    (line,) = ledger(db, data)
    balance = db.scalar(select(StockBalance).filter_by(identity_id=line.identity_id))
    assert (balance.on_hand, balance.held, balance.reserved) == (12, 2, 4)
    order = db.scalar(select(OutboundOrder).filter_by(order_no=code))
    assert order.state == "allocated"
    from factoryflow.domain.outbound import OutboundAllocation

    allocation = db.scalar(
        select(OutboundAllocation).filter_by(identity_id=line.identity_id)
    )
    assert allocation.state == "reserved" and allocation.reservation_group_id
    cancel_outbound_order(db, order_id=order.id, actor="sales", reason="客户撤销")
    db.commit()
    db.refresh(balance)
    assert (balance.on_hand, balance.held, balance.reserved) == (12, 2, 0)
    assert ok(query(c, user, data))["receipt"]["controls"][0]["reserved"] == "4"


def test_carry_rollback(db, scene):
    from factoryflow.domain.outbound import OutboundOrder

    c, user, data = setup(db, scene)
    code = with_order(db, scene, c, operator(db, scene), data)
    row = data["rows"][0]
    data["rows"].append(
        dict(
            row,
            line="2",
            location=scene["bin2"].code,
            reserved="0",
            order_no="",
            order_line="",
            held="0",
            reason="",
            responsible="",
            freeze_ref="",
            expiry="2098-02-01",
            lot=uniq("FIRST"),
        )
    )
    data["controls"][0]["qty"] = "24"
    plan, grant = prepare(db, scene, c, user, data)
    r = execute(c, user, plan, grant)
    assert r.status_code == 409, r.text[:300]
    assert not ledger(db, data)
    assert not db.scalar(
        select(StockBalance).filter_by(warehouse_id=data["warehouse_id"])
    )
    assert not db.scalar(select(Lot.id).filter_by(product_id=scene["product"].id))
    assert db.scalar(select(OutboundOrder).filter_by(order_no=code)).state == "open"
    assert (
        db.scalar(select(ApprovalRequest.status).filter_by(approval_id=grant))
        == "approved"
    )


def container(db, scene, data, limit):
    from factoryflow.domain.hu import HuType
    from factoryflow.services.hu_service import create_hu

    kind = uniq("drum")[:25]
    db.add(HuType(code=kind, name="桶", max_weight_kg=limit, tare_weight_kg=1))
    scene["product"].unit_net_weight_kg = D("1.2")
    db.flush()
    hu = create_hu(
        db,
        code=uniq("HU"),
        hu_type=kind,
        owner_id=data["owner_id"],
        warehouse_id=data["warehouse_id"],
    )
    data["rows"][0]["hu"] = hu.code
    db.commit()
    return hu


def test_hu_serial_and_quarantine(db, scene):
    from factoryflow.services.inventory_service import available

    c, user, data = setup(db, scene)
    hu = container(db, scene, data, 25)
    serial = Product(
        sku=uniq("ST"),
        name="备件",
        owner_id=data["owner_id"],
        uom="EA",
        serial_controlled=True,
    )
    db.add(serial)
    db.commit()
    data["rows"].append(
        dict(
            data["rows"][0],
            sku=serial.sku,
            qty="1",
            line="2",
            lot="",
            expiry="",
            serial=uniq("SN"),
            hu="",
            quality="QUARANTINE",
            location=scene["bin2"].code,
            held="0",
            reason="",
            responsible="",
            freeze_ref="",
        )
    )
    data["controls"].append(
        dict(sku=serial.sku, qty="1", held="0", reserved="0", uom="EA")
    )
    plan, grant = prepare(db, scene, c, user, data)
    ok(execute(c, user, plan, grant))
    lines = {r.task_ref: r for r in ledger(db, data)}
    assert hu.status == "loading"
    assert lines["1"].hu_id == hu.id and hu.location_id == scene["bin"].id
    assert not available(
        db, identity_id=lines["2"].identity_id, location_id=lines["2"].location_id
    ).allocatable


def test_overweight_rollback(db, scene):
    c, user, data = setup(db, scene)
    hu = container(db, scene, data, 10)
    plan, grant = prepare(db, scene, c, user, data)
    r = execute(c, user, plan, grant)
    assert r.status_code == 422, r.text[:300]
    assert not ledger(db, data)
    assert hu.location_id is None and not db.scalar(
        select(Lot.id).filter_by(product_id=scene["product"].id)
    )


def test_bad_imports(db, scene):
    c, user, data = setup(db, scene)
    for changes in [
        dict(qty="11"),
        dict(held="0"),
        dict(freeze_ref=""),
        dict(order_no="wrong"),
        dict(expiry="2020-01-01"),
        dict(expiry="bad"),
        dict(lot=""),
        dict(quality_ref=" "),
        dict(hu="not-mine"),
        dict(serial="wrong"),
        dict(location=scene["dock"].code),
        dict(sku="bad"),
    ]:
        r = call(c, user, PREVIEW, dict(data, rows=[dict(data["rows"][0], **changes)]))
        assert r.status_code == 422, (changes, r.text[:200])
    assert call(c, user, PREVIEW, dict(data, other_open=1)).status_code == 400
    duplicate = deepcopy(data)
    duplicate["rows"].append(dict(data["rows"][0], location=scene["bin2"].code))
    duplicate["controls"][0].update(qty="24", held="4")
    assert call(c, user, PREVIEW, duplicate).status_code == 422
    for changes in [
        dict(cutoff="2099-01-01T01:01:01+08:00"),
        dict(cutoff="2025-02-28"),
        dict(restore_proof=" "),
    ]:
        assert call(c, user, PREVIEW, dict(data, **changes)).status_code == 422
    assert not ledger(db, data)


def test_stale(db, scene):
    c, user, data = setup(db, scene)
    plan, grant = prepare(db, scene, c, user, data)
    scene["bin"].version += 1
    db.commit()
    assert execute(c, user, plan, grant).status_code == 409
    assert not ledger(db, data)


def test_two_approved_cutoffs_serialize(engine, db, scene, monkeypatch):
    from factoryflow.services import opening
    from test_p0007_review_concurrency import _start, _pid_of
    import threading
    from time import monotonic
    from sqlalchemy import text

    c, auth, data = setup(db, scene)
    undo, one = prepare(db, scene, c, auth, data)
    another, two = prepare(db, scene, c, auth, dict(data, snapshot=uniq("another")))
    entered, release = threading.Event(), threading.Event()
    holder = []
    original = opening.post

    def pause(session, **kwargs):
        result = original(session, **kwargs)
        holder.append(_pid_of(session))
        entered.set()
        assert release.wait(30)
        return result

    monkeypatch.setattr(opening, "post", pause)
    worker, first = _start(lambda: execute(c, auth, undo, one))
    try:
        assert entered.wait(15), first
        other, second = _start(lambda: execute(http(db), auth, another, two))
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
    assert len(holder) == 1 and len(ledger(db, data)) == 1
    assert (
        db.scalar(select(ApprovalRequest.status).filter_by(approval_id=two))
        == "approved"
    )


def test_scope_approval_and_replay(db, scene):
    from factoryflow.identity import (
        AppRole,
        AppPrincipalRole,
        AppPrincipal,
        replace_role_permissions,
    )

    c, user, data = setup(db, scene)
    outside = operator(db, scene, owner=scene["oy"].id, permissions=RIGHTS)
    limited = operator(db, scene, permissions=WRITE)
    assert call(c, outside, PREVIEW, data).status_code == 404
    plan, grant = prepare(db, scene, c, user, data)
    assert (
        c.post(
            "/v1/approvals",
            headers=limited,
            json={"capability_id": KEY, "payload": plan},
        ).status_code
        == 403
    )
    assert (
        c.post(
            "/v1/approvals",
            headers=user,
            json={"capability_id": KEY, "payload": dict(plan, observed="提前签核")},
        ).status_code
        == 422
    )
    r = execute(c, user, dict(plan, stop_proof="换证"), grant)
    assert r.status_code == 400 and r.headers["x-error-code"] == "APPROVAL_INVALID"
    assert not ledger(db, data)
    ref = uniq("R")
    ok(execute(c, user, plan, grant, ref))
    assert query(c, outside, data).status_code == 404
    actor = ledger(db, data)[0].actor
    app = db.scalar(
        select(AppRole)
        .join(AppPrincipalRole)
        .join(AppPrincipal)
        .where(AppPrincipal.code == actor)
    )
    replace_role_permissions(
        db,
        code=app.code,
        permissions=set(RIGHTS) - {"count.write"},
        expected_version=app.version,
    )
    db.commit()
    assert execute(c, user, plan, grant, ref).status_code == 403
    assert len(ledger(db, data)) == 1


def test_unknown_history_before_cutover_and_age(db, scene):
    from types import SimpleNamespace
    from datetime import timedelta
    from factoryflow.security.authorization import DataScope
    from factoryflow.services import stock_history, integration_business

    c, user, data = setup(db, scene)
    plan, grant = prepare(db, scene, c, user, data)
    ok(execute(c, user, plan, grant))
    (line,) = ledger(db, data)
    scope = DataScope.unrestricted_for()
    params = dict(warehouse_id=data["warehouse_id"], owner_id=data["owner_id"])
    route = SimpleNamespace(**params)

    def compare(at):
        claim = dict(
            line_ref="1",
            lot=line.batch,
            material=scene["product"].sku,
            unit=line.uom,
            quality="AVAILABLE",
            bucket="warehouse",
            on_hand="0",
        )
        return integration_business.compare(
            db, route, dict(as_of=at.isoformat(), lines=[claim])
        )["lines"][0]

    before = line.at - timedelta(seconds=1)
    assert compare(before)["state"] == "unknown"
    assert D(compare(line.at)["actual_qty"]) == 12
    for view in ["sku", "position"]:
        (row,) = stock_history.query(
            db, scope, dict(params, view=view, since=before.isoformat())
        )["rows"]
        assert row["opening"] is None
        assert (
            D(row["initial"]) == 12
            and D(row["incoming"]) == 0
            and D(row["closing"]) == 12
        )
        if view == "sku":
            assert row["age_new"] is row["age_middle"] is row["age_old"] is None
            assert row["turns"] is None
        (later,) = stock_history.query(
            db,
            scope,
            dict(
                params,
                view=view,
                since=(line.at + timedelta(microseconds=1)).isoformat(),
            ),
        )["rows"]
        assert D(later["opening"]) == 12 and D(later["initial"]) == 0


def test_weighted_drum_cutoff(db, scene):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.services.inventory_service import available

    c, user, data = setup(db, scene)
    kg = db.scalar(select(Uom).where(Uom.code == "KG"))
    if not kg:
        db.add(Uom(code="KG", name="千克", decimals_allowed=True))
    p = scene["product"]
    p.decimals_allowed = True
    p.batch_tracked = True
    p.uom = "KG"
    hu = container(db, scene, data, 220)
    p.unit_net_weight_kg = D("1")
    db.commit()
    for r in (data["controls"][0], data["rows"][0]):
        r.update(uom="KG", qty="200.0000", held="0.1250")
    plan, grant = prepare(db, scene, c, user, data)
    ok(execute(c, user, plan, grant))
    (line,) = ledger(db, data)
    item = db.get(InventoryIdentity, line.identity_id)
    assert item.hu_id == hu.id and item.uom == "KG" and hu.status == "loading"
    assert available(
        db, location_id=line.location_id, identity_id=line.identity_id
    ).allocatable == D("199.875")
    assert str(db.get(Lot, item.lot_id).expiry_date) == "2099-08-15"


def test_approval_rejects_container_config_change(db, scene):
    from factoryflow.services.equipment_service import hu_type_of

    c, user, data = setup(db, scene)
    hu = container(db, scene, data, 40)
    plan, grant = prepare(db, scene, c, user, data)
    kind = hu_type_of(db, hu)
    kind.version += 1
    db.commit()
    assert execute(c, user, plan, grant).status_code == 409
    assert not ledger(db, data)
    assert hu.location_id is None and hu.status == "empty"
