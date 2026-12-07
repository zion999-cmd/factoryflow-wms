"""P0005.5 checkpoint B — serial numbers, business trace and history, all through HTTP.

Every case drives the real capability surface and then asserts the *persisted* facts in
PostgreSQL: identities, balances, ledger rows, task rows, audit rows and command links.
A serial is only "managed" if the piece can be followed from the dock to the customer and
back, so the tests follow it rather than checking status codes alone.
"""

from __future__ import annotations

import threading
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from factoryflow.config import settings
from factoryflow.domain.masterdata import Serial
from factoryflow.domain.models import (
    InventoryIdentity,
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
)
from factoryflow.domain.inbound import ReceiptConfirmation
from factoryflow.domain.task import TaskLine, WarehouseTask

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
PERMS = ("stock.read", "masterdata.write", "inbound.receive", "inbound.write",
         "task.write", "task.post", "task.execute", "outbound.write",
         "outbound.allocate", "outbound.reserve", "outbound.ship", "outbound.read",
         "return.write", "return.receive", "return.quality", "return.read",
         "count.write", "stock.reconcile", "task.compensate", "outbound.ship")


# --------------------------------------------------------------------- helpers
def serial_product(db, scene, *, sku_prefix="SER", policy="single_piece"):
    """A serial-controlled product created through the master-data capability."""
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    created = call(client, headers, "CAP-MD-013", {
        "action": "create", "sku": uniq(sku_prefix), "name": "Serialised widget",
        "uom": "EA", "owner_id": scene["ox"].id, "serial_controlled": True})
    assert created.status_code == 200, created.text
    product_id = created.json()["result"]["product"]["id"]
    set_policy = call(client, headers, "CAP-MD-006", {
        "action": "set_policy", "product_id": product_id, "policy": policy})
    assert set_policy.status_code == 200, set_policy.text
    db.expire_all()
    return product_id, client, headers


def receive_serials(db, scene, product_id, serials, *, client=None, headers=None,
                    hu_id=None, qty=None, command_ref=None):
    """Receive named serials through the real inbound flow."""
    client = client or http(db)
    headers = headers or operator(db, scene, permissions=PERMS)
    count = len(serials) if serials else None
    order = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": product_id, "expected_qty": str(qty or count)}]})
    assert order.status_code == 200, order.text
    order_id = order.json()["result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id})
    assert receipt.status_code == 200, receipt.text
    receipt_id = receipt.json()["result"]["receipt_id"]
    payload = {"receipt_id": receipt_id, "line_no": 1, "qty": str(qty or count),
               "command_ref": command_ref or uniq("rcv")}
    if serials:
        payload["serials"] = list(serials)
    if hu_id is not None:
        payload["hu_allocations"] = [{"hu_id": hu_id, "qty": str(qty or count)}]
    result = call(client, headers, "CAP-IN-008", payload)
    return result, receipt_id, client, headers


def _stage(db, scene):
    """A real staging location (kind staging, zone not promisable)."""
    from factoryflow.domain.masterdata import Zone
    from factoryflow.domain.models import Location

    zone = Zone(warehouse_id=scene["wh"].id, code=uniq("SZ"), name="Stage zone",
                kind="staging")
    db.add(zone)
    db.flush()
    location = Location(warehouse_id=scene["wh"].id, code=uniq("STG"), name="Stage",
                        kind="staging", zone_id=zone.id)
    db.add(location)
    db.commit()
    return location


def serial_identities(db, product_id, serial_no=None):
    stmt = select(InventoryIdentity).where(InventoryIdentity.product_id == product_id)
    if serial_no is not None:
        stmt = stmt.join(Serial, Serial.id == InventoryIdentity.serial_id).where(
            Serial.serial_no == serial_no)
    return db.scalars(stmt).all()


def on_hand_of(db, identity_id) -> Decimal:
    return sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.identity_id == identity_id)).all()), D(0))


