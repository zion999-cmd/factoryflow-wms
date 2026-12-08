"""RP-01 W4-0 — capability security admission on the trusted path.

Admission is a *gate before* the existing checks: an unadmitted capability is
refused before validation, approval or any handler side effect, even when the
caller holds the declared action permission and a valid scope.

Admission is **not** an authorisation decision. The 13 admitted capabilities still
run their own object authorisation, and being admitted does not mean W4 has
certified them.
"""

from __future__ import annotations

import json
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.models import Product, StockBalance, StockLedger
from factoryflow.security import ADMITTED_CAPABILITIES, CapabilityNotAdmitted
from factoryflow.testing import verified_test_context

D = Decimal


@pytest.fixture()
def yard(db):
    from factoryflow.domain.models import Location, Warehouse
    from factoryflow.domain.masterdata import Owner, Site, Zone
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="WH")
    db.add_all([site, wh])
    db.flush()
    owner = Owner(code=f"O{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    loc = Location(
        warehouse_id=wh.id, code=f"L{u}", name="Bulk", kind="bulk", zone_id=zone.id,
        pick_sequence=1,
    )
    dock = Location(
        warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock", zone_id=zone.id,
        pick_sequence=2,
    )
    db.add_all([loc, dock])
    db.flush()
    product = Product(sku=f"SKU{u}", name="P", uom="EA", owner_id=owner.id)
    db.add(product)
    db.flush()
    lines = [
        PostingLine(
            location_id=loc.id, product_id=product.id, qty_change=D(50), uom="EA",
            movement_type="receipt", owner_id=owner.id,
        )
    ]
    post(db, command_ref=f"rcv-{u}", payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, warehouse=wh, owner=owner, loc=loc, dock=dock, product=product)


def _client(db, yard, *, permissions, registry=None):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids={yard["warehouse"].id},
            owner_ids={yard["owner"].id},
        ),
        registry=registry or build_registry(),
    )


def _isolated_registry(base_capability="CAP-INV-015", new_id="CAP-TST-999"):
    """A registry with one extra capability that is **not** in the allowlist.

    Every registered capability is admitted now, so the admission gate can only be
    proven with an isolated test capability: it goes through the same lookup,
    permission and admission path, and the gate must refuse it (W4-5-ADMIT-3).
    """
    import dataclasses

    registry = build_registry()
    clone = dataclasses.replace(registry.get(base_capability), capability_id=new_id)
    registry.register(clone)
    return registry


def _unadmitted():
    registry = build_registry()
    return [c.capability_id for c in registry.all()
            if c.capability_id not in ADMITTED_CAPABILITIES]


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return (count(StockBalance), count(StockLedger),
            db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))).scalar_one())


# ---------------------------------------------------------------- the gate
def test_allowlist_is_the_13_wired_plus_the_6_reads_plus_the_3_writes():
    """W3 delivered 13; W4-1A-ADMIT added 6 reads; W4-2A-ADMIT added 3 writes."""
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
    registry = build_registry()
    assert {c.capability_id for c in registry.all()} >= ADMITTED_CAPABILITIES
    # W4-5-ADMIT-3 admitted the last two: the registry and the allowlist now agree.
    assert len(_unadmitted()) == 0, sorted(_unadmitted())


def test_all_unadmitted_capabilities_are_refused_on_the_trusted_path(db, yard):
    registry = build_registry()
    client = _client(db, yard, permissions={p for c in registry.all() for p in c.permissions})
    refused = []
    for capability_id in _unadmitted():
        with pytest.raises(CapabilityNotAdmitted):
            client.invoke(capability_id, {})
        refused.append(capability_id)
    assert refused == []
    assert {c.capability_id for c in registry.all()} == ADMITTED_CAPABILITIES


def test_an_isolated_capability_is_refused_before_any_business_fact(db, yard):
    """Every registered capability is admitted; the gate must still refuse this one."""
    client = _client(db, yard, permissions={"stock.read", "stock.reconcile"},
                     registry=_isolated_registry())
    before = _facts(db)
    with pytest.raises(CapabilityNotAdmitted):
        client.invoke("CAP-TST-999", {"warehouse_id": 1, "threshold": "0"})
    assert _facts(db) == before, "refusal must precede any business fact change"


def test_refusal_is_audited_without_leaking_other_owners(db, yard):
    # CAP-INV-015 is the remaining read-shaped capability outside the gate.
    client = _client(db, yard, permissions={"stock.read", "stock.reconcile"},
                     registry=_isolated_registry())
    with pytest.raises(CapabilityNotAdmitted):
        client.invoke("CAP-TST-999", {"warehouse_id": 1, "threshold": "0"})

    rows = db.execute(
        text(
            "SELECT actor_id, reason_code, sanitized_metadata FROM audit_event "
            "WHERE action = 'CAP-TST-999.refused' ORDER BY id DESC LIMIT 1"
        )
    ).all()
    assert rows, "an admission refusal must be audited"
    actor_id, reason, metadata = rows[0]
    assert actor_id == "test-principal"
    assert reason == "CAPABILITY_NOT_ADMITTED"
    assert "owner" not in str(metadata).lower()


# ------------------------------------------------------- admitted still works
def test_admitted_capabilities_keep_working(db, yard):
    client = _client(db, yard, permissions={"stock.read"})
    rows = client.invoke("CAP-MD-001", {"product_id": yard["product"].id})["rows"]
    assert rows and sum(D(r["on_hand"]) for r in rows) == D(50)


def test_admission_does_not_replace_object_authorisation(db, yard):
    """Admitted, permitted, but out of scope: the object check still refuses."""
    from factoryflow.security import ScopeViolation

    client = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"stock.read"},
            warehouse_ids={yard["warehouse"].id},
            owner_ids={yard["owner"].id + 999},
        ),
        registry=build_registry(),
    )
    rows = client.invoke("CAP-MD-001", {"product_id": yard["product"].id})["rows"]
    assert rows == [], "the scope still filters, admission grants nothing"


# ------------------------------------------------- client cannot self-extend
def test_caller_cannot_extend_the_allowlist(db, yard):
    client = _client(db, yard, permissions={"stock.read", "stock.reconcile"},
                     registry=_isolated_registry())
    # Neither a payload field, nor a permission, nor an attribute changes the gate.
    with pytest.raises(CapabilityNotAdmitted):
        client.invoke(
            "CAP-TST-999",
            {"warehouse_id": 1, "threshold": "0",
             "admitted": True, "capability_admitted": True},
        )
    assert "CAP-TST-999" not in ADMITTED_CAPABILITIES
    assert isinstance(ADMITTED_CAPABILITIES, frozenset), "the allowlist is immutable"


def test_legacy_path_is_not_a_production_evidence(db, yard):
    """The legacy granted= path still runs, but it is not an admission decision."""
    legacy = CapabilityClient(db, granted={"task.read"}, registry=build_registry())
    assert legacy.context is None
    # It is reachable only in-process, never through the HTTP surface.
    from factoryflow.api import routes

    source = open(routes.__file__, encoding="utf-8").read()
    assert "CapabilityClient" not in source, "no HTTP entry may wire the legacy path"


def test_registry_permissions_are_unchanged_by_admission():
    manifest = {c.capability_id: c.permissions for c in build_registry().all()}
    assert manifest["CAP-OUT-003"] == ("outbound.reserve",)
    assert manifest["CAP-MD-001"] == ("stock.read",)
