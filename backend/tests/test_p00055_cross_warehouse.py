"""P0005.5 checkpoint C — cross-warehouse movement, in-transit facts and recovery.

The tests follow the goods: they assert balances at the source, in the in-transit bucket and
at the destination after every step, so "no double counting" and "arrival is not posting"
are checked against the database rather than against a status code.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit, TransferLine, TransferOrder

from test_p00051_capability_http_matrix import (  # shared fixtures
    approve_via_http,
    call,
    http,
    operator,
    uniq,
)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)

D = Decimal
PERMS = ("stock.read", "stock.reconcile", "masterdata.write", "inbound.receive",
         "inbound.write", "task.read", "task.write", "task.post", "task.execute",
         "outbound.write", "outbound.allocate", "outbound.reserve", "outbound.ship",
         "outbound.read", "return.write", "return.receive", "return.quality",
         "return.read", "count.write", "task.compensate")


# --------------------------------------------------------------------- fixtures
@pytest.fixture()
def two_warehouses(db):
    """Two warehouses, one owner, one product, and a legal location in each."""
    from factoryflow.domain.masterdata import Uom
    from factoryflow.services.masterdata_service import create_uom
    if db.scalar(select(Uom.id).where(Uom.code == "EA")) is None:
        create_uom(db, code="EA", name="件")
        db.commit()
    tag = uniq("CW").replace("-", "")[:8]
    site = Site(code=f"S{tag}", name="Site")
    db.add(site)
    db.flush()
    first = Warehouse(code=f"W1{tag}", name="Source", site_id=site.id)
    second = Warehouse(code=f"W2{tag}", name="Target", site_id=site.id)
    db.add_all([first, second])
    db.flush()
    owner = Owner(code=f"OW{tag}", name="Owner")
    other_owner = Owner(code=f"OX{tag}", name="Other")
    db.add_all([owner, other_owner])
    db.flush()
    locations = {}
    for warehouse in (first, second):
        zone = Zone(warehouse_id=warehouse.id, code=f"Z{warehouse.id}", name="Bulk",
                    kind="bulk")
        db.add(zone)
        db.flush()
        dock = Location(warehouse_id=warehouse.id, code=f"D{warehouse.id}", name="Dock",
                        kind="dock", zone_id=zone.id)
        bin_a = Location(warehouse_id=warehouse.id, code=f"B{warehouse.id}", name="Bin",
                         kind="bulk", zone_id=zone.id, pick_sequence=1)
        bin_b = Location(warehouse_id=warehouse.id, code=f"B2{warehouse.id}", name="Bin2",
                         kind="bulk", zone_id=zone.id, pick_sequence=2)
        stage_zone = Zone(warehouse_id=warehouse.id, code=f"SZ{warehouse.id}",
                          name="Stage", kind="staging")
        db.add(stage_zone)
        db.flush()
        stage = Location(warehouse_id=warehouse.id, code=f"ST{warehouse.id}", name="Stage",
                        kind="staging", zone_id=stage_zone.id)
        transit_zone = Zone(warehouse_id=warehouse.id, code=f"IT{warehouse.id}",
                           name="In transit", kind="in_transit")
        db.add(transit_zone)
        db.flush()
        bucket = Location(warehouse_id=warehouse.id, code=f"ITL{warehouse.id}",
                          name="In transit", kind="in_transit", zone_id=transit_zone.id)
        db.add_all([dock, bin_a, bin_b, stage, bucket])
        db.flush()
        locations[warehouse.id] = {"dock": dock, "bin": bin_a, "bin2": bin_b,
                                   "stage": stage, "zone": zone, "bucket": bucket}
    product = Product(sku=f"SKU{tag}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return {"source": first, "target": second, "owner": owner, "other": other_owner,
            "product": product, "loc": locations, "tag": tag}


PASSWORD = "correct horse battery staple"


def operator_in(db, *, warehouses, owners, permissions=PERMS):
    """A principal that really holds both warehouses (a transfer needs both)."""
    from factoryflow.identity import create_principal, create_role, grant_role, login, set_scopes

    code = uniq("op")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("r")
    create_role(db, code=role, permissions=set(permissions))
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code, warehouse_ids={w.id for w in warehouses},
               owner_ids=set(owners))
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    return {"Authorization": f"Bearer {token}"}


def client_and_headers(db, two_warehouses, *extra_owners):
    scene = {"wh": two_warehouses["source"], "ox": two_warehouses["owner"],
             "oy": two_warehouses["other"], "product": two_warehouses["product"]}
    headers = operator_in(
        db, warehouses=(two_warehouses["source"], two_warehouses["target"]),
        owners=(two_warehouses["owner"].id, *extra_owners))
    return http(db), headers, scene


def stock_in_warehouse(db, whs, scene, qty, *, warehouse="source", location="dock"):
    """Real receiving into a dock of the chosen warehouse."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    loc = whs["loc"][whs[warehouse].id][location]
    line = PostingLine(location_id=loc.id, product_id=whs["product"].id,
                       qty_change=D(qty), uom="EA", movement_type="receipt",
                       owner_id=whs["owner"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    return db.scalar(select(StockBalance.identity_id).where(
        StockBalance.location_id == loc.id, StockBalance.on_hand > 0))


def approve_cross(db, client, whs, requester_headers, capability_id, payload):
    """File and approve through the real API with an approver who covers both warehouses."""
    from factoryflow.identity import (
        create_principal, create_role, grant_role, login, set_scopes,
    )

    created = client.post("/v1/approvals", headers=requester_headers,
                          json={"capability_id": capability_id, "payload": payload})
    assert created.status_code == 200, created.text
    approval_id = created.json()["approval_id"]

    code = uniq("appr")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("appr-role")
    create_role(db, code=role, permissions={"approval.decide"})
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code,
               warehouse_ids={whs["source"].id, whs["target"].id},
               owner_ids={whs["owner"].id})
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    decided = client.post(f"/v1/approvals/{approval_id}/decide",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"approve": True})
    assert decided.status_code == 200, decided.text
    return approval_id, requester_headers


def on_hand(db, identity_id, location_id) -> Decimal:
    return D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity_id,
        StockBalance.location_id == location_id)) or 0)


def transit_bucket(db, warehouse_id) -> Location:
    return db.scalar(select(Location).where(
        Location.warehouse_id == warehouse_id, Location.kind == "in_transit"))


def start_cross_warehouse(db, client, headers, whs, identity_id, qty, *, target="bin",
                          source="dock"):
    """Create the order + task through the API and start the movement."""
    from factoryflow.services import transfer_service

    target_location = whs["loc"][whs["target"].id][target]
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=whs["source"].id,
        kind="cross_warehouse", to_warehouse_id=whs["target"].id,
        lines=[{"identity_id": identity_id,
                "from_location_id": whs["loc"][whs["source"].id][source].id,
                "to_location_id": target_location.id, "qty": D(qty)}])
    db.commit()
    created = call(client, headers, "CAP-MV-003", {"order_id": order.id})
    assert created.status_code == 200, created.text
    task_id = created.json()["result"]["task_id"]
    started = call(client, headers, "CAP-TASK-011", {"task_id": task_id})
    assert started.status_code == 200, started.text
    return order.id, task_id


def line_no_of(db, task_id) -> int:
    return db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))