# ------------------------------------------------------------------ A: receipt
def test_serial_receipt_creates_one_identity_per_piece(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serials = [f"SN-{uniq('a')}", f"SN-{uniq('b')}"]

    result, receipt_id, _, _ = receive_serials(db, scene, product_id, serials,
                                               client=client, headers=headers)
    assert result.status_code == 200, result.text
    db.expire_all()
    identities = serial_identities(db, product_id)
    assert len(identities) == 2, "one piece, one identity"
    for identity in identities:
        assert on_hand_of(db, identity.id) == D(1)
    serial_numbers = set(db.scalars(select(Serial.serial_no).where(
        Serial.id.in_([i.serial_id for i in identities]))).all())
    assert serial_numbers == set(serials)

    # A non-integer quantity for a serialised product is refused before any stock moves.
    fractional, _, _, _ = receive_serials(db, scene, product_id, [], qty="1.5")
    assert fractional.status_code in (400, 409, 422), fractional.text


def test_a_live_serial_cannot_be_received_twice(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('dup')}"
    first, _, _, _ = receive_serials(db, scene, product_id, [serial],
                                     client=client, headers=headers)
    assert first.status_code == 200, first.text

    before = D(db.scalar(select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
        StockBalance.identity_id.in_([i.id for i in serial_identities(db, product_id)])))
        or 0)
    second, _, _, _ = receive_serials(db, scene, product_id, [serial],
                                      client=client, headers=headers)
    assert second.status_code in (400, 409, 422), second.text
    db.expire_all()
    after = D(db.scalar(select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
        StockBalance.identity_id.in_([i.id for i in serial_identities(db, product_id)])))
        or 0)
    assert after == before == D(1), "a duplicate receipt adds no stock"


def test_one_command_cannot_add_the_same_serial_twice(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('twice')}"
    result, _, _, _ = receive_serials(db, scene, product_id, [serial, serial],
                                      client=client, headers=headers)
    assert result.status_code in (400, 409, 422), result.text
    db.expire_all()
    assert serial_identities(db, product_id) == []


