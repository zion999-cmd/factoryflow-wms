"""P0007 foundation — definitions, roles, partners, onboarding, scope.

These tests exercise the foundation surface the way the console and the API use it: through the
capability handlers with a real data scope, against real rows. They are refusal-first, because the
failure modes that matter here are *silent* ones: a scope that filters in Python instead of SQL, a
"fixed" vocabulary that turns out to be writable, a preview that authorises a change against a
different warehouse state, an import that half-succeeds.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.capabilities.config_handlers import build_handlers
from factoryflow.domain.definitions import DefinitionItem
from factoryflow.domain.masterdata import Owner, Site, Uom, Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, Warehouse
from factoryflow.errors import AppError, ConflictError, ValidationError
from factoryflow.identity.permissions import (
    ROLE_TEMPLATES,
    assert_can_grant,
    assert_known,
    known_permissions,
    seed_role_templates,
)
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import DataScope
from factoryflow.services import definition_service, onboarding_service, partner_service

D = Decimal


# --------------------------------------------------------------------------- helpers

def _context(permissions: set[str], *, warehouses: set[int] | None = None,
             owners: set[int] | None = None, global_scope: bool = False):
    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    return build_authorization_context(
        principal=TrustedPrincipal(principal_id="tester", principal_type=PrincipalType.USER),
        permissions=frozenset(permissions),
        warehouse_ids=frozenset(warehouses or ()),
        owner_ids=frozenset(owners or ()),
        session_id="test-session", global_scope=global_scope)


def _scope(permissions: set[str], *, warehouses: set[int] | None = None,
           owners: set[int] | None = None, global_scope: bool = False) -> DataScope:
    return DataScope.from_context(_context(permissions, warehouses=warehouses, owners=owners,
                                           global_scope=global_scope))


def _physical_handlers(db, warehouse, owner, *, global_scope=False):
    """Physical changes reauthorise the real caller after acquiring the locks."""
    from sqlalchemy.orm import sessionmaker
    from factoryflow.identity import DatabaseCredentialVerifier
    from factoryflow.capabilities.contracts import make_handlers
    from test_p00051_capability_http_matrix import operator

    rights = {"masterdata.write"}
    if global_scope:
        rights.add("*.global")
    auth = operator(db, {"wh": warehouse, "ox": owner}, permissions=rights)
    verifier = DatabaseCredentialVerifier(sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    ctx = verifier.verify(auth["Authorization"].removeprefix("Bearer "))
    assert ctx.global_scope == global_scope
    return make_handlers(db, scope=DataScope.from_context(ctx), permissions=ctx.permissions,
                         principal=ctx.principal.principal_id, context=ctx)


def _handlers(db, scope, permissions: set[str]):
    return build_handlers(db, scope=scope, actor="tester", permissions=permissions)


def _site_warehouse(db, code: str) -> tuple[Site, Warehouse]:
    site = Site(code=f"S-{code}", name=f"site {code}")
    db.add(site)
    db.flush()
    warehouse = Warehouse(code=f"WH-{code}", name=f"warehouse {code}", site_id=site.id)
    db.add(warehouse)
    db.flush()
    return site, warehouse


def _ensure_uom(db, code: str = "EA", name: str = "件") -> None:
    if db.scalar(select(Uom).where(Uom.code == code)) is None:
        db.add(Uom(code=code, name=name))
        db.flush()


def _owner(db, code: str) -> Owner:
    owner = Owner(code=f"OW-{code}", name=f"owner {code}")
    db.add(owner)
    db.flush()
    return owner


# --------------------------------------------------------------------------- definitions

def test_fixed_vocabulary_is_published_from_code_and_is_not_writable(db):
    scope = _scope({"masterdata.read", "config.manage"}, global_scope=True)
    handlers = _handlers(db, scope, {"masterdata.read", "config.manage"})

    groups = handlers["CAP-CFG-001"]({"action": "list_groups"})["groups"]
    fixed = {group["code"] for group in groups if group["kind"] == "fixed"}
    assert {"zone.kind", "location.kind", "quality.status", "hu.mixing_policy"} <= fixed
    assert all(group["editable"] is False for group in groups if group["kind"] == "fixed")

    items = handlers["CAP-CFG-001"]({"action": "list_items", "group": "zone.kind",
                                     "limit": 50})
    codes = [row["code"] for row in items["rows"]]
    assert "staging" in codes and "in_transit" in codes
    assert all(row["editable"] is False for row in items["rows"])

    with pytest.raises(ValidationError):
        handlers["CAP-CFG-002"]({"action": "create", "group": "zone.kind", "code": "WEIRD",
                                 "name": "非标准库区"})


def test_configurable_group_create_update_version_conflict_and_disable(db):
    scope = _scope({"masterdata.read", "config.manage"}, global_scope=True)
    handlers = _handlers(db, scope, {"masterdata.read", "config.manage"})

    created = handlers["CAP-CFG-002"]({"action": "create", "group": "product.category",
                                       "code": "BULKMAT", "name": "散装原料"})["item"]
    assert created["editable"] is True and created["version"] == 1

    updated = handlers["CAP-CFG-002"]({"action": "update", "group": "product.category",
                                       "code": "BULKMAT", "name": "散装物料",
                                       "expected_version": 1})["item"]
    assert updated["version"] == 2 and updated["name"] == "散装物料"

    with pytest.raises(ConflictError):
        handlers["CAP-CFG-002"]({"action": "update", "group": "product.category",
                                 "code": "BULKMAT", "name": "过期写入",
                                 "expected_version": 1})

    disabled = handlers["CAP-CFG-002"]({"action": "disable", "group": "product.category",
                                        "code": "BULKMAT", "expected_version": 2})["item"]
    assert disabled["active"] is False

    # A disabled code stays readable (history) but may not be used for new business.
    row = definition_service.describe(db, group="product.category", code="BULKMAT")
    assert row["active"] is False
    with pytest.raises(ValidationError):
        definition_service.assert_code_usable(db, group="product.category", code="BULKMAT")


def test_definition_write_requires_config_manage_and_global_scope(db):
    narrow = _scope({"masterdata.read"}, warehouses={1}, owners={1})
    handlers = _handlers(db, narrow, {"masterdata.read"})
    with pytest.raises(PermissionDenied):
        handlers["CAP-CFG-002"]({"action": "create", "group": "product.category",
                                 "code": "NOPE", "name": "x"})

    scoped = _scope({"masterdata.read", "config.manage"}, warehouses={1}, owners={1})
    handlers = _handlers(db, scoped, {"masterdata.read", "config.manage"})
    with pytest.raises(PermissionDenied):
        handlers["CAP-CFG-002"]({"action": "create", "group": "product.category",
                                 "code": "NOPE", "name": "x"})


def test_seed_is_idempotent_and_never_overwrites_a_customer_edit(db):
    from factoryflow.services import standard_seed

    standard_seed.seed_definitions(db)
    # A customer edit on a seeded code must survive a re-run (the seed only inserts).
    row = db.scalar(select(DefinitionItem).where(
        DefinitionItem.group_code == "product.category", DefinitionItem.code == "RAW"))
    if row is None:  # another test may have removed it; create the same situation explicitly
        row = DefinitionItem(group_code="product.category", code="RAW", name="原料",
                             active=True, version=1)
        db.add(row)
        db.flush()
    row.name = "原料（本厂叫法）"
    row.active = False
    db.flush()

    again = standard_seed.seed_definitions(db)
    assert again["product.category"] == [] and again["reason"] == []
    db.refresh(row)
    assert row.name == "原料（本厂叫法）" and row.active is False

    # A brand-new code is the only thing a seed adds, and only once.
    db.delete(row)
    db.flush()
    created = standard_seed.seed_definitions(db)
    assert "RAW" in created["product.category"]
    assert standard_seed.seed_definitions(db)["product.category"] == []


# --------------------------------------------------------------------------- permissions

def test_permission_catalog_covers_contracts_and_refuses_unknown_strings():
    known = known_permissions()
    assert {"masterdata.read", "config.manage", "approval.read", "hu.type.manage",
            "carrier.type.manage", "admin.identity", "*.global"} <= set(known)
    assert_known({"masterdata.read"})
    with pytest.raises(ValidationError):
        assert_known({"masterdata.read", "invented.permission"})


def test_role_templates_only_reference_declared_permissions():
    for template in ROLE_TEMPLATES:
        assert_known(set(template.permissions))
        # A template never carries a business write it does not need.
        assert template.code != "platform-admin" or "inbound.write" not in template.permissions


def test_role_editing_cannot_mint_a_broader_reach():
    # A role manager may assign ordinary business permissions (that is what templates are for)…
    assert_can_grant({"admin.identity", "masterdata.read"},
                     {"masterdata.read", "inbound.write", "outbound.ship"})
    # …but not a scope or platform authority it does not itself hold.
    with pytest.raises(PermissionDenied):
        assert_can_grant({"admin.identity"}, {"*.global"})
    with pytest.raises(PermissionDenied):
        assert_can_grant({"masterdata.read"}, {"admin.identity"})
    assert_can_grant({"admin.identity", "*.global"}, {"*.global"})


def test_role_templates_are_seeded_once_and_disabled_roles_stop_granting(db):
    from factoryflow.identity import (
        AppPrincipal,
        AppRole,
        create_principal,
        grant_role,
        principal_permissions,
        set_role_active,
    )

    created = seed_role_templates(db)
    # Idempotent: a second call creates nothing, and whatever was created is a known template.
    assert set(created) <= {template.code for template in ROLE_TEMPLATES}
    assert seed_role_templates(db) == []

    principal = create_principal(db, code="templates-approver", kind="user",
                                 password="password-12345")
    grant_role(db, code=principal.code, role_code="independent-approver", actor="test")
    db.flush()
    permissions = principal_permissions(db, principal)
    assert permissions == {"approval.read", "approval.decide", "masterdata.read"}
    # The reviewer is not a warehouse operator.
    assert "inbound.write" not in permissions

    role = db.scalar(select(AppRole).where(AppRole.code == "independent-approver"))
    set_role_active(db, code=role.code, active=False, expected_version=role.version)
    db.flush()
    assert principal_permissions(db, principal) == frozenset()


# --------------------------------------------------------------------------- master data scope

def test_masterdata_query_scopes_in_sql_and_never_leaks_another_warehouse(db):
    _, warehouse_a = _site_warehouse(db, "sc1a")
    _, warehouse_b = _site_warehouse(db, "sc1b")
    zone_a = Zone(warehouse_id=warehouse_a.id, code="SAME", name="A zone", kind="bulk")
    zone_b = Zone(warehouse_id=warehouse_b.id, code="SAME", name="B zone", kind="bulk")
    db.add_all([zone_a, zone_b])
    db.flush()

    narrow = _scope({"masterdata.read"}, warehouses={warehouse_a.id}, owners={1})
    handlers = _handlers(db, narrow, {"masterdata.read"})
    rows = handlers["CAP-CFG-003"]({"action": "list", "entity": "zone", "limit": 100})["rows"]
    codes = {row["code"] for row in rows}
    assert "SAME" in codes
    assert all(row["warehouse_id"] == warehouse_a.id for row in rows)
    assert handlers["CAP-CFG-003"]({"action": "list", "entity": "zone"})["total"] <= 1

    # Describing by a bare code is ambiguous across warehouses and must be refused.
    with pytest.raises(ValidationError):
        handlers["CAP-CFG-003"]({"action": "describe", "entity": "zone", "code": "SAME"})

    # With the warehouse named, the stable object is returned; the other warehouse is invisible.
    row = handlers["CAP-CFG-003"]({"action": "describe", "entity": "zone", "code": "SAME",
                                   "warehouse_id": warehouse_a.id})["row"]
    assert row["id"] == zone_a.id
    with pytest.raises(AppError):
        handlers["CAP-CFG-003"]({"action": "describe", "entity": "zone", "code": "SAME",
                                 "warehouse_id": warehouse_b.id})


def test_product_and_owner_visibility_follow_the_owner_scope(db):
    owner_a = _owner(db, "pa")
    owner_b = _owner(db, "pb")
    product_a = Product(sku=f"SKU-{owner_a.code}", name="A product", uom="EA",
                        owner_id=owner_a.id)
    product_b = Product(sku=f"SKU-{owner_b.code}", name="B product", uom="EA",
                        owner_id=owner_b.id)
    db.add_all([product_a, product_b])
    db.flush()

    scope = _scope({"masterdata.read"}, warehouses={1}, owners={owner_a.id})
    handlers = _handlers(db, scope, {"masterdata.read"})
    rows = handlers["CAP-CFG-003"]({"action": "list", "entity": "product",
                                    "limit": 100})["rows"]
    assert {row["sku"] for row in rows} == {product_a.sku}
    with pytest.raises(AppError):
        handlers["CAP-CFG-003"]({"action": "describe", "entity": "product",
                                 "id": product_b.id})


def test_structure_write_resolves_by_id_and_refuses_ambiguity(db):
    """The old `code`-only lookup edited whichever warehouse came first."""
    from factoryflow.capabilities.contracts import make_handlers

    _, warehouse_a = _site_warehouse(db, "wr1a")
    _, warehouse_b = _site_warehouse(db, "wr1b")
    zone_a = Zone(warehouse_id=warehouse_a.id, code="DUP", name="A", kind="bulk")
    zone_b = Zone(warehouse_id=warehouse_b.id, code="DUP", name="B", kind="bulk")
    db.add_all([zone_a, zone_b])
    db.flush()

    scope = _scope({"masterdata.write"}, warehouses={warehouse_a.id, warehouse_b.id},
                   owners={1}, global_scope=True)
    handlers = make_handlers(db, scope=scope, permissions={"masterdata.write"})
    with pytest.raises(ValidationError):
        handlers["CAP-MD-012"]({"action": "update", "entity": "zone", "code": "DUP",
                                "name": "ambiguous"})
    # By stable id the right row is edited and the other one is untouched.
    handlers["CAP-MD-012"]({"action": "update", "entity": "zone", "id": zone_a.id,
                            "name": "renamed A"})   # name only: no impact preview needed
    db.refresh(zone_a)
    db.refresh(zone_b)
    assert zone_a.name == "renamed A" and zone_b.name == "B"


def test_structure_list_is_scoped(db):
    from factoryflow.capabilities.contracts import make_handlers

    _, warehouse_a = _site_warehouse(db, "sl1a")
    _, warehouse_b = _site_warehouse(db, "sl1b")
    db.add_all([Location(warehouse_id=warehouse_a.id, code="LA", name="A", kind="shelf"),
                Location(warehouse_id=warehouse_b.id, code="LB", name="B", kind="shelf")])
    db.flush()
    scope = _scope({"masterdata.write"}, warehouses={warehouse_a.id}, owners={1})
    handlers = make_handlers(db, scope=scope, permissions={"masterdata.write"})
    rows = handlers["CAP-MD-012"]({"action": "list", "entity": "location"})["rows"]
    assert {row["code"] for row in rows} == {"LA"}


def test_location_kind_and_type_must_agree(db):
    from factoryflow.domain.masterdata import LocationType
    from factoryflow.services import masterdata_service

    _, warehouse = _site_warehouse(db, "kind1")
    dock_type = LocationType(code="DOCK-T", name="dock type", kind="dock", allocatable=False)
    db.add(dock_type)
    db.flush()
    with pytest.raises(ValidationError):
        masterdata_service.create_location(
            db, warehouse_id=warehouse.id, code="X1", name="x", kind="shelf",
            location_type_id=dock_type.id)
    with pytest.raises(ValidationError):
        masterdata_service.create_location(
            db, warehouse_id=warehouse.id, code="X2", name="x", kind="bin")
    location = masterdata_service.create_location(
        db, warehouse_id=warehouse.id, code="X3", name="x", kind="dock",
        location_type_id=dock_type.id)
    assert location.kind == "dock"


# --------------------------------------------------------------------------- partners

def test_partner_scope_links_and_last_link_protection(db):
    owner_a = _owner(db, "prta")
    owner_b = _owner(db, "prtb")
    scope = _scope({"masterdata.write"}, warehouses={1}, owners={owner_a.id})

    created = partner_service.create_partner(
        db, code="SUP-1", name="示例供应商", roles=["SUPPLIER"], owner_ids=[owner_a.id],
        actor="tester", scope=scope)
    assert created["roles"] == ["SUPPLIER"] and created["owner_ids"] == [owner_a.id]

    # A caller cannot pull the partner into an owner it does not hold.
    with pytest.raises(PermissionDenied):
        partner_service.attach_owner(db, scope=scope, partner_id=created["id"],
                                     owner_id=owner_b.id, expected_version=created["version"],
                                     actor="tester")

    # The last owner link is never removed: disable the partner instead.
    with pytest.raises(ValidationError):
        partner_service.detach_owner(db, scope=scope, partner_id=created["id"],
                                     owner_id=owner_a.id, expected_version=created["version"],
                                     actor="tester")

    # Another owner's scope does not see it at all.
    other = _scope({"masterdata.write"}, warehouses={1}, owners={owner_b.id})
    listed = partner_service.list_partners(db, scope=other)
    assert all(row["code"] != "SUP-1" for row in listed["rows"])
    with pytest.raises(AppError):
        partner_service.describe_partner(db, scope=other, code="SUP-1")


# --------------------------------------------------------------------------- onboarding

def test_template_preview_apply_digest_and_partial_selection(db):
    _, warehouse = _site_warehouse(db, "tpl1")
    scope = _scope({"masterdata.read", "config.manage", "masterdata.write"},
                   warehouses={warehouse.id}, owners={1}, global_scope=True)

    preview = onboarding_service.preview_template(
        db, scope=scope, template_code="rack-warehouse", warehouse_id=warehouse.id,
        area_codes=["STORAGE", "PICK"])
    assert [item["code"] for item in preview["objects"]] == ["STORAGE", "PICK"]
    assert all(item["action"] == "create" for item in preview["objects"])

    result = onboarding_service.apply_template(
        db, scope=scope, template_code="rack-warehouse", warehouse_id=warehouse.id,
        expected_digest=preview["digest"], area_codes=["STORAGE", "PICK"], actor="tester")
    assert {item["code"] for item in result["created"]} == {"STORAGE", "PICK"}

    # Repeating is idempotent; a stale digest is refused.
    again = onboarding_service.preview_template(
        db, scope=scope, template_code="rack-warehouse", warehouse_id=warehouse.id,
        area_codes=["STORAGE", "PICK"])
    assert all(item["action"] == "exists" for item in again["objects"])
    with pytest.raises(ConflictError):
        onboarding_service.apply_template(
            db, scope=scope, template_code="rack-warehouse", warehouse_id=warehouse.id,
            expected_digest="stale-digest", area_codes=["STORAGE"], actor="tester")


def test_template_apply_creates_no_location_capacity_or_stock(db):
    _, warehouse = _site_warehouse(db, "tpl2")
    scope = _scope({"masterdata.read", "config.manage", "masterdata.write"},
                   warehouses={warehouse.id}, owners={1}, global_scope=True)
    preview = onboarding_service.preview_template(
        db, scope=scope, template_code="flat-warehouse", warehouse_id=warehouse.id)
    onboarding_service.apply_template(
        db, scope=scope, template_code="flat-warehouse", warehouse_id=warehouse.id,
        expected_digest=preview["digest"], area_codes=None, actor="tester")
    db.flush()
    assert db.scalar(select(Location).where(Location.warehouse_id == warehouse.id)) is None
    assert db.scalar(select(StockBalance).where(
        StockBalance.warehouse_id == warehouse.id)) is None


def test_check_warehouse_reports_blockers_not_a_fake_pass(db):
    _, warehouse = _site_warehouse(db, "chk1")
    scope = _scope({"masterdata.read"}, warehouses={warehouse.id}, owners={1},
                   global_scope=True)
    result = onboarding_service.check_warehouse(db, scope=scope, warehouse_id=warehouse.id)
    codes = {item["code"]: item["status"] for item in result["checks"]}
    assert result["summary"]["ready"] is False
    assert codes["warehouse.locations"] == "blocker"
    assert codes["flow.receiving"] == "blocker"

    owner = _owner(db, "chk1")
    uom = db.scalar(select(Uom).where(Uom.code == "EA"))
    if uom is None:
        uom = Uom(code="EA", name="件")
        db.add(uom)
    db.add(Product(sku="CHK-1", name="p", uom="EA", owner_id=owner.id))
    db.add(Location(warehouse_id=warehouse.id, code="DOCK-1", name="dock", kind="dock"))
    db.add(Location(warehouse_id=warehouse.id, code="STG-1", name="staging", kind="staging"))
    db.flush()
    result = onboarding_service.check_warehouse(db, scope=scope, warehouse_id=warehouse.id)
    codes = {item["code"]: item["status"] for item in result["checks"]}
    assert codes["flow.receiving"] == "pass" and codes["flow.shipping"] == "pass"


def test_impact_preview_refuses_a_limit_below_the_load(db):
    _, warehouse = _site_warehouse(db, "imp1")
    owner = _owner(db, "imp1")
    product = Product(sku="IMP-1", name="p", uom="EA", owner_id=owner.id,
                      unit_net_weight_kg=D("10"))
    db.add(product)
    db.flush()
    location = Location(warehouse_id=warehouse.id, code="L-1", name="l", kind="shelf",
                        max_weight=D("800"), capacity=D("100"), capacity_uom="EA",
                        mixing="mixed", access="ground")
    db.add(location)
    db.flush()
    identity = InventoryIdentity(owner_id=owner.id, product_id=product.id, uom="EA",
                                quality_status="AVAILABLE")
    db.add(identity)
    db.flush()
    db.add(StockBalance(warehouse_id=warehouse.id, location_id=location.id,
                        product_id=product.id, uom="EA",
                        identity_id=identity.id, on_hand=D("80")))
    db.flush()

    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    preview = onboarding_service.preview_change(
        db, scope=scope, entity="location", entity_id=location.id,
        changes={"max_weight": "500"})
    assert preview["allowed"] is False
    assert any(item["code"] == "weight.below_load" for item in preview["blockers"])

    safe = onboarding_service.preview_change(
        db, scope=scope, entity="location", entity_id=location.id,
        changes={"max_weight": "2000"})
    assert safe["allowed"] is True and safe["digest"]

    with pytest.raises(ValidationError):
        onboarding_service.preview_change(
            db, scope=scope, entity="location", entity_id=location.id,
            changes={"max_weight": "NaN"})
    with pytest.raises(ValidationError):
        onboarding_service.preview_change(
            db, scope=scope, entity="location", entity_id=location.id,
            changes={"unsupported_field": "x"})


def test_impact_preview_refuses_narrowing_mixing_under_two_products(db):
    _, warehouse = _site_warehouse(db, "imp2")
    owner = _owner(db, "imp2")
    location = Location(warehouse_id=warehouse.id, code="L-2", name="l", kind="shelf")
    db.add(location)
    db.flush()
    for index, sku in enumerate(("IMP2-A", "IMP2-B"), start=1):
        product = Product(sku=sku, name=sku, uom="EA", owner_id=owner.id)
        db.add(product)
        db.flush()
        identity = InventoryIdentity(owner_id=owner.id, product_id=product.id, uom="EA",
                                     quality_status="AVAILABLE")
        db.add(identity)
        db.flush()
        db.add(StockBalance(warehouse_id=warehouse.id, location_id=location.id,
                            product_id=product.id, uom="EA",
                            identity_id=identity.id, on_hand=D("1")))
    db.flush()
    scope = _scope({"masterdata.write"}, warehouses={warehouse.id}, owners={owner.id})
    preview = onboarding_service.preview_change(
        db, scope=scope, entity="location", entity_id=location.id,
        changes={"mixing": "single_sku"})
    assert preview["allowed"] is False
    assert any(item["code"] == "mixing.multiple_products" for item in preview["blockers"])


def test_import_preview_apply_is_all_or_nothing_and_digest_bound(db):
    owner = _owner(db, "imp3")
    _ensure_uom(db, "EA")
    scope = _scope({"masterdata.write"}, warehouses={1}, owners={owner.id})
    rows = [
        {"code": "IMP-A", "name": "A", "uom": "EA", "owner_id": owner.id},
        {"code": "IMP-B", "name": "B", "uom": "EA", "owner_id": owner.id},
    ]
    preview = onboarding_service.preview_import(
        db, scope=scope, dataset="product", rows=rows, actor="tester")
    assert preview["summary"]["create"] == 2

    with pytest.raises(ConflictError):
        onboarding_service.apply_import(db, scope=scope, dataset="product", rows=rows,
                                        expected_digest="stale", actor="tester")

    applied = onboarding_service.apply_import(
        db, scope=scope, dataset="product", rows=rows,
        expected_digest=preview["digest"], actor="tester")
    assert applied["created"] == 2

    # A batch with one invalid row creates nothing at all.
    bad = [{"code": "IMP-C", "name": "C", "uom": "EA", "owner_id": owner.id},
           {"code": "IMP-C", "name": "duplicate", "uom": "EA", "owner_id": owner.id}]
    preview_bad = onboarding_service.preview_import(
        db, scope=scope, dataset="product", rows=bad, actor="tester")
    assert preview_bad["summary"]["invalid"] >= 1 or preview_bad["summary"]["conflict"] >= 1
    with pytest.raises(ValidationError):
        onboarding_service.apply_import(db, scope=scope, dataset="product", rows=bad,
                                        expected_digest=preview_bad["digest"], actor="tester")
    assert db.scalar(select(Product).where(Product.sku == "IMP-C")) is None


def test_import_cannot_create_a_product_for_another_owners_scope(db):
    _ensure_uom(db)
    owner_a = _owner(db, "imp4a")
    owner_b = _owner(db, "imp4b")
    scope = _scope({"masterdata.write"}, warehouses={1}, owners={owner_a.id})
    rows = [{"code": "IMP-X", "name": "X", "uom": "EA", "owner_id": owner_b.id}]
    preview = onboarding_service.preview_import(
        db, scope=scope, dataset="product", rows=rows, actor="tester")
    assert preview["summary"]["invalid"] == 1
    with pytest.raises(ValidationError):
        onboarding_service.apply_import(db, scope=scope, dataset="product", rows=rows,
                                        expected_digest=preview["digest"], actor="tester")


def test_category_must_exist_and_be_active_for_a_product(db):
    _ensure_uom(db)
    owner = _owner(db, "imp5")
    scope = _scope({"masterdata.write", "config.manage"}, warehouses={1}, owners={owner.id},
                   global_scope=True)
    rows = [{"code": "IMP-CAT", "name": "x", "uom": "EA", "owner_id": owner.id,
             "category": "NOT-A-CATEGORY"}]
    preview = onboarding_service.preview_import(
        db, scope=scope, dataset="product", rows=rows, actor="tester")
    assert preview["summary"]["invalid"] == 1
