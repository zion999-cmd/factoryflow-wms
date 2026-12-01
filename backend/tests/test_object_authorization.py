"""RP-01 W3 — object authorisation and scoped data access (real PostgreSQL).

Two warehouses, two owners, the *same SKU* stocked under both owners and in both
warehouses. A principal holding only part of that grid must never see, or be able
to touch, the rest - and the refusal must leave the facts untouched.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from factoryflow.api.deps import get_verifier
from factoryflow.api.errors import install_error_handlers
from factoryflow.api.routes import router as routes_router
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.models import Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.security import ScopeViolation, StaticTokenVerifier
from factoryflow.security.authorization import DataScope, authorize_object, scoped_query
from factoryflow.testing import verified_test_context

D = Decimal


# --------------------------------------------------------------------- fixture
def _grid(db):
    """2 warehouses x 2 owners, same SKU, stock in each cell."""
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.masterdata import Owner, Site, Zone
    from factoryflow.domain.reservation import ReservationGroup  # noqa: F401
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh_a = Warehouse(code=f"WHA{u}", name="A")
    wh_b = Warehouse(code=f"WHB{u}", name="B")
    db.add_all([site, wh_a, wh_b])
    db.flush()
    owner_x = Owner(code=f"OX{u}", name="Owner X")
    owner_y = Owner(code=f"OY{u}", name="Owner Y")
    db.add_all([owner_x, owner_y])
    db.flush()

    cells = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        db.add(zone)
        db.flush()
        loc = Location(
            warehouse_id=wh.id, code=f"L{u}-{wh.id}", name="Bulk", kind="bulk",
            zone_id=zone.id, pick_sequence=1,
        )
        db.add(loc)
        db.flush()
        cells[wh.id] = loc

    product = Product(sku=f"SKU{u}", name="Shared SKU", uom="EA")
    db.add(product)
    db.flush()

    created = []
    for owner, qty in ((owner_x, D(100)), (owner_y, D(70))):
        for wh in (wh_a, wh_b):
            hu = HandlingUnit(
                code=f"HU{u}-{owner.id}-{wh.id}", owner_id=owner.id, warehouse_id=wh.id,
                hu_type="pallet", status="open",
            )
            db.add(hu)
            db.flush()
            lines = [
                PostingLine(
                    location_id=cells[wh.id].id,
                    product_id=product.id,
                    qty_change=qty,
                    uom="EA",
                    movement_type="receipt",
                    owner_id=owner.id,
                    hu_id=hu.id,
                )
            ]
            post(
                db,
                command_ref=f"rcv-{uuid4().hex[:10]}",
                payload_hash=compute_payload_hash(lines),
                lines=lines,
            )
            created.append((wh.id, owner.id, qty))
    db.commit()
    return {
        "site": site, "wh_a": wh_a, "wh_b": wh_b, "owner_x": owner_x,
        "owner_y": owner_y, "product": product, "loc_a": cells[wh_a.id],
        "loc_b": cells[wh_b.id], "cells": cells,
    }


@pytest.fixture()
def grid(db):
    return _grid(db)


def _client(db, *, permissions=("stock.read",), **scope):
    return CapabilityClient(
        db, context=verified_test_context(permissions=set(permissions), **scope),
        registry=build_registry(),
    )


def _identity_ids(db, wh_id, owner_id):
    from factoryflow.domain.models import InventoryIdentity

    return [
        r for r in db.execute(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id == owner_id,
            )
        ).scalars()
    ]


# ------------------------------------------------------------------ W3-E 1,2,3
def test_same_sku_other_owner_is_invisible(db, grid):
    client = _client(
        db, warehouse_ids={grid["wh_a"].id, grid["wh_b"].id},
        owner_ids={grid["owner_x"].id},
        permissions={"stock.read", "inbound.receive"},
    )
    rows = client.invoke("CAP-MD-001", {"product_id": grid["product"].id})["rows"]
    assert rows, "the authorised owner's stock is visible"
    assert {r["owner_id"] for r in rows} == {grid["owner_x"].id}
    assert sum(D(r["on_hand"]) for r in rows) == D(200)  # 100 in each warehouse


def test_same_sku_other_warehouse_is_invisible(db, grid):
    client = _client(db, warehouse_ids={grid["wh_a"].id},
                     owner_ids={grid["owner_x"].id, grid["owner_y"].id})
    rows = client.invoke("CAP-MD-001", {"product_id": grid["product"].id})["rows"]
    assert {r["location_id"] for r in rows} == {grid["loc_a"].id}
    assert sum(D(r["on_hand"]) for r in rows) == D(170)  # 100 X + 70 Y, warehouse A only


def test_scope_without_owner_parameter_still_filters(db, grid):
    """No owner_id in the request: the trusted scope is what restricts the query."""
    client = _client(db, warehouse_ids={grid["wh_b"].id}, owner_ids={grid["owner_y"].id})
    rows = client.invoke("CAP-MD-001", {"product_id": grid["product"].id})["rows"]
    assert len(rows) == 1
    assert rows[0]["owner_id"] == grid["owner_y"].id
    assert rows[0]["location_id"] == grid["loc_b"].id


def test_out_of_scope_parameters_are_refused(db, grid):
    client = _client(db, warehouse_ids={grid["wh_a"].id}, owner_ids={grid["owner_x"].id})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-INV-014", {
            "location_id": grid["loc_b"].id, "identity_id": _identity_ids(
                db, grid["wh_b"].id, grid["owner_y"].id
            )[0],
        })


# ---------------------------------------------------------------------- W3-E 5
def test_hu_of_another_owner_reads_as_unknown(db, grid):
    from factoryflow.domain.hu import HandlingUnit

    other = db.execute(
        select(HandlingUnit).where(HandlingUnit.owner_id == grid["owner_y"].id)
    ).scalars().first()
    client = _client(db, warehouse_ids={grid["wh_a"].id}, owner_ids={grid["owner_x"].id})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-HU-007", {"hu_code": other.code})


# ------------------------------------------------------------------- W3-E 7,8
def test_batch_with_one_out_of_scope_object_fails_whole(db, grid):
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    in_scope = db.get(Location, grid["loc_a"].id)
    out_of_scope = db.get(Location, grid["loc_b"].id)
    authorize_object(db, scope, in_scope)  # alone: fine
    with pytest.raises(ScopeViolation):
        authorize_object(db, scope, out_of_scope)
    # The refusal happens before any write: facts unchanged.
    assert _on_hand(db, grid["product"].id) == D(340)


def test_scoped_query_filters_in_sql(db, grid):
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    stmt = scoped_query(select(func.count()).select_from(StockBalance), StockBalance, scope)
    counted = db.execute(stmt).scalar_one()
    total = db.execute(select(func.count()).select_from(StockBalance)).scalar_one()
    assert counted < total, "the database, not the caller, applies the restriction"


# ------------------------------------------------------ W3-E 6 / facts untouched
def test_cross_owner_write_is_refused_and_changes_nothing(db, grid):
    from factoryflow.services import inbound_service

    before = _facts(db)
    client = _client(
        db, warehouse_ids={grid["wh_a"].id}, owner_ids={grid["owner_x"].id},
        permissions={"stock.read", "inbound.write"},
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-IN-006", {
            "order_no": f"IN-{uuid4().hex[:8]}",
            "owner_id": grid["owner_y"].id,
            "warehouse_id": grid["wh_a"].id,
            "lines": [{"product_id": grid["product"].id, "expected_qty": "10"}],
        })
    assert _facts(db) == before, "a refused write must not change any business fact"

    rows = db.execute(
        text("SELECT reason_code FROM audit_event WHERE action = 'CAP-IN-006.refused' "
             "ORDER BY id DESC LIMIT 1")
    ).all()
    assert rows and rows[0][0] == "SCOPE_VIOLATION"


def test_inbound_order_of_another_owner_is_refused(db, grid):
    from factoryflow.domain.inbound import InboundOrder
    from factoryflow.services import inbound_service

    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=grid["owner_y"].id,
        warehouse_id=grid["wh_b"].id,
        lines=[InboundLineInput(product_id=grid["product"].id, expected_qty=D(10))],
    )
    db.commit()
    before = _facts(db)
    client = _client(
        db, warehouse_ids={grid["wh_a"].id, grid["wh_b"].id},
        owner_ids={grid["owner_x"].id},
        permissions={"stock.read", "inbound.receive"},
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-IN-007", {
            "receipt_no": f"RC-{uuid4().hex[:8]}",
            "inbound_order_id": order.id,
            "dock_location_id": grid["loc_b"].id,
        })
    assert _facts(db) == before


# ----------------------------------------------------------------- W3-E 9, 10
def test_legitimate_principal_keeps_the_business_cycle(db, grid):
    client = _client(db, warehouse_ids={grid["wh_a"].id}, owner_ids={grid["owner_x"].id})
    rows = client.invoke("CAP-MD-001", {"product_id": grid["product"].id})["rows"]
    assert sum(D(r["on_hand"]) for r in rows) == D(100)


def test_public_error_does_not_leak_identifiers(db, grid):
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(routes_router)
    verifier = StaticTokenVerifier({
        "tok-partial": {
            "principal_id": "u-partial", "permissions": ["stock.read"],
            "warehouse_ids": [grid["wh_a"].id], "owner_ids": [grid["owner_x"].id],
        }
    })
    app.dependency_overrides[get_verifier] = lambda: verifier
    http = TestClient(app)

    ok = http.get("/v1/stock/balances", headers={"Authorization": "Bearer tok-partial"})
    assert ok.status_code == 200
    body = ok.json()
    assert body and {r["warehouse_id"] for r in body} == {grid["wh_a"].id}

    # Anonymous: 401, nothing.
    anon = http.get("/v1/stock/balances")
    assert anon.status_code == 401 and "warehouse_id" not in anon.text


def test_unscoped_principal_is_refused_publicly_without_detail(db, grid):
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(routes_router)
    verifier = StaticTokenVerifier({
        "tok-empty": {"principal_id": "u-empty", "permissions": ["stock.read"]}
    })
    app.dependency_overrides[get_verifier] = lambda: verifier
    http = TestClient(app)

    response = http.get("/v1/stock/balances", headers={"Authorization": "Bearer tok-empty"})
    assert response.status_code == 404
    assert response.json()["error"]["message"] == "not found"
    # The public body names no object, no id and no policy detail.
    assert str(grid["wh_a"].id) not in response.text
    assert str(grid["loc_a"].id) not in response.text
    assert "warehouse" not in response.text.lower()


def test_unregistered_model_has_no_implicit_allow(db, grid):
    from factoryflow.domain.models import Product

    scope = DataScope(warehouse_ids=frozenset({grid["wh_a"].id}),
                      owner_ids=frozenset({grid["owner_x"].id}))
    with pytest.raises(ScopeViolation):
        scope.predicates(Product)


def test_empty_scope_is_a_refusal_not_a_wildcard(db):
    from factoryflow.security import ScopeViolation as SV

    with pytest.raises(SV):
        DataScope(warehouse_ids=frozenset(), owner_ids=frozenset())


# ---------------------------------------------------------------------- helpers
def _on_hand(db, product_id: int) -> Decimal:
    return D(
        db.execute(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.product_id == product_id
            )
        ).scalar_one()
    )


def _facts(db) -> tuple:
    from factoryflow.domain.inbound import InboundOrder, Receipt
    from factoryflow.domain.task import WarehouseTask

    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return (
        count(StockBalance),
        count(StockLedger),
        count(InboundOrder),
        count(Receipt),
        count(WarehouseTask),
        _on_hand(db, db.execute(select(StockBalance.product_id).limit(1)).scalar_one())
        if count(StockBalance) else D(0),
    )