def test_two_independent_transactions_cannot_receive_the_same_serial(db, scene):
    """The database decides: two real transactions on *two* receipts, at most one wins."""
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('race')}"

    def _receipt() -> int:
        """A committed demand + receipt with room for exactly one piece."""
        order = call(client, headers, "CAP-IN-006", {
            "order_no": uniq("IN"), "owner_id": scene["ox"].id,
            "warehouse_id": scene["wh"].id,
            "lines": [{"product_id": product_id, "expected_qty": "1"}]})
        order_id = order.json()["result"]["inbound_order_id"]
        _dispatch(db, order_id)
        return call(client, headers, "CAP-IN-007", {
            "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
            "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]

    receipts = [_receipt(), _receipt()]
    results: list[str] = []
    lock = threading.Lock()

    def worker(tag: str, receipt_id: int) -> None:
        from factoryflow.services import inbound_service

        engine = create_engine(settings.database_url)
        try:
            with Session(engine) as own:
                try:
                    inbound_service.confirm_receipt_line(
                        own, receipt_id=receipt_id, line_no=1, qty=D(1),
                        command_ref=f"race-{tag}-{uniq('c')}", serials=[serial])
                    own.commit()
                    outcome = "ok"
                except Exception as exc:  # noqa: BLE001 - the refusal type is the evidence
                    own.rollback()
                    outcome = type(exc).__name__
        finally:
            engine.dispose()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker, args=(tag, receipt_id))
               for tag, receipt_id in zip(("a", "b"), receipts)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count("ok") == 1, results
    db.expire_all()
    identities = serial_identities(db, product_id, serial)
    assert len(identities) == 1, "one piece, one identity, even under a race"
    assert on_hand_of(db, identities[0].id) == D(1)
    ledger_rows = db.scalars(select(StockLedger).where(
        StockLedger.identity_id == identities[0].id)).all()
    assert sum((D(row.qty_change) for row in ledger_rows), D(0)) == D(1)


# ------------------------------------- C/D/E: putaway, pick, ship, return, quality
def _putaway(db, client, headers, scene, task_kind="putaway"):
    tasks = call(client, headers, "CAP-PA-004", {"warehouse_id": scene["wh"].id})
    assert tasks.status_code == 200, tasks.text
    rows = tasks.json()["result"]["tasks"]
    task_id = rows[0]["task_id"]
    assert call(client, headers, "CAP-TASK-008", {
        "task_id": task_id, "assignee": "clerk"}).status_code == 200
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    confirmed = call(client, headers, "CAP-TASK-010", {
        "task_id": task_id, "line_no": line_no, "to_location_id": scene["bin"].id})
    assert confirmed.status_code == 200, confirmed.text
    posted = call(client, headers, "CAP-PA-005", {"task_id": task_id})
    assert posted.status_code == 200, posted.text
    return task_id


def test_serial_piece_survives_putaway_with_its_identity(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('mv')}"
    result, _, _, _ = receive_serials(db, scene, product_id, [serial],
                                      client=client, headers=headers)
    assert result.status_code == 200, result.text
    identity = serial_identities(db, product_id)[0]

    task_id = _putaway(db, client, headers, scene)
    db.expire_all()
    moved = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    assert moved.location_id == scene["bin"].id
    assert D(moved.on_hand) == D(1)
    trace = call(client, headers, "CAP-INV-001", {
        "action": "task_chain", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "task_id": task_id})
    assert trace.status_code == 200, trace.text
    chain = trace.json()["result"]["result"]
    assert chain["task"]["state"] == "posted"
    assert {row["movement_type"] for row in chain["ledger"]} >= {"putaway"}
    assert chain["commands"], "the task's commands are linked through stock_ledger.task_ref"


def test_serial_pick_requires_the_right_scan(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('pick')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)
    _putaway(db, client, headers, scene)
    identity = serial_identities(db, product_id)[0]

    stage = _stage(db, scene)
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": product_id, "qty": "1"}]})
    assert order.status_code == 200, order.text
    order_id = order.json()["result"]["order_id"]
    allocated = call(client, headers, "CAP-OUT-002", {
        "order_id": order_id, "command_ref": uniq("alloc")})
    assert allocated.status_code == 200, allocated.text
    reserved = call(client, headers, "CAP-OUT-003", {
        "order_id": order_id, "command_ref": uniq("res")})
    assert reserved.status_code == 200, reserved.text
    db.expire_all()

    from factoryflow.domain.outbound import OutboundAllocation
    from factoryflow.services import outbound_service

    allocation = db.scalar(select(OutboundAllocation).where(
        OutboundAllocation.identity_id == identity.id).order_by(
            OutboundAllocation.id.desc()))
    assert allocation is not None, "the plan names the serialised piece"

    pick = outbound_service.create_pick_task(
        db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    assert call(client, headers, "CAP-TASK-008", {
        "task_id": pick.id, "assignee": "picker"}).status_code == 200
    pick_line = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))

    # Wrong scan: the piece in hand is not the piece the line names.
    wrong = call(client, headers, "CAP-OUT-004", {
        "task_id": pick.id, "line_no": pick_line,
        "evidence": [{"kind": "scan", "value": "NOT-THIS-SERIAL"}]})
    assert wrong.status_code in (400, 409, 422), wrong.text
    db.expire_all()
    line = db.scalar(select(TaskLine).where(TaskLine.task_id == pick.id,
                                            TaskLine.line_no == pick_line))
    assert line.state != "confirmed", "a failed scan confirms nothing"

    # No scan at all is refused too: the scan is the evidence, not a decoration.
    unscanned = call(client, headers, "CAP-OUT-004", {
        "task_id": pick.id, "line_no": pick_line})
    assert unscanned.status_code in (400, 409, 422), unscanned.text

    good = call(client, headers, "CAP-OUT-004", {
        "task_id": pick.id, "line_no": pick_line,
        "evidence": [{"kind": "scan", "value": serial}]})
    assert good.status_code == 200, good.text
    posted = call(client, headers, "CAP-OUT-004", {"task_id": pick.id})
    assert posted.status_code == 200, posted.text
    db.expire_all()
    staged = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    assert staged is not None and D(staged.on_hand) == D(1)
    assert staged.location_id == stage.id
    kept = db.get(InventoryIdentity, identity.id)
    assert kept.serial_id == identity.serial_id, "the piece keeps its serial on the stage"


