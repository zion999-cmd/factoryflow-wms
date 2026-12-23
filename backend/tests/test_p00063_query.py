"""P0006.3 — product query surfaces (`CAP-WEB-*`).

The console reads a *range* of documents, not one object, so these tests are about the three
things that can go wrong when you page a business table:

* **scope**: another warehouse's receipt or another owner's stock must not appear - and must not
  appear in the count either, which would leak its existence;
* **range vs page**: a total must describe the filtered range, not the page that happens to be
  loaded;
* **units**: quantities are grouped by unit of measure, never summed across units.

They also assert that the surfaces are genuinely read-only and that availability comes from the
engine (`inventory_service.available`), not from a second implementation.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from factoryflow.domain.inbound import InboundOrder, Receipt
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.errors import AppError
from factoryflow.security.authorization import DataScope
from factoryflow.services import inventory_service, query_service

from test_p00051_capability_http_matrix import (  # noqa: F401
    PERMISSIONS,
    _dispatch,
    call,
    http,
    operator,
    scene,
    uniq,
)

D = Decimal


def _global_scope(warehouse_id: int) -> DataScope:
    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    return DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="admin", principal_type=PrincipalType.USER),
        permissions={"stock.read", "inbound.read", "outbound.read", "task.read",
                     "count.read", "return.read"},
        warehouse_ids=frozenset({warehouse_id}), owner_ids=frozenset(),
        session_id="admin-session", global_scope=True))


def _scope(warehouse_id: int, owner_id: int) -> DataScope:
    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    return DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="clerk", principal_type=PrincipalType.USER),
        permissions={"stock.read", "inbound.read", "outbound.read", "task.read",
                     "count.read", "return.read"},
        warehouse_ids=frozenset({warehouse_id}), owner_ids=frozenset({owner_id}),
        session_id="clerk-session"))


def _inbound_order(db, scene, *, qty="10", uom="EA") -> int:
    from factoryflow.services import inbound_service

    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        lines=[inbound_service.InboundLineInput(product_id=scene["product"].id,
                                                expected_qty=D(qty))])
    db.commit()
    return order.id


# ---------------------------------------------------------------- inbound console
def test_inbound_console_pages_the_filtered_range(db, scene):
    scope = _scope(scene["wh"].id, scene["ox"].id)
    for _ in range(3):
        _inbound_order(db, scene)

    page = query_service.inbound_documents(db, scope=scope, warehouse_id=scene["wh"].id,
                                           limit=2)
    assert page["orders"]["total"] >= 3
    assert len(page["orders"]["rows"]) == 2, "the page is bounded"
    # Per-unit quantities, from the document itself.
    row = page["orders"]["rows"][0]
    assert row["expected_by_uom"][0]["uom"] == "EA"
    assert D(row["expected_by_uom"][0]["qty"]) == D("10")
    assert row["state"] == "draft"

    # A search narrows the range, and the total follows the filter - not the page.
    target = page["orders"]["rows"][0]["order_no"]
    narrowed = query_service.inbound_documents(db, scope=scope,
                                               warehouse_id=scene["wh"].id,
                                               search=target, limit=2)
    assert narrowed["orders"]["total"] == 1
    assert narrowed["orders"]["rows"][0]["order_no"] == target

    # An unknown number is an empty range, not an unfiltered one.
    empty = query_service.inbound_documents(db, scope=scope, warehouse_id=scene["wh"].id,
                                            search="NOPE-MISSING")
    assert empty["orders"]["total"] == 0 and empty["receipts"]["total"] == 0


def test_inbound_console_hides_another_warehouse(db, scene):
    from factoryflow.domain.models import Warehouse

    other = Warehouse(code=uniq("W2"), name="Other warehouse")
    db.add(other)
    db.flush()
    from factoryflow.services import inbound_service

    foreign = inbound_service.create_inbound_order(
        db, order_no=uniq("INX"), warehouse_id=other.id, owner_id=scene["ox"].id,
        lines=[inbound_service.InboundLineInput(product_id=scene["product"].id,
                                                expected_qty=D("5"))])
    db.commit()

    scope = _scope(scene["wh"].id, scene["ox"].id)
    page = query_service.inbound_documents(db, scope=scope, limit=200)
    assert all(row["warehouse_id"] == scene["wh"].id for row in page["orders"]["rows"])
    assert foreign.id not in {row["id"] for row in page["orders"]["rows"]}
    # Naming the other warehouse is refused, not silently emptied.
    with pytest.raises(AppError):
        query_service.inbound_documents(db, scope=scope, warehouse_id=other.id)


def test_receipt_progress_is_real(db, scene):
    """The console shows the receipt's own numbers, including what is still unstoked."""
    client, headers = http(db), operator(db, scene)
    order_id = _inbound_order(db, scene, qty="10")
    _dispatch(db, order_id)
    arrival = call(client, headers, "CAP-IN-007", {
        "inbound_order_id": order_id, "receipt_no": uniq("RCV"),
        "dock_location_id": scene["dock"].id})
    assert arrival.status_code == 200, arrival.text
    receipt_id = arrival.json()["result"]["receipt_id"]
    confirmed = call(client, headers, "CAP-IN-008", {
        "command_ref": uniq("cmd"), "receipt_id": receipt_id, "line_no": 1, "qty": "4",
        "hu_allocations": [{"qty": "4"}]})
    assert confirmed.status_code == 200, confirmed.text

    scope = _global_scope(scene["wh"].id)
    page = query_service.inbound_documents(db, scope=scope, warehouse_id=scene["wh"].id,
                                           limit=50)
    receipt = next(row for row in page["receipts"]["rows"] if row["id"] == receipt_id)
    assert D(receipt["expected_by_uom"][0]["qty"]) == D("10")
    assert D(receipt["arrived_by_uom"][0]["qty"]) == D("4")
    assert D(receipt["accepted_by_uom"][0]["qty"]) == D("4")
    assert D(receipt["lines"][0]["unstocked_qty"]) == D("0")
    assert receipt["pending_putaway"] >= 1, "receipt stock creates real putaway demand"


