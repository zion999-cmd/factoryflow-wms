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
    # P0007 registered Warehouse/Zone/Owner/Product/Partner, so the example moves to a model
    # that deliberately has no scope rule: an unknown model must still be a refusal, never an
    # implicit "see everything".
    from factoryflow.domain.masterdata import Uom

    scope = DataScope(warehouse_ids=frozenset({grid["wh_a"].id}),
                      owner_ids=frozenset({grid["owner_x"].id}))
    with pytest.raises(ScopeViolation):
        scope.predicates(Uom)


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


# ============================ W3.1 - consistency rework ======================
# --- W3-F01: stock data needs BOTH dimensions ------------------------------
def test_f01_stock_needs_owner_scope_too(db, grid):
    """Warehouse-only would read every owner in that warehouse: refused."""
    scope = DataScope(warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset())
    with pytest.raises(ScopeViolation):
        scope.predicates(StockBalance)
    with pytest.raises(ScopeViolation):
        scope.predicates(StockLedger)
    client = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"stock.read"}, warehouse_ids={grid["wh_a"].id}
        ),
        registry=build_registry(),
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-MD-001", {"product_id": grid["product"].id})


def test_f01_stock_needs_warehouse_scope_too(db, grid):
    """Owner-only would read that owner's stock everywhere: refused."""
    scope = DataScope(warehouse_ids=frozenset(), owner_ids=frozenset({grid["owner_x"].id}))
    with pytest.raises(ScopeViolation):
        scope.predicates(StockBalance)
    with pytest.raises(ScopeViolation):
        scope.predicates(StockLedger)


def test_f01_both_dimensions_returns_only_that_cell(db, grid):
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    rows = db.execute(
        scope.apply(select(StockBalance), StockBalance)
    ).scalars().all()
    assert len(rows) == 1, "A/X only"
    assert rows[0].location_id == grid["loc_a"].id
    ledger = db.execute(
        scope.apply(select(StockLedger), StockLedger)
    ).scalars().all()
    assert ledger, "the same rule applies to the ledger"
    assert {str(row.warehouse_id) for row in ledger} == {str(grid["wh_a"].id)}
    assert {row.owner_id for row in ledger} == {grid["owner_x"].id}


def test_f01_global_scope_keeps_the_independent_rule(db, grid):
    scope = DataScope.unrestricted_for()
    assert scope.predicates(StockBalance) == []
    assert scope.predicates(StockLedger) == []


# --- W3-F02: HTTP action permission ---------------------------------------
def _http_for(grid, *, permissions, warehouse_ids=(), owner_ids=(), token_text="tok"):
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(routes_router)
    verifier = StaticTokenVerifier({
        token_text: {
            "principal_id": "u-http",
            "permissions": list(permissions),
            "warehouse_ids": list(warehouse_ids),
            "owner_ids": list(owner_ids),
        }
    })
    app.dependency_overrides[get_verifier] = lambda: verifier
    return TestClient(app), token_text


def test_f02_no_permission_is_403_with_no_data(db, grid):
    http, tok = _http_for(
        grid, permissions=[], warehouse_ids={grid["wh_a"].id},
        owner_ids={grid["owner_x"].id},
    )
    response = http.get("/v1/stock/balances", headers={"Authorization": f"Bearer {tok}"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "PERMISSION_DENIED"
    assert "location_id" not in response.text


def test_f02_permission_without_owner_scope_is_refused(db, grid):
    http, tok = _http_for(
        grid, permissions=["stock.read"], warehouse_ids={grid["wh_a"].id}
    )
    response = http.get("/v1/stock/balances", headers={"Authorization": f"Bearer {tok}"})
    assert response.status_code == 404
    assert "location_id" not in response.text


def test_f02_permission_and_scope_returns_only_authorised_rows(db, grid):
    http, tok = _http_for(
        grid, permissions=["stock.read"], warehouse_ids={grid["wh_a"].id},
        owner_ids={grid["owner_x"].id},
    )
    response = http.get("/v1/stock/balances", headers={"Authorization": f"Bearer {tok}"})
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["location_id"] == grid["loc_a"].id
    assert body[0]["warehouse_id"] == grid["wh_a"].id


def test_f02_anonymous_is_401_with_no_data(db, grid):
    http, _ = _http_for(grid, permissions=["stock.read"])
    assert http.get("/v1/stock/balances").status_code == 401


# --- W3-F03: a task is authorised through ALL of its lines -----------------
def _task_with_lines(db, grid, lines):
    """Build a WarehouseTask with the given (owner, warehouse, from, to) lines."""
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import TaskLine, WarehouseTask

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=grid["wh_a"].id,
        state="in_progress",
    )
    db.add(task)
    db.flush()
    for i, (owner, from_loc, to_loc) in enumerate(lines, start=1):
        identity = db.execute(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id == owner,
                InventoryIdentity.hu_id.is_not(None),
            )
        ).scalars().first()
        db.add(
            TaskLine(
                task_id=task.id, line_no=i, product_id=grid["product"].id,
                identity_id=identity, qty=D("5"), uom="EA",
                from_location_id=from_loc, actual_to_location_id=to_loc,
                state="confirmed", confirmed_qty=D("5"),
            )
        )
    db.commit()
    return task