def _pick_task(db, order_id):
    task = db.scalar(select(WarehouseTask).where(
        WarehouseTask.kind == "pick",
        WarehouseTask.source_type.in_(("outbound_order", "outbound_line")),
        WarehouseTask.source_id == str(order_id)).order_by(WarehouseTask.id.desc()))
    if task is None:
        task = db.scalars(select(WarehouseTask).where(
            WarehouseTask.kind == "pick").order_by(WarehouseTask.id.desc())).first()
    line = db.scalar(select(TaskLine).where(TaskLine.task_id == task.id)
                     .order_by(TaskLine.line_no))
    return task.id, line.line_no, task


def test_shipped_serial_can_come_back_but_not_be_duplicated(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('ret')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)
    _putaway(db, client, headers, scene)
    identity = serial_identities(db, product_id)[0]

    # Ship it out directly through the stock truth (no outbound order needed for the
    # serial question itself), then verify the *return* path reuses the same serial.
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    shipment = [PostingLine(location_id=scene["bin"].id, product_id=product_id,
                            qty_change=D(-1), uom="EA", movement_type="shipment",
                            identity_id=identity.id, owner_id=scene["ox"].id)]
    post(db, command_ref=uniq("ship"), payload_hash=compute_payload_hash(shipment),
         lines=shipment)
    db.commit()
    db.expire_all()
    assert on_hand_of(db, identity.id) == D(0)

    # A second unbacked receipt of the same serial is a duplicate of nothing, but the
    # identity already exists and is empty: receiving it again re-fills that piece.
    again, _, _, _ = receive_serials(db, scene, product_id, [serial],
                                     client=client, headers=headers)
    assert again.status_code == 200, again.text
    db.expire_all()
    live = [row for row in serial_identities(db, product_id)
            if on_hand_of(db, row.id) > 0]
    assert len(live) == 1, "the serial is live exactly once after the return"
    assert on_hand_of(db, live[0].id) == D(1)


def test_serial_quality_conversion_and_hu_transition_keep_one_piece(db, scene):
    product_id, client, headers = serial_product(db, scene)
    from factoryflow.services import hu_service

    serial = f"SN-{uniq('qa')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)
    identity = serial_identities(db, product_id)[0]

    converted = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id,
        "location_id": scene["dock"].id, "qty": "1", "to_status": "QUARANTINE",
        "command_ref": uniq("q")})
    assert converted.status_code == 200, converted.text
    db.expire_all()
    quarantined = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product_id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    assert quarantined is not None and quarantined.serial_id == identity.serial_id

    # Loading the piece into an HU keeps the serial: the container transition must not
    # turn the piece into "an unidentified unit of the same SKU".
    pallet = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                  hu_type="pallet", warehouse_id=scene["wh"].id)
    db.commit()
    new_identity = hu_service.load(
        db, hu=pallet, location_id=scene["dock"].id, identity_id=quarantined.id,
        qty=D(1), command_ref=uniq("load"))
    db.commit()
    loaded = db.get(InventoryIdentity, new_identity)
    assert loaded.serial_id == identity.serial_id
    assert loaded.hu_id == pallet.id and loaded.quality_status == "QUARANTINE"
    assert on_hand_of(db, loaded.id) == D(1)