# ------------------------------------------------------- A: the normal delivery
def test_cross_warehouse_partial_then_full_delivery(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 10)
    source_dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 10)
    db.expire_all()
    bucket = transit_bucket(db, two_warehouses["source"].id)
    assert on_hand(db, identity, source_dock.id) == D(0), "the source is emptied"
    assert on_hand(db, identity, bucket.id) == D(10), "the goods are in the bucket"

    listed = call(client, headers, "CAP-INV-011", {
        "action": "list", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id})
    assert listed.status_code == 200, listed.text
    rows = listed.json()["result"]["rows"]
    assert len(rows) == 1 and rows[0]["qty"] == "10.0000"
    assert rows[0]["to_warehouse_id"] == two_warehouses["target"].id

    line_no = line_no_of(db, task_id)
    partial = call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "qty": "4"})
    assert partial.status_code == 200, partial.text
    posted = call(client, headers, "CAP-MV-001", {"task_id": task_id})
    assert posted.status_code == 200, posted.text
    db.expire_all()
    target_bin = two_warehouses["loc"][two_warehouses["target"].id]["bin"]
    assert on_hand(db, identity, target_bin.id) == D(4), "what arrived is posted"
    assert on_hand(db, identity, bucket.id) == D(6), "the rest stays on the road"

    rest = call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "qty": "6"})
    assert rest.status_code == 200, rest.text
    assert call(client, headers, "CAP-MV-001",
                {"task_id": task_id}).status_code == 200
    db.expire_all()
    assert on_hand(db, identity, target_bin.id) == D(10)
    assert on_hand(db, identity, bucket.id) == D(0)

    closed = call(client, headers, "CAP-IE-005", {
        "action": "close", "warehouse_id": two_warehouses["target"].id,
        "order_id": order_id})
    assert closed.status_code == 200, closed.text
    db.expire_all()
    assert db.get(TransferOrder, order_id).state == "completed"
    assert len(db.scalars(select(TaskTransit).where(
        TaskTransit.task_line_id.in_(select(TaskLine.id).where(
            TaskLine.task_id == task_id)),
        TaskTransit.state == "PENDING")).all()) == 0

    # Nothing was counted twice: the ledger for this identity nets to what exists.
    net = sum((D(row.qty_change) for row in db.scalars(select(StockLedger).where(
        StockLedger.identity_id == identity)).all()), D(0))
    assert net == D(10)
    assert on_hand(db, identity, target_bin.id) == D(10)


def test_cross_warehouse_whole_pallet(db, two_warehouses):
    """A pallet travels as a pallet: same HU, same content, one position."""
    client, headers, scene = client_and_headers(db, two_warehouses)
    # The pallet receives its stock on the source dock of *this* fixture's warehouse.
    source = two_warehouses["loc"][two_warehouses["source"].id]
    scene = scene | {"dock": source["dock"], "bin": source["bin"]}
    _stock_in(db, scene, hu_type="pallet", qty=6)
    db.commit()
    pallet = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == two_warehouses["product"].id))
    hu_id = pallet.hu_id
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              pallet.id, 6, source="bin")
    db.expire_all()
    from factoryflow.domain.hu import HandlingUnit

    bucket = transit_bucket(db, two_warehouses["source"].id)
    assert db.get(HandlingUnit, hu_id).location_id == bucket.id, "the pallet moved too"
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no}).status_code == 200
    assert call(client, headers, "CAP-MV-001",
                {"task_id": task_id}).status_code == 200
    db.expire_all()
    target_bin = two_warehouses["loc"][two_warehouses["target"].id]["bin"]
    assert db.get(HandlingUnit, hu_id).location_id == target_bin.id
    assert on_hand(db, pallet.id, target_bin.id) == D(6)
    assert call(client, headers, "CAP-IE-005", {
        "action": "close", "warehouse_id": two_warehouses["target"].id,
        "order_id": order_id}).status_code == 200


# ---------------------------------------- B: cancellation, shortage, return to source
def test_cancel_before_dispatch_keeps_stock_at_source(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 5)
    source_dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    from factoryflow.services import transfer_service

    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=two_warehouses["source"].id,
        kind="cross_warehouse", to_warehouse_id=two_warehouses["target"].id,
        lines=[{"identity_id": identity, "from_location_id": source_dock.id,
                "to_location_id": two_warehouses["loc"][
                    two_warehouses["target"].id]["bin"].id, "qty": D(5)}])
    db.commit()
    task_id = call(client, headers, "CAP-MV-003",
                   {"order_id": order.id}).json()["result"]["task_id"]
    cancelled = call(client, headers, "CAP-TASK-009", {
        "task_id": task_id, "reason": "wrong paperwork"})
    assert cancelled.status_code == 200, cancelled.text
    db.expire_all()
    assert on_hand(db, identity, source_dock.id) == D(5), "nothing moved"
    assert transit_bucket(db, two_warehouses["source"].id) is None or on_hand(
        db, identity, transit_bucket(db, two_warehouses["source"].id).id) == D(0)


def test_return_to_source_after_dispatch(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 8)
    source_dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 8)
    # Nothing has arrived yet, so returning the goods to their source is a *cancellation*
    # with a real reverse posting, not a compensation of a delivered movement.
    returned = call(client, headers, "CAP-TASK-009", {
        "task_id": task_id, "reason": "wrong destination"})
    assert returned.status_code == 200, returned.text
    db.expire_all()
    bucket = transit_bucket(db, two_warehouses["source"].id)
    assert on_hand(db, identity, source_dock.id) == D(8), "the goods came back"
    assert on_hand(db, identity, bucket.id) == D(0)
    transits = db.scalars(select(TaskTransit).where(
        TaskTransit.task_line_id.in_(select(TaskLine.id).where(
            TaskLine.task_id == task_id)))).all()
    assert {row.state for row in transits} == {"CANCELLED"}
    assert db.get(TransferOrder, order_id).state in ("in_progress", "cancelled")


def test_short_delivery_requires_a_written_off_loss_before_closing(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 10)
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 10)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "qty": "7"}).status_code == 200
    assert call(client, headers, "CAP-MV-001", {"task_id": task_id}).status_code == 200
    db.expire_all()
    declared = call(client, headers, "CAP-IE-005", {
        "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "reason": "carton never loaded"})
    assert declared.status_code == 200, declared.text
    assert declared.json()["result"]["result"]["short_qty"] == "3.0000"

    # The three units are still on the books: closing now would lie about them.
    refused = call(client, headers, "CAP-IE-005", {
        "action": "close", "warehouse_id": two_warehouses["target"].id,
        "order_id": order_id})
    assert refused.status_code in (400, 409, 422), refused.text

    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "write_off_loss", "task_id": task_id,
                                 "reason": "verified loss"})
    written = call(client, headers, "CAP-TASK-005", {
        "action": "write_off_loss", "task_id": task_id, "reason": "verified loss"},
        approval=approval)
    assert written.status_code == 200, written.text
    db.expire_all()
    bucket = transit_bucket(db, two_warehouses["source"].id)
    assert on_hand(db, identity, bucket.id) == D(0), "the missing units left the books"
    net = sum((D(row.qty_change) for row in db.scalars(select(StockLedger).where(
        StockLedger.identity_id == identity)).all()), D(0))
    assert net == D(7), "seven delivered, three written off"

    closed = call(client, headers, "CAP-IE-005", {
        "action": "close", "warehouse_id": two_warehouses["target"].id,
        "order_id": order_id})
    assert closed.status_code == 200, closed.text
    variances = call(client, headers, "CAP-IE-005", {
        "action": "variances", "warehouse_id": two_warehouses["target"].id,
        "order_id": order_id})
    assert variances.status_code == 200, variances.text
    assert variances.json()["result"]["rows"][0]["state"] == "accepted"