# ---------------------------------------------------------------- stock workbench
def test_stock_workbench_matches_the_engines_availability(db, scene):
    client, headers = http(db), operator(db, scene)
    order_id = _inbound_order(db, scene, qty="10")
    _dispatch(db, order_id)
    arrival = call(client, headers, "CAP-IN-007", {
        "inbound_order_id": order_id, "receipt_no": uniq("RCV"),
        "dock_location_id": scene["dock"].id})
    receipt_id = arrival.json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {
        "command_ref": uniq("cmd"), "receipt_id": receipt_id, "line_no": 1, "qty": "10",
        "hu_allocations": [{"qty": "10"}]})

    scope = _global_scope(scene["wh"].id)
    page = query_service.stock_query(db, scope=scope, warehouse_id=scene["wh"].id, limit=50)
    assert page["total"] >= 1
    row = next(item for item in page["rows"] if item["product_id"] == scene["product"].id)
    assert D(row["on_hand"]) == D("10")
    # Availability is the engine's answer for the same pair - not a second implementation.
    engine = inventory_service.available(
        db, location_id=row["location_id"], identity_id=row["identity_id"])
    assert D(row["allocatable"]) == engine.allocatable
    assert D(row["protected_free"]) == engine.protected_free
    assert row["uom"] == "EA"
    # The range total is present only when the page holds the whole range.
    assert page["range_on_hand_by_uom"] is not None or page["total"] > len(page["rows"])


def test_stock_workbench_filters_by_owner_and_quality(db, scene):
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.models import InventoryIdentity

    other = Owner(code=uniq("OW"), name="Second owner")
    db.add(other)
    db.flush()
    other_product = Product(sku=uniq("SKU2"), name="Other", uom="EA", owner_id=other.id)
    db.add(other_product)
    db.flush()
    for owner_id, product_id, qty, quality in (
        (scene["ox"].id, scene["product"].id, D("4"), "AVAILABLE"),
        (other.id, other_product.id, D("7"), "QUARANTINE"),
    ):
        identity = InventoryIdentity(owner_id=owner_id, product_id=product_id, uom="EA",
                                     quality_status=quality)
        db.add(identity)
        db.flush()
        db.add(StockBalance(identity_id=identity.id, location_id=scene["bin"].id,
                            warehouse_id=scene["wh"].id, product_id=product_id, uom="EA",
                            on_hand=qty, reserved=D("0"), held=D("0")))
    db.commit()

    scope = _scope(scene["wh"].id, scene["ox"].id)
    mine = query_service.stock_query(db, scope=scope, warehouse_id=scene["wh"].id, limit=50)
    assert {row["owner_id"] for row in mine["rows"]} == {scene["ox"].id}
    # Another owner's stock is not in the page *and* not in the total.
    assert all(D(row["on_hand"]) != D("7") for row in mine["rows"])

    quarantined = query_service.stock_query(
        db, scope=scope, warehouse_id=scene["wh"].id, quality_status=["QUARANTINE"], limit=50)
    assert quarantined["total"] == 0, "another owner's quarantined stock stays invisible"