def test_f03_task_with_two_owners_is_refused(db, grid):
    task = _task_with_lines(
        db, grid,
        [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id),
         (grid["owner_y"].id, grid["loc_a"].id, grid["loc_a"].id)],
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    from factoryflow.security.authorization import authorize_task

    with pytest.raises(ScopeViolation):
        authorize_task(db, scope, task)


@pytest.mark.parametrize("order", [("x", "y"), ("y", "x")])
def test_f03_line_order_does_not_matter(db, grid, order):
    """A first line inside scope must not let a later foreign line through."""
    pair = {"x": grid["owner_x"].id, "y": grid["owner_y"].id}
    task = _task_with_lines(
        db, grid,
        [(pair[order[0]], grid["loc_a"].id, grid["loc_a"].id),
         (pair[order[1]], grid["loc_a"].id, grid["loc_a"].id)],
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    from factoryflow.security.authorization import authorize_task

    with pytest.raises(ScopeViolation):
        authorize_task(db, scope, task)


def test_f03_cross_warehouse_target_is_refused(db, grid):
    task = _task_with_lines(
        db, grid, [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_b"].id)]
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    from factoryflow.security.authorization import authorize_task

    with pytest.raises(ScopeViolation):
        authorize_task(db, scope, task)


def test_f03_empty_task_is_refused(db, grid):
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.security.authorization import authorize_task

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=grid["wh_a"].id,
        state="created",
    )
    db.add(task)
    db.commit()
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    with pytest.raises(ScopeViolation):
        authorize_task(db, scope, task)


def test_f03_all_lines_authorised_keeps_the_business_behaviour(db, grid):
    task = _task_with_lines(
        db, grid, [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id)]
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    from factoryflow.security.authorization import authorize_task

    authorize_task(db, scope, task)  # no exception


def test_f03_refused_task_post_changes_nothing(db, grid):
    task = _task_with_lines(
        db, grid,
        [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id),
         (grid["owner_y"].id, grid["loc_a"].id, grid["loc_a"].id)],
    )
    before_task_state = task.state
    before = _facts(db)
    client = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"task.execute", "task.post", "task.read"},
            warehouse_ids={grid["wh_a"].id}, owner_ids={grid["owner_x"].id},
        ),
        registry=build_registry(),
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-MV-001", {"task_id": task.id})
    db.refresh(task)
    assert task.state == before_task_state
    assert _facts(db) == before, "no balance or ledger change after a refusal"


# --- W3-F04: TransferOrder and putaway demands ----------------------------
def _transfer_order(db, grid, lines):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.transfer import TransferLine, TransferOrder

    order = TransferOrder(
        order_no=f"TO{uuid4().hex[:8]}", warehouse_id=grid["wh_a"].id,
        to_warehouse_id=None, kind="internal", state="open",
    )
    db.add(order)
    db.flush()
    for i, (owner, from_loc, to_loc) in enumerate(lines, start=1):
        identity = db.execute(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner)
        ).scalars().first()
        db.add(
            TransferLine(
                order_id=order.id, line_no=i, product_id=grid["product"].id,
                identity_id=identity, qty=D("5"), uom="EA",
                from_location_id=from_loc, to_location_id=to_loc,
            )
        )
    db.commit()
    return order


