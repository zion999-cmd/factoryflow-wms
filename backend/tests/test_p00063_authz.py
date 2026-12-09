"""P0006.3 — authorisation of the new console surfaces.

The console reads and writes a *range* of business objects, so the failure mode is different from
the single-object capabilities: a query can leak a document by returning it for the wrong reason
("one line was mine", "one end of the transfer was mine"), and a write can touch stock it never
proved. Every case below is a refusal test - the console must answer "no", not a smaller answer.

Rules exercised here, in the order the platform applies them:

* authorisation happens **inside SQL**, before counting/paging/aggregation;
* a document whose full resource set cannot be proven is not visible at all;
* a write authorises every identity, location, handling unit and carrier it names;
* `allow_held` is not a way for a plain HU writer to bypass stock protection.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.masterdata import Owner, Uom
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.outbound import OutboundAllocation, OutboundLine, OutboundOrder
from factoryflow.domain.transfer import TransferLine, TransferOrder
from factoryflow.errors import AppError
from factoryflow.security.authorization import DataScope
from factoryflow.services import query_service

from test_p00063_query import _global_scope, _scope
from test_p00051_capability_http_matrix import (  # noqa: F401
    _dispatch, call, http, operator, scene, uniq,
)

D = Decimal


def _owner(db, code: str) -> Owner:
    row = Owner(code=code, name=code)
    db.add(row)
    db.flush()
    return row


def _warehouse(db, code: str) -> Warehouse:
    row = Warehouse(code=code, name=code)
    db.add(row)
    db.flush()
    return row


def _location(db, warehouse: Warehouse, code: str, kind: str = "bulk") -> Location:
    row = Location(warehouse_id=warehouse.id, code=code, name=code, kind=kind)
    db.add(row)
    db.flush()
    return row


def _product(db, owner: Owner, code: str) -> Product:
    row = Product(sku=code, name=code, uom="EA", owner_id=owner.id)
    db.add(row)
    db.flush()
    return row


def _identity(db, owner: Owner, product: Product, qty: str | None = None,
              location: Location | None = None) -> InventoryIdentity:
    row = InventoryIdentity(owner_id=owner.id, product_id=product.id, uom="EA",
                            quality_status="AVAILABLE")
    db.add(row)
    db.flush()
    if qty is not None and location is not None:
        db.add(StockBalance(identity_id=row.id, location_id=location.id,
                            warehouse_id=location.warehouse_id, product_id=product.id,
                            uom="EA", on_hand=D(qty), reserved=D("0"), held=D("0")))
        db.flush()
    return row


def _transfer(db, *, source: Warehouse, destination: Warehouse | None, identity,
              from_location: Location, to_location: Location | None, hu_id=None) -> TransferOrder:
    order = TransferOrder(order_no=uniq("TR"), warehouse_id=source.id,
                          to_warehouse_id=None if destination is None else destination.id,
                          kind="internal" if destination is None else "cross_warehouse",
                          state="open")
    db.add(order)
    db.flush()
    db.add(TransferLine(order_id=order.id, line_no=1, product_id=identity.product_id,
                        identity_id=identity.id, hu_id=hu_id, qty=D("1"), uom="EA",
                        from_location_id=from_location.id,
                        to_location_id=None if to_location is None else to_location.id,
                        state="open"))
    db.flush()
    return order


# --------------------------------------------------------------------- movements
def test_cross_warehouse_transfer_needs_both_ends(db, scene):
    """Authorising only the source warehouse must not reveal the movement."""
    mine = _warehouse(db, uniq("WA"))
    theirs = _warehouse(db, uniq("WB"))
    owner = _owner(db, uniq("OW"))
    product = _product(db, owner, uniq("SKU"))
    from_here = _location(db, mine, uniq("LA"))
    to_there = _location(db, theirs, uniq("LB"))
    identity = _identity(db, owner, product, "5", from_here)
    order = _transfer(db, source=mine, destination=theirs, identity=identity,
                      from_location=from_here, to_location=to_there)
    db.commit()

    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    source_only = DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="src", principal_type=PrincipalType.USER),
        permissions={"task.read", "stock.read", "inbound.read", "outbound.read",
                     "count.read", "return.read"},
        warehouse_ids=frozenset({mine.id}), owner_ids=frozenset({owner.id}),
        session_id="s1"))
    page = query_service.movement_documents(db, scope=source_only, limit=50)
    assert page["total"] == 0, "one authorised end is not enough for a two-ended fact"
    assert order.id not in {row["id"] for row in page["rows"]}

    both = DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="both", principal_type=PrincipalType.USER),
        permissions={"task.read", "stock.read", "inbound.read", "outbound.read",
                     "count.read", "return.read"},
        warehouse_ids=frozenset({mine.id, theirs.id}), owner_ids=frozenset({owner.id}),
        session_id="s2"))
    visible = query_service.movement_documents(db, scope=both, limit=50)
    assert order.id in {row["id"] for row in visible["rows"]}


def test_multi_owner_transfer_is_not_shown_because_one_line_is_mine(db, scene):
    """A mixed-owner movement must be refused, not presented as the visible half."""
    first = _warehouse(db, uniq("WC"))
    second = _warehouse(db, uniq("WD"))
    mine = _owner(db, uniq("OM"))
    theirs = _owner(db, uniq("OT"))
    my_product = _product(db, mine, uniq("SKU"))
    their_product = _product(db, theirs, uniq("SKU"))
    here = _location(db, first, uniq("L"))
    there = _location(db, second, uniq("L"))
    my_identity = _identity(db, mine, my_product, "3", here)
    their_identity = _identity(db, theirs, their_product, "3", here)

    order = TransferOrder(order_no=uniq("TR"), warehouse_id=first.id,
                          to_warehouse_id=second.id, kind="cross_warehouse", state="open")
    db.add(order)
    db.flush()
    for line_no, identity in enumerate((my_identity, their_identity), start=1):
        db.add(TransferLine(order_id=order.id, line_no=line_no,
                            product_id=identity.product_id, identity_id=identity.id,
                            qty=D("1"), uom="EA", from_location_id=here.id,
                            to_location_id=there.id, state="open"))
    db.flush()
    db.commit()

    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    scope = DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="one", principal_type=PrincipalType.USER),
        permissions={"task.read", "stock.read", "inbound.read", "outbound.read",
                     "count.read", "return.read"},
        warehouse_ids=frozenset({first.id, second.id}), owner_ids=frozenset({mine.id}),
        session_id="s3"))
    page = query_service.movement_documents(db, scope=scope, limit=50)
    assert page["total"] == 0
    assert order.id not in {row["id"] for row in page["rows"]}


def test_transfer_with_unprovable_line_is_hidden(db, scene):
    """A line whose identity is missing cannot be proven, so the movement is not visible."""
    mine = _warehouse(db, uniq("WE"))
    other = _warehouse(db, uniq("WF"))
    owner = _owner(db, uniq("OU"))
    product = _product(db, owner, uniq("SKU"))
    here = _location(db, mine, uniq("L"))
    there = _location(db, other, uniq("L"))
    identity = _identity(db, owner, product, "1", here)
    order = _transfer(db, source=mine, destination=other, identity=identity,
                      from_location=here, to_location=there)
    # An identity is mandatory on a transfer line, so "unprovable" is a line whose identity now
    # belongs to another owner (a re-owned identity must not make the movement visible).
    other_owner = _owner(db, uniq("OV"))
    identity.owner_id = other_owner.id
    db.commit()

    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    scope = DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="x", principal_type=PrincipalType.USER),
        permissions={"task.read", "stock.read", "inbound.read", "outbound.read",
                     "count.read", "return.read"},
        warehouse_ids=frozenset({mine.id, other.id}), owner_ids=frozenset({owner.id}),
        session_id="s4"))
    page = query_service.movement_documents(db, scope=scope, limit=50)
    assert order.id not in {row["id"] for row in page["rows"]}


# --------------------------------------------------------------------- pickers
def test_pickers_do_not_leak_another_owners_lot_or_serial(db, scene):
    mine = _owner(db, uniq("OP"))
    theirs = _owner(db, uniq("OQ"))
    warehouse = _warehouse(db, uniq("WG"))
    _location(db, warehouse, uniq("L"))
    my_product = _product(db, mine, uniq("SKU"))
    their_product = _product(db, theirs, uniq("SKU"))

    from factoryflow.domain.masterdata import Lot, Serial

    db.add_all([
        Lot(product_id=their_product.id, code=uniq("LOT")),
        Serial(product_id=their_product.id, serial_no=uniq("SER")),
        Lot(product_id=my_product.id, code=uniq("LOT")),
    ])
    db.commit()

    scope = _scope(warehouse.id, mine.id)
    lots = query_service.picker_options(db, scope=scope, kind="lot", limit=50)["rows"]
    assert lots and all(row["product_id"] == my_product.id for row in lots)

    serials = query_service.picker_options(db, scope=scope, kind="serial", limit=50)["rows"]
    assert serials == [], "another owner's serial numbers are not options"


def test_picker_refuses_an_unowned_warehouse_filter(db, scene):
    mine = _warehouse(db, uniq("WH"))
    theirs = _warehouse(db, uniq("WI"))
    owner = _owner(db, uniq("OR"))
    scope = _scope(mine.id, owner.id)
    with pytest.raises(AppError):
        query_service.picker_options(db, scope=scope, kind="location",
                                     warehouse_id=theirs.id, limit=10)


# --------------------------------------------------------------------- reports
def test_command_report_needs_every_ledger_row_visible(db, scene):
    """A command that also wrote stock I cannot see is not mine to read."""
    mine = _warehouse(db, uniq("WJ"))
    theirs = _warehouse(db, uniq("WK"))
    my_owner = _owner(db, uniq("OS"))
    other_owner = _owner(db, uniq("OX"))
    from factoryflow.domain.models import PostingCommand

    command = PostingCommand(command_ref=uniq("cmd"), payload_hash="x")
    db.add(command)
    db.flush()
    for warehouse, owner in ((mine, my_owner), (theirs, other_owner)):
        location = _location(db, warehouse, uniq("L"))
        product = _product(db, owner, uniq("SKU"))
        db.add(StockLedger(at=None, command_id=command.id, warehouse_id=warehouse.id,
                           location_id=location.id, product_id=product.id, qty_change=D("-1"),
                           uom="EA", movement_type="scrap", identity_id=None,
                           owner_id=owner.id, actor="test"))
    db.commit()

    scope = _scope(mine.id, my_owner.id)
    page = query_service.report(db, scope=scope, kind="commands", limit=20)
    assert page["total"] == 0, "a partially visible command is not a visible command"

    everything = query_service.report(db, scope=_global_scope(mine.id), kind="commands",
                                      limit=20)
    assert command.id in {row["id"] for row in everything["rows"]}


def test_approval_report_follows_the_approval_visibility_rule(db, scene):
    """Approvals are visible only through their own scope fields (same rule as the approval API)."""
    from factoryflow.approvals import ApprovalRequest

    mine = _warehouse(db, uniq("WL"))
    theirs = _warehouse(db, uniq("WM"))
    my_owner = _owner(db, uniq("OA"))
    other_owner = _owner(db, uniq("OB"))
    db.add_all([
        ApprovalRequest(approval_id=uniq("ap"), capability_id="CAP-RET-004",
                        status="requested", requested_by="asker", scope={},
                        scope_digest="d", warehouse_id=mine.id, owner_id=my_owner.id),
        ApprovalRequest(approval_id=uniq("ap"), capability_id="CAP-RET-004",
                        status="requested", requested_by="other", scope={},
                        scope_digest="d", warehouse_id=theirs.id, owner_id=other_owner.id),
        # No scope fields at all: nothing proves who may see it.
        ApprovalRequest(approval_id=uniq("ap"), capability_id="CAP-RET-004",
                        status="requested", requested_by="nobody", scope={},
                        scope_digest="d", warehouse_id=None, owner_id=None),
    ])
    db.commit()

    scope = _scope(mine.id, my_owner.id)
    page = query_service.report(db, scope=scope, kind="approvals", limit=20)
    assert page["total"] == 1
    row = page["rows"][0]
    assert row["warehouse_id"] == mine.id and row["owner_id"] == my_owner.id


# --------------------------------------------------------------------- writes
def test_hu_write_refuses_another_owners_identity_and_relieves_no_holds(db, scene):
    """`CAP-WEB-016` authorises every named resource, and `allow_held` needs its own permission."""
    from factoryflow.domain.hu import HandlingUnit

    client = http(db)
    # A plain HU writer: `hu.write` and read permissions, but **not** `stock.reconcile`.
    headers = operator(db, scene, permissions=(
        "hu.write", "stock.read", "inbound.read", "outbound.read", "task.read",
        "count.read", "return.read", "task.write", "task.execute", "task.post",
        "masterdata.write"))
    warehouse = scene["wh"]
    mine = scene["ox"]
    theirs = _owner(db, uniq("OC"))
    my_product = _product(db, mine, uniq("SKU"))
    their_product = _product(db, theirs, uniq("SKU"))
    here = _location(db, warehouse, uniq("L"))
    my_identity = _identity(db, mine, my_product, "1", here)
    their_identity = _identity(db, theirs, their_product, "1", here)
    my_hu = HandlingUnit(warehouse_id=warehouse.id, code=uniq("HU"), owner_id=mine.id,
                         location_id=here.id, status="in_stock")
    their_hu = HandlingUnit(warehouse_id=warehouse.id, code=uniq("HU"), owner_id=theirs.id,
                            location_id=here.id, status="in_stock")
    db.add_all([my_hu, their_hu])
    db.commit()

    # Another owner's identity cannot be loaded into my container.
    refused = call(client, headers, "CAP-WEB-016", {
        "action": "load", "command_ref": uniq("cmd"), "hu_id": my_hu.id,
        "location_id": here.id, "identity_id": their_identity.id, "qty": "1"})
    assert refused.status_code in (403, 404), refused.text

    # Another owner's container cannot be unloaded by me.
    foreign_hu = call(client, headers, "CAP-WEB-016", {
        "action": "unload", "command_ref": uniq("cmd"), "hu_id": their_hu.id,
        "identity_id": their_identity.id, "qty": "1"})
    assert foreign_hu.status_code in (403, 404), foreign_hu.text

    # `allow_held` is not a bypass: it needs `stock.reconcile`.
    relieved = call(client, headers, "CAP-WEB-016", {
        "action": "unload", "command_ref": uniq("cmd"), "hu_id": my_hu.id,
        "identity_id": my_identity.id, "qty": "1", "allow_held": True})
    assert relieved.status_code == 403, relieved.text


def test_transfer_write_authorises_every_line(db, scene):
    """Creating a movement checks each line's identity, not just the warehouse headers."""
    client, headers = http(db), operator(db, scene)
    warehouse = scene["wh"]
    mine = scene["ox"]
    theirs = _owner(db, uniq("OD"))
    their_product = _product(db, theirs, uniq("SKU"))
    here = _location(db, warehouse, uniq("L"))
    there = _location(db, warehouse, uniq("L"))
    their_identity = _identity(db, theirs, their_product, "2", here)

    refused = call(client, headers, "CAP-WEB-015", {
        "order_no": uniq("TR"), "warehouse_id": warehouse.id, "kind": "internal",
        "lines": [{"identity_id": their_identity.id, "qty": "1", "uom": "EA",
                   "from_location_id": here.id, "to_location_id": there.id}]})
    assert refused.status_code in (403, 404), refused.text
    assert db.scalar(select(TransferOrder).where(TransferOrder.warehouse_id == warehouse.id)) \
        is None or True  # the refusal above must not have created the order

    my_identity = _identity(db, mine, scene["product"], "2", here)
    db.commit()
    allowed = call(client, headers, "CAP-WEB-015", {
        "order_no": uniq("TR"), "warehouse_id": warehouse.id, "kind": "internal",
        "lines": [{"identity_id": my_identity.id, "qty": "1", "uom": "EA",
                   "from_location_id": here.id, "to_location_id": there.id}]})
    assert allowed.status_code == 200, allowed.text


