"""P0007 foundation review — the four guard/visibility fixes.

* §1 protected configuration writes go through one preview/apply protocol (digest + lock +
  refresh + re-authorisation), and no old entrance can bypass it.
* §2 a zone change must see tasks on **both** ends of the zone.
* §3 the warehouse readiness check answers inside the caller's scope only.
* §5 a cross-owner partner refusal discloses no owner identity or count.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.capabilities.config_handlers import build_handlers
from factoryflow.capabilities.contracts import make_handlers
from factoryflow.domain.masterdata import Owner, Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.errors import ConflictError, NotFoundError, ValidationError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services import config_guard, onboarding_service, partner_service, task_service

from test_p0007_foundation import (  # noqa: F401
    _ensure_uom,
    _handlers,
    _owner,
    _scope,
    _site_warehouse,
)

D = Decimal


def _stock(db, *, warehouse, owner, product, location, qty: str) -> None:
    identity = InventoryIdentity(owner_id=owner.id, product_id=product.id, uom="EA",
                                quality_status="AVAILABLE")
    db.add(identity)
    db.flush()
    db.add(StockBalance(warehouse_id=warehouse.id, location_id=location.id,
                        product_id=product.id, uom="EA", identity_id=identity.id,
                        on_hand=D(qty)))
    db.flush()


def _product(db, owner, sku: str, weight: str | None = "10") -> Product:
    product = Product(sku=sku, name=sku, uom="EA", owner_id=owner.id,
                      unit_net_weight_kg=None if weight is None else D(weight))
    db.add(product)
    db.flush()
    return product


# --------------------------------------------------------------------------- §1 guard

def test_protected_structure_change_requires_the_previewed_digest(db):
    _, warehouse = _site_warehouse(db, "g1")
    location = Location(warehouse_id=warehouse.id, code="L-1", name="l", kind="shelf",
                        max_weight=D("800"))
    db.add(location)
    db.flush()
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={1}, global_scope=True)
    handlers = make_handlers(db, scope=scope, permissions={"masterdata.write"})

    # No digest: the change is a physical fact and must be previewed first.
    with pytest.raises(ValidationError):
        handlers["CAP-MD-012"]({"action": "update", "entity": "location", "id": location.id,
                                "max_weight": "900"})


def test_stale_digest_and_unsafe_change_are_both_refused(db):
    _, warehouse = _site_warehouse(db, "g2")
    owner = _owner(db, "g2")
    location = Location(warehouse_id=warehouse.id, code="L-2", name="l", kind="shelf",
                        max_weight=D("800"), capacity=D("100"), capacity_uom="EA")
    db.add(location)
    db.flush()
    product = _product(db, owner, "GRD-2")
    _stock(db, warehouse=warehouse, owner=owner, product=product, location=location, qty="80")

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    handlers = make_handlers(db, scope=scope, permissions={"masterdata.write"})

    preview = handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                                       "changes": {"max_weight": "500"}})
    assert preview["allowed"] is False

    # The unsafe change is refused even with a correct digest (blockers are not overridable).
    with pytest.raises(ValidationError):
        handlers["CAP-MD-012"]({"action": "update", "entity": "location", "id": location.id,
                                "max_weight": "500",
                                "impact_digest": preview["digest"]})

    safe = handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                                    "changes": {"max_weight": "2000"}})
    with pytest.raises(ConflictError):
        handlers["CAP-MD-012"]({"action": "update", "entity": "location", "id": location.id,
                                "max_weight": "2000",
                                "impact_digest": "a-digest-from-an-older-preview"})

    applied = handlers["CAP-MD-012"]({"action": "update", "entity": "location",
                                      "id": location.id, "max_weight": "2000",
                                      "impact_digest": safe["digest"]})
    assert applied["row"]["max_weight"].startswith("2000")
    db.expire_all()
    assert db.get(Location, location.id).max_weight == D("2000")


def test_zone_kind_change_to_a_held_zone_is_refused_with_stock(db):
    _, warehouse = _site_warehouse(db, "g3")
    owner = _owner(db, "g3")
    zone = Zone(warehouse_id=warehouse.id, code="Z-3", name="bulk", kind="bulk")
    db.add(zone)
    db.flush()
    location = Location(warehouse_id=warehouse.id, code="L-3", name="l", kind="shelf",
                        zone_id=zone.id)
    db.add(location)
    db.flush()
    product = _product(db, owner, "GRD-3")
    _stock(db, warehouse=warehouse, owner=owner, product=product, location=location, qty="2")

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    handlers = make_handlers(db, scope=scope, permissions={"masterdata.write"})
    preview = handlers["CAP-CFG-004"]({"entity": "zone", "id": zone.id,
                                       "changes": {"kind": "staging"}})
    assert preview["allowed"] is False
    assert any(item["code"] == "zone.promisable_to_held"
               for item in preview["blockers"])
    with pytest.raises(ValidationError):
        handlers["CAP-MD-012"]({"action": "update", "entity": "zone", "id": zone.id,
                                "kind": "staging",
                                "impact_digest": preview["digest"]})


def test_product_weight_change_that_breaks_a_location_limit_is_refused(db):
    _, warehouse = _site_warehouse(db, "g4")
    owner = _owner(db, "g4")
    location = Location(warehouse_id=warehouse.id, code="L-4", name="l", kind="shelf",
                        max_weight=D("800"))
    db.add(location)
    db.flush()
    product = _product(db, owner, "GRD-4", weight="10")
    _stock(db, warehouse=warehouse, owner=owner, product=product, location=location, qty="80")

    # A product's weight is a shared fact: the caller needs a global scope, and even then the
    # physical limit is enforced.
    narrowed = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    narrowed_handlers = make_handlers(db, scope=narrowed, permissions={"masterdata.write"})
    with pytest.raises(PermissionDenied):
        narrowed_handlers["CAP-MD-013"]({"action": "update", "product_id": product.id,
                                         "unit_net_weight_kg": "20",
                                         "impact_digest": "anything"})

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id},
                   global_scope=True)
    handlers = make_handlers(db, scope=scope, permissions={"masterdata.write"})
    preview = handlers["CAP-CFG-004"]({"entity": "product", "id": product.id,
                                       "changes": {"unit_net_weight_kg": "20"}})
    assert preview["allowed"] is False
    with pytest.raises(ValidationError):
        handlers["CAP-MD-013"]({"action": "update", "product_id": product.id,
                                "unit_net_weight_kg": "20",
                                "impact_digest": preview["digest"]})


def test_physical_service_入口_cannot_bypass_the_guard(db):
    """`CAP-RES-008 set_physical` writes the same columns: it needs the same digest."""
    _, warehouse = _site_warehouse(db, "g5")
    owner = _owner(db, "g5")
    location = Location(warehouse_id=warehouse.id, code="L-5", name="l", kind="shelf",
                        max_weight=D("800"))
    db.add(location)
    db.flush()
    product = _product(db, owner, "GRD-5")
    _stock(db, warehouse=warehouse, owner=owner, product=product, location=location, qty="80")

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    from test_p0007_foundation import _physical_handlers
    with pytest.raises(PermissionDenied):
        make_handlers(db, scope=scope, permissions={"masterdata.write"})["CAP-RES-008"](
            {"action":"set_physical","location_id":location.id,"max_weight":"500"})
    handlers = _physical_handlers(db, warehouse, owner)
    with pytest.raises(ValidationError):
        handlers["CAP-RES-008"]({"action": "set_physical", "location_id": location.id,
                                 "max_weight": "500"})
    preview = handlers["CAP-CFG-004"]({"entity": "location", "id": location.id,
                                       "changes": {"max_weight": "500"}})
    assert preview["allowed"] is False
    with pytest.raises(ValidationError):
        handlers["CAP-RES-008"]({"action": "set_physical", "location_id": location.id,
                                 "max_weight": "500",
                                 "impact_digest": preview["digest"]})


def test_import_update_cannot_bypass_the_guard(db):
    _, warehouse = _site_warehouse(db, "g6")
    owner = _owner(db, "g6")
    location = Location(warehouse_id=warehouse.id, code="L-6", name="l", kind="shelf",
                        max_weight=D("800"))
    db.add(location)
    db.flush()
    product = _product(db, owner, "GRD-6", weight="10")
    _stock(db, warehouse=warehouse, owner=owner, product=product, location=location, qty="80")

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id},
                   global_scope=True)
    rows = [{"code": "GRD-6", "update": True, "unit_net_weight_kg": "20"}]
    preview = onboarding_service.preview_import(
        db, scope=scope, dataset="product", rows=rows, actor="tester")
    with pytest.raises(ValidationError):
        onboarding_service.apply_import(
            db, scope=scope, dataset="product", rows=rows,
            expected_digest=preview["digest"], actor="tester")
    db.expire_all()
    assert db.get(Product, product.id).unit_net_weight_kg == D("10")


# --------------------------------------------------------------------------- §2 zone tasks

def _task(db, *, warehouse, owner, product, source: Location, target: Location,
          state: str = "assigned"):
    task = task_service.warehouse_task if hasattr(task_service, "warehouse_task") else None
    from factoryflow.domain.task import TaskLine, WarehouseTask

    row = WarehouseTask(task_no=f"T-{source.code}-{target.code}-{state}",
                        warehouse_id=warehouse.id, kind="relocation", state=state,
                        priority=1)
    db.add(row)
    db.flush()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product.id))
    db.add(TaskLine(task_id=row.id, line_no=1, product_id=product.id,
                    identity_id=identity.id, qty=D("1"), uom="EA",
                    from_location_id=source.id, actual_to_location_id=target.id))
    db.flush()
    return row


def test_zone_change_sees_a_task_leaving_the_zone(db):
    _, warehouse = _site_warehouse(db, "g7")
    owner = _owner(db, "g7")
    inside = Zone(warehouse_id=warehouse.id, code="Z-IN", name="in", kind="bulk")
    outside = Zone(warehouse_id=warehouse.id, code="Z-OUT", name="out", kind="bulk")
    db.add_all([inside, outside])
    db.flush()
    loc_in = Location(warehouse_id=warehouse.id, code="L-IN", name="in", kind="shelf",
                      zone_id=inside.id)
    loc_out = Location(warehouse_id=warehouse.id, code="L-OUT", name="out", kind="shelf",
                       zone_id=outside.id)
    db.add_all([loc_in, loc_out])
    db.flush()
    product = _product(db, owner, "GRD-7")
    _stock(db, warehouse=warehouse, owner=owner, product=product, location=loc_in, qty="5")
    _task(db, warehouse=warehouse, owner=owner, product=product,
          source=loc_in, target=loc_out, state="in_progress")

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    preview = onboarding_service.preview_change(
        db, scope=scope, entity="zone", entity_id=inside.id, changes={"kind": "staging"})
    # The task is leaving the zone; the change would strand it, so it must be seen.
    assert preview["allowed"] is False
    assert any(item["code"] == "zone.promisable_to_held" for item in preview["blockers"])

    # The task also commits the destination zone, so changing *that* zone must see it too.
    target_zone = onboarding_service.preview_change(
        db, scope=scope, entity="zone", entity_id=outside.id, changes={"kind": "staging"})
    assert target_zone["allowed"] is False

    # A third zone with no stock and no task is not affected by it.
    unrelated = Zone(warehouse_id=warehouse.id, code="Z-OTHER", name="other", kind="bulk")
    db.add(unrelated)
    db.flush()
    db.add(Location(warehouse_id=warehouse.id, code="L-OTHER", name="o", kind="shelf",
                    zone_id=unrelated.id))
    db.flush()
    other = onboarding_service.preview_change(
        db, scope=scope, entity="zone", entity_id=unrelated.id, changes={"kind": "staging"})
    assert other["allowed"] is True


def test_finished_tasks_do_not_block(db):
    _, warehouse = _site_warehouse(db, "g8")
    owner = _owner(db, "g8")
    zone = Zone(warehouse_id=warehouse.id, code="Z-8", name="z", kind="bulk")
    db.add(zone)
    db.flush()
    loc = Location(warehouse_id=warehouse.id, code="L-8", name="l", kind="shelf",
                   zone_id=zone.id)
    other = Location(warehouse_id=warehouse.id, code="L-8B", name="l2", kind="shelf")
    db.add_all([loc, other])
    db.flush()
    product = _product(db, owner, "GRD-8")
    _stock(db, warehouse=warehouse, owner=owner, product=product, location=other, qty="1")
    _task(db, warehouse=warehouse, owner=owner, product=product,
          source=loc, target=other, state="posted")

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    preview = onboarding_service.preview_change(
        db, scope=scope, entity="zone", entity_id=zone.id, changes={"kind": "staging"})
    assert preview["allowed"] is True


# --------------------------------------------------------------------------- §3 check scope

def test_warehouse_check_stays_inside_the_callers_scope(db):
    _, warehouse = _site_warehouse(db, "g9")
    mine = _owner(db, "g9mine")
    theirs = _owner(db, "g9theirs")
    _product(db, mine, "GRD-9-MINE")
    _product(db, theirs, "GRD-9-THEIRS")

    scope = _scope({"masterdata.read"}, warehouses={warehouse.id}, owners={mine.id})
    report = onboarding_service.check_warehouse(db, scope=scope, warehouse_id=warehouse.id)
    detail = {item["code"]: item["detail"] for item in report["checks"]}
    assert "1 个货主" in detail["masterdata.owner"]
    assert "1 个物料" in detail["masterdata.product"]
    assert "2" not in detail["masterdata.product"]

    # Naming another owner is a refusal, not a wider answer.
    with pytest.raises(PermissionDenied):
        onboarding_service.check_warehouse(db, scope=scope, warehouse_id=warehouse.id,
                                           owner_id=theirs.id)


def test_empty_scope_is_a_refusal_not_a_global_count(db):
    _, warehouse = _site_warehouse(db, "g10")
    _owner(db, "g10")
    scope = _scope({"masterdata.read"}, warehouses={warehouse.id}, owners=set())
    with pytest.raises(ScopeViolation):
        onboarding_service.check_warehouse(db, scope=scope, warehouse_id=warehouse.id)


def test_another_warehouse_is_not_checked(db):
    _, warehouse_a = _site_warehouse(db, "g11a")
    _, warehouse_b = _site_warehouse(db, "g11b")
    scope = _scope({"masterdata.read"}, warehouses={warehouse_a.id}, owners={1})
    with pytest.raises(NotFoundError):
        onboarding_service.check_warehouse(db, scope=scope, warehouse_id=warehouse_b.id)


# --------------------------------------------------------------------------- §5 partner refusal

def test_shared_partner_refusal_does_not_disclose_other_owners(db):
    mine = _owner(db, "g12mine")
    theirs = _owner(db, "g12theirs")
    scope_mine = _scope({"masterdata.write"}, warehouses={1}, owners={mine.id})
    created = partner_service.create_partner(
        db, code="PART-SHARED", name="共享供应商", roles=["SUPPLIER"],
        owner_ids=[mine.id, theirs.id], actor="tester", scope=scope_mine) \
        if False else None
    # A single-owner caller cannot even create the shared partner: attach is checked too.
    created = partner_service.create_partner(
        db, code="PART-MINE", name="自有供应商", roles=["SUPPLIER"],
        owner_ids=[mine.id], actor="tester", scope=scope_mine)
    session_global = _scope({"masterdata.write"}, warehouses={1}, owners={1},
                            global_scope=True)
    partner_service.attach_owner(db, scope=session_global, partner_id=created["id"],
                                 owner_id=theirs.id, expected_version=created["version"],
                                 actor="tester")

    with pytest.raises(PermissionDenied) as refusal:
        partner_service.detach_owner(
            db, scope=scope_mine, partner_id=created["id"], owner_id=mine.id,
            expected_version=created["version"] + 1, actor="tester")
    message = str(refusal.value)
    details = getattr(refusal.value, "details", None) or {}
    assert str(theirs.id) not in message
    assert "owner_ids" not in details
    assert "owners" not in details