# ----------------------------------------------- C: protection, freeze, reconciling
def test_reserved_stock_and_its_claim_arrive_together(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 6)
    db.commit()
    # A real reservation: an outbound order allocated and reserved against this stock.
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "owner_id": two_warehouses["owner"].id,
        "warehouse_id": two_warehouses["source"].id,
        "staging_location_id": two_warehouses["loc"][
            two_warehouses["source"].id]["stage"].id,
        "lines": [{"product_id": two_warehouses["product"].id, "qty": "2"}]})
    assert order.status_code == 200, order.text
    outbound_id = order.json()["result"]["order_id"]
    assert call(client, headers, "CAP-OUT-002", {
        "order_id": outbound_id, "command_ref": uniq("a")}).status_code == 200
    assert call(client, headers, "CAP-OUT-003", {
        "order_id": outbound_id, "command_ref": uniq("r")}).status_code == 200
    db.expire_all()
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 6)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no}).status_code == 200
    assert call(client, headers, "CAP-MV-001", {"task_id": task_id}).status_code == 200
    db.expire_all()
    target_bin = two_warehouses["loc"][two_warehouses["target"].id]["bin"]
    from factoryflow.domain.reservation import ReservationAllocation

    allocations = db.scalars(select(ReservationAllocation).where(
        ReservationAllocation.identity_id == identity,
        ReservationAllocation.location_id == target_bin.id)).all()
    assert allocations, "the reservation followed the goods"
    assert sum((D(row.qty) for row in allocations), D(0)) == D(2)

    listed = call(client, headers, "CAP-INV-008", {
        "action": "list", "warehouse_id": two_warehouses["target"].id,
        "owner_id": two_warehouses["owner"].id, "identity_id": identity})
    assert listed.status_code == 200, listed.text
    assert listed.json()["result"]["rows"], "the claim is visible from the destination"
    verified = call(client, headers, "CAP-INV-008", {
        "action": "verify", "warehouse_id": two_warehouses["target"].id,
        "owner_id": two_warehouses["owner"].id})
    assert verified.status_code == 200, verified.text
    assert verified.json()["result"]["result"]["problems"] == 0

    source_dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    source_claims = db.scalars(select(ReservationAllocation).where(
        ReservationAllocation.identity_id == identity,
        ReservationAllocation.location_id == source_dock.id)).all()
    assert not source_claims, "no claim was left behind on an empty source"


def test_freeze_stops_the_dispatch_and_survives_transit(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 4)
    source_dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    frozen = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "identity_id": identity, "location_id": source_dock.id,
        "qty": "4", "reason_code": "quality-hold", "responsible": "clerk"})
    assert frozen.status_code == 200, frozen.text

    from factoryflow.services import transfer_service

    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=two_warehouses["source"].id,
        kind="cross_warehouse", to_warehouse_id=two_warehouses["target"].id,
        lines=[{"identity_id": identity, "from_location_id": source_dock.id,
                "to_location_id": two_warehouses["loc"][
                    two_warehouses["target"].id]["bin"].id, "qty": D(4)}])
    db.commit()
    task_id = call(client, headers, "CAP-MV-003",
                   {"order_id": order.id}).json()["result"]["task_id"]
    started = call(client, headers, "CAP-TASK-011", {"task_id": task_id})
    assert started.status_code in (400, 409, 422), started.text
    db.expire_all()
    assert on_hand(db, identity, source_dock.id) == D(4), "frozen stock did not move"
    assert D(db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity,
        StockBalance.location_id == source_dock.id))) == D(4)


def test_position_mismatch_needs_a_real_correction_before_it_can_be_resolved(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    source = two_warehouses["loc"][two_warehouses["source"].id]
    _stock_in(db, scene | {"bin": source["bin"], "dock": source["dock"]},
              hu_type="pallet", qty=3)
    db.commit()
    from factoryflow.domain.hu import HandlingUnit

    pallet = db.scalar(select(HandlingUnit).where(
        HandlingUnit.owner_id == two_warehouses["owner"].id))
    identity_id = db.scalar(select(StockBalance.identity_id).where(
        StockBalance.location_id == source["bin"].id, StockBalance.on_hand > 0))
    # Simulate an observation: the container is reported somewhere its content is not.
    pallet.location_id = source["bin2"].id
    db.commit()

    detected = call(client, headers, "CAP-INV-012", {
        "action": "detect", "warehouse_id": two_warehouses["source"].id})
    assert detected.status_code == 200, detected.text
    rows = detected.json()["result"]["rows"]
    assert rows, "the discrepancy is found"
    mismatch_id = rows[0]["id"]

    # Its stock is protected by its own, traceable freeze.
    protected = call(client, headers, "CAP-INV-012", {
        "action": "protect", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": mismatch_id})
    assert protected.status_code == 200, protected.text
    hold_id = protected.json()["result"]["result"]["hold_id"]
    db.expire_all()
    from factoryflow.domain.reservation import StockHold

    hold = db.get(StockHold, hold_id)
    assert hold.reason_code == f"position_mismatch:{mismatch_id}"
    assert D(hold.allocated_qty) == D(3)

    # Resolving while the discrepancy still exists is refused: a state change is not a fix.
    early = call(client, headers, "CAP-INV-012", {
        "action": "resolve", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": mismatch_id, "note": "looks fine to me"})
    assert early.status_code in (400, 409, 422), early.text

    # The protection blocks the stock from being promised to a customer...
    from factoryflow.domain.reservation import ReservationAllocation  # noqa: F401
    from factoryflow.services import inventory_service

    available_now = inventory_service.available(
        db, location_id=source["bin"].id, identity_id=identity_id)
    assert available_now.allocatable == D(0), "protected stock cannot be allocated"

    # ...and releasing it is explicit, so the correction can be a real movement.
    unprotected = call(client, headers, "CAP-INV-012", {
        "action": "unprotect", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": mismatch_id})
    assert unprotected.status_code == 200, unprotected.text

    # Correct it with a real movement: the stock travels to where the container is.
    from factoryflow.services import transfer_service

    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=two_warehouses["source"].id,
        lines=[{"identity_id": identity_id, "from_location_id": source["bin"].id,
                "to_location_id": source["bin2"].id, "qty": D(3)}])
    db.commit()
    task_id = call(client, headers, "CAP-MV-003",
                   {"order_id": order.id}).json()["result"]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    call(client, headers, "CAP-TASK-011", {"task_id": task_id})
    line_no = line_no_of(db, task_id)
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                          "to_location_id": source["bin2"].id})
    assert call(client, headers, "CAP-MV-001",
                {"task_id": task_id}).status_code == 200
    db.expire_all()

    resolved = call(client, headers, "CAP-INV-012", {
        "action": "resolve", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": mismatch_id, "note": "stock moved to the container"})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["result"]["result"]["state"] == "resolved"
    # Only this discrepancy's protection was released; the stock is really at bin2.
    db.expire_all()
    assert db.get(StockHold, hold_id).state == "released"
    assert on_hand(db, identity_id, source["bin2"].id) == D(3)
    again = call(client, headers, "CAP-INV-012", {
        "action": "detect", "warehouse_id": two_warehouses["source"].id})
    assert [row for row in again.json()["result"]["rows"]
            if row["id"] == mismatch_id] == [], "the discrepancy is really gone"


def test_mismatch_records_are_scoped_to_their_owner(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    source = two_warehouses["loc"][two_warehouses["source"].id]
    _stock_in(db, scene | {"bin": source["bin"], "dock": source["dock"]},
              hu_type="pallet", qty=2)
    db.commit()
    from factoryflow.domain.hu import HandlingUnit

    pallet = db.scalar(select(HandlingUnit).where(
        HandlingUnit.owner_id == two_warehouses["owner"].id))
    pallet.location_id = source["bin2"].id
    db.commit()
    assert call(client, headers, "CAP-INV-012", {
        "action": "detect", "warehouse_id": two_warehouses["source"].id}).status_code == 200

    other = operator_in(db, warehouses=(two_warehouses["source"],),
                        owners=(two_warehouses["other"].id,))
    listed = call(client, other, "CAP-INV-012", {
        "action": "list", "warehouse_id": two_warehouses["source"].id})
    assert listed.status_code == 200, listed.text
    assert listed.json()["result"]["rows"] == [], "another owner's discrepancy is invisible"

    mine = call(client, headers, "CAP-INV-012", {
        "action": "list", "warehouse_id": two_warehouses["source"].id})
    assert mine.status_code == 200 and mine.json()["result"]["rows"]

    # Leave the warehouse consistent for the rest of the suite: correct the position with a
    # real movement instead of leaving a deliberate discrepancy behind.
    from factoryflow.services import transfer_service as _transfer

    identity_id = db.scalar(select(StockBalance.identity_id).where(
        StockBalance.location_id == source["bin"].id, StockBalance.on_hand > 0))
    order = _transfer.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=two_warehouses["source"].id,
        lines=[{"identity_id": identity_id, "from_location_id": source["bin"].id,
                "to_location_id": source["bin2"].id, "qty": D(2)}])
    db.commit()
    task = _transfer.create_transfer_task(db, order_id=order.id)
    _transfer.start_transfer_task(db, task.id)
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task.id))
    _transfer.confirm_transfer_line(db, task_id=task.id, line_no=line_no)
    _transfer.post_transfer_task(db, task.id)
    db.commit()


# ------------------------------------------------------------ D: the LOST closure
def test_suspected_loss_changes_nothing_and_verified_loss_posts(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 5)
    source_dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 5)
    db.expire_all()
    bucket = transit_bucket(db, two_warehouses["source"].id)
    booked_before = on_hand(db, identity, bucket.id)

    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "mark_lost", "task_id": task_id,
                                 "reason": "van did not arrive"})
    suspected = call(client, headers, "CAP-TASK-005", {
        "action": "mark_lost", "task_id": task_id, "reason": "van did not arrive"},
        approval=approval)
    assert suspected.status_code == 200, suspected.text
    db.expire_all()
    assert on_hand(db, identity, bucket.id) == booked_before, (
        "a suspected loss must not touch stock")
    assert db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity,
        StockBalance.location_id == bucket.id)) == booked_before, "it is protected"

    # Found again: recovery releases the protection and continues the movement.
    recovered = call(client, headers, "CAP-TASK-004", {
        "action": "recover", "task_id": task_id, "reason": "found in the wrong bay"})
    assert recovered.status_code == 200, recovered.text
    db.expire_all()
    assert on_hand(db, identity, bucket.id) == booked_before
    assert D(db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity,
        StockBalance.location_id == bucket.id)) or 0) == D(0)

    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no}).status_code == 200
    assert call(client, headers, "CAP-MV-001", {"task_id": task_id}).status_code == 200
    db.expire_all()
    target_bin = two_warehouses["loc"][two_warehouses["target"].id]["bin"]
    assert on_hand(db, identity, target_bin.id) == D(5)