def test_stock_workbench_groups_by_unit_and_never_sums_them(db, scene):
    from factoryflow.domain.models import InventoryIdentity

    for uom, qty in (("EA", D("3")), ("BOX", D("2"))):
        identity = InventoryIdentity(owner_id=scene["ox"].id, product_id=scene["product"].id,
                                     uom=uom, quality_status="AVAILABLE")
        db.add(identity)
        db.flush()
        db.add(StockBalance(identity_id=identity.id, location_id=scene["bin2"].id,
                            warehouse_id=scene["wh"].id, product_id=scene["product"].id,
                            uom=uom, on_hand=qty, reserved=D("0"), held=D("0")))
    db.commit()

    scope = _global_scope(scene["wh"].id)
    page = query_service.stock_query(db, scope=scope, warehouse_id=scene["wh"].id,
                                     product_id=scene["product"].id, limit=200)
    units = {row["uom"] for row in page["rows"]}
    assert {"EA", "BOX"} <= units
    totals = {item["uom"]: D(item["qty"]) for item in page["range_on_hand_by_uom"]}
    assert totals["EA"] == D("3") and totals["BOX"] == D("2"), "units stay separate"


# ---------------------------------------------------------------- pickers & reports
def test_pickers_respect_scope_and_inactive_resources(db, scene):
    from factoryflow.domain.models import Warehouse

    other = Warehouse(code=uniq("W3"), name="Foreign")
    db.add(other)
    db.flush()
    foreign = Location(warehouse_id=other.id, code=uniq("FX"), name="Foreign bin", kind="bulk")
    disabled = Location(warehouse_id=scene["wh"].id, code=uniq("OFF"), name="Off", kind="bulk",
                        active=False)
    db.add_all([foreign, disabled])
    db.commit()

    scope = _scope(scene["wh"].id, scene["ox"].id)
    rows = query_service.picker_options(db, scope=scope, kind="location",
                                        warehouse_id=scene["wh"].id, limit=200)["rows"]
    codes = {row["code"] for row in rows}
    assert foreign.code not in codes, "another warehouse is not an option"
    assert disabled.code not in codes, "a disabled location is not an option"
    assert scene["bin"].code in codes

    products = query_service.picker_options(db, scope=scope, kind="product", limit=50)["rows"]
    assert all(row["owner_id"] == scene["ox"].id for row in products)

    with pytest.raises(AppError):
        query_service.picker_options(db, scope=scope, kind="unknown-thing")


def test_reports_filter_before_paging_and_aggregation(db, scene):
    scope = _global_scope(scene["wh"].id)
    from factoryflow.domain.models import StockLedger

    for _ in range(5):
        db.add(StockLedger(at=func.now(), warehouse_id=scene["wh"].id,
                           location_id=scene["bin"].id, product_id=scene["product"].id,
                           qty_change=D("1"), uom="EA", movement_type="receipt",
                           identity_id=None, owner_id=scene["ox"].id, actor="test"))
    db.commit()

    ledger = query_service.report(db, scope=scope, kind="ledger",
                                  warehouse_id=scene["wh"].id, limit=2)
    assert ledger["total"] >= 5, "the total describes the range"
    assert len(ledger["rows"]) == 2

    # A restricted caller sees the rows of its own owners only.
    clerk = _scope(scene["wh"].id, scene["oy"].id)
    foreign = query_service.report(db, scope=clerk, kind="ledger",
                                   warehouse_id=scene["wh"].id, limit=50)
    assert foreign["total"] == 0

    with pytest.raises(AppError):
        query_service.report(db, scope=scope, kind="not-a-report")
    with pytest.raises(AppError):
        query_service.report(db, scope=scope, kind="ledger", date_from="not-a-date")


