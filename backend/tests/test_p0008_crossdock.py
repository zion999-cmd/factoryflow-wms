"""真实采购收货、越库预占、拣配发运及剩余上架。"""

from decimal import Decimal as D

import pytest
from sqlalchemy import select

from factoryflow.domain.models import StockBalance
from factoryflow.domain.outbound import OutboundAllocation, StagingBinding
from factoryflow.services import outbound_service
from test_p00051_capability_http_matrix import call, operator, scene, uniq
from test_p00051_http_outbound import _stage
from test_p0007_packing import draft, open_box, pack
from test_p0007_putaway import claim, confirm, queue, stock
from test_p0007_receipt import start, accept, detail, ok

OPTIONS, BIND, RELEASE = "CAP-XD-001", "CAP-XD-002", "CAP-XD-003"


def setup_dock(db, scene, qty=10, hu=None):
    c, auth, _, receipt = start(db, scene)
    if hu is None:
        accept(c, auth, receipt, qty)
    else:
        ok(
            c,
            auth,
            "CAP-IN-008",
            dict(
                receipt_id=receipt,
                line_no=1,
                qty=str(qty),
                command_ref=uniq("rcv"),
                hu_allocations=[dict(hu_id=hu.id, qty=str(qty))],
            ),
        )
    stage = _stage(db, scene)
    base = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)
    order = ok(
        c,
        auth,
        "CAP-OUT-001",
        dict(
            base,
            order_no=uniq("XD"),
            staging_location_id=stage.id,
            lines=[{"product_id": scene["product"].id, "qty": "6"}],
        ),
    )["order_id"]
    (row,) = queue(db, receipt)
    return (
        c,
        auth,
        receipt,
        dict(
            base,
            order_id=order,
            line_no=1,
            demand_id=row.id,
            identity_id=row.identity_id,
            staging_location_id=stage.id,
            qty="6",
        ),
    )


def send(c, auth, data, ref=None, key=BIND):
    return c.post(
        "/v1/capabilities/" + key,
        headers=auth,
        json={"payload": data, "command_ref": ref or uniq("XD")},
    )


def bound(c, auth, data, ref=None):
    res = send(c, auth, data, ref)
    assert res.status_code == 200, res.text
    return res.json()["result"]["allocation_id"]


def release(data, allocation):
    return {k: data[k] for k in ("warehouse_id", "owner_id", "order_id")} | {
        "allocation_id": allocation,
        "reason": "核实尚未搬运",
    }


def picked(c, auth, data, qty):
    task = ok(
        c,
        auth,
        "CAP-WEB-014",
        {k: data[k] for k in ("order_id", "staging_location_id")},
    )["task_id"]
    ok(
        c,
        auth,
        "CAP-OUT-004",
        dict(
            task_id=task,
            line_no=1,
            qty=str(qty),
            evidence=[{"kind": "manual", "value": "已核对实物和目的暂存位"}],
        ),
    )
    ok(c, auth, "CAP-OUT-004", dict(task_id=task))


def progress(c, auth, receipt):
    return {k: D(v) for k, v in detail(c, auth, receipt)["lines"][0]["putaway"].items()}


def test_six_for_despatch_four_for_storage(db, scene):
    c, auth, receipt, data = setup_dock(db, scene)
    match = ok(
        c,
        auth,
        OPTIONS,
        {k: data[k] for k in ("demand_id", "warehouse_id", "owner_id")},
    )
    assert match["total"] == 1 and D(match["rows"][0]["maximum"]) == 6
    ref = uniq("dock")
    allocation = bound(c, auth, data, ref)
    assert send(c, auth, data, ref).json()["replayed"]
    assert send(c, auth, data).status_code == 409
    dock, remainder = queue(db, receipt)
    assert (dock.state, dock.qty, remainder.state, remainder.qty) == (
        "claimed",
        6,
        "pending",
        4,
    )
    assert stock(db, scene, "dock") == 10
    assert (
        db.scalar(
            select(StockBalance.reserved).filter_by(identity_id=data["identity_id"])
        )
        == 6
    )
    picked(c, auth, data, 6)
    assert progress(c, auth, receipt) == dict(
        pending=4, claimed=0, done=0, crossdocked=6
    )
    assert send(c, auth, release(data, allocation), key=RELEASE).status_code == 409
    task = claim(c, auth, scene, [remainder])
    confirm(c, auth, scene, task, 1, 4)
    ok(c, auth, "CAP-PA-005", dict(task_id=task))
    binding = db.scalar(select(StagingBinding).filter_by(allocation_id=allocation))
    code, _ = open_box(db, scene, c, auth)
    order = data["order_id"]
    box = ok(c, auth, "CAP-OUT-012", pack(code, order, binding.id, 6))
    ok(c, auth, "CAP-OUT-012", dict(action="seal", code=code))
    shipment = ok(c, auth, "CAP-WEB-010", draft(order, box["binding_id"], 6))[
        "shipment_id"
    ]
    ok(
        c,
        auth,
        "CAP-OUT-012",
        dict(action="link_shipment", code=code, shipment_id=shipment),
    )
    ok(c, auth, "CAP-OUT-005", dict(shipment_id=shipment))
    db.expire_all()
    assert db.get(OutboundAllocation, allocation).shipped_qty == 6
    assert stock(db, scene, "bin") == 4 and stock(db, scene, "dock") == 0
    assert progress(c, auth, receipt) == dict(
        pending=0, claimed=0, done=4, crossdocked=6
    )
    assert not outbound_service.outbound_invariant_violations(db)


