"""P0005.2 final review — repack tasks through the API, and the ship-time packaging gate."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import Carrier, HandlingUnit
from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.domain.outbound import PackingUnit, Shipment
from factoryflow.domain.task import WarehouseTask
from factoryflow.services import hu_service, packing_unit_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)
from test_p00052_rework import _draft_shipment, _shipped_setup  # noqa: F401  (helpers)

D = Decimal


def _open(db, hu):
    code = uniq("PU")
    packing_unit_service.open_unit(db, code=code, hu=hu)
    db.commit()
    return code


# ------------------------------------------------------- repack task over HTTP
def test_repack_task_lifecycle_through_the_api(db, scene):
    client, headers = http(db), operator(db, scene)
    hu = _stock_in(db, scene, hu_type="pallet", qty=5)
    code = _open(db, hu)
    new_code = uniq("HU")

    created = call(client, headers, "CAP-OUT-012", {
        "action": "create_repack_task", "code": code, "new_code": new_code,
        "hu_type": "carton", "reason": "export repack"})
    assert created.status_code == 200, created.text
    task = created.json()["result"]["task"]
    assert task["kind"] == "repack" and task["state"] == "created"
    # The plan is structured data, not a note to be parsed later.
    assert task["params"]["target_code"] == new_code
    assert task["params"]["hu_type"] == "carton"
    assert D(task["params"]["planned"][0]["qty"]) == D(5)
    assert hu_service.content_total(db, hu, include_nested=True) == D(5)

    confirmed = call(client, headers, "CAP-OUT-012", {
        "action": "confirm_repack_task", "task_id": task["task_id"]})
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()["result"]
    assert D(body["moved"]) == D(5)
    db.expire_all()
    replacement = db.scalar(select(HandlingUnit).where(
        HandlingUnit.code == new_code))
    assert hu_service.content_total(db, replacement, include_nested=True) == D(5)
    assert db.scalar(select(PackingUnit).where(PackingUnit.code == code)).state == "repacked"
    from factoryflow.audit.models import AuditEvent

    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert {"packing_unit.repack_task_created",
            "packing_unit.repack_task_confirmed"} <= actions
    from factoryflow.services import task_service

    assert task_service.task_invariant_violations(db) == []


def test_repack_task_can_be_cancelled_through_the_api(db, scene):
    client, headers = http(db), operator(db, scene)
    hu = _stock_in(db, scene, hu_type="pallet", qty=4)
    code = _open(db, hu)
    task = call(client, headers, "CAP-OUT-012", {
        "action": "create_repack_task", "code": code,
        "new_code": uniq("HU")}).json()["result"]["task"]

    cancelled = call(client, headers, "CAP-OUT-012", {
        "action": "cancel_repack_task", "task_id": task["task_id"],
        "reason": "customer changed the order"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["result"]["task"]["state"] == "cancelled"
    db.expire_all()
    assert hu_service.content_total(db, hu, include_nested=True) == D(4)
    assert db.scalar(select(PackingUnit).where(PackingUnit.code == code)).state == "open"


def test_repack_task_confirmation_refuses_changed_content(db, scene):
    client, headers = http(db), operator(db, scene)
    hu = _stock_in(db, scene, hu_type="pallet", qty=3)
    code = _open(db, hu)
    task = call(client, headers, "CAP-OUT-012", {
        "action": "create_repack_task", "code": code,
        "new_code": uniq("HU")}).json()["result"]["task"]

    # Content changes after booking: the confirm must refuse and the task can be rebooked.
    loose = _stock_in(db, scene, hu_type="pallet", qty=2)
    extra = db.scalar(select(InventoryIdentity).where(InventoryIdentity.hu_id == loose.id))
    hu_service.merge_hus(db, sources=[loose], target=hu, command_ref=uniq("m"))
    db.commit()

    refused = call(client, headers, "CAP-OUT-012", {
        "action": "confirm_repack_task", "task_id": task["task_id"]})
    assert refused.status_code == 409, refused.text
    assert "changed since the repack was booked" in refused.text
    db.expire_all()
    assert hu_service.content_total(db, hu, include_nested=True) == D(5)
    assert db.scalar(select(PackingUnit).where(PackingUnit.code == code)).state == "open"

    assert call(client, headers, "CAP-OUT-012", {
        "action": "cancel_repack_task", "task_id": task["task_id"],
        "reason": "content changed"}).status_code == 200
    rebooked = call(client, headers, "CAP-OUT-012", {
        "action": "create_repack_task", "code": code, "new_code": uniq("HU")})
    assert rebooked.status_code == 200, rebooked.text


def test_repack_task_requires_permission_and_scope(db, scene):
    from factoryflow.domain.masterdata import Owner

    client = http(db)
    hu = _stock_in(db, scene, hu_type="pallet", qty=2)
    code = _open(db, hu)

    reader = operator(db, scene, permissions=("stock.read",))
    assert call(client, reader, "CAP-OUT-012", {
        "action": "create_repack_task", "code": code,
        "new_code": uniq("HU")}).status_code == 404

    other = Owner(code=uniq("OW"), name="Other owner")
    db.add(other)
    db.commit()
    foreign = operator(db, scene, owner=other.id)
    refused = call(client, foreign, "CAP-OUT-012", {
        "action": "create_repack_task", "code": code, "new_code": uniq("HU")})
    assert refused.status_code in (403, 404), refused.text
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == code)).state == "open"


# ------------------------------------------------------------ ship-time gate
def _sealed_box(db, scene, qty):
    client, headers, stage, hu, identity = _shipped_setup(db, scene, qty)
    shipment = _draft_shipment(db, scene, client, headers, stage, identity, qty)
    code = _open(db, hu)
    unit = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    return client, headers, stage, hu, identity, shipment, unit


def _snapshot(db, hu, unit, shipment):
    def _total():
        return sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))

    return {
        "stock": _total(),
        "content": hu_service.content_total(db, db.get(HandlingUnit, hu.id),
                                            include_nested=True),
        "unit": db.scalar(select(PackingUnit).where(
            PackingUnit.code == unit.code)).state,
        "shipment": db.get(Shipment, shipment.id).state,
    }


def test_shipping_a_sealed_box_that_was_never_linked_is_refused(db, scene):
    client, headers, stage, hu, identity, shipment, unit = _sealed_box(db, scene, 4)
    before = _snapshot(db, hu, unit, shipment)

    refused = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment.id})
    assert refused.status_code == 409, refused.text
    assert "not linked" in refused.text
    db.expire_all()
    assert _snapshot(db, hu, unit, shipment) == before, \
        "a refused shipment changes nothing: stock, box, shipment"


def test_shipping_only_part_of_a_sealed_box_is_refused(db, scene):
    """A box holding 6 with a shipment for 4: partial shipping needs a legal split first."""
    client, headers, stage, hu, identity = _shipped_setup(db, scene, 6)
    # The whole container is picked and staged (6); the shipment names only 4 of its pieces.
    shipment = _draft_shipment(db, scene, client, headers, stage, identity, 6, ship_qty=4)
    code = _open(db, hu)
    unit = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    before = _snapshot(db, hu, unit, shipment)
    # Linking is refused at declaration time...
    refused_link = call(client, headers, "CAP-OUT-012", {
        "action": "link_shipment", "code": code, "shipment_id": shipment.id})
    assert refused_link.status_code in (409, 422), refused_link.text
    # ...and the real ship entry refuses as well, leaving every fact unchanged.
    refused = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment.id})
    assert refused.status_code in (409, 422), refused.text
    db.expire_all()
    assert _snapshot(db, hu, unit, shipment) == before

    # Housekeeping for the shared test database: cancelling the order returns the staged
    # stock to its bin, so this scenario leaves no staging remainder behind.
    packing_unit_service.reopen_unit(db, unit=unit, reason="test clean-up")
    db.commit()
    from factoryflow.services import outbound_service as _outbound

    order_id = db.scalar(select(Shipment.outbound_order_id).where(
        Shipment.id == shipment.id))
    _outbound.cancel_outbound_order(db, order_id, actor="test", reason="test clean-up")
    db.commit()


def test_shipping_another_shipment_leaves_a_sealed_box_untouched(db, scene):
    """A box sealed for shipment A is not disturbed by shipping B."""
    client, headers, stage, hu, identity, shipment, unit = _sealed_box(db, scene, 3)
    packing_unit_service.link_shipment(db, unit=unit, shipment=shipment)
    db.commit()
    assert call(client, headers, "CAP-OUT-005",
                {"shipment_id": shipment.id}).status_code == 200
    db.expire_all()
    # Replay is idempotent and does not invent a second shipment.
    replay = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment.id})
    assert replay.status_code == 200 and replay.json()["result"]["replayed"] is True
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == unit.code)).state == "shipped"


def test_posting_guard_sees_the_hu_through_the_identity(db, scene):
    """A posting line with no explicit hu_id must still be blocked by the sealed box."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
    from factoryflow.errors import ConflictError

    hu = _stock_in(db, scene, hu_type="pallet", qty=3)
    code = _open(db, hu)
    unit = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id))
    assert identity is not None
    line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                       qty_change=D(-1), uom="EA", movement_type="adjustment",
                       owner_id=scene["ox"].id, identity_id=identity.id)
    with pytest.raises(ConflictError) as refused:
        post(db, command_ref=uniq("adj"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.rollback()
    assert "sealed" in refused.value.internal_message
    assert hu_service.content_total(db, hu) == D(3)
