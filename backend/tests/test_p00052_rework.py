"""P0005.2 review rework — HU types as real business data, mixing semantics, carrier
authority, packing/shipment consistency and the end-to-end container flow."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import Carrier, HandlingUnit, HuType
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.outbound import PackingUnit, ShipmentLine
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import equipment_service, hu_service, packing_unit_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00051_http_outbound import _stage  # noqa: F401  (fixture)

D = Decimal


# ------------------------------------------------------------------ helpers
def _type(client, headers, **payload):
    body = {"action": "create", "name": payload.get("name", "custom")}
    body.update(payload)
    response = call(client, headers, "CAP-HU-008", body)
    assert response.status_code == 200, response.text
    return payload["code"]


def _load(db, scene, hu, product_id, qty, location_id=None):
    """Put stock into an HU through the business service (conserving transition)."""
    location_id = location_id or scene["bin"].id
    line = PostingLine(location_id=location_id, product_id=product_id,
                       qty_change=D(qty), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("seed"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id,
        InventoryIdentity.hu_id.is_(None), InventoryIdentity.owner_id == scene["ox"].id))
    hu_service.load(db, hu=hu, location_id=location_id, identity_id=identity.id,
                    qty=D(qty), command_ref=uniq("load"))
    db.commit()
    return identity


def _load_identity(db, hu, identity_id, qty):
    """Load already-received stock into a container (business service, conserving)."""
    from factoryflow.domain.models import StockBalance

    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity_id, StockBalance.on_hand > 0))
    assert balance is not None, "the stock to load must exist"
    hu_service.load(db, hu=hu, location_id=balance.location_id,
                    identity_id=identity_id, qty=D(qty), command_ref=uniq("load"))
    db.commit()


def _hu(db, scene, code=None, hu_type="pallet"):
    hu = hu_service.create_hu(db, code=code or uniq("HU"), owner_id=scene["ox"].id,
                             hu_type=hu_type, warehouse_id=scene["wh"].id)
    hu.location_id = scene["bin"].id
    db.commit()
    return hu


# -------------------------------------------------------------- HU Type usage
def test_custom_hu_type_is_created_and_used_through_business_entries(db, scene):
    client, headers = http(db), operator(db, scene)
    code = _type(client, headers, code=uniq("BIN"), mixing_policy="MIXED_PRODUCT",
                 can_hold=["carton"], allowed_carrier_types=["pallet"])

    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type=code, warehouse_id=scene["wh"].id)
    db.commit()
    assert hu.hu_type_code == code, "the registered type is what the HU records"
    hu.location_id = scene["bin"].id
    db.commit()
    _load(db, scene, hu, scene["product"].id, 4)
    assert hu_service.content_total(db, hu) == D(4)

    # A disabled type stops new HUs *and* further loading into existing ones.
    assert call(client, headers, "CAP-HU-008",
                {"action": "disable", "code": code}).status_code == 200
    with pytest.raises(ValidationError):
        hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type=code, warehouse_id=scene["wh"].id)
    db.rollback()


def test_unverified_and_unknown_types_are_refused(db, scene):
    with pytest.raises(ValidationError):
        hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type="UNVERIFIED", warehouse_id=scene["wh"].id)
    db.rollback()
    with pytest.raises(ValidationError):
        hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type="not-a-type", warehouse_id=scene["wh"].id)
    db.rollback()


def test_allowed_carrier_types_actually_gates_binding(db, scene):
    client, headers = http(db), operator(db, scene)
    code = _type(client, headers, code=uniq("IBC"), mixing_policy="MIXED_PRODUCT",
                 allowed_carrier_types=["ibc"])
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type=code, warehouse_id=scene["wh"].id)
    db.commit()
    pallet_carrier = equipment_service.register_carrier(
        db, code=uniq("PLT"), carrier_type="pallet", owner_id=scene["ox"].id)
    ibc_carrier = equipment_service.register_carrier(
        db, code=uniq("IBCU"), carrier_type="ibc", owner_id=scene["ox"].id)
    db.commit()

    with pytest.raises(EquipmentError) as refused:
        equipment_service.bind_carrier(db, carrier_code=pallet_carrier.code, hu=hu)
    db.rollback()
    assert "cannot use a pallet carrier" in refused.value.internal_message

    equipment_service.bind_carrier(db, carrier_code=ibc_carrier.code, hu=hu)
    db.commit()
    db.expire_all()
    assert db.get(HandlingUnit, hu.id).carrier_id == ibc_carrier.id


def test_explicitly_empty_can_hold_forbids_nesting(db, scene):
    client, headers = http(db), operator(db, scene)
    strict = _type(client, headers, code=uniq("NEST"), mixing_policy="MIXED_PRODUCT",
                   can_hold=[])
    outer = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                hu_type=strict, warehouse_id=scene["wh"].id)
    inner = _hu(db, scene, hu_type="carton")
    outer.location_id = scene["bin"].id
    db.commit()
    with pytest.raises(EquipmentError) as refused:
        hu_service.nest(db, hu=inner, parent=outer)
    db.rollback()
    assert "cannot hold anything" in refused.value.internal_message

    # A type with no explicit configuration still uses the built-in matrix.
    pallet = _hu(db, scene, hu_type="pallet")
    carton = _hu(db, scene, hu_type="carton")
    hu_service.nest(db, hu=carton, parent=pallet)
    db.commit()
    assert carton.parent_hu_id == pallet.id


# ----------------------------------------------------------------- mixing rules
def test_same_goods_from_two_hus_may_share_a_single_identity_container(db, scene):
    """Two rows of the same goods are one identity: loading both into a drum is normal."""
    client, headers = http(db), operator(db, scene)
    drum_type = _type(client, headers, code=uniq("DRUM"),
                      mixing_policy="SINGLE_IDENTITY")
    first, second = _hu(db, scene), _hu(db, scene)
    _load(db, scene, first, scene["product"].id, 3)
    _load(db, scene, second, scene["product"].id, 2)

    drum = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                               hu_type=drum_type, warehouse_id=scene["wh"].id)
    drum.location_id = scene["bin"].id
    db.commit()
    hu_service.merge_hus(db, sources=[first], target=drum, command_ref=uniq("m1"))
    db.commit()
    hu_service.merge_hus(db, sources=[second], target=drum, command_ref=uniq("m2"))
    db.commit()
    assert hu_service.content_total(db, drum) == D(5)


def test_a_different_product_is_still_refused_by_single_identity(db, scene):
    client, headers = http(db), operator(db, scene)
    drum_type = _type(client, headers, code=uniq("DRUM"),
                      mixing_policy="SINGLE_IDENTITY")
    from factoryflow.domain.models import Product

    other = Product(sku=uniq("SKU"), name="Other", uom="EA", owner_id=scene["ox"].id)
    db.add(other)
    db.commit()
    first, second = _hu(db, scene), _hu(db, scene)
    _load(db, scene, first, scene["product"].id, 2)
    _load(db, scene, second, other.id, 1)
    drum = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                               hu_type=drum_type, warehouse_id=scene["wh"].id)
    drum.location_id = scene["bin"].id
    db.commit()
    hu_service.merge_hus(db, sources=[first], target=drum, command_ref=uniq("m1"))
    db.commit()
    with pytest.raises(EquipmentError):
        hu_service.merge_hus(db, sources=[second], target=drum, command_ref=uniq("m2"))
    db.rollback()


def test_nested_child_cannot_grow_past_its_parent_policy(db, scene):
    """A nested tote may not later receive goods the parent forbids."""
    client, headers = http(db), operator(db, scene)
    tote_type = _type(client, headers, code=uniq("TOTE"),
                      mixing_policy="MIXED_PRODUCT", can_hold=[])
    parent_type = _type(client, headers, code=uniq("BOX"),
                        mixing_policy="SINGLE_PRODUCT", can_hold=[tote_type])
    from factoryflow.domain.models import Product

    other = Product(sku=uniq("SKU"), name="Other", uom="EA", owner_id=scene["ox"].id)
    db.add(other)
    db.commit()
    parent = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                 hu_type=parent_type, warehouse_id=scene["wh"].id)
    child = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                 hu_type=tote_type, warehouse_id=scene["wh"].id)
    parent.location_id = child.location_id = scene["bin"].id
    db.commit()
    _load(db, scene, child, scene["product"].id, 2)
    hu_service.nest(db, hu=child, parent=parent)
    db.commit()

    # The parent's policy still applies to the child's later content.
    with pytest.raises(EquipmentError):
        _load(db, scene, child, other.id, 1)
    db.rollback()


def test_nesting_judges_the_childs_whole_content(db, scene):
    client, headers = http(db), operator(db, scene)
    from factoryflow.domain.models import Product

    other = Product(sku=uniq("SKU"), name="Other", uom="EA", owner_id=scene["ox"].id)
    db.add(other)
    db.commit()
    # A container that only allows a single product, willing to hold the inner box type.
    carton_code = _type(client, headers, code=uniq("CARTON"),
                        mixing_policy="MIXED_PRODUCT", can_hold=[])
    strict = _type(client, headers, code=uniq("ONE"), mixing_policy="SINGLE_PRODUCT",
                   can_hold=[carton_code])
    outer = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                hu_type=strict, warehouse_id=scene["wh"].id)
    carton = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                 hu_type=carton_code, warehouse_id=scene["wh"].id)
    outer.location_id = scene["bin"].id
    db.commit()
    _load(db, scene, carton, scene["product"].id, 1)
    _load(db, scene, carton, other.id, 1)
    with pytest.raises(EquipmentError):
        hu_service.nest(db, hu=carton, parent=outer)
    db.rollback()


def test_hu_owner_must_match_its_content(db, scene):
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.models import Product

    foreign_owner = Owner(code=uniq("OW"), name="Foreign")
    db.add(foreign_owner)
    product = Product(sku=uniq("SKU"), name="Foreign goods", uom="EA",
                      owner_id=foreign_owner.id)
    db.add(product)
    db.commit()
    hu = _hu(db, scene)
    line = PostingLine(location_id=scene["bin"].id, product_id=product.id,
                       qty_change=D(2), uom="EA", movement_type="receipt",
                       owner_id=foreign_owner.id)
    post(db, command_ref=uniq("seed"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product.id))
    with pytest.raises(EquipmentError):
        hu_service.load(db, hu=hu, location_id=scene["bin"].id,
                        identity_id=identity.id, qty=D(2), command_ref=uniq("load"))
    db.rollback()


# ------------------------------------------------------- carrier authority
def test_carrier_list_and_unbind_respect_data_scope(db, scene):
    client, headers = http(db), operator(db, scene)
    mine = equipment_service.register_carrier(db, code=uniq("PLT"), carrier_type="pallet",
                                             owner_id=scene["ox"].id)
    from factoryflow.domain.masterdata import Owner

    other_owner = Owner(code=uniq("OW"), name="Other")
    db.add(other_owner)
    db.commit()
    theirs = equipment_service.register_carrier(db, code=uniq("PLT"),
                                                carrier_type="pallet",
                                                owner_id=other_owner.id)
    db.commit()

    listed = call(client, headers, "CAP-HU-009", {"action": "list"})
    assert listed.status_code == 200, listed.text
    codes = {row["code"] for row in listed.json()["result"]["carriers"]}
    assert mine.code in codes
    assert theirs.code not in codes, "another owner's equipment is not visible"

    refused = call(client, headers, "CAP-HU-009",
                   {"action": "unbind", "carrier_code": theirs.code})
    assert refused.status_code == 404, refused.text


def test_unbind_requires_scope_over_the_bound_hu(db, scene):
    from factoryflow.domain.masterdata import Owner

    owner = Owner(code=uniq("OW"), name="Other")
    db.add(owner)
    db.commit()
    foreign_hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=owner.id,
                                     hu_type="pallet", warehouse_id=scene["wh"].id)
    db.commit()
    carrier = equipment_service.register_carrier(db, code=uniq("PLT"),
                                                 carrier_type="pallet", owner_id=owner.id)
    equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=foreign_hu)
    db.commit()

    client, headers = http(db), operator(db, scene)  # scope = ox/wh, not `owner`
    refused = call(client, headers, "CAP-HU-009",
                   {"action": "unbind", "carrier_code": carrier.code})
    assert refused.status_code == 404, refused.text
    db.expire_all()
    assert db.scalar(select(Carrier).where(
        Carrier.code == carrier.code)).current_hu_id == foreign_hu.id


# ---------------------------------------- packing / shipment consistency
def _draft_shipment(db, scene, client, headers, stage, identity, qty, *, ship_qty=None):
    """Order → allocate → reserve → pick to the stage → draft shipment for that stock.

    `ship_qty` smaller than `qty` leaves a partly-shipped binding: the stock is staged as a
    whole container and the shipment names only part of it.
    """
    from factoryflow.domain.task import TaskLine
    from factoryflow.services import outbound_service

    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": str(qty)}]})
    order_id = order.json()["result"]["order_id"]
    call(client, headers, "CAP-OUT-002", {"order_id": order_id, "command_ref": uniq("a")})
    call(client, headers, "CAP-OUT-003", {"order_id": order_id, "command_ref": uniq("r")})
    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                            staging_location_id=stage.id)
    db.commit()
    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "p"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    call(client, headers, "CAP-OUT-004", {"task_id": pick.id, "line_no": line_no})
    assert call(client, headers, "CAP-OUT-004", {"task_id": pick.id}).status_code == 200
    db.expire_all()
    view = call(client, headers, "CAP-OUT-009",
                {"order_id": order_id}).json()["result"]["order"]
    binding = view["lines"][0]["bindings"][0]
    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding["id"], "qty": D(qty if ship_qty is None else ship_qty)}],
        actor="test")
    db.commit()
    return shipment


def _shipped_setup(db, scene, qty=10):
    """Staged stock + draft shipment, using the same helpers as the other suites."""
    from test_p00051_http_concurrency import _stocked  # real receiving + putaway

    client, headers = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, headers, scene, qty)
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    hu = _hu(db, scene)
    _load_identity(db, hu, identity.id, qty)
    # The whole receipt must be in the container, otherwise the pick would (correctly)
    # allocate the loose remainder and the shipment would not name this HU.
    from factoryflow.domain.models import StockBalance

    loose = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    assert loose is None or D(loose.on_hand) == 0
    return client, headers, stage, hu, identity


def test_link_shipment_refuses_unrelated_packing(db, scene):
    client, headers, stage, hu, identity = _shipped_setup(db, scene, 6)
    other_hu = _hu(db, scene)
    _load(db, scene, other_hu, scene["product"].id, 4)
    shipment = _draft_shipment(db, scene, client, headers, stage, identity, 6)

    # The box holds different stock rows than the shipment lines: attaching it must fail,
    # otherwise the trace would claim goods that never shipped.
    code = uniq("PU")
    wrong = packing_unit_service.open_unit(db, code=code, hu=other_hu)
    packing_unit_service.seal_unit(db, unit=wrong)
    db.commit()
    with pytest.raises(EquipmentError) as refused:
        packing_unit_service.link_shipment(db, unit=wrong, shipment=shipment)
    db.rollback()
    assert "does not ship" in refused.value.internal_message


def test_shipment_releases_the_carrier_as_departed_not_available(db, scene):
    client, headers, stage, hu, identity = _shipped_setup(db, scene, 5)
    carrier = equipment_service.register_carrier(db, code=uniq("PLT"),
                                                 carrier_type="pallet",
                                                 owner_id=scene["ox"].id)
    equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=hu)
    db.commit()
    # Legal order: pick first, then pack what is actually on the stage.
    shipment = _draft_shipment(db, scene, client, headers, stage, identity, 5)
    code = uniq("PU")
    packing_unit_service.open_unit(db, code=code, hu=hu)
    unit = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    packing_unit_service.link_shipment(db, unit=unit, shipment=shipment)
    db.commit()
    # The goods have not left yet, so the unit may not be reported as shipped.
    with pytest.raises(ConflictError):
        packing_unit_service.mark_shipped(db, shipment=shipment)
    db.rollback()

    shipped = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment.id})
    assert shipped.status_code == 200, shipped.text
    db.expire_all()
    carrier_after = db.scalar(select(Carrier).where(Carrier.code == carrier.code))
    assert carrier_after.carrier_status == "departed", \
        "the carrier left the building with the goods"
    assert carrier_after.current_hu_id is None
    # It cannot be reused before it is physically recovered.
    fresh = _hu(db, scene)
    with pytest.raises(ConflictError):
        equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=fresh)
    db.rollback()

    recovered = call(client, headers, "CAP-HU-009",
                     {"action": "recover", "carrier_code": carrier.code})
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["result"]["carrier"]["carrier_status"] == "available"
    # Recovered means reusable: it carries a fresh HU, and its history is intact.
    it_again(db, client, headers, carrier.code, fresh)


def it_again(db, client, headers, carrier_code, hu):
    rebound = call(client, headers, "CAP-HU-009", {
        "action": "bind", "carrier_code": carrier_code, "hu_code": hu.code})
    assert rebound.status_code == 200, rebound.text
    assert rebound.json()["result"]["carrier"]["carrier_status"] == "occupied"
    db.expire_all()
    carrier = db.scalar(select(Carrier).where(Carrier.code == carrier_code))
    assert carrier.current_hu_id == hu.id


def test_sealed_box_cannot_be_picked_and_a_partial_shipment_cannot_claim_it(db, scene):
    """A sealed box ships whole: partial shipping needs a legal unpack/split/repack first."""
    client, headers, stage, hu, identity = _shipped_setup(db, scene, 6)
    # Sealing before the pick blocks the pick itself: the box is closed.
    code = uniq("PU")
    packing_unit_service.open_unit(db, code=code, hu=hu)
    unit = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    task_id, order_id = _pick_task_only(db, scene, client, headers, stage, identity, 6)
    refused_pick = call(client, headers, "CAP-OUT-004", {"task_id": task_id})
    assert refused_pick.status_code == 409, refused_pick.text
    assert "sealed" in refused_pick.text

    # Reopen, pick with the same task, and seal again: the legal path.
    packing_unit_service.reopen_unit(db, unit=unit, reason="pick after all")
    db.commit()
    assert call(client, headers, "CAP-OUT-004",
                {"task_id": task_id}).status_code == 200, "the reopened box may be picked"
    db.expire_all()
    view = call(client, headers, "CAP-OUT-009",
                {"order_id": order_id}).json()["result"]["order"]
    from factoryflow.services import outbound_service

    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": view["lines"][0]["bindings"][0]["id"], "qty": D(6)}],
        actor="test")
    db.commit()
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    # A shipment that only covers part of the box cannot claim the whole box.
    from factoryflow.domain.outbound import ShipmentLine

    line = db.scalar(select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id))
    line.qty = D(3)
    db.commit()
    with pytest.raises(EquipmentError) as refused:
        packing_unit_service.link_shipment(db, unit=unit, shipment=shipment)
    db.rollback()
    assert "ships whole" in refused.value.internal_message


def _pick_task_only(db, scene, client, headers, stage, identity, qty):
    """Reserve an order and create its pick task, returning the task id."""
    from factoryflow.services import outbound_service

    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": str(qty)}]})
    order_id = order.json()["result"]["order_id"]
    call(client, headers, "CAP-OUT-002", {"order_id": order_id, "command_ref": uniq("a")})
    call(client, headers, "CAP-OUT-003", {"order_id": order_id, "command_ref": uniq("r")})
    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                            staging_location_id=stage.id)
    db.commit()
    from factoryflow.domain.task import TaskLine

    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "p"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    # Confirm the line (no stock change yet), then post: posting is what the box refuses.
    assert call(client, headers, "CAP-OUT-004",
                {"task_id": pick.id, "line_no": line_no}).status_code == 200
    return pick.id, order_id


def test_sealed_content_cannot_change_from_outside(db, scene):
    client, headers, stage, hu, identity = _shipped_setup(db, scene, 4)
    code = uniq("PU")
    packing_unit_service.open_unit(db, code=code, hu=hu)
    packing_unit_service.seal_unit(
        db, unit=db.scalar(select(PackingUnit).where(PackingUnit.code == code)))
    db.commit()

    with pytest.raises(ConflictError) as refused:
        _load(db, scene, hu, scene["product"].id, 1)
    db.rollback()
    assert "sealed" in refused.value.internal_message
    assert hu_service.content_total(db, hu) == D(4)