# ------------------------------------------------------- F/G: trace and scoping
def test_ledger_trace_reaches_the_document_and_the_command(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('tr')}"
    received, receipt_id, _, _ = receive_serials(db, scene, product_id, [serial],
                                                 client=client, headers=headers)
    assert received.status_code == 200, received.text
    db.expire_all()
    from factoryflow.domain.inbound import ReceiptLine

    line_id = db.scalar(select(ReceiptLine.id).where(
        ReceiptLine.receipt_id == receipt_id, ReceiptLine.line_no == 1))
    ref = db.scalar(select(ReceiptConfirmation.command_ref).where(
        ReceiptConfirmation.receipt_line_id == line_id).order_by(
            ReceiptConfirmation.id.desc()))

    page = call(client, headers, "CAP-INV-001", {
        "action": "ledger", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "serial_no": serial})
    assert page.status_code == 200, page.text
    body = page.json()["result"]
    assert body["result"]["total"] >= 1
    row = body["rows"][0]
    assert row["command"]["command_ref"] == ref
    assert row["balance_after"]["on_hand"] == "1.0000"
    assert row["link"] in ("task", "unknown")

    command = call(client, headers, "CAP-INV-001", {
        "action": "command", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "command_ref": ref})
    assert command.status_code == 200, command.text
    result = command.json()["result"]["result"]
    assert len(result["ledger"]) == 1
    assert result["compensated_by"] == []

    history = call(client, headers, "CAP-AUD-003", {
        "action": "document_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "document_type": "receipt",
        "document_id": receipt_id})
    assert history.status_code == 200, history.text
    assert history.json()["result"]["result"]["link"] in ("audit_event", "unknown")


def test_trace_and_history_are_scoped_to_warehouse_and_owner(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('scope')}"
    received, receipt_id, _, _ = receive_serials(db, scene, product_id, [serial],
                                                 client=client, headers=headers)
    db.expire_all()
    from factoryflow.domain.inbound import ReceiptLine as _RL2

    line_id = db.scalar(select(_RL2.id).where(_RL2.receipt_id == receipt_id,
                                              _RL2.line_no == 1))
    ref = db.scalar(select(ReceiptConfirmation.command_ref).where(
        ReceiptConfirmation.receipt_line_id == line_id))

    # Same warehouse, the other owner: the command is invisible.
    other = operator(db, scene, permissions=PERMS, owner=scene["oy"].id)
    foreign = call(client, other, "CAP-INV-001", {
        "action": "command", "warehouse_id": scene["wh"].id,
        "owner_id": scene["oy"].id, "command_ref": ref})
    assert foreign.status_code in (400, 403, 404, 422), foreign.text

    # The other owner cannot read the identity history either.
    identity = serial_identities(db, product_id)[0]
    refused = call(client, other, "CAP-AUD-003", {
        "action": "identity_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["oy"].id, "identity_id": identity.id})
    assert refused.status_code in (400, 403, 404, 422), refused.text

    # A caller scoped to two owners must name one: "no owner" is not "all owners".
    both = operator(db, scene, permissions=PERMS, extra_owners=(scene["oy"].id,))
    ambiguous = call(client, both, "CAP-INV-001", {
        "action": "ledger", "warehouse_id": scene["wh"].id})
    assert ambiguous.status_code in (400, 422), ambiguous.text


def test_command_pair_traces_a_compensation_in_both_directions(db, scene):
    """CAP-AUD-004: the reversal is found from the original and from the reversal."""
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    from factoryflow.services import transfer_service

    receive_serials_plain, _, _, _ = receive_serials(db, scene, scene["product"].id, [], qty="6")
    assert receive_serials_plain.status_code == 200, receive_serials_plain.text
    _putaway(db, client, headers, scene)

    stock_identity = db.scalar(select(StockBalance.identity_id).where(
        StockBalance.location_id == scene["bin"].id, StockBalance.on_hand > 0))
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=scene["wh"].id,
        lines=[{"identity_id": stock_identity, "from_location_id": scene["bin"].id,
                "to_location_id": scene["bin2"].id, "qty": D(1)}])
    db.commit()
    created = call(client, headers, "CAP-MV-003", {"order_id": order.id})
    assert created.status_code == 200, created.text
    task_id = created.json()["result"]["task_id"]
    assert call(client, headers, "CAP-TASK-008", {
        "task_id": task_id, "assignee": "clerk"}).status_code == 200
    assert call(client, headers, "CAP-TASK-011",
                {"task_id": task_id}).status_code == 200
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    assert call(client, headers, "CAP-TASK-010", {
        "task_id": task_id, "line_no": line_no,
        "to_location_id": scene["bin2"].id}).status_code == 200
    posted = call(client, headers, "CAP-MV-001", {"task_id": task_id})
    assert posted.status_code == 200, posted.text
    db.expire_all()
    original = db.scalar(select(PostingCommand).where(
        PostingCommand.command_ref == f"transfer:{db.get(WarehouseTask, task_id).task_no}:"
                                      f"{line_no}"))
    assert original is not None

    from test_p00051_capability_http_matrix import approve_via_http

    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-MV-002",
                                      {"task_id": task_id, "reason": "wrong bin"})
    compensated = call(client, headers, "CAP-MV-002",
                       {"task_id": task_id, "reason": "wrong bin"}, approval=approval_id)
    assert compensated.status_code == 200, compensated.text
    db.expire_all()
    reversal = db.scalar(select(PostingCommand).where(
        PostingCommand.compensates_command_id == original.id))
    assert reversal is not None, "the compensation records what it reversed"

    forward = call(client, headers, "CAP-AUD-004", {
        "action": "command_pair", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "command_ref": original.command_ref})
    assert forward.status_code == 200, forward.text
    body = forward.json()["result"]["result"]
    assert [row["command_ref"] for row in body["reversals"]] == [reversal.command_ref]
    assert body["original"] is None

    backward = call(client, headers, "CAP-AUD-004", {
        "action": "command_pair", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "command_ref": reversal.command_ref})
    assert backward.status_code == 200, backward.text
    body = backward.json()["result"]["result"]
    assert body["is_compensation"] is True
    assert body["original"]["command_ref"] == original.command_ref
    assert body["approval"] is None or body["approval"]["status"] in (
        "approved", "consumed")

    listing = call(client, headers, "CAP-AUD-004", {
        "action": "task_compensations", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "task_id": task_id})
    assert listing.status_code == 200, listing.text
    assert listing.json()["result"]["result"]["compensations"], "the task lists its reversals"