def test_loss_write_off_needs_the_right_approval(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 2)
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 2)
    # An approval to *suspect* a loss must not authorise *writing it off*: the action is
    # part of the subject, not a label on the request.
    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "mark_lost", "task_id": task_id,
                                 "reason": "suspected only"})
    refused = call(client, headers, "CAP-TASK-005", {
        "action": "write_off_loss", "task_id": task_id, "reason": "no evidence"},
        approval=approval)
    assert refused.status_code in (400, 403, 409, 422), refused.text
    db.expire_all()
    assert on_hand(db, identity, transit_bucket(
        db, two_warehouses["source"].id).id) == D(2)


# ------------------------------------------------ E: a serial across two warehouses
def test_serial_piece_crosses_warehouses_and_stays_one_piece(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    created = call(client, headers, "CAP-MD-013", {
        "action": "create", "sku": uniq("SER"), "name": "Serialised", "uom": "EA",
        "owner_id": two_warehouses["owner"].id, "serial_controlled": True})
    product_id = created.json()["result"]["product"]["id"]
    serial = f"SN-{uniq('cw')}"

    from test_p00055_serial_trace import receive_serials

    scene_for_receipt = {"wh": two_warehouses["source"], "ox": two_warehouses["owner"],
                         "oy": two_warehouses["other"],
                         "dock": two_warehouses["loc"][two_warehouses["source"].id]["dock"],
                         "product": two_warehouses["product"]}
    result, _, _, _ = receive_serials(db, scene_for_receipt, product_id, [serial],
                                      client=client, headers=headers)
    assert result.status_code == 200, result.text
    db.expire_all()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id))

    # Put it away in the source warehouse, then send it across.
    putaway = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": two_warehouses["source"].id})
    task_id = putaway.json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = line_no_of(db, task_id)
    call(client, headers, "CAP-TASK-010", {
        "task_id": task_id, "line_no": line_no,
        "to_location_id": two_warehouses["loc"][two_warehouses["source"].id]["bin"].id})
    assert call(client, headers, "CAP-PA-005",
                {"task_id": task_id}).status_code == 200

    from factoryflow.services import transfer_service

    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=two_warehouses["source"].id,
        kind="cross_warehouse", to_warehouse_id=two_warehouses["target"].id,
        lines=[{"identity_id": identity.id,
                "from_location_id": two_warehouses["loc"][
                    two_warehouses["source"].id]["bin"].id,
                "to_location_id": two_warehouses["loc"][
                    two_warehouses["target"].id]["bin"].id, "qty": D(1)}])
    db.commit()
    move_task = call(client, headers, "CAP-MV-003",
                     {"order_id": order.id}).json()["result"]["task_id"]
    assert call(client, headers, "CAP-TASK-011",
                {"task_id": move_task}).status_code == 200

    # In transit the piece is still one piece: receiving the same serial again is refused.
    again, _, _, _ = receive_serials(db, scene_for_receipt, product_id, [serial],
                                     client=client, headers=headers)
    assert again.status_code in (400, 409, 422), again.text

    line = line_no_of(db, move_task)
    assert call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": move_task, "line_no": line}).status_code == 200
    assert call(client, headers, "CAP-MV-001",
                {"task_id": move_task}).status_code == 200
    db.expire_all()
    target_bin = two_warehouses["loc"][two_warehouses["target"].id]["bin"]
    assert on_hand(db, identity.id, target_bin.id) == D(1)
    trace = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id, "product_id": product_id,
        "serial_no": serial})
    assert trace.status_code == 200, trace.text
    body = trace.json()["result"]["result"]
    assert {row["movement_type"] for row in body["movements"]} >= {"transfer_out",
                                                                  "transfer"}
    assert body["live_count"] == 0, "nothing is live in the source warehouse any more"