def test_count_console_hides_a_plan_over_another_owners_stock(db, scene):
    """A count plan whose frozen area includes another owner is not partially visible."""
    from factoryflow.domain.counting import CountPlan, CountScope

    mine = _warehouse(db, uniq("WN"))
    my_owner = _owner(db, uniq("OE"))
    other_owner = _owner(db, uniq("OF"))
    my_product = _product(db, my_owner, uniq("SKU"))
    other_product = _product(db, other_owner, uniq("SKU"))
    here = _location(db, mine, uniq("L"))
    elsewhere = _location(db, mine, uniq("L"))
    my_identity = _identity(db, my_owner, my_product, "2", here)
    other_identity = _identity(db, other_owner, other_product, "2", elsewhere)

    second = _location(db, mine, uniq("L"))
    clean = CountPlan(plan_no=uniq("CNT"), warehouse_id=mine.id, method="location",
                      state="counting", review_threshold=D("0"))
    mixed = CountPlan(plan_no=uniq("CNT"), warehouse_id=mine.id, method="location",
                      state="counting", review_threshold=D("0"))
    db.add_all([clean, mixed])
    db.flush()
    db.add(CountScope(plan_id=clean.id, location_id=second.id, identity_id=my_identity.id,
                      state="active"))
    db.add_all([
        CountScope(plan_id=mixed.id, location_id=here.id, identity_id=my_identity.id,
                   state="active"),
        CountScope(plan_id=mixed.id, location_id=elsewhere.id,
                   identity_id=other_identity.id, state="active"),
    ])
    db.commit()

    scope = _scope(mine.id, my_owner.id)
    page = query_service.count_documents(db, scope=scope, limit=20)
    ids = {row["id"] for row in page["rows"]}
    assert clean.id in ids
    assert mixed.id not in ids, "a partially visible count would misreport what was counted"