def test_query_surfaces_are_read_only(db, scene):
    """Calling every surface twice writes nothing at all."""
    from factoryflow.db import Base

    scope = _global_scope(scene["wh"].id)
    tables = [table for name, table in Base.metadata.tables.items()]
    before = {table.name: db.scalar(select(func.count()).select_from(table)) for table in tables}
    for _ in range(2):
        query_service.inbound_documents(db, scope=scope, warehouse_id=scene["wh"].id)
        query_service.outbound_documents(db, scope=scope, warehouse_id=scene["wh"].id)
        query_service.stock_query(db, scope=scope, warehouse_id=scene["wh"].id)
        query_service.task_centre(db, scope=scope, warehouse_id=scene["wh"].id)
        query_service.count_documents(db, scope=scope, warehouse_id=scene["wh"].id)
        query_service.return_documents(db, scope=scope, warehouse_id=scene["wh"].id)
        query_service.movement_documents(db, scope=scope, warehouse_id=scene["wh"].id)
        query_service.picker_options(db, scope=scope, kind="product")
        query_service.report(db, scope=scope, kind="ledger", warehouse_id=scene["wh"].id)
    db.flush()
    after = {table.name: db.scalar(select(func.count()).select_from(table)) for table in tables}
    assert after == before


# ---------------------------------------------------------------- HTTP wiring
def test_console_surfaces_are_callable_over_http(db, scene):
    client, headers = http(db), operator(db, scene)
    _inbound_order(db, scene)

    response = call(client, headers, "CAP-WEB-001", {"warehouse_id": scene["wh"].id,
                                                    "limit": 10})
    assert response.status_code == 200, response.text
    body = response.json()["result"]
    assert body["orders"]["total"] >= 1
    assert all(row["warehouse_id"] == scene["wh"].id for row in body["orders"]["rows"])

    stock = call(client, headers, "CAP-WEB-003", {"warehouse_id": scene["wh"].id})
    assert stock.status_code == 200, stock.text

    picker = call(client, headers, "CAP-WEB-008", {"kind": "owner"})
    assert picker.status_code == 200, picker.text
    assert {row["id"] for row in picker.json()["result"]["rows"]} == {scene["ox"].id}

    # The product surfaces are reads: no approval is required and no command is created.
    assert call(client, headers, "CAP-WEB-004", {}).status_code == 200


def test_console_surfaces_refuse_without_scope(db, scene):
    """A token without the read permission is refused by the capability API itself."""
    client = http(db)
    headers = operator(db, scene, permissions=("stock.read",))
    response = call(client, headers, "CAP-WEB-001", {"warehouse_id": scene["wh"].id})
    # A capability the caller may not use does not exist for it: 404, not 403, so the console
    # cannot probe for capabilities its account is not granted.
    assert response.status_code == 404, response.text
    stock = call(client, headers, "CAP-WEB-003", {"warehouse_id": scene["wh"].id})
    assert stock.status_code == 200, "its own read permission is enough"


@pytest.mark.parametrize("kind", ["outbound", "document"])
def test_document_picker_filters_before_window_and_reloads_selected_id(db, scene, kind):
    from factoryflow.services.outbound_service import create_outbound_order
    from factoryflow.domain.models import Warehouse

    f, owner = scene["wh"], scene["ox"]
    foreign = Warehouse(code=uniq("else"), name="异仓")
    db.add(foreign)
    db.flush()
    def create(wh):
        data = dict(scene, wh=wh)
        if kind == "document":
            return db.get(InboundOrder, _inbound_order(db, data))
        return create_outbound_order(db, order_no=uniq("wave"), warehouse_id=wh.id,
            owner_id=owner.id, lines=[dict(product_id=scene["product"].id, qty="1")])
    target = create(f)
    more = [create(f) for _ in range(32)]
    other = create(foreign)
    db.commit()
    def query(**kw):
        return query_service.picker_options(db, scope=_global_scope(f.id), kind=kind,
            warehouse_id=f.id, owner_id=owner.id, limit=30, **kw)["rows"]
    assert [r["id"] for r in query(search=target.order_no)] == [target.id]
    assert [r["id"] for r in query(object_id=target.id)] == [target.id]
    assert query(object_id=other.id) == []
    assert [r["id"] for r in query(offset=30)] == [more[1].id, more[0].id, target.id]
    with pytest.raises(AppError):
        query_service.picker_options(db, scope=_scope(f.id, owner.id), kind=kind, owner_id=owner.id+1000)