# ------------------------------------------- F: authorisation and failure protection
def test_foreign_warehouse_and_owner_cannot_drive_the_delivery(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 3)
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 3)
    # A caller who only sees the target warehouse cannot confirm or post the movement.
    target_only = operator_in(db, warehouses=(two_warehouses["target"],),
                              owners=(two_warehouses["owner"].id,))
    line_no = line_no_of(db, task_id)
    refused = call(client, target_only, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "qty": "3"})
    assert refused.status_code in (400, 403, 404, 422), refused.text

    other_owner = operator_in(
        db, warehouses=(two_warehouses["source"], two_warehouses["target"]),
        owners=(two_warehouses["other"].id,))
    refused_owner = call(client, other_owner, "CAP-INV-011", {
        "action": "detail", "warehouse_id": two_warehouses["source"].id,
        "transit_id": db.scalar(select(TaskTransit.id).where(
            TaskTransit.task_line_id.in_(select(TaskLine.id).where(
                TaskLine.task_id == task_id))))})
    assert refused_owner.status_code in (400, 403, 404, 422), refused_owner.text


def test_repeated_arrival_and_post_do_not_double_count(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 4)
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 4)
    line_no = line_no_of(db, task_id)
    first = call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "qty": "4"})
    assert first.status_code == 200, first.text
    second = call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "qty": "4"})
    assert second.status_code in (400, 409, 422), second.text

    assert call(client, headers, "CAP-MV-001", {"task_id": task_id}).status_code == 200
    replay = call(client, headers, "CAP-MV-001", {"task_id": task_id})
    assert replay.status_code in (200, 400, 409, 422), replay.text
    db.expire_all()
    target_bin = two_warehouses["loc"][two_warehouses["target"].id]["bin"]
    assert on_hand(db, identity, target_bin.id) == D(4), "not eight"


# -------------------------------------------------- G: lifecycle and trace facts
def test_lifecycle_and_trace_explain_the_closure(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity = stock_in_warehouse(db, two_warehouses, scene, 9)
    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity, 9)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "qty": "6"}).status_code == 200
    assert call(client, headers, "CAP-MV-001", {"task_id": task_id}).status_code == 200
    assert call(client, headers, "CAP-IE-005", {
        "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "reason": "damaged in transit"
    }).status_code == 200
    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "write_off_loss", "task_id": task_id,
                                 "reason": "damage confirmed"})
    assert call(client, headers, "CAP-TASK-005", {
        "action": "write_off_loss", "task_id": task_id, "reason": "damage confirmed"},
        approval=approval).status_code == 200
    assert call(client, headers, "CAP-IE-005", {
        "action": "close", "warehouse_id": two_warehouses["target"].id,
        "order_id": order_id}).status_code == 200

    lifecycle = call(client, headers, "CAP-TASK-002", {
        "action": "document", "warehouse_id": two_warehouses["target"].id,
        "owner_id": two_warehouses["owner"].id, "order_id": order_id})
    assert lifecycle.status_code == 200, lifecycle.text
    body = lifecycle.json()["result"]["result"]
    assert body["document"]["state"] == "completed"
    assert body["posted_qty"] == "6.0000"
    assert body["short_qty"] == "3.0000"
    assert body["state_matches_facts"] is True

    task_view = call(client, headers, "CAP-TASK-002", {
        "action": "task", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id, "task_id": task_id})
    assert task_view.status_code == 200, task_view.text
    states = [row["state"] for row in task_view.json()["result"]["rows"]]
    # The timeline is built from real timestamps, so an abandoned task shows the steps it
    # really passed through (started → confirmed → abandoned by the loss decision).
    assert "started" in states and "confirmed" in states

    evidence = call(client, headers, "CAP-TASK-002", {
        "action": "evidence", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id, "task_id": task_id})
    assert evidence.status_code == 200, evidence.text
    kinds = {row["kind"] for row in evidence.json()["result"]["rows"]}
    assert {"start", "post"} <= kinds

    in_transit = call(client, headers, "CAP-INV-011", {
        "action": "list", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id, "include_closed": True})
    assert in_transit.status_code == 200, in_transit.text
    states = {row["state"] for row in in_transit.json()["result"]["rows"]}
    assert "LOST_WRITTEN_OFF" in states


# ------------------------------------- D-rework: loss facts bound at execution time
def _loss_task(db, client, headers, whs, qty, *, serials=None):
    """A dispatched cross-warehouse movement whose stock can be declared lost."""
    identity = stock_in_warehouse(db, whs, {"wh": whs["source"], "ox": whs["owner"],
                                            "oy": whs["other"],
                                            "product": whs["product"]}, qty)
    order_id, task_id = start_cross_warehouse(db, client, headers, whs, identity, qty)
    return identity, order_id, task_id


def test_write_off_is_refused_when_the_loss_changed_after_approval(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity, order_id, task_id = _loss_task(db, client, headers, two_warehouses, 4)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "reason": "not loaded"}).status_code == 200

    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "write_off_loss", "task_id": task_id,
                                 "reason": "approved for 4"})
    db.expire_all()
    from factoryflow.domain.reservation import StockHold
    from factoryflow.domain.transfer import TransferVariance

    bucket = transit_bucket(db, two_warehouses["source"].id)
    stock_before = on_hand(db, identity, bucket.id)
    held_before = sum((D(h.allocated_qty) for h in db.scalars(select(StockHold)).all()
                       if h.state != "released"), D(0))
    approval_status_before = _approval_status(db, approval)

    # The loss grows while the approval waits: one more unit is found missing, so the
    # approved record set is no longer what would be written off.
    transit = db.scalar(select(TaskTransit).where(
        TaskTransit.task_line_id.in_(select(TaskLine.id).where(
            TaskLine.task_id == task_id)), TaskTransit.state == "SHORT"))
    assert transit is not None
    transit.qty = D(5)
    db.commit()

    refused = call(client, headers, "CAP-TASK-005", {
        "action": "write_off_loss", "task_id": task_id, "reason": "execute old approval"},
        approval=approval)
    assert refused.status_code in (400, 409, 422), refused.text
    db.expire_all()
    assert on_hand(db, identity, bucket.id) == stock_before, "no stock was written off"
    held_after = sum((D(h.allocated_qty) for h in db.scalars(select(StockHold)).all()
                      if h.state != "released"), D(0))
    assert held_after == held_before, "the protection is untouched"
    assert _approval_status(db, approval) == approval_status_before, (
        "a refused execution must not consume the approval")


def _approval_status(db, approval_id: str) -> str:
    from factoryflow.approvals import ApprovalRequest

    db.expire_all()
    return db.scalar(select(ApprovalRequest.status).where(
        ApprovalRequest.approval_id == approval_id))


# ------------------------------------- D-rework: restoration of a written-off loss
def _write_off(db, client, headers, two_warehouses, task_id, reason="lost"):
    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "write_off_loss", "task_id": task_id,
                                 "reason": reason})
    result = call(client, headers, "CAP-TASK-005", {
        "action": "write_off_loss", "task_id": task_id, "reason": reason},
        approval=approval)
    assert result.status_code == 200, result.text
    return result