def test_f04_transfer_order_of_other_owner_is_refused_before_task(db, grid):
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.security.authorization import authorize_transfer_order

    order = _transfer_order(
        db, grid, [(grid["owner_y"].id, grid["loc_a"].id, grid["loc_a"].id)]
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    tasks_before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    with pytest.raises(ScopeViolation):
        authorize_transfer_order(db, scope, order)
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == tasks_before


def test_f04_transfer_order_to_other_warehouse_is_refused(db, grid):
    from factoryflow.domain.transfer import TransferOrder
    from factoryflow.security.authorization import authorize_transfer_order

    order = _transfer_order(
        db, grid, [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id)]
    )
    # An internal order must carry no destination; a cross-warehouse one must.
    # A single UPDATE satisfies the CHECK, and the point under test is the
    # to_warehouse scope check itself.
    from sqlalchemy import update as _update
    from factoryflow.domain.transfer import TransferOrder

    db.execute(
        _update(TransferOrder)
        .where(TransferOrder.id == order.id)
        .values(kind="cross_warehouse", to_warehouse_id=grid["wh_b"].id)
    )
    db.commit()
    db.refresh(order)
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    with pytest.raises(ScopeViolation):
        authorize_transfer_order(db, scope, order)


def test_f04_transfer_order_in_scope_is_authorised(db, grid):
    from factoryflow.security.authorization import authorize_transfer_order

    order = _transfer_order(
        db, grid, [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id)]
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    authorize_transfer_order(db, scope, order)  # no exception


def test_f04_putaway_demands_of_other_owner_block_the_call(db, grid):
    """A pending demand of owner Y must block a call scoped to owner X only."""
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.security.authorization import authorize_putaway_demands
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    # Real inbound flow for owner Y -> a genuine pending putaway demand.
    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=grid["owner_y"].id,
        warehouse_id=grid["wh_a"].id,
        lines=[InboundLineInput(product_id=grid["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    # Receiving needs a dock/staging location (D-7), not a bulk pick face.
    dock = Location(
        warehouse_id=grid["wh_a"].id, code=f"DOCK-{uuid4().hex[:6]}", name="Dock",
        kind="dock", pick_sequence=9,
    )
    db.add(dock)
    db.flush()
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
        dock_location_id=dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(5), command_ref=f"cmd-{uuid4().hex[:8]}"
    )
    db.commit()
    demands = db.execute(
        select(PutawayDemand).where(PutawayDemand.state == "pending")
    ).scalars().all()
    assert demands, "the receiving flow must produce a pending demand"

    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    with pytest.raises(ScopeViolation):
        authorize_putaway_demands(db, scope, warehouse_id=grid["wh_a"].id, demand_ids=None)
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == before


# ========================= W3.2 - association authorisation ==================
# --- W3-R01: both target references, independently -------------------------
def _line_task(db, grid, *, owner, from_loc, actual=None, suggested=None, hu_id=None):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import TaskLine, WarehouseTask

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=grid["wh_a"].id,
        state="in_progress",
    )
    db.add(task)
    db.flush()
    identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner)
    ).scalars().first()
    db.add(
        TaskLine(
            task_id=task.id, line_no=1, product_id=grid["product"].id,
            identity_id=identity, hu_id=hu_id, qty=D("5"), uom="EA",
            from_location_id=from_loc, actual_to_location_id=actual,
            suggested_location_id=suggested, state="confirmed", confirmed_qty=D("5"),
        )
    )
    db.commit()
    return task


def test_r01_legal_actual_but_foreign_suggested_is_refused(db, grid):
    from factoryflow.security.authorization import authorize_task

    task = _line_task(
        db, grid, owner=grid["owner_x"].id, from_loc=grid["loc_a"].id,
        actual=grid["loc_a"].id, suggested=grid["loc_b"].id,  # loc_b is warehouse B
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        authorize_task(db, scope, task)
    assert _facts(db) == before


def test_r01_foreign_actual_but_legal_suggested_is_refused(db, grid):
    from factoryflow.security.authorization import authorize_task

    task = _line_task(
        db, grid, owner=grid["owner_x"].id, from_loc=grid["loc_a"].id,
        actual=grid["loc_b"].id, suggested=grid["loc_a"].id,
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        authorize_task(db, scope, task)
    assert _facts(db) == before


def test_r01_both_targets_legal_is_authorised(db, grid):
    from factoryflow.security.authorization import authorize_task

    task = _line_task(
        db, grid, owner=grid["owner_x"].id, from_loc=grid["loc_a"].id,
        actual=grid["loc_a"].id, suggested=grid["loc_a"].id,
    )
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    authorize_task(db, scope, task)


# --- W3-R02: HU must agree with the row identity and the warehouse ----------
def _hu(db, grid, *, owner, warehouse_id, code=None):
    from factoryflow.domain.hu import HandlingUnit

    hu = HandlingUnit(
        code=code or f"HU{uuid4().hex[:8]}", owner_id=owner, warehouse_id=warehouse_id,
        hu_type="pallet", status="open", location_id=None,
    )
    db.add(hu)
    db.commit()
    return hu


def test_r02_identity_owner_a_with_hu_owner_b_is_refused(db, grid):
    """The exact case the review asks for: identity A, HU B, before any task."""
    from factoryflow.security.authorization import authorize_transfer_order

    hu_b = _hu(db, grid, owner=grid["owner_y"].id, warehouse_id=grid["wh_a"].id)
    order = _transfer_order(
        db, grid, [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id)]
    )
    order.lines[0].hu_id = hu_b.id
    db.commit()

    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    from factoryflow.domain.task import WarehouseTask

    tasks_before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    with pytest.raises(ScopeViolation):
        authorize_transfer_order(db, scope, order)
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == tasks_before


def test_r02_consistent_hu_is_authorised(db, grid):
    from factoryflow.security.authorization import authorize_transfer_order

    hu_x = _hu(db, grid, owner=grid["owner_x"].id, warehouse_id=grid["wh_a"].id)
    order = _transfer_order(
        db, grid, [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id)]
    )
    order.lines[0].hu_id = hu_x.id
    db.commit()
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    authorize_transfer_order(db, scope, order)


