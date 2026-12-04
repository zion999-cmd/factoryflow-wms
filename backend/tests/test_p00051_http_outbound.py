"""P0005.1 HTTP evidence — outbound (CAP-OUT-001..005, 008, 009)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.task import TaskLine, WarehouseTask

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
COVERED = {"CAP-OUT-001", "CAP-OUT-002", "CAP-OUT-003", "CAP-OUT-004",
           "CAP-OUT-005", "CAP-OUT-008", "CAP-OUT-009"}


def _stage(db, scene):
    """A real staging location: kind must be staging and the zone not promisable."""
    from factoryflow.domain.masterdata import Zone
    from factoryflow.domain.models import Location

    zone = Zone(warehouse_id=scene["wh"].id, code=uniq("SZ"), name="Stage zone",
                kind="staging")
    db.add(zone)
    db.flush()
    stage = Location(warehouse_id=scene["wh"].id, code=uniq("STG"), name="Stage",
                     kind="staging", zone_id=zone.id)
    db.add(stage)
    db.commit()
    return stage


def _stocked(db, client, headers, scene, qty=20):
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": str(qty)}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                         "qty": str(qty), "command_ref": uniq("arr")})
    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                           "to_location_id": scene["bin"].id})
    call(client, headers, "CAP-PA-005", {"task_id": task_id})
    db.expire_all()
    from factoryflow.domain.models import InventoryIdentity

    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))


def test_outbound_lifecycle_through_http(db, scene):
    client, headers = http(db), operator(db, scene)
    stage = _stage(db, scene)
    identity = _stocked(db, client, headers, scene, 20)

    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "6"}]})
    assert order.status_code == 200, order.text
    order_id = order.json()["result"]["order_id"]

    allocated = call(client, headers, "CAP-OUT-002",
                     {"order_id": order_id, "command_ref": uniq("a")})
    assert allocated.status_code == 200, allocated.text
    reserved = call(client, headers, "CAP-OUT-003",
                    {"order_id": order_id, "command_ref": uniq("r")})
    assert reserved.status_code == 200, reserved.text
    db.expire_all()
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert D(balance.reserved) == D(6), "the reservation is persisted"

    from factoryflow.services import outbound_service

    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                            staging_location_id=stage.id)
    db.commit()
    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "picker"})
    pick_line = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    picked = call(client, headers, "CAP-OUT-004", {"task_id": pick.id,
                                                  "line_no": pick_line})
    assert picked.status_code == 200, picked.text
    posted_pick = call(client, headers, "CAP-OUT-004", {"task_id": pick.id})
    assert posted_pick.status_code == 200, posted_pick.text
    db.expire_all()
    staged = db.scalar(select(StockBalance).where(
        StockBalance.location_id == stage.id,
        StockBalance.identity_id == identity.id))
    assert staged is not None and D(staged.on_hand) == D(6), "picked stock waits on the stage"

    db.expire_all()
    assert db.get(WarehouseTask, pick.id).state in ("posted", "confirmed")

    # The order is staged; a shipment document is created by the business service
    # (fixture setup), then shipping itself goes through the capability.
    from factoryflow.services import outbound_service as _outbound

    view = call(client, headers, "CAP-OUT-009", {"order_id": order_id})
    assert view.status_code == 200, view.text
    order_view = view.json()["result"]["order"]
    assert order_view["state"] == "staged"
    binding = order_view["lines"][0]["bindings"][0]
    shipment = _outbound.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding["id"], "qty": D(6)}])
    db.commit()
    shipment_id = shipment.id

    shipped = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment_id})
    assert shipped.status_code == 200, shipped.text
    db.expire_all()
    # Business result, not a movement-name guess: the stage is emptied and the order
    # leaves the building.
    stage_after = db.scalar(select(StockBalance).where(
        StockBalance.location_id == stage.id,
        StockBalance.identity_id == identity.id))
    assert stage_after is None or D(stage_after.on_hand) == D(0), "the stage is empty"
    shipped_view = call(client, headers, "CAP-OUT-009", {"order_id": order_id})
    assert shipped_view.json()["result"]["order"]["state"] in ("shipped", "closed")
    net = sum(D(row.qty_change) for row in db.scalars(select(StockLedger)).all()
              if row.identity_id == identity.id and row.location_id == stage.id)
    assert net == D(0), "staged in then shipped out"

    # Refusal: cancelling after shipping is refused by the same endpoint.
    cancelled = call(client, headers, "CAP-OUT-008", {"order_id": order_id,
                                                     "reason": "too late"})
    # Refused with a business rule (422), not a silent cancellation or a 500.
    assert cancelled.status_code in (400, 409, 422), cancelled.text


def test_outbound_cancel_before_pick(db, scene):
    client, headers = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, headers, scene, 10)
    order_id = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "4"}]}).json()["result"]["order_id"]
    cancelled = call(client, headers, "CAP-OUT-008",
                     {"order_id": order_id, "reason": "customer withdrew"})
    assert cancelled.status_code == 200, cancelled.text
    detail = call(client, headers, "CAP-OUT-009", {"order_id": order_id})
    order_view = detail.json()["result"]["order"]
    assert order_view["state"] in ("cancelled", "closed"), order_view

    # Refusal: another owner's order is not reachable at all.
    foreign = operator(db, scene, owner=scene["oy"].id)
    assert call(client, foreign, "CAP-OUT-009",
                {"order_id": order_id}).status_code in (403, 404)