def test_written_off_stock_is_restored_in_parts_within_the_written_quantity(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity, order_id, task_id = _loss_task(db, client, headers, two_warehouses, 5)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "reason": "van missing"}).status_code == 200
    _write_off(db, client, headers, two_warehouses, task_id)
    db.expire_all()
    bucket = transit_bucket(db, two_warehouses["source"].id)
    dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    assert on_hand(db, identity, bucket.id) == D(0), "five units left the books"

    # A: 2 then 3, each under its own approval that binds the remaining facts.
    first_approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                      {"action": "restore_loss", "task_id": task_id,
                                       "location_id": dock.id, "qty": "2",
                                       "reason": "found 2"})
    first = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "2", "reason": "found 2"}, approval=first_approval)
    assert first.status_code == 200, first.text
    db.expire_all()
    assert on_hand(db, identity, dock.id) == D(2)

    # C: replaying the same restoration does not add stock again.
    replay = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "2", "reason": "found 2"}, approval=first_approval)
    assert replay.status_code in (400, 409, 422), replay.text
    db.expire_all()
    assert on_hand(db, identity, dock.id) == D(2), "no double restoration"

    # Requesting more than the remaining three is refused outright, not trimmed to 3.
    over_request = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "4", "reason": "found 4"})
    assert over_request.status_code in (400, 409, 422), over_request.text
    over_approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                     {"action": "restore_loss", "task_id": task_id,
                                      "location_id": dock.id, "qty": "4",
                                      "reason": "found 4"})
    over_with_grant = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "4", "reason": "found 4"}, approval=over_approval)
    assert over_with_grant.status_code in (400, 409, 422), over_with_grant.text
    db.expire_all()
    assert on_hand(db, identity, dock.id) == D(2), "the refused request added nothing"

    second_approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                       {"action": "restore_loss", "task_id": task_id,
                                        "location_id": dock.id, "qty": "3",
                                        "reason": "found 3"})
    second = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "3", "reason": "found 3"}, approval=second_approval)
    assert second.status_code == 200, second.text
    db.expire_all()
    assert on_hand(db, identity, dock.id) == D(5), "five units are back"

    # B: nothing is left to restore, so an over-restoration is refused.
    over_approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                     {"action": "restore_loss", "task_id": task_id,
                                      "location_id": dock.id, "qty": "1",
                                      "reason": "extra"})
    over = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "1", "reason": "extra"}, approval=over_approval)
    assert over.status_code in (400, 409, 422), over.text
    db.expire_all()
    assert on_hand(db, identity, dock.id) == D(5)

    # F: the original loss rows are unchanged and the recovery answers them.
    from factoryflow.domain.models import PostingCommand

    loss_rows = db.scalars(select(StockLedger).where(
        StockLedger.identity_id == identity,
        StockLedger.movement_type == "loss_write_off")).all()
    assert len(loss_rows) == 1 and D(loss_rows[0].qty_change) == D(-5)
    recovery_row = db.scalar(select(StockLedger).where(
        StockLedger.identity_id == identity,
        StockLedger.movement_type == "loss_recovery").order_by(StockLedger.id.desc()))
    recovery_command = db.get(PostingCommand, recovery_row.command_id)
    loss_command = db.get(PostingCommand, loss_rows[0].command_id)
    assert recovery_command.compensates_command_id == loss_command.id
    pair = call(client, headers, "CAP-AUD-004", {
        "action": "command_pair", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id,
        "command_ref": recovery_command.command_ref})
    assert pair.status_code == 200, pair.text
    assert pair.json()["result"]["result"]["original"]["command_ref"] == (
        loss_command.command_ref)


def test_restoration_refuses_changed_quantity_or_location(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity, order_id, task_id = _loss_task(db, client, headers, two_warehouses, 3)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "reason": "gone"}).status_code == 200
    _write_off(db, client, headers, two_warehouses, task_id)
    dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    other = two_warehouses["loc"][two_warehouses["source"].id]["bin"]

    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "restore_loss", "task_id": task_id,
                                 "location_id": dock.id, "qty": "1", "reason": "one found"})
    changed_qty = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "2", "reason": "one found"}, approval=approval)
    assert changed_qty.status_code in (400, 409, 422), changed_qty.text
    changed_place = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": other.id,
        "qty": "1", "reason": "one found"}, approval=approval)
    assert changed_place.status_code in (400, 409, 422), changed_place.text
    db.expire_all()
    assert on_hand(db, identity, dock.id) == D(0)
    assert on_hand(db, identity, other.id) == D(0)


def test_restoration_binds_the_loss_command_of_its_own_line(db, two_warehouses):
    """Two independent losses on one identity: each recovery answers its own command."""
    client, headers, scene = client_and_headers(db, two_warehouses)
    # Six units of the *same* identity: two dispatches, two losses, two loss commands.
    identity = stock_in_warehouse(
        db, two_warehouses,
        {"wh": two_warehouses["source"], "ox": two_warehouses["owner"],
         "oy": two_warehouses["other"], "product": two_warehouses["product"]}, 6)

    def _dispatch_and_lose(qty: int, reason: str) -> int:
        order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                                  identity, qty)
        line_no = line_no_of(db, task_id)
        assert call(client, headers, "CAP-IE-005", {
            "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
            "task_id": task_id, "line_no": line_no, "reason": reason}).status_code == 200
        _write_off(db, client, headers, two_warehouses, task_id, reason=reason)
        return task_id

    first_task = _dispatch_and_lose(2, "first loss")
    second_task = _dispatch_and_lose(4, "second loss")
    db.expire_all()
    identity_one = db.scalar(select(TaskLine.identity_id).where(
        TaskLine.task_id == first_task))
    identity_two = db.scalar(select(TaskLine.identity_id).where(
        TaskLine.task_id == second_task))
    assert identity_one == identity_two == identity, "both losses are on one identity"

    dock = two_warehouses["loc"][two_warehouses["source"].id]["dock"]
    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "restore_loss", "task_id": first_task,
                                 "location_id": dock.id, "qty": "2", "reason": "found"})
    restored = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": first_task, "location_id": dock.id,
        "qty": "2", "reason": "found"}, approval=approval)
    assert restored.status_code == 200, restored.text
    db.expire_all()
    from factoryflow.domain.models import PostingCommand

    first_no = db.get(WarehouseTask, first_task).task_no
    second_no = db.get(WarehouseTask, second_task).task_no
    recovery = db.scalar(select(PostingCommand).where(
        PostingCommand.command_ref.like(f"loss-recovery:{first_no}:%")))
    assert recovery is not None
    original = db.get(PostingCommand, recovery.compensates_command_id)
    assert original.command_ref == f"loss:{first_no}:1", (
        "the recovery answers its own line's loss command")
    second_loss = db.scalar(select(PostingCommand).where(
        PostingCommand.command_ref == f"loss:{second_no}:1"))
    assert second_loss is not None and second_loss.id != original.id
    assert on_hand(db, identity, dock.id) == D(2), "only the first task's units came back"


def test_two_losses_on_one_identity_keep_separate_protection(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    identity, order_id, task_id = _loss_task(db, client, headers, two_warehouses, 6)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "reason": "half missing"}).status_code == 200
    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "mark_lost", "task_id": task_id,
                                 "reason": "suspected"})
    marked = call(client, headers, "CAP-TASK-005", {
        "action": "mark_lost", "task_id": task_id, "reason": "suspected"},
        approval=approval)
    assert marked.status_code == 200, marked.text
    db.expire_all()
    from factoryflow.domain.reservation import StockHold

    task_no = db.get(WarehouseTask, task_id).task_no
    holds = db.scalars(select(StockHold).where(
        StockHold.reason_code == f"in_transit_lost:{task_no}:1")).all()
    assert len(holds) == 1, "this task's loss has exactly its own protection"
    assert db.scalar(select(StockHold).where(
        StockHold.reason_code == "in_transit_lost")) is None