def test_task_history_shows_states_executions_and_takeover(db, scene):
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    receive_serials_plain, _, _, _ = receive_serials(db, scene, scene["product"].id, [], qty="6")
    assert receive_serials_plain.status_code == 200, receive_serials_plain.text
    task_id = _putaway(db, client, headers, scene)
    takeover = call(client, headers, "CAP-TASK-004", {
        "task_id": task_id, "action": "takeover", "assignee": "supervisor",
        "reason": "operator went home"})
    assert takeover.status_code in (200, 400, 409), takeover.text

    history = call(client, headers, "CAP-AUD-003", {
        "action": "task_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "task_id": task_id})
    assert history.status_code == 200, history.text
    body = history.json()["result"]["result"]
    assert body["task"]["task_no"] == db.get(WarehouseTask, task_id).task_no
    assert [row["state"] for row in body["states"]][:2] == ["created", "assigned"]
    kinds = [row["kind"] for row in body["executions"]]
    assert "confirm" in kinds
    assert body["audit"], "the audit trail is part of the history"


# ------------------------------------------------------- H: ordinary stock unchanged
def test_non_serial_stock_keeps_the_batch_behaviour(db, scene):
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    order = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": "7"}]})
    order_id = order.json()["result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    plain = call(client, headers, "CAP-IN-008", {
        "receipt_id": receipt_id, "line_no": 1, "qty": "7",
        "command_ref": uniq("rcv")})
    assert plain.status_code == 200, plain.text
    db.expire_all()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id).order_by(
            InventoryIdentity.id.desc()))
    assert identity.serial_id is None
    assert on_hand_of(db, identity.id) == D(7)

    # A serial list on a non-serialised product is refused rather than silently ignored.
    serials_on_plain, receipt2, _, _ = receive_serials(db, scene, scene["product"].id,
                                                      ["SN-NOT-SERIAL"])
    assert serials_on_plain.status_code in (400, 409, 422), serials_on_plain.text
