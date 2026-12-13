"""P0007 foundation — every protected field, applied and read back.

The guard declares a set of fields whose change can make stock, capacity or an open task illegal.
A declaration is only worth something if the write actually lands: a dispatch that silently skips
a field would return "applied" for a limit that never moved. These tests walk every declared field
through preview → apply → read-back, and cover the three ways a value can go wrong: an explicit
clear (unknown, not zero), a missing value (unchanged), and an invalid one (refused, nothing
written).

`CAP-RES-008 set_physical` is checked here too, because it is the other door to the same columns:
the three dimensions used to bypass the digest entirely.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.capabilities.config_handlers import build_handlers as _config_handlers
from factoryflow.capabilities.contracts import make_handlers as _business_handlers
from factoryflow.domain.hu import HuType
from factoryflow.domain.masterdata import LocationType, Zone
from factoryflow.domain.models import Location, Product
from factoryflow.errors import AppError, ValidationError
from factoryflow.security import PermissionDenied
from factoryflow.services import config_guard, resource_service

from test_p0007_foundation import _scope, _site_warehouse

D = Decimal


def _handlers(db, scope, permissions):
    """Both registries: the configuration surface and the business doors to the same columns."""
    handlers = dict(_business_handlers(db, scope=scope, principal="tester",
                                       permissions=set(permissions)))
    handlers.update(_config_handlers(db, scope=scope, actor="tester",
                                     permissions=set(permissions)))
    return handlers


# --------------------------------------------------------------------------- fixtures

def _location(db, code: str):
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.models import Warehouse

    warehouse = db.scalar(select(Warehouse).order_by(Warehouse.id))
    if warehouse is None:
        _site, warehouse = _site_warehouse(db, "CF")
    owner = db.scalar(select(Owner).where(Owner.code == f"OW-CF{code}"))
    if owner is None:
        owner = Owner(code=f"OW-CF{code}", name=code)
        db.add(owner)
        db.flush()
    location_type = db.scalar(select(LocationType).where(LocationType.code == "LT-CF"))
    if location_type is None:
        location_type = LocationType(code="LT-CF", name="rack", kind="shelf")
        db.add(location_type)
        db.flush()
    zone = db.scalar(select(Zone).where(Zone.code == f"Z-CF{code}"))
    if zone is None:
        zone = Zone(warehouse_id=warehouse.id, code=f"Z-CF{code}", name=code, kind="bulk")
        db.add(zone)
        db.flush()
    location = db.scalar(select(Location).where(Location.code == f"L-CF{code}"))
    if location is None:
        location = Location(warehouse_id=warehouse.id, code=f"L-CF{code}", name=code,
                            kind="shelf", zone_id=zone.id)
        db.add(location)
        db.flush()
    db.commit()
    return warehouse, owner, zone, location, location_type


def _apply(db, scope, entity: str, entity_id: int, changes: dict) -> dict:
    preview = config_guard.preview(db, scope=scope, entity=entity, entity_id=entity_id,
                                   changes=changes)
    if not preview["allowed"]:
        raise ValidationError("preview refused: " + "; ".join(
            item["detail"] for item in preview["blockers"]))
    result = config_guard.apply_change(db, scope=scope, entity=entity, entity_id=entity_id,
                                       changes=changes,
                                       expected_digest=preview["digest"], actor="tester",
                                       expected_version=preview["expected_version"])
    db.commit()
    return result


# --------------------------------------------------------------------------- A1: dispatch

def test_every_declared_hu_type_field_is_written_and_read_back(db):
    """The whole declared set, not the four fields the first dispatch happened to cover."""
    from factoryflow.services import equipment_service

    other = HuType(code="CF-CHILD", name="child")
    db.add(other)
    db.flush()
    row = HuType(code="CF-PARENT", name="parent",
                 mixing_policy="SINGLE_IDENTITY", max_weight_kg=D("500"), capacity_l=D("300"))
    db.add(row)
    db.commit()
    scope = _scope({"hu.write"}, global_scope=True)

    assert equipment_service.POLICIES, "the mixing vocabulary must exist"
    changes = {
        "mixing_policy": "MIXED_PRODUCT",
        "can_hold": ["CF-CHILD"],
        "allowed_carrier_types": ["pallet", "cage"],
        "max_weight_kg": "620.5",
        "capacity_l": "410",
        "tare_weight_kg": "32.25",
        "max_bearing_weight_kg": "900",
        "length_cm": "120",
        "width_cm": "80",
        "height_cm": "95.5",
    }
    result = _apply(db, scope, "hu_type", row.id, changes)
    assert result["applied"] == sorted(changes)

    db.expire_all()
    fresh = db.get(HuType, row.id)
    assert fresh.mixing_policy == "MIXED_PRODUCT"
    assert fresh.can_hold == ["CF-CHILD"]
    assert fresh.allowed_carrier_types == ["cage", "pallet"]
    assert fresh.max_weight_kg == D("620.5000")
    assert fresh.capacity_l == D("410.0000")
    assert fresh.tare_weight_kg == D("32.2500")
    assert fresh.max_bearing_weight_kg == D("900.0000")
    assert (fresh.length_cm, fresh.width_cm, fresh.height_cm) == (
        D("120.00"), D("80.00"), D("95.50"))
    assert fresh.version == 2


def test_hu_type_status_is_a_protected_fact(db):
    row = HuType(code="CF-STATUS", name="s")
    db.add(row)
    db.commit()
    scope = _scope({"hu.write"}, global_scope=True)
    _apply(db, scope, "hu_type", row.id, {"status": "disabled"})
    db.expire_all()
    assert db.get(HuType, row.id).status == "disabled"
    with pytest.raises(ValidationError):
        _apply(db, scope, "hu_type", row.id, {"status": "archived"})


def test_every_declared_location_field_is_written_and_read_back(db):
    warehouse, _owner, _zone, location, location_type = _location(db, "LOC")
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, global_scope=True)

    changes = {"storage_mode": "fixed", "capacity": "12", "capacity_uom": "PLT",
               "max_weight": "800", "max_volume_l": "1500", "length_cm": "120",
               "width_cm": "80", "height_cm": "150", "mixing": "single_sku",
               "access": "forklift", "location_type_id": location_type.id,
               "kind": "shelf", "allocatable_override": True}
    _apply(db, scope, "location", location.id, changes)

    db.expire_all()
    fresh = db.get(Location, location.id)
    assert fresh.storage_mode == "fixed"
    assert fresh.capacity == D("12.0000")
    assert fresh.capacity_uom == "PLT"
    assert fresh.max_weight == D("800.0000")
    assert fresh.max_volume_l == D("1500.0000")
    assert (fresh.length_cm, fresh.width_cm, fresh.height_cm) == (
        D("120.00"), D("80.00"), D("150.00"))
    assert fresh.mixing == "single_sku"
    assert fresh.access == "forklift"
    assert fresh.location_type_id == location_type.id
    assert fresh.kind == "shelf"
    assert fresh.allocatable is True


def test_every_declared_zone_and_product_field_is_written_and_read_back(db):
    warehouse, owner, zone, _location_, _lt = _location(db, "ZP")
    scope = _scope({"masterdata.write", "config.manage"},
                   warehouses={warehouse.id}, owners={owner.id}, global_scope=True)

    _apply(db, scope, "zone", zone.id, {"kind": "pickface", "mixing": "single_batch"})
    db.expire_all()
    fresh_zone = db.get(Zone, zone.id)
    assert (fresh_zone.kind, fresh_zone.mixing) == ("pickface", "single_batch")

    # A category is a maintained vocabulary entry, so the test adds one the way a customer would.
    from factoryflow.services import definition_service

    try:
        definition_service.create_item(db, group="product.category", code="CF-ELEC",
                                       name="电气", actor="tester")
    except AppError:
        db.rollback()
    product = Product(sku="CF-SKU-1", name="p", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    _apply(db, scope, "product", product.id,
           {"unit_net_weight_kg": "1.25", "unit_volume_l": "0.4", "category": "CF-ELEC"})
    db.expire_all()
    fresh_product = db.get(Product, product.id)
    assert fresh_product.unit_net_weight_kg == D("1.250000")
    assert fresh_product.unit_volume_l == D("0.400000")
    assert fresh_product.category == "CF-ELEC"


def test_every_declared_location_type_field_is_written_and_read_back(db):
    _warehouse, _owner, _zone_, _location_, _shared_type = _location(db, "LT")
    location_type = LocationType(code="LT-CF-FREE", name="free", kind="shelf")
    db.add(location_type)
    db.commit()
    scope = _scope({"masterdata.write"}, global_scope=True)

    _apply(db, scope, "location_type", location_type.id,
           {"kind": "pickface", "allocatable": False, "status": "disabled"})
    db.expire_all()
    fresh = db.get(LocationType, location_type.id)
    assert fresh.kind == "pickface"
    assert fresh.allocatable is False
    assert fresh.active is False
    assert fresh.version == 2


def test_explicit_clear_returns_a_limit_to_unknown_not_zero(db):
    warehouse, _owner, _zone_, location, _lt = _location(db, "CLR")
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, global_scope=True)
    _apply(db, scope, "location", location.id,
           {"max_weight": "500", "capacity": "9", "capacity_uom": "PLT", "length_cm": "100"})

    _apply(db, scope, "location", location.id,
           {"max_weight": None, "capacity": None, "length_cm": None})
    db.expire_all()
    fresh = db.get(Location, location.id)
    assert fresh.max_weight is None
    assert fresh.capacity is None
    assert fresh.capacity_uom is None        # the unit goes with the capacity it measured
    assert fresh.length_cm is None

    product = Product(sku="CF-SKU-CLR", name="p", uom="EA",
                      unit_net_weight_kg=D("2"), unit_volume_l=D("1"))
    db.add(product)
    db.commit()
    _apply(db, scope, "product", product.id,
           {"unit_net_weight_kg": None, "unit_volume_l": None})
    db.expire_all()
    fresh_product = db.get(Product, product.id)
    assert fresh_product.unit_net_weight_kg is None
    assert fresh_product.unit_volume_l is None


def test_a_missing_field_is_left_untouched(db):
    warehouse, _owner, _zone_, location, _lt = _location(db, "MISS")
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, global_scope=True)
    _apply(db, scope, "location", location.id, {"max_weight": "700", "max_volume_l": "900"})
    _apply(db, scope, "location", location.id, {"max_weight": "750"})

    db.expire_all()
    fresh = db.get(Location, location.id)
    assert fresh.max_weight == D("750.0000")
    assert fresh.max_volume_l == D("900.0000")     # not part of the change, still there


@pytest.mark.parametrize("changes", [
    {"max_weight": "0"},
    {"max_weight": "-1"},
    {"max_weight": "not-a-number"},
    {"max_volume_l": "inf"},
    {"kind": "nowhere"},
    {"mixing": "whatever"},
    {"storage_mode": "hanging"},
])
def test_an_invalid_value_is_refused_and_writes_nothing(db, changes):
    warehouse, _owner, _zone_, location, _lt = _location(db, "BAD")
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, global_scope=True)
    with pytest.raises(AppError):
        preview = config_guard.preview(db, scope=scope, entity="location",
                                       entity_id=location.id, changes=changes)
        config_guard.apply_change(db, scope=scope, entity="location",
                                  entity_id=location.id, changes=changes,
                                  expected_digest=preview["digest"], actor="tester")

    db.expire_all()
    fresh = db.get(Location, location.id)
    assert fresh.max_weight is None
    assert fresh.max_volume_l is None
    assert fresh.kind == "shelf"
    assert fresh.mixing == "mixed"
    assert fresh.storage_mode == "mixed"
    assert fresh.version == 1, "a refused change must not move the version"


def test_unknown_change_field_is_named_in_the_refusal(db):
    warehouse, _owner, _zone_, location, _lt = _location(db, "UNK")
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, global_scope=True)
    preview = config_guard.preview(db, scope=scope, entity="location",
                                   entity_id=location.id, changes={"max_weight": "10"})
    with pytest.raises(ValidationError) as caught:
        config_guard.apply_change(db, scope=scope, entity="location", entity_id=location.id,
                                  changes={"active": False},
                                  expected_digest=preview["digest"], actor="tester")
    assert "active" in str(caught.value)


def test_the_write_refuses_when_the_value_did_not_land(db, monkeypatch):
    """The read-back is the guarantee: a dispatch that drops a field cannot report success."""
    warehouse, _owner, _zone_, location, _lt = _location(db, "NOP")
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, global_scope=True)
    preview = config_guard.preview(db, scope=scope, entity="location",
                                   entity_id=location.id, changes={"max_weight": "640"})

    original = resource_service.set_location_physical

    def forgetful(*args, **kwargs):
        # Simulates the defect this test exists for: the call succeeds, the column does not move.
        kwargs.pop("max_weight", None)
        return original(*args, **kwargs)

    monkeypatch.setattr(resource_service, "set_location_physical", forgetful)
    with pytest.raises(ValidationError) as caught:
        config_guard.apply_change(db, scope=scope, entity="location", entity_id=location.id,
                                  changes={"max_weight": "640"},
                                  expected_digest=preview["digest"], actor="tester")
    assert "max_weight" in str(caught.value)
    db.rollback()
    assert db.get(Location, location.id).max_weight is None


# --------------------------------------------------------------------------- A2: set_physical

@pytest.mark.parametrize("field,value", [("length_cm", "110"), ("width_cm", "70"),
                                         ("height_cm", "180")])
def test_set_physical_dimensions_need_the_previewed_digest(db, field, value):
    """A dimension changes what fits; it cannot be written without the preview."""
    warehouse, _owner, _zone_, location, _lt = _location(db, f"DIM{field[:2]}")
    handlers = _handlers(db, _scope({"masterdata.write"}, warehouses={warehouse.id},
                                    global_scope=True), {"masterdata.write"})

    with pytest.raises(AppError):
        handlers["CAP-RES-008"]({"action": "set_physical", "location_id": location.id,
                                 field: value})
    db.rollback()
    assert getattr(db.get(Location, location.id), field) is None

    preview = handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                                       "changes": {field: value}})
    assert preview["allowed"] is True
    result = handlers["CAP-RES-008"]({
        "action": "set_physical", "location_id": location.id, field: value,
        "impact_digest": preview["digest"],
        "expected_version": preview["expected_version"]})
    db.commit()
    assert D(result["location"][field]) == D(value)
    db.expire_all()
    assert D(str(getattr(db.get(Location, location.id), field))) == D(value)


def test_set_physical_dimension_takes_the_guarded_path_not_a_second_writer(db):
    """`set_physical` must not reach the columns a second time after the guard."""
    warehouse, _owner, _zone_, location, _lt = _location(db, "ONCE")
    handlers = _handlers(db, _scope({"masterdata.write"}, warehouses={warehouse.id},
                                    global_scope=True), {"masterdata.write"})
    preview = handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                                       "changes": {"length_cm": "100"}})
    handlers["CAP-RES-008"]({"action": "set_physical", "location_id": location.id,
                             "length_cm": "100", "impact_digest": preview["digest"],
                             "expected_version": preview["expected_version"]})
    db.commit()
    db.expire_all()
    fresh = db.get(Location, location.id)
    assert fresh.length_cm == D("100.00")
    assert fresh.version == 2, "one accepted change, one version step (not two writes)"


def test_set_physical_with_a_stale_digest_is_refused(db):
    warehouse, _owner, _zone_, location, _lt = _location(db, "STALE")
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, global_scope=True)
    handlers = _handlers(db, scope, {"masterdata.write"})
    preview = handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                                       "changes": {"max_weight": "600"}})
    # Someone else saves first.
    handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                             "changes": {"max_weight": "650"}})
    other = config_guard.preview(db, scope=scope, entity="location",
                                 entity_id=location.id, changes={"max_weight": "650"})
    config_guard.apply_change(db, scope=scope, entity="location", entity_id=location.id,
                              changes={"max_weight": "650"}, expected_digest=other["digest"],
                              actor="tester")
    db.commit()

    with pytest.raises(AppError):
        handlers["CAP-RES-008"]({"action": "set_physical", "location_id": location.id,
                                 "max_weight": "600", "impact_digest": preview["digest"],
                                 "expected_version": preview["expected_version"]})
    db.rollback()
    db.expire_all()
    assert db.get(Location, location.id).max_weight == D("650.0000")


# --------------------------------------------------------------------------- A3: versions

@pytest.mark.parametrize("entity", ["location", "zone", "product", "hu_type", "location_type"])
def test_preview_reports_the_real_version_the_digest_binds(db, entity):
    warehouse, owner, zone, location, location_type = _location(db, f"V{entity[:4]}")
    product = Product(sku=f"CF-V-{entity}", name="p", uom="EA", owner_id=owner.id)
    hu_type = HuType(code=f"CF-V-{entity}", name="h")
    db.add_all([product, hu_type])
    db.commit()
    scope = _scope({"masterdata.write", "hu.write"}, warehouses={warehouse.id},
                   owners={owner.id}, global_scope=True)
    ids = {"location": location.id, "zone": zone.id, "product": product.id,
           "hu_type": hu_type.id, "location_type": location_type.id}
    changes = {"location": {"max_weight": "100"}, "zone": {"mixing": "single_sku"},
               "product": {"unit_net_weight_kg": "3"}, "hu_type": {"capacity_l": "50"},
               "location_type": {"allocatable": True}}[entity]

    first = config_guard.preview(db, scope=scope, entity=entity, entity_id=ids[entity],
                                 changes=changes)
    assert first["expected_version"] == first["version"]
    assert first["expected_version"] == int(getattr(db.get(
        {"location": Location, "zone": Zone, "product": Product, "hu_type": HuType,
         "location_type": LocationType}[entity], ids[entity]), "version"))

    config_guard.apply_change(db, scope=scope, entity=entity, entity_id=ids[entity],
                              changes=changes, expected_digest=first["digest"], actor="tester",
                              expected_version=first["expected_version"])
    db.commit()

    second = config_guard.preview(db, scope=scope, entity=entity, entity_id=ids[entity],
                                  changes=changes)
    assert second["expected_version"] == first["expected_version"] + 1
    assert second["digest"] != first["digest"]


def test_cfg_004_returns_the_version_it_expects_on_the_write(db):
    warehouse, _owner, _zone_, location, _lt = _location(db, "CFG4")
    handlers = _handlers(db, _scope({"masterdata.write"}, warehouses={warehouse.id},
                                    global_scope=True), {"masterdata.write"})
    answer = handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                                      "changes": {"max_weight": "120"}})
    assert answer["expected_version"] == answer["version"] == 1
    with pytest.raises(AppError):
        handlers["CAP-MD-012"]({"action": "update", "entity": "location",
                                "id": location.id, "max_weight": "120",
                                "impact_digest": answer["digest"],
                                "expected_version": 5})


def test_product_search_uses_the_sku_not_a_missing_code_column(db):
    """Searching products is a real query: a product's identity is its SKU, not `code`."""
    warehouse, owner, _zone_row, _location_row, _lt = _location(db, "SRCH")
    product = Product(sku="CF-SRCH-1", name="searchable", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    handlers = _handlers(db, _scope({"masterdata.read"}, warehouses={warehouse.id},
                                   owners={owner.id}, global_scope=True), {"masterdata.read"})

    found = handlers["CAP-CFG-003"]({"action": "list", "entity": "product",
                                     "search": "CF-SRCH"})
    assert found["total"] == 1
    assert [row["sku"] for row in found["rows"]] == ["CF-SRCH-1"]
    assert handlers["CAP-CFG-003"]({"action": "list", "entity": "product",
                                    "search": "nothing-matches"})["total"] == 0


# --------------------------------------------------------------------------- selection read-back

def test_selection_read_back_answers_every_id_across_pages(db):
    """A selection spans pages: the server, not the table, answers for each id."""
    warehouse, _owner, _zone, _location_, _lt = _location(db, "SEL")
    for index in range(1, 6):
        db.add(Location(warehouse_id=warehouse.id, code=f"SEL-{index:02d}",
                        name=f"shelf {index}", kind="shelf"))
    db.commit()
    scope = _scope({"masterdata.read"}, warehouses={warehouse.id}, global_scope=True)
    handlers = _handlers(db, scope, {"masterdata.read"})

    first = handlers["CAP-CFG-003"]({"action": "list", "entity": "location",
                                     "warehouse_id": warehouse.id, "limit": 2})
    ids = [row["id"] for row in first["rows"]]
    # A second "page": the rows the client never had in view.
    second = handlers["CAP-CFG-003"]({"action": "list", "entity": "location",
                                      "warehouse_id": warehouse.id, "limit": 2, "offset": 2})
    ids += [row["id"] for row in second["rows"]]
    assert len(ids) == 4 and len(set(ids)) == 4

    answer = handlers["CAP-CFG-003"]({"action": "by_ids", "entity": "location", "ids": ids})
    assert answer["requested"] == 4
    assert answer["missing"] == []
    assert [row["id"] for row in answer["rows"]] == ids      # the caller's order is preserved
    assert all(row["warehouse_id"] == warehouse.id for row in answer["rows"])


def test_selection_read_back_reports_unknown_and_out_of_scope_ids(db):
    """Neither a deleted row nor another warehouse's row may be dropped silently."""
    mine, _owner, _zone, location, _lt = _location(db, "SELM")
    scope = _scope({"masterdata.read"}, warehouses={mine.id}, global_scope=True)
    handlers = _handlers(db, scope, {"masterdata.read"})

    from factoryflow.domain.models import Warehouse

    other = Warehouse(code="WH-SEL-OTHER", name="other")
    db.add(other)
    db.flush()
    stranger = Location(warehouse_id=other.id, code="L-SEL-OTHER", name="outside", kind="shelf")
    db.add(stranger)
    db.commit()

    limited = _handlers(db, _scope({"masterdata.read"}, warehouses={mine.id}),
                        {"masterdata.read"})
    answer = limited["CAP-CFG-003"]({
        "action": "by_ids", "entity": "location",
        "ids": [location.id, stranger.id, 999_999]})
    assert [row["id"] for row in answer["rows"]] == [location.id]
    assert sorted(answer["missing"]) == sorted([stranger.id, 999_999])


def test_selection_read_back_works_for_products_whose_identity_is_the_sku(db):
    """A product has no `code`: its identity is the SKU, and the read-back is by id."""
    warehouse, owner, _zone, _location_, _lt = _location(db, "SELP")
    product = Product(sku="CF-SELP-1", name="pickable", uom="EA", owner_id=owner.id)
    other = Product(sku="CF-SELP-2", name="other owner", uom="EA")
    db.add_all([product, other])
    db.commit()
    # A warehouse-and-owner scope, not a global one: that is the case where a null owner must
    # not be treated as a shared record.
    handlers = _handlers(db, _scope({"masterdata.read"}, warehouses={warehouse.id},
                                    owners={owner.id}), {"masterdata.read"})

    answer = handlers["CAP-CFG-003"]({"action": "by_ids", "entity": "product",
                                      "ids": [product.id, other.id]})
    assert [row["sku"] for row in answer["rows"]] == ["CF-SELP-1"]
    # The ownerless product is not "everybody's" (rules §3): its id is reported as missing.
    assert answer["missing"] == [other.id]


def test_selection_read_back_needs_a_real_id_list(db):
    warehouse, _owner, _zone, _location_, _lt = _location(db, "SELE")
    handlers = _handlers(db, _scope({"masterdata.read"}, warehouses={warehouse.id},
                                   global_scope=True), {"masterdata.read"})
    with pytest.raises(AppError):
        handlers["CAP-CFG-003"]({"action": "by_ids", "entity": "location", "ids": []})
    with pytest.raises(AppError):
        handlers["CAP-CFG-003"]({"action": "by_ids", "entity": "location"})