# ------------------------------- D-rework: a multi-material container in one discrepancy
def test_multi_material_hu_discrepancy_protects_everything_it_carries(db, two_warehouses):
    client, headers, scene = client_and_headers(db, two_warehouses)
    source = two_warehouses["loc"][two_warehouses["source"].id]
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.services import hu_service

    pallet = hu_service.create_hu(db, code=uniq("HU"), owner_id=two_warehouses["owner"].id,
                                  hu_type="pallet", warehouse_id=two_warehouses["source"].id)
    db.commit()
    second_product = Product(sku=uniq("SKU2"), name="Second", uom="EA",
                             owner_id=two_warehouses["owner"].id)
    db.add(second_product)
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    for product in (two_warehouses["product"], second_product):
        line = PostingLine(location_id=source["bin"].id, product_id=product.id,
                           qty_change=D(2), uom="EA", movement_type="receipt",
                           owner_id=two_warehouses["owner"].id, hu_id=pallet.id)
        post(db, command_ref=uniq("mm"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    db.expire_all()

    pallet.location_id = source["bin2"].id     # observed position disagrees
    db.commit()
    detected = call(client, headers, "CAP-INV-012", {
        "action": "detect", "warehouse_id": two_warehouses["source"].id})
    assert detected.status_code == 200, detected.text
    hu_mismatch = next(row for row in detected.json()["result"]["rows"]
                       if row["kind"] == "hu_position" and row["hu_id"] == pallet.id)

    protected = call(client, headers, "CAP-INV-012", {
        "action": "protect", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": hu_mismatch["id"]})
    assert protected.status_code == 200, protected.text
    holds = protected.json()["result"]["result"]["holds"]
    assert len(holds) == 2, "both products are protected, not just the first"

    from factoryflow.services import inventory_service

    for product in (two_warehouses["product"], second_product):
        identity_id = db.scalar(select(StockBalance.identity_id).where(
            StockBalance.product_id == product.id, StockBalance.on_hand > 0))
        available = inventory_service.available(
            db, location_id=source["bin"].id, identity_id=identity_id)
        assert available.allocatable == D(0), f"{product.sku} is not allocatable"

    # Protecting again after releasing must still cover the whole container, not shrink to
    # the first identity it happened to freeze.
    assert call(client, headers, "CAP-INV-012", {
        "action": "unprotect", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": hu_mismatch["id"]}).status_code == 200
    again = call(client, headers, "CAP-INV-012", {
        "action": "protect", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": hu_mismatch["id"]})
    assert again.status_code == 200, again.text
    assert len(again.json()["result"]["result"]["holds"]) == 2, (
        "the second protection covers both products again")

    # A caller who sees only another owner cannot protect this container.
    other = operator_in(db, warehouses=(two_warehouses["source"],),
                        owners=(two_warehouses["other"].id,))
    refused = call(client, other, "CAP-INV-012", {
        "action": "protect", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": hu_mismatch["id"]})
    assert refused.status_code in (400, 403, 404, 422), refused.text

    # Correct with a real movement of both products to where the container is, then resolve.
    from factoryflow.services import transfer_service

    ids = [db.scalar(select(StockBalance.identity_id).where(
        StockBalance.product_id == product.id, StockBalance.on_hand > 0))
        for product in (two_warehouses["product"], second_product)]
    released = call(client, headers, "CAP-INV-012", {
        "action": "unprotect", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": hu_mismatch["id"]})
    assert released.status_code == 200, released.text
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=two_warehouses["source"].id,
        lines=[{"identity_id": identity_id, "from_location_id": source["bin"].id,
                "to_location_id": source["bin2"].id, "qty": D(2)} for identity_id in ids])
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    for line in task.lines:
        transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=line.line_no)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    resolved = call(client, headers, "CAP-INV-012", {
        "action": "resolve", "warehouse_id": two_warehouses["source"].id,
        "mismatch_id": hu_mismatch["id"], "note": "content moved to the container"})
    assert resolved.status_code == 200, resolved.text
    db.expire_all()
    from factoryflow.domain.reservation import StockHold

    remaining = db.scalars(select(StockHold).where(
        StockHold.reason_code == f"position_mismatch:{hu_mismatch['id']}",
        StockHold.state != "released")).all()
    assert remaining == [], "only this discrepancy's protection was released"


def test_serial_lifecycle_across_warehouses_from_receipt_to_customer_return(db, two_warehouses):
    """One piece, one serial: received, stored, shipped across, delivered, sold and returned."""
    client, headers, scene = client_and_headers(db, two_warehouses)
    created = call(client, headers, "CAP-MD-013", {
        "action": "create", "sku": uniq("SER"), "name": "Serialised", "uom": "EA",
        "owner_id": two_warehouses["owner"].id, "serial_controlled": True})
    product_id = created.json()["result"]["product"]["id"]
    serial = f"SN-{uniq('life')}"
    source = two_warehouses["loc"][two_warehouses["source"].id]
    target = two_warehouses["loc"][two_warehouses["target"].id]

    # 1. Receive into the source warehouse (real inbound flow, one scanned serial).
    from test_p00055_serial_trace import receive_serials

    scene_for_receipt = {"wh": two_warehouses["source"],
                         "ox": two_warehouses["owner"], "oy": two_warehouses["other"],
                         "dock": source["dock"], "product": two_warehouses["product"]}
    received, _, _, _ = receive_serials(db, scene_for_receipt, product_id, [serial],
                                        client=client, headers=headers)
    assert received.status_code == 200, received.text
    db.expire_all()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id))
    assert identity is not None

    # 2. Put it away in the source warehouse.
    putaway = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": two_warehouses["source"].id})
    pa_task = putaway.json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": pa_task, "assignee": "clerk"})
    pa_line = line_no_of(db, pa_task)
    call(client, headers, "CAP-TASK-010", {
        "task_id": pa_task, "line_no": pa_line, "to_location_id": source["bin"].id})
    assert call(client, headers, "CAP-PA-005",
                {"task_id": pa_task}).status_code == 200

    # 3. Ship it across: dispatch into the in-transit bucket, receive at the target.
    from factoryflow.services import transfer_service as _transfer

    order = _transfer.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=two_warehouses["source"].id,
        kind="cross_warehouse", to_warehouse_id=two_warehouses["target"].id,
        lines=[{"identity_id": identity.id, "from_location_id": source["bin"].id,
                "to_location_id": target["bin"].id, "qty": D(1)}])
    db.commit()
    move_task = call(client, headers, "CAP-MV-003",
                     {"order_id": order.id}).json()["result"]["task_id"]
    assert call(client, headers, "CAP-TASK-011",
                {"task_id": move_task}).status_code == 200
    db.expire_all()
    # In transit the piece is still exactly one live piece.
    again, _, _, _ = receive_serials(db, scene_for_receipt, product_id, [serial],
                                     client=client, headers=headers)
    assert again.status_code in (400, 409, 422), again.text
    move_line = line_no_of(db, move_task)
    assert call(client, headers, "CAP-IE-005", {
        "action": "receive", "warehouse_id": two_warehouses["target"].id,
        "task_id": move_task, "line_no": move_line}).status_code == 200
    assert call(client, headers, "CAP-MV-001", {"task_id": move_task}).status_code == 200
    db.expire_all()
    assert on_hand(db, identity.id, target["bin"].id) == D(1)

    # 4. Sell it from the destination warehouse: allocate that serial, pick it with a scan.
    stage = two_warehouses["loc"][two_warehouses["target"].id]["stage"]
    outbound = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "owner_id": two_warehouses["owner"].id,
        "warehouse_id": two_warehouses["target"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": product_id, "qty": "1"}]})
    assert outbound.status_code == 200, outbound.text
    outbound_id = outbound.json()["result"]["order_id"]
    pinned = call(client, headers, "CAP-OUT-002", {
        "order_id": outbound_id, "command_ref": uniq("a"),
        "serial_pins": [{"line_no": 1, "serial_no": serial}]})
    assert pinned.status_code == 200, pinned.text
    assert call(client, headers, "CAP-OUT-003", {
        "order_id": outbound_id, "command_ref": uniq("r")}).status_code == 200
    from factoryflow.services import outbound_service

    pick = outbound_service.create_pick_task(
        db, order_id=outbound_id, staging_location_id=stage.id)
    db.commit()
    assert call(client, headers, "CAP-TASK-008", {
        "task_id": pick.id, "assignee": "picker"}).status_code == 200
    pick_line = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    wrong = call(client, headers, "CAP-OUT-004", {
        "task_id": pick.id, "line_no": pick_line,
        "evidence": [{"kind": "scan", "value": "NOT-THIS-ONE"}]})
    assert wrong.status_code in (400, 409, 422), wrong.text
    assert call(client, headers, "CAP-OUT-004", {
        "task_id": pick.id, "line_no": pick_line,
        "evidence": [{"kind": "scan", "value": serial}]}).status_code == 200
    assert call(client, headers, "CAP-OUT-004", {"task_id": pick.id}).status_code == 200

    view = call(client, headers, "CAP-OUT-009", {"order_id": outbound_id})
    binding_id = view.json()["result"]["order"]["lines"][0]["bindings"][0]["id"]
    shipment = outbound_service.create_shipment(
        db, order_id=outbound_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding_id, "qty": D(1)}])
    db.commit()
    assert call(client, headers, "CAP-OUT-005",
                {"shipment_id": shipment.id}).status_code == 200
    db.expire_all()
    assert on_hand(db, identity.id, stage.id) == D(0), "the piece left the building"

    # 5. The customer sends it back against that shipment.
    from factoryflow.domain.outbound import ShipmentLine

    shipment_line_id = db.scalar(select(ShipmentLine.id).where(
        ShipmentLine.shipment_id == shipment.id))
    return_order = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET"), "warehouse_id": two_warehouses["target"].id,
        "owner_id": two_warehouses["owner"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": product_id, "qty": "1",
                   "shipment_line_id": shipment_line_id}]})
    assert return_order.status_code == 200, return_order.text
    return_id = return_order.json()["result"]["return_order_id"]
    returned = call(client, headers, "CAP-RET-003", {
        "return_order_id": return_id, "receipt_no": uniq("RR"),
        "location_id": target["bin2"].id,
        "lines": [{"line_no": 1, "qty": "1", "serial_no": serial}]})
    assert returned.status_code == 200, returned.text
    db.expire_all()
    from factoryflow.domain.models import StockBalance as _SB

    live = [row for row in db.scalars(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id)).all()
        if D(db.scalar(select(func.coalesce(func.sum(_SB.on_hand), 0)).where(
            _SB.identity_id == row.id)) or 0) > 0]
    assert len(live) == 1, "the serial is live exactly once after the return"
    assert live[0].quality_status == "QUARANTINE", "a return is not sellable by default"

    # 6. The whole journey is traceable, and the piece never duplicated itself.
    trace = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": two_warehouses["target"].id,
        "owner_id": two_warehouses["owner"].id, "product_id": product_id,
        "serial_no": serial})
    assert trace.status_code == 200, trace.text
    body = trace.json()["result"]["result"]
    kinds = {row["movement_type"] for row in body["movements"]}
    # The source warehouse's putaway belongs to the same piece but another warehouse, so it
    # is not part of this warehouse's trace; what happened here is pick → ship → return.
    assert {"pick", "shipment", "return_receipt"} <= kinds
    source_trace = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id, "product_id": product_id,
        "serial_no": serial})
    assert source_trace.status_code == 200, source_trace.text
    assert "putaway" in {row["movement_type"]
                         for row in source_trace.json()["result"]["result"]["movements"]}
    assert body["live_count"] == 1


