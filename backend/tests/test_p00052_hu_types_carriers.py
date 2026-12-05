"""P0005.2 — HU type mixing policies and carrier lifecycle (real PostgreSQL)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import Carrier, HandlingUnit, HuType
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, Warehouse
from factoryflow.services import equipment_service, hu_service
from factoryflow.services.equipment_service import EquipmentError

D = Decimal


def uniq(prefix: str) -> str:
    return f"{prefix}-{__import__('uuid').uuid4().hex[:8]}"


@pytest.fixture()
def site(db):
    u = uniq("S")
    s = Site(code=u, name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([s, wh])
    db.flush()
    ox = Owner(code=f"OX{u}", name="Owner")
    oy = Owner(code=f"OY{u}", name="Owner2")
    db.add_all([ox, oy])
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    loc = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
                   zone_id=zone.id, pick_sequence=1)
    db.add(loc)
    db.flush()
    p1 = Product(sku=f"SKU1{u}", name="A", uom="EA", owner_id=ox.id)
    p2 = Product(sku=f"SKU2{u}", name="B", uom="EA", owner_id=ox.id)
    db.add_all([p1, p2])
    db.commit()
    return {"wh": wh, "ox": ox, "oy": oy, "loc": loc, "p1": p1, "p2": p2}


def _identity(db, *, owner_id, product_id, quality="AVAILABLE"):
    """Distinct identities are distinguished by quality (the model's 7-key identity)."""
    identity = InventoryIdentity(owner_id=owner_id, product_id=product_id, uom="EA",
                                 quality_status=quality)
    db.add(identity)
    db.flush()
    return identity


def _hu(db, site, *, code, hu_type, hu_type_code=None, owner=None):
    hu = HandlingUnit(code=code, owner_id=(owner or site["ox"]).id,
                      warehouse_id=site["wh"].id, location_id=site["loc"].id,
                      hu_type=hu_type, hu_type_code=hu_type_code or hu_type,
                      status="active")
    db.add(hu)
    db.flush()
    return hu


# ------------------------------------------------------------------ HU types
def test_hu_type_master_data_and_policy_validation(db, site):
    created = equipment_service.create_hu_type(
        db, code=uniq("TOT"), name="Tote", mixing_policy="SINGLE_PRODUCT",
        max_weight_kg=25, capacity_l=60, can_hold=["carton"],
        allowed_carrier_types=["stillage"])
    db.commit()
    row = db.scalar(select(HuType).where(HuType.code == created.code))
    assert row.mixing_policy == "SINGLE_PRODUCT"
    assert D(row.max_weight_kg) == D(25)

    with pytest.raises(Exception):
        equipment_service.create_hu_type(db, code=uniq("BAD"),
                                         mixing_policy="MIXED_OWNER")
    db.rollback()
    equipment_service.create_hu_type(db, code=uniq("DIS"), name="x")
    db.commit()
    target = db.scalar(select(HuType).where(HuType.status == "active")
                       .order_by(HuType.id.desc()))
    equipment_service.set_hu_type_status(db, code=target.code, status="disabled")
    db.commit()
    assert db.scalar(select(HuType.status).where(HuType.code == target.code)) == "disabled"


def test_single_identity_type_refuses_a_second_identity(db, site):
    identity_a = _identity(db, owner_id=site["ox"].id, product_id=site["p1"].id,
                           quality="AVAILABLE")
    identity_b = _identity(db, owner_id=site["ox"].id, product_id=site["p1"].id,
                           quality="QUARANTINE")
    drum = _hu(db, site, code=uniq("DRUM"), hu_type="drum")
    db.commit()

    equipment_service.assert_mixing_allowed(db, hu=drum, identity_ids=[identity_a.id])
    with pytest.raises(EquipmentError) as refused:
        # Two identities in one drum: refused by the policy.
        equipment_service.assert_mixing_allowed(
            db, hu=drum, identity_ids=[identity_a.id, identity_b.id])
    assert "single inventory identity" in refused.value.internal_message


def test_single_product_type_allows_lots_but_not_another_product(db, site):
    lot_a = _identity(db, owner_id=site["ox"].id, product_id=site["p1"].id,
                      quality="AVAILABLE")
    lot_b = _identity(db, owner_id=site["ox"].id, product_id=site["p1"].id,
                      quality="QUARANTINE")
    other = _identity(db, owner_id=site["ox"].id, product_id=site["p2"].id,
                      quality="AVAILABLE")
    carton = _hu(db, site, code=uniq("CARTON"), hu_type="carton")
    db.commit()

    equipment_service.assert_mixing_allowed(db, hu=carton, identity_ids=[lot_a.id])
    equipment_service.assert_mixing_allowed(db, hu=carton,
                                            identity_ids=[lot_a.id, lot_b.id])
    with pytest.raises(EquipmentError) as refused:
        equipment_service.assert_mixing_allowed(db, hu=carton,
                                                identity_ids=[lot_a.id, other.id])
    assert "single product" in refused.value.internal_message


def test_mixed_product_type_refuses_cross_owner(db, site):
    mine = _identity(db, owner_id=site["ox"].id, product_id=site["p1"].id)
    theirs = _identity(db, owner_id=site["oy"].id, product_id=site["p1"].id)
    pallet = _hu(db, site, code=uniq("PAL"), hu_type="pallet")
    db.commit()

    # Mixed products of one owner is fine...
    equipment_service.assert_mixing_allowed(db, hu=pallet,
                                            identity_ids=[mine.id])
    # ...but never across owners, whatever the policy.
    with pytest.raises(EquipmentError) as refused:
        equipment_service.assert_mixing_allowed(db, hu=pallet,
                                                identity_ids=[mine.id, theirs.id])
    assert "different owners" in refused.value.internal_message


def test_unverified_legacy_type_is_strict_and_disabled(db, site):
    hu = _hu(db, site, code=uniq("LEGACY"), hu_type="weird-old-value",
             hu_type_code=None)
    db.commit()
    # The master row is resolved through UNVERIFIED, whose policy is the strictest.
    row = equipment_service.hu_type_of(db, hu)
    assert row.code == "UNVERIFIED" and row.mixing_policy == "SINGLE_IDENTITY"
    assert row.status == "unverified"


def test_nesting_respects_the_type_relation(db, site):
    parent = _hu(db, site, code=uniq("PAL"), hu_type="pallet")
    child = _hu(db, site, code=uniq("CARTON"), hu_type="carton")
    db.commit()
    equipment_service.create_hu_type(
        db, code="pallet-test", name="p", can_hold=["carton-test"])
    db.commit()
    # pallet (from migration) has no can_hold restriction, so the built-in rule applies;
    # a restricted type refuses a child it does not name.
    equipment_service.assert_nesting_allowed(db, child=child, parent=parent)
    strict = equipment_service.create_hu_type(
        db, code=uniq("STRICT"), name="s", can_hold=["tote"])
    db.commit()
    strict_hu = _hu(db, site, code=uniq("STRICTPAL"), hu_type="pallet",
                    hu_type_code=strict.code)
    db.commit()
    with pytest.raises(EquipmentError) as refused:
        equipment_service.assert_nesting_allowed(db, child=child, parent=strict_hu)
    assert "cannot hold" in refused.value.internal_message


# -------------------------------------------------------------------- carriers
def test_carrier_lifecycle_bind_conflict_and_reuse(db, site):
    carrier = equipment_service.register_carrier(
        db, code=uniq("CAR"), carrier_type="pallet", model="EPAL-1200x800")
    db.commit()
    assert carrier.carrier_status == "available"

    first = _hu(db, site, code=uniq("HU1"), hu_type="pallet")
    db.commit()
    equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=first)
    db.commit()
    assert db.scalar(select(Carrier.carrier_status).where(
        Carrier.id == carrier.id)) == "occupied"

    # A second HU cannot take the same physical carrier.
    second = _hu(db, site, code=uniq("HU2"), hu_type="pallet")
    db.commit()
    with pytest.raises(EquipmentError) as refused:
        equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=second)
    assert "already occupied" in refused.value.internal_message
    db.rollback()

    # Releasing it makes it usable again (empty-carrier recycling).
    equipment_service.unbind_carrier(db, carrier_code=carrier.code, reason="returned")
    db.commit()
    assert db.scalar(select(Carrier.carrier_status).where(
        Carrier.id == carrier.id)) == "available"
    equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=second)
    db.commit()
    assert db.scalar(select(Carrier.current_hu_id).where(
        Carrier.id == carrier.id)) == second.id

    # A loaded carrier cannot be retired; an empty one can, and then refuses binding.
    with pytest.raises(Exception):
        equipment_service.retire_carrier(db, carrier_code=carrier.code)
    db.rollback()
    equipment_service.unbind_carrier(db, carrier_code=carrier.code)
    db.commit()
    equipment_service.retire_carrier(db, carrier_code=carrier.code)
    db.commit()
    third = _hu(db, site, code=uniq("HU3"), hu_type="pallet")
    db.commit()
    with pytest.raises(Exception) as refused:
        equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=third)
    assert "retired" in str(getattr(refused.value, "internal_message", refused.value))
