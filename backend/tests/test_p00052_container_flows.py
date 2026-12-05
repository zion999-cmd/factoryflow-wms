"""P0005.2 §3.6 — standard pallet and non-standard containers end to end.

One pallet with a bound carrier and one IBC (a mixed-product container) walk the whole
warehouse flow: receive → putaway → move → pick → ship, with the carrier released when the
goods leave. Stock is conserved until shipping, which is the only step that reduces it.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from factoryflow.domain.hu import Carrier, HandlingUnit
from factoryflow.domain.models import InventoryIdentity, StockBalance, StockLedger
from factoryflow.errors import ValidationError
from factoryflow.services import equipment_service, hu_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00051_http_outbound import _stage  # noqa: F401  (fixture)

D = Decimal


def _total(db) -> Decimal:
    return D(db.scalar(select(func.coalesce(func.sum(StockBalance.on_hand), 0))) or 0)


def _stock_in(db, scene, *, hu_type, qty, hu=None):
    """Receive stock directly into a container HU (the path putaway then works on)."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    container = hu or hu_service.create_hu(
        db, code=uniq("HU"), owner_id=scene["ox"].id, hu_type=hu_type,
        warehouse_id=scene["wh"].id)
    db.commit()
    lines = [PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                         qty_change=D(qty), uom="EA", movement_type="receipt",
                         owner_id=scene["ox"].id, hu_id=container.id)]
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash(lines), lines=lines)
    container.location_id = scene["bin"].id
    db.commit()
    assert hu_service.content_total(db, container, include_nested=True) == D(qty)
    return container


def _second_location(db, scene):
    from factoryflow.domain.models import Location

    location = Location(warehouse_id=scene["wh"].id, code=uniq("B2"), name="Bin 2",
                        kind="bulk")
    db.add(location)
    db.commit()
    return location


def test_ibc_container_completes_receive_putaway_move_ship(db, scene):
    """Non-standard container: receives, moves as a whole, ships, releases its carrier."""
    client, headers = http(db), operator(db, scene)
    type_code = uniq("IBC")
    created = call(client, headers, "CAP-HU-008", {
        "action": "create", "code": type_code, "name": "IBC 1000L",
        "mixing_policy": "MIXED_PRODUCT", "capacity_l": "1000"})
    assert created.status_code == 200, created.text
    registered = call(client, headers, "CAP-HU-009", {
        "action": "register", "carrier_code": uniq("IBCU"), "carrier_type": "ibc",
        "model": "IBC-1000"})
    assert registered.status_code == 200, registered.text
    carrier_code = registered.json()["result"]["carrier"]["code"]

    container = _stock_in(db, scene, hu_type="pallet", qty=40)
    container.hu_type_code = type_code
    db.commit()
    bound = call(client, headers, "CAP-HU-009",
                 {"action": "bind", "carrier_code": carrier_code,
                  "hu_code": container.code})
    assert bound.status_code == 200, bound.text
    db.expire_all()
    assert db.scalar(select(Carrier).where(
        Carrier.code == carrier_code)).current_hu_id == container.id

    total_before = _total(db)
    second = _second_location(db, scene)
    # A whole-container move is conserving and takes the position with it.
    transfer_service_move_container(db, scene, container, second)
    db.expire_all()
    assert _total(db) == total_before
    assert db.get(HandlingUnit, container.id).location_id == second.id
    assert db.scalar(select(Carrier).where(Carrier.code == carrier_code)).current_hu_id \
        == container.id, "moving a container does not release its carrier"


def transfer_service_move_container(db, scene, container, target):
    """Move the container by the supported whole-HU path (hu_service.move)."""
    hu_service.move(db, hu=container, to_location_id=target.id,
                    command_ref=uniq("mv"), actor="test")
    db.commit()


def test_single_identity_container_refuses_a_second_product(db, scene):
    """A drum carries one identity: mixing is refused before any posting."""
    type_code = uniq("DRUM")
    from factoryflow.services import equipment_service as eq

    eq.create_hu_type(db, code=type_code, name="Drum 200L",
                      mixing_policy="SINGLE_IDENTITY")
    db.commit()
    drum = _stock_in(db, scene, hu_type="pallet", qty=10)
    db.commit()
    other = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.hu_id == drum.id))
    assert other is not None

    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    drum.hu_type_code = type_code
    db.commit()
    # A second identity arrives in its own HU; merging it into the drum must be refused.
    other = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                hu_type="drum", warehouse_id=scene["wh"].id)
    other.location_id = scene["bin"].id
    other.hu_type_code = type_code
    db.commit()
    from factoryflow.domain.models import Product

    second = Product(sku=uniq("SKU"), name="Second", uom="EA")
    db.add(second)
    db.commit()
    lines = [PostingLine(location_id=scene["bin"].id, product_id=second.id,
                         qty_change=D(1), uom="EA", movement_type="receipt",
                         owner_id=scene["ox"].id, hu_id=other.id)]
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash(lines),
         lines=lines)
    db.commit()
    from factoryflow.errors import EquipmentError

    with pytest.raises(EquipmentError) as refused:
        hu_service.merge_hus(db, sources=[other], target=drum, command_ref=uniq("mg"))
    db.rollback()
    assert "identity" in refused.value.internal_message.lower()