def test_restored_serial_piece_stays_one_piece(db, two_warehouses):
    """A lost serialised piece that comes back is still exactly one piece."""
    client, headers, scene = client_and_headers(db, two_warehouses)
    created = call(client, headers, "CAP-MD-013", {
        "action": "create", "sku": uniq("SERL"), "name": "Serialised", "uom": "EA",
        "owner_id": two_warehouses["owner"].id, "serial_controlled": True})
    product_id = created.json()["result"]["product"]["id"]
    serial = f"SN-{uniq('losts')}"
    source = two_warehouses["loc"][two_warehouses["source"].id]
    scene_for_receipt = {"wh": two_warehouses["source"],
                         "ox": two_warehouses["owner"], "oy": two_warehouses["other"],
                         "dock": source["dock"], "product": two_warehouses["product"]}
    from test_p00055_serial_trace import receive_serials

    received, _, _, _ = receive_serials(db, scene_for_receipt, product_id, [serial],
                                        client=client, headers=headers)
    assert received.status_code == 200, received.text
    db.expire_all()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id))

    order_id, task_id = start_cross_warehouse(db, client, headers, two_warehouses,
                                              identity.id, 1)
    line_no = line_no_of(db, task_id)
    assert call(client, headers, "CAP-IE-005", {
        "action": "declare_short", "warehouse_id": two_warehouses["target"].id,
        "task_id": task_id, "line_no": line_no, "reason": "carton missing"}).status_code == 200
    _write_off(db, client, headers, two_warehouses, task_id, reason="serial lost")
    db.expire_all()
    bucket = transit_bucket(db, two_warehouses["source"].id)
    assert on_hand(db, identity.id, bucket.id) == D(0)
    from factoryflow.services import inventory_service

    live = [row for row in db.scalars(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id)).all()
        if D(db.scalar(select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.identity_id == row.id)) or 0) > 0]
    assert live == [], "the piece is off the books"

    dock = source["dock"]
    approval, _ = approve_cross(db, client, two_warehouses, headers, "CAP-TASK-005",
                                {"action": "restore_loss", "task_id": task_id,
                                 "location_id": dock.id, "qty": "1", "reason": "found"})
    restored = call(client, headers, "CAP-TASK-005", {
        "action": "restore_loss", "task_id": task_id, "location_id": dock.id,
        "qty": "1", "reason": "found"}, approval=approval)
    assert restored.status_code == 200, restored.text
    db.expire_all()
    live = [row for row in db.scalars(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id)).all()
        if D(db.scalar(select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.identity_id == row.id)) or 0) > 0]
    assert len(live) == 1, "the restored piece is live exactly once"
    assert live[0].serial_id == identity.serial_id, "and it is the same serial"
    restored_identity = live[0]

    # Receiving the same serial again as new stock is still a duplicate.
    again, _, _, _ = receive_serials(db, scene_for_receipt, product_id, [serial],
                                     client=client, headers=headers)
    assert again.status_code in (400, 409, 422), again.text
    db.expire_all()
    assert D(db.scalar(select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
        StockBalance.identity_id == restored_identity.id)) or 0) == D(1)

    trace = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": two_warehouses["source"].id,
        "owner_id": two_warehouses["owner"].id, "product_id": product_id,
        "serial_no": serial})
    assert trace.status_code == 200, trace.text
    kinds = {row["movement_type"] for row in trace.json()["result"]["result"]["movements"]}
    assert {"loss_write_off", "loss_recovery"} <= kinds