def test_short_receipt_and_undo(db, scene):
    c, auth, receipt, data = setup_dock(db, scene, 4)
    assert send(c, auth, data).status_code == 409
    assert send(c, operator(db, scene, owner=scene["oy"].id), data).status_code == 404
    assert call(c, auth, BIND, data).status_code == 422
    a = bound(c, auth, dict(data, qty="3"))
    ref = uniq("undo")
    for again in (False, True):
        response = send(c, auth, release(data, a), ref, RELEASE)
        assert response.status_code == 200, response.text
        assert response.json().get("replayed", False) is again
    assert progress(c, auth, receipt) == dict(pending=4, claimed=0, done=0)
    db.expire_all()
    assert db.get(OutboundAllocation, a).state == "released"
    assert (
        db.scalar(
            select(StockBalance.reserved).filter_by(identity_id=data["identity_id"])
        )
        == 0
    )
    assert bound(c, auth, dict(data, qty="3")) != a


def verified_return(db, c, auth, scene, data, qty=10):
    from test_p0007_putback import request

    order = data["order_id"]
    before = stock(db, scene, "dock")
    assert (
        call(c, auth, "CAP-OUT-008", dict(order_id=order, reason="仅取消")).status_code
        == 409
    )
    assert stock(db, scene, "dock") == before
    assert (
        sum(
            db.scalars(
                select(StockBalance.reserved).filter_by(product_id=scene["product"].id)
            )
        )
        == 6
    )
    ok(c, auth, "CAP-OUT-021", request(c, auth, order))
    assert stock(db, scene, "dock") == qty


def test_return_after_short_pick(db, scene):
    c, auth, receipt, data = setup_dock(db, scene)
    bound(c, auth, data)
    picked(c, auth, data, 2)
    assert progress(c, auth, receipt) == dict(
        pending=4, claimed=4, done=0, crossdocked=2
    )
    verified_return(db, c, auth, scene, data)
    ok(
        c,
        auth,
        "CAP-OUT-008",
        dict(order_id=data["order_id"], reason="撤销并核实已返源"),
    )
    assert stock(db, scene, "dock") == 10
    assert progress(c, auth, receipt) == dict(pending=10, claimed=0, done=0)
    assert not outbound_service.outbound_invariant_violations(db)


def test_competing_putaway_owns_claim(engine, db, scene):
    from factoryflow.services.task_service import create_putaway_tasks
    from test_p0007_putaway import after_wait

    c, auth, receipt, data = setup_dock(db, scene)
    wh = data["warehouse_id"]
    create_putaway_tasks(db, warehouse_id=wh, demand_ids=[data["demand_id"]])
    after_wait(engine, db, lambda: send(c, auth, data))
    (row,) = queue(db, receipt)
    assert (row.state, row.qty) == ("claimed", 10)
    assert not db.scalar(select(OutboundAllocation.id).filter_by(dock_demand_id=row.id))


def test_conflict_rolls_back_split_and_reservation(db, scene, monkeypatch):
    from factoryflow.services import crossdock
    from factoryflow.errors import ConflictError

    c, auth, receipt, data = setup_dock(db, scene)

    def conflict(*args, **kwargs):
        raise ConflictError("测试末步回滚")

    ref = uniq("retry")
    with monkeypatch.context() as patch:
        patch.setattr(crossdock, "audit", conflict)
        failed = send(c, auth, data, ref)
        assert failed.status_code == 409 and "测试末步回滚" in failed.text
    (row,) = queue(db, receipt)
    assert (row.state, row.qty) == ("pending", 10)
    assert not db.scalar(select(OutboundAllocation.id).filter_by(dock_demand_id=row.id))
    assert (
        db.scalar(select(StockBalance.reserved).filter_by(identity_id=row.identity_id))
        == 0
    )
    assert bound(c, auth, data, ref)


def test_open_pick_blocks_release_and_cancel(db, scene):
    c, auth, receipt, data = setup_dock(db, scene)
    a = bound(c, auth, data)
    task = ok(
        c,
        auth,
        "CAP-WEB-014",
        {k: data[k] for k in ("order_id", "staging_location_id")},
    )["task_id"]
    assert send(c, auth, release(data, a), key=RELEASE).status_code == 409
    assert (
        call(
            c, auth, "CAP-OUT-008", dict(order_id=data["order_id"], reason="未确认")
        ).status_code
        == 409
    )
    ok(c, auth, "CAP-TASK-009", dict(task_id=task, reason="尚未搬运"))
    assert send(c, auth, release(data, a), key=RELEASE).status_code == 200
    assert progress(c, auth, receipt) == dict(pending=10, claimed=0, done=0)