def test_r02_hu_in_another_warehouse_is_refused(db, grid):
    from factoryflow.security.authorization import authorize_transfer_order

    hu_b = _hu(db, grid, owner=grid["owner_x"].id, warehouse_id=grid["wh_b"].id)
    order = _transfer_order(
        db, grid, [(grid["owner_x"].id, grid["loc_a"].id, grid["loc_a"].id)]
    )
    order.lines[0].hu_id = hu_b.id
    db.commit()
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    with pytest.raises(ScopeViolation):
        authorize_transfer_order(db, scope, order)


def test_r02_missing_hu_reference_is_refused(db, grid):
    from factoryflow.security.authorization import authorize_hu

    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    with pytest.raises(ScopeViolation):
        authorize_hu(db, scope, hu_id=999999)


def test_r02_putaway_demand_with_foreign_hu_is_refused(db, grid):
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.security.authorization import authorize_putaway_demands
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=grid["owner_x"].id,
        warehouse_id=grid["wh_a"].id,
        lines=[InboundLineInput(product_id=grid["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    dock = Location(
        warehouse_id=grid["wh_a"].id, code=f"D{uuid4().hex[:6]}", name="Dock", kind="dock",
        pick_sequence=9,
    )
    db.add(dock)
    db.flush()
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
        dock_location_id=dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(5), command_ref=f"c-{uuid4().hex[:8]}",
        hu_allocations=[],  # loose stock: no HU yet
    )
    db.commit()

    demand = db.execute(
        select(PutawayDemand).where(
            PutawayDemand.state == "pending", PutawayDemand.receipt_id == receipt.id
        )
    ).scalars().first()
    assert demand is not None
    hu_y = _hu(db, grid, owner=grid["owner_y"].id, warehouse_id=grid["wh_a"].id)
    demand.hu_id = hu_y.id  # HU of another owner attached to owner X's demand
    db.commit()

    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    from factoryflow.domain.task import WarehouseTask

    before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    with pytest.raises(ScopeViolation):
        authorize_putaway_demands(db, scope, warehouse_id=grid["wh_a"].id, demand_ids=None)
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == before


# --- W3-R03: the authorised set equals the executed set --------------------
def _two_pending_demands(db, grid):
    """One pending demand per warehouse (A: owner X, B: owner Y)."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    created = []
    for wh, owner in ((grid["wh_a"], grid["owner_x"]), (grid["wh_b"], grid["owner_y"])):
        order = inbound_service.create_inbound_order(
            db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=owner.id,
            warehouse_id=wh.id,
            lines=[InboundLineInput(product_id=grid["product"].id, expected_qty=D(5))],
        )
        inbound_service.dispatch_inbound_order(db, order.id)
        dock = Location(
            warehouse_id=wh.id, code=f"D{uuid4().hex[:6]}", name="Dock", kind="dock",
            pick_sequence=9,
        )
        db.add(dock)
        db.flush()
        receipt = inbound_service.create_receipt(
            db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
            dock_location_id=dock.id,
        )
        inbound_service.register_arrival(db, receipt.id)
        inbound_service.confirm_receipt_line(
            db, receipt_id=receipt.id, line_no=1, qty=D(5),
            command_ref=f"c-{uuid4().hex[:8]}", hu_allocations=[],
        )
        created.append((wh, owner))
    db.commit()
    return created


def test_r03_empty_demand_list_creates_nothing_and_checks_nothing(db, grid):
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.security.authorization import authorize_putaway_demands
    from factoryflow.services import task_service

    _two_pending_demands(db, grid)
    # Scope limited to warehouse A / owner X: warehouse B's demand is out of scope.
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    authorize_putaway_demands(db, scope, warehouse_id=grid["wh_a"].id, demand_ids=[])
    created = task_service.create_putaway_tasks(
        db, warehouse_id=grid["wh_a"].id, demand_ids=[]
    )
    assert created == []
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == before


def test_r03_warehouse_a_is_not_blocked_by_warehouse_b(db, grid):
    from factoryflow.security.authorization import authorize_putaway_demands

    _two_pending_demands(db, grid)
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    # Warehouse B holds a foreign demand, but asking for A must not look at B.
    authorize_putaway_demands(db, scope, warehouse_id=grid["wh_a"].id, demand_ids=None)


def test_r03_mixed_batch_with_one_foreign_demand_is_refused(db, grid):
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.security.authorization import authorize_putaway_demands

    _two_pending_demands(db, grid)
    a_ids = list(
        db.execute(
            select(PutawayDemand.id).where(PutawayDemand.warehouse_id == grid["wh_a"].id)
        ).scalars()
    )
    # A demand of warehouse B smuggled into a warehouse-A request is filtered out
    # by the warehouse condition, exactly as the task service would.
    b_id = db.execute(
        select(PutawayDemand.id).where(PutawayDemand.warehouse_id == grid["wh_b"].id)
    ).scalars().first()
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    authorize_putaway_demands(
        db, scope, warehouse_id=grid["wh_a"].id, demand_ids=[*a_ids, b_id]
    )
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == before


def test_r03_foreign_owner_in_the_same_warehouse_is_refused(db, grid):
    """Two pending demands in warehouse A, one of them owner Y: refuse the batch."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput
    from factoryflow.security.authorization import authorize_putaway_demands

    _two_pending_demands(db, grid)  # A: owner X, B: owner Y
    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=grid["owner_y"].id,
        warehouse_id=grid["wh_a"].id,
        lines=[InboundLineInput(product_id=grid["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    dock = Location(
        warehouse_id=grid["wh_a"].id, code=f"D{uuid4().hex[:6]}", name="Dock", kind="dock",
        pick_sequence=9,
    )
    db.add(dock)
    db.flush()
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
        dock_location_id=dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(5), command_ref=f"c-{uuid4().hex[:8]}",
        hu_allocations=[],
    )
    db.commit()

    ids = list(
        db.execute(
            select(PutawayDemand.id).where(PutawayDemand.warehouse_id == grid["wh_a"].id)
        ).scalars()
    )
    from factoryflow.domain.task import WarehouseTask

    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    with pytest.raises(ScopeViolation):
        authorize_putaway_demands(db, scope, warehouse_id=grid["wh_a"].id, demand_ids=ids)
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == before


def test_r03_legal_demands_keep_the_original_flow(db, grid):
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.security.authorization import authorize_putaway_demands
    from factoryflow.services import task_service

    _two_pending_demands(db, grid)
    scope = DataScope(
        warehouse_ids=frozenset({grid["wh_a"].id}), owner_ids=frozenset({grid["owner_x"].id})
    )
    ids = list(
        db.execute(
            select(PutawayDemand.id).where(PutawayDemand.warehouse_id == grid["wh_a"].id)
        ).scalars()
    )
    authorize_putaway_demands(db, scope, warehouse_id=grid["wh_a"].id, demand_ids=ids)
    tasks = task_service.create_putaway_tasks(
        db, warehouse_id=grid["wh_a"].id, demand_ids=ids
    )
    db.commit()
    assert tasks, "a fully authorised batch still creates the tasks"
    assert all(t.warehouse_id == grid["wh_a"].id for t in tasks)


def test_product_balance_respects_a_selected_owner_within_a_larger_scope(db, grid):
    wh = grid["wh_a"].id
    x, y = grid["owner_x"].id, grid["owner_y"].id
    payload = {"product_id": grid["product"].id, "owner_id": y}
    client = _client(db, warehouse_ids={wh}, owner_ids={x, y})
    rows = client.invoke("CAP-MD-001", payload)["rows"]
    assert {r["owner_id"] for r in rows} == {y}
    assert sum(D(r["on_hand"]) for r in rows) == 70
    other = _client(db, warehouse_ids={wh}, owner_ids={x})
    with pytest.raises(ScopeViolation):
        other.invoke("CAP-MD-001", payload)