def test_mismatch_and_revoked_replay(db, scene):
    from factoryflow.identity import (
        AppPrincipal,
        AppRole,
        AppPrincipalRole,
        revoke_role,
    )

    c, auth, receipt, data = setup_dock(db, scene)
    for change in (
        {"identity_id": 999999},
        {"qty": "6.0001"},
        {"staging_location_id": scene["dock"].id},
    ):
        assert send(c, auth, {**data, **change}).status_code == 409
    assert progress(c, auth, receipt) == dict(pending=10, claimed=0, done=0)
    ref = uniq("ref")
    bound(c, auth, data, ref)
    code = c.get("/v1/auth/me", headers=auth).json()["principal_id"]
    role = db.scalar(
        select(AppRole.code)
        .join(AppPrincipalRole)
        .join(AppPrincipal)
        .where(AppPrincipal.code == code)
    )
    revoke_role(db, code=code, role_code=role)
    db.commit()
    assert send(c, auth, data, ref).status_code == 404
    assert stock(db, scene, "dock") == 10


def test_partial_shipment_putback_then_settle(db, scene):
    from test_p0007_putback import request
    from test_p0007_disposition import impact
    from factoryflow.services import inventory_service

    c, auth, receipt, data = setup_dock(db, scene)
    a = bound(c, auth, data)
    picked(c, auth, data, 6)
    binding = db.scalar(select(StagingBinding).filter_by(allocation_id=a))
    key = data["order_id"]
    shipment = ok(c, auth, "CAP-WEB-010", draft(key, binding.id, 3))["shipment_id"]
    ok(c, auth, "CAP-OUT-005", {"shipment_id": shipment})
    ok(c, auth, "CAP-OUT-021", request(c, auth, key))
    assert progress(c, auth, receipt) == dict(
        pending=4, claimed=3, done=0, crossdocked=3
    )
    ok(c, auth, "CAP-OUT-018", impact(c, auth, key))
    assert progress(c, auth, receipt) == dict(
        pending=7, claimed=0, done=0, crossdocked=3
    )
    assert stock(db, scene, "dock") == 7
    assert not inventory_service.invariant_violations(
        db, warehouse_id=data["warehouse_id"]
    )
    assert not outbound_service.outbound_invariant_violations(db)


def test_non_promisable_dock_and_quality_are_not_bypassed(db, scene):
    c, auth, receipt, data = setup_dock(db, scene)
    scene["dock"].allocatable_override = False
    db.commit()
    assert send(c, auth, data).status_code == 409
    assert progress(c, auth, receipt) == dict(pending=10, claimed=0, done=0)
    scene["dock"].allocatable_override = True
    db.commit()
    from test_p0007_receipt import arrive
    from test_p0007_document_review import inbound

    order = ok(c, auth, "CAP-IN-006", inbound(scene, dispatch=True))["inbound_order_id"]
    other = arrive(c, auth, scene, order)
    ok(
        c,
        auth,
        "CAP-IN-008",
        dict(
            receipt_id=other,
            line_no=1,
            qty="10",
            command_ref=uniq("qa"),
            quality_status="QUARANTINE",
        ),
    )
    (held,) = queue(db, other)
    assert (
        send(
            c, auth, dict(data, demand_id=held.id, identity_id=held.identity_id)
        ).status_code
        == 409
    )
    assert progress(c, auth, other) == dict(pending=10, claimed=0, done=0)


@pytest.mark.parametrize("qty", [6, 10])
def test_hu_crossdock_and_cancel(db, scene, qty):
    from factoryflow.services import equipment_service, hu_service
    from test_p0007_hu_pick_split import hu_invariants

    scene["product"].unit_net_weight_kg = D("2")
    kind = equipment_service.create_hu_type(
        db, code=uniq("DOCK")[:15], max_weight_kg="200", tare_weight_kg="1"
    )
    box = hu_service.create_hu(
        db,
        code=uniq("HU"),
        hu_type=kind.code,
        owner_id=scene["ox"].id,
        warehouse_id=scene["wh"].id,
    )
    db.commit()
    c, auth, receipt, data = setup_dock(db, scene, qty=qty, hu=box)
    a = bound(c, auth, data)
    picked(c, auth, data, 6)
    db.expire_all()
    binding = db.scalar(select(StagingBinding).filter_by(allocation_id=a))
    if qty == 6:
        assert binding.hu_id == box.id and binding.identity_id == data["identity_id"]
        assert box.location_id == data["staging_location_id"]
    else:
        assert binding.hu_id is None and binding.identity_id != data["identity_id"]
        assert box.location_id == scene["dock"].id
    assert stock(db, scene, "dock") == qty - 6
    assert not hu_invariants(db, scene)
    verified_return(db, c, auth, scene, data, qty)
    assert box.location_id == scene["dock"].id
    ok(c, auth, "CAP-OUT-008", dict(order_id=data["order_id"], reason="核实已回原托"))
    assert stock(db, scene, "dock") == qty
    assert progress(c, auth, receipt) == dict(pending=qty, claimed=0, done=0)
    assert not hu_invariants(db, scene)
