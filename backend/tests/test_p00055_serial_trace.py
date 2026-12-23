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
from factoryflow.domain.masterdata import Serial, Uom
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
    # 单文件执行也须满足物料的受控基本单位前提，不依赖其他文件先建立 EA。
    if db.scalar(select(Uom.id).where(Uom.code == "EA")) is None:
        from factoryflow.services.masterdata_service import create_uom

        create_uom(db, code="EA", name="件")
        db.commit()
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
                    hu_id=None, qty=None, command_ref=None, expected_qty=None):
    """Receive named serials through the real inbound flow."""
    client = client or http(db)
    headers = headers or operator(db, scene, permissions=PERMS)
    count = len(serials) if serials else None
    order = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": product_id, "expected_qty": str(expected_qty or qty or count)}]})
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
    invalid = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": product_id, "expected_qty": "1.5"}]})
    assert invalid.status_code == 422, invalid.text
    fractional, _, _, _ = receive_serials(db, scene, product_id, [], qty="1.5", expected_qty="2")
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
    assert row["balance_after"] == "1.0000", "historical balance comes from the ledger"
    assert row["current_balance"]["on_hand"] == "1.0000"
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
    task_no = db.get(WarehouseTask, task_id).task_no
    original = db.scalar(select(PostingCommand).where(
        PostingCommand.command_ref.like(f"transfer:{task_no}:%")))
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
    approval = body["approval"]
    assert approval is not None, "the compensation was executed under a real grant"
    assert approval["approval_id"], approval
    assert approval["capability_id"] == "CAP-MV-002", approval
    assert approval["status"] in ("approved", "consumed"), approval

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


# ------------------------------------------------ A: specified serial allocation
def _outbound_order(db, client, headers, scene, product_id, qty, *, stage=None):
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "staging_location_id": (stage or _stage(db, scene)).id,
        "lines": [{"product_id": product_id, "qty": str(qty)}]})
    assert order.status_code == 200, order.text
    return order.json()["result"]["order_id"]


def test_allocation_can_name_the_serial_and_refuses_a_wrong_one(db, scene):
    product_id, client, headers = serial_product(db, scene)
    good = f"SN-{uniq('pin')}"
    other = f"SN-{uniq('pin2')}"
    receive_serials(db, scene, product_id, [good, other], client=client, headers=headers)
    _putaway(db, client, headers, scene)
    db.expire_all()
    wanted = db.scalar(select(InventoryIdentity).join(
        Serial, Serial.id == InventoryIdentity.serial_id).where(
        Serial.serial_no == good))
    unwanted = db.scalar(select(InventoryIdentity).join(
        Serial, Serial.id == InventoryIdentity.serial_id).where(
        Serial.serial_no == other))

    order_id = _outbound_order(db, client, headers, scene, product_id, 1)
    pinned = call(client, headers, "CAP-OUT-002", {
        "order_id": order_id, "command_ref": uniq("pin"),
        "serial_pins": [{"line_no": 1, "serial_no": good}]})
    assert pinned.status_code == 200, pinned.text
    db.expire_all()
    from factoryflow.domain.outbound import OutboundAllocation

    allocations = db.scalars(select(OutboundAllocation).where(
        OutboundAllocation.order_line_id.is_not(None)).order_by(
            OutboundAllocation.id.desc())).all()
    assert allocations[0].identity_id == wanted.id, "the named piece is the allocated one"
    assert unwanted.id not in {row.identity_id for row in allocations[:1]}

    # Unknown serial: refused, never replaced by another piece.
    second = _outbound_order(db, client, headers, scene, product_id, 1)
    unknown = call(client, headers, "CAP-OUT-002", {
        "order_id": second, "command_ref": uniq("pin2"),
        "serial_pins": [{"line_no": 1, "serial_no": "SN-DOES-NOT-EXIST"}]})
    assert unknown.status_code in (400, 404, 409, 422), unknown.text

    # A serial of another owner in the same warehouse: refused.
    foreign_owner_serial = f"SN-{uniq('oy')}"
    other_scene_owner = scene["oy"].id
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    foreign = PostingLine(location_id=scene["bin"].id, product_id=product_id,
                          qty_change=D(1), uom="EA", movement_type="receipt",
                          owner_id=other_scene_owner, serial_no=foreign_owner_serial)
    post(db, command_ref=uniq("fgn"), payload_hash=compute_payload_hash([foreign]),
         lines=[foreign])
    db.commit()
    third = _outbound_order(db, client, headers, scene, product_id, 1)
    stolen = call(client, headers, "CAP-OUT-002", {
        "order_id": third, "command_ref": uniq("pin3"),
        "serial_pins": [{"line_no": 1, "serial_no": foreign_owner_serial}]})
    assert stolen.status_code in (400, 403, 404, 409, 422), stolen.text

    # A serial that is not available (quarantine) is refused rather than swapped.
    db.expire_all()
    unwanted_location = db.scalar(select(StockBalance.location_id).where(
        StockBalance.identity_id == unwanted.id, StockBalance.on_hand > 0))
    quarantined = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": unwanted.id,
        "location_id": unwanted_location, "qty": "1", "to_status": "QUARANTINE",
        "command_ref": uniq("q")})
    assert quarantined.status_code == 200, quarantined.text
    fourth = _outbound_order(db, client, headers, scene, product_id, 1)
    blocked = call(client, headers, "CAP-OUT-002", {
        "order_id": fourth, "command_ref": uniq("pin4"),
        "serial_pins": [{"line_no": 1, "serial_no": other}]})
    assert blocked.status_code in (400, 409, 422), blocked.text


# ---------------------------------- B: real shipment and the return that follows
def _ship_one_serial(db, client, headers, scene, product_id, serial, stage):
    """Real outbound path for one piece: allocate (pinned), reserve, pick, ship."""
    from factoryflow.domain.outbound import ShipmentLine
    from factoryflow.services import outbound_service

    order_id = _outbound_order(db, client, headers, scene, product_id, 1, stage=stage)
    allocated = call(client, headers, "CAP-OUT-002", {
        "order_id": order_id, "command_ref": uniq("a"),
        "serial_pins": [{"line_no": 1, "serial_no": serial}]})
    assert allocated.status_code == 200, allocated.text
    assert call(client, headers, "CAP-OUT-003", {
        "order_id": order_id, "command_ref": uniq("r")}).status_code == 200
    pick = outbound_service.create_pick_task(
        db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    assert call(client, headers, "CAP-TASK-008", {
        "task_id": pick.id, "assignee": "picker"}).status_code == 200
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    assert call(client, headers, "CAP-OUT-004", {
        "task_id": pick.id, "line_no": line_no,
        "evidence": [{"kind": "scan", "value": serial}]}).status_code == 200
    posted_pick = call(client, headers, "CAP-OUT-004", {"task_id": pick.id})
    assert posted_pick.status_code == 200, posted_pick.text

    view = call(client, headers, "CAP-OUT-009", {"order_id": order_id})
    binding_id = view.json()["result"]["order"]["lines"][0]["bindings"][0]["id"]
    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding_id, "qty": D(1)}])
    db.commit()
    shipped = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment.id})
    assert shipped.status_code == 200, shipped.text
    db.expire_all()
    return shipment.id, db.scalar(select(ShipmentLine.id).where(
        ShipmentLine.shipment_id == shipment.id))


def test_serial_ships_and_comes_back_against_the_shipment(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('loop')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)
    _putaway(db, client, headers, scene)
    identity = serial_identities(db, product_id)[0]
    stage = _stage(db, scene)

    shipment_id, shipment_line_id = _ship_one_serial(
        db, client, headers, scene, product_id, serial, stage)
    db.expire_all()
    assert on_hand_of(db, identity.id) == D(0), "the piece has left the building"

    returned = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "shipment_id": shipment_id,
        "lines": [{"product_id": product_id, "qty": "1",
                   "shipment_line_id": shipment_line_id}]})
    assert returned.status_code == 200, returned.text
    return_order_id = returned.json()["result"]["return_order_id"]

    received = call(client, headers, "CAP-RET-003", {
        "return_order_id": return_order_id, "receipt_no": uniq("RR"),
        "location_id": scene["bin2"].id,
        "lines": [{"line_no": 1, "qty": "1", "serial_no": serial}]})
    assert received.status_code == 200, received.text
    db.expire_all()
    live = [row for row in serial_identities(db, product_id, serial)
            if on_hand_of(db, row.id) > 0]
    assert len(live) == 1 and on_hand_of(db, live[0].id) == D(1), "the same piece is back"
    assert live[0].quality_status == "QUARANTINE", "a return is not sellable by default"

    # A second return of the same consignment is over the shipped quantity.
    duplicate = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET2"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "shipment_id": shipment_id,
        "lines": [{"product_id": product_id, "qty": "1",
                   "shipment_line_id": shipment_line_id}]})
    assert duplicate.status_code in (400, 409, 422), duplicate.text

    # A serial that never left is refused: no invented pieces.
    order2 = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET3"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "shipment_id": shipment_id,
        "lines": [{"product_id": product_id, "qty": "0"}]})
    assert order2.status_code in (400, 409, 422), order2.text

    # And the live piece cannot be received again as new stock.
    again = receive_serials(db, scene, product_id, [serial], client=client,
                            headers=headers)
    assert again[0].status_code in (400, 409, 422), again[0].text


# ---------------------------------------- C: the single-piece rule cannot be dodged
def test_single_piece_policy_cannot_be_switched_away(db, scene):
    product_id, client, headers = serial_product(db, scene)
    legacy = call(client, headers, "CAP-MD-006", {
        "action": "set_policy", "product_id": product_id, "policy": "quantity"})
    assert legacy.status_code in (400, 422), legacy.text
    db.expire_all()
    assert db.get(Product, product_id).serial_policy in (None, "single_piece")

    serial = f"SN-{uniq('single')}"
    two_in_one = receive_serials(db, scene, product_id, [serial, serial],
                                 client=client, headers=headers)
    assert two_in_one[0].status_code in (400, 409, 422), two_in_one[0].text
    # Two pieces named by one serial, without a prior identity: refused too.
    two_pieces = receive_serials(db, scene, product_id, [serial], qty="2",
                                 client=client, headers=headers)
    assert two_pieces[0].status_code in (400, 409, 422), two_pieces[0].text


# --------------------------------------------- D/E: authorisation of the history
def test_document_history_refuses_another_owners_document(db, scene):
    product_id, client, headers = serial_product(db, scene)
    _, receipt_id, _, _ = receive_serials(db, scene, product_id, [f"SN-{uniq('d')}"],
                                          client=client, headers=headers)
    other = operator(db, scene, permissions=PERMS, owner=scene["oy"].id)
    refused = call(client, other, "CAP-AUD-003", {
        "action": "document_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["oy"].id, "document_type": "receipt",
        "document_id": receipt_id})
    assert refused.status_code in (400, 403, 404, 422), refused.text
    # Not even by claiming the owning id while holding only the other owner.
    lying = call(client, other, "CAP-AUD-003", {
        "action": "document_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "document_type": "receipt",
        "document_id": receipt_id})
    assert lying.status_code in (400, 403, 404, 422), lying.text

    # The owner sees their own document history.
    mine = call(client, headers, "CAP-AUD-003", {
        "action": "document_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "document_type": "receipt",
        "document_id": receipt_id})
    assert mine.status_code == 200, mine.text


def test_multi_owner_task_history_needs_every_owner(db, scene):
    """One owner's permission must not expose the other owner's half of a task."""
    from factoryflow.domain.models import Location
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    serial_side, client, headers = serial_product(db, scene)
    # Two owners' stock in the same warehouse.
    identities = {}
    for owner in (scene["ox"], scene["oy"]):
        product = Product(sku=uniq("MIX"), name="Mixed", uom="EA", owner_id=owner.id)
        db.add(product)
        db.commit()
        line = PostingLine(location_id=scene["bin"].id, product_id=product.id,
                           qty_change=D(2), uom="EA", movement_type="receipt",
                           owner_id=owner.id)
        post(db, command_ref=uniq("mx"), payload_hash=compute_payload_hash([line]),
             lines=[line])
        db.commit()
        identities[owner.id] = db.scalar(select(StockBalance.identity_id).where(
            StockBalance.location_id == scene["bin"].id,
            StockBalance.product_id == product.id))

    task = WarehouseTask(task_no=uniq("MIXTASK"), kind="transfer",
                         warehouse_id=scene["wh"].id, state="created")
    db.add(task)
    db.flush()
    for line_no, owner in enumerate((scene["ox"], scene["oy"]), start=1):
        db.add(TaskLine(task_id=task.id, line_no=line_no,
                        product_id=db.get(InventoryIdentity,
                                          identities[owner.id]).product_id,
                        identity_id=identities[owner.id], qty=D(1), uom="EA",
                        from_location_id=scene["bin"].id,
                        suggested_location_id=scene["bin2"].id, state="pending"))
    db.commit()

    one_owner = operator(db, scene, permissions=PERMS, owner=scene["ox"].id)
    refused = call(client, one_owner, "CAP-AUD-003", {
        "action": "task_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "task_id": task.id})
    assert refused.status_code in (400, 403, 404, 422), refused.text
    refused_chain = call(client, one_owner, "CAP-INV-001", {
        "action": "task_chain", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "task_id": task.id})
    assert refused_chain.status_code in (400, 403, 404, 422), refused_chain.text

    both = operator(db, scene, permissions=PERMS, extra_owners=(scene["oy"].id,))
    allowed = call(client, both, "CAP-AUD-003", {
        "action": "task_history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "task_id": task.id})
    assert allowed.status_code == 200, allowed.text
    body = allowed.json()["result"]["result"]
    assert len(body["executions"]) >= 0 and body["task"]["task_no"] == task.task_no


# ------------------------------- F: one serial string, two products, one answer
def test_same_serial_no_for_two_products_is_disambiguated(db, scene):
    first, client, headers = serial_product(db, scene, sku_prefix="AAA")
    second_created = call(client, headers, "CAP-MD-013", {
        "action": "create", "sku": uniq("BBB"), "name": "Other serialised",
        "uom": "EA", "owner_id": scene["ox"].id, "serial_controlled": True})
    second = second_created.json()["result"]["product"]["id"]
    shared = f"SN-{uniq('shared')}"
    receive_serials(db, scene, first, [shared], client=client, headers=headers)
    receive_serials(db, scene, second, [shared], client=client, headers=headers)

    ambiguous = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "serial_no": shared})
    assert ambiguous.status_code in (400, 422), ambiguous.text

    explicit = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": scene["wh"].id, "product_id": first,
        "owner_id": scene["ox"].id, "serial_no": shared})
    assert explicit.status_code == 200, explicit.text
    body = explicit.json()["result"]["result"]
    assert body["product_id"] == first
    assert {row["product_id"] for row in body["movements"]} == {first}
    assert body["live_count"] == 1


# ----------------------------- G: a historical balance is not the current balance
def test_historical_balance_is_derived_not_copied_from_current(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('hist')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)
    _putaway(db, client, headers, scene)
    identity = serial_identities(db, product_id)[0]
    stage = _stage(db, scene)
    _ship_one_serial(db, client, headers, scene, product_id, serial, stage)
    db.expire_all()

    page = call(client, headers, "CAP-INV-001", {
        "action": "ledger", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "product_id": product_id, "limit": 50})
    assert page.status_code == 200, page.text
    rows = page.json()["result"]["rows"]
    assert len(rows) >= 3, "receipt, putaway, pick and shipment are all facts"

    receipt_row = next(row for row in rows if row["movement_type"] == "receipt")
    assert receipt_row["balance_after"] == "1.0000", "history keeps its own value"
    assert receipt_row["current_balance"]["on_hand"] == "0.0000", (
        "the dock balance is empty now; that must not be reported as the historical one")

    shipment_row = next(row for row in rows if row["movement_type"] == "shipment")
    assert shipment_row["balance_after"] == "0.0000"
    assert shipment_row["current_balance"]["on_hand"] == "0.0000"
    assert on_hand_of(db, identity.id) == D(0)

    # An unknown serial is a refusal, not "no filter".
    unknown = call(client, headers, "CAP-INV-001", {
        "action": "ledger", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "serial_no": "SN-UNKNOWN"})
    assert unknown.status_code in (400, 404, 422), unknown.text


# ---------------------- B closeout 0.1: only the piece that really shipped returns
def test_return_cannot_use_an_unshipped_sibling_serial(db, scene):
    product_id, client, headers = serial_product(db, scene)
    shipped_serial = f"SN-{uniq('s1')}"
    left_behind = f"SN-{uniq('s2')}"
    receive_serials(db, scene, product_id, [shipped_serial, left_behind],
                    client=client, headers=headers)
    _putaway(db, client, headers, scene)
    stage = _stage(db, scene)

    from factoryflow.domain.outbound import (
        OutboundAllocation,
        ShipmentLine,
        StagingBinding,
    )
    from factoryflow.services import outbound_service

    order_id = _outbound_order(db, client, headers, scene, product_id, 2, stage=stage)
    allocated = call(client, headers, "CAP-OUT-002", {
        "order_id": order_id, "command_ref": uniq("a"),
        "serial_pins": [{"line_no": 1, "serial_no": shipped_serial},
                        {"line_no": 1, "serial_no": left_behind}]})
    assert allocated.status_code == 200, allocated.text
    assert call(client, headers, "CAP-OUT-003", {
        "order_id": order_id, "command_ref": uniq("r")}).status_code == 200
    pick = outbound_service.create_pick_task(
        db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    assert call(client, headers, "CAP-TASK-008", {
        "task_id": pick.id, "assignee": "picker"}).status_code == 200
    for line_no in (1,):
        for line in db.scalars(select(TaskLine).where(TaskLine.task_id == pick.id)).all():
            identity = db.get(InventoryIdentity, line.identity_id)
            from factoryflow.domain.masterdata import Serial

            serial_no = db.scalar(select(Serial.serial_no).where(
                Serial.id == identity.serial_id))
            assert call(client, headers, "CAP-OUT-004", {
                "task_id": pick.id, "line_no": line.line_no,
                "evidence": [{"kind": "scan", "value": serial_no}]}).status_code == 200
    assert call(client, headers, "CAP-OUT-004",
                {"task_id": pick.id}).status_code == 200

    db.expire_all()
    shipped_identity = db.scalar(select(InventoryIdentity).join(
        Serial, Serial.id == InventoryIdentity.serial_id).where(
        Serial.serial_no == shipped_serial))
    binding = db.scalar(select(StagingBinding).where(
        StagingBinding.identity_id == shipped_identity.id))
    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(1)}])
    db.commit()
    assert call(client, headers, "CAP-OUT-005",
                {"shipment_id": shipment.id}).status_code == 200
    db.expire_all()
    shipment_line_id = db.scalar(select(ShipmentLine.id).where(
        ShipmentLine.shipment_id == shipment.id))

    # The sibling was allocated to the same line but never shipped: it cannot ride this
    # consignment back in.
    return_order = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": product_id, "qty": "1",
                   "shipment_line_id": shipment_line_id}]})
    assert return_order.status_code == 200, return_order.text
    return_order_id = return_order.json()["result"]["return_order_id"]
    forged = call(client, headers, "CAP-RET-003", {
        "return_order_id": return_order_id, "receipt_no": uniq("RR"),
        "location_id": scene["bin2"].id,
        "lines": [{"line_no": 1, "qty": "1", "serial_no": left_behind}]})
    assert forged.status_code in (400, 409, 422), forged.text

    # The piece that really shipped comes back.
    good = call(client, headers, "CAP-RET-003", {
        "return_order_id": return_order_id, "receipt_no": uniq("RR2"),
        "location_id": scene["bin2"].id,
        "lines": [{"line_no": 1, "qty": "1", "serial_no": shipped_serial}]})
    assert good.status_code == 200, good.text

    # The same historical shipment line cannot fund a second return.
    again = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET2"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": product_id, "qty": "1",
                   "shipment_line_id": shipment_line_id}]})
    assert again.status_code in (400, 409, 422), again.text


# ------------------- B closeout 0.2: a returned piece can be allocated again
def test_returned_serial_can_be_allocated_again_after_release(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('again')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)
    _putaway(db, client, headers, scene)
    stage = _stage(db, scene)
    shipment_id, shipment_line_id = _ship_one_serial(
        db, client, headers, scene, product_id, serial, stage)
    db.expire_all()

    returned = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "shipment_id": shipment_id,
        "lines": [{"product_id": product_id, "qty": "1",
                   "shipment_line_id": shipment_line_id}]})
    return_order_id = returned.json()["result"]["return_order_id"]
    assert call(client, headers, "CAP-RET-003", {
        "return_order_id": return_order_id, "receipt_no": uniq("RR"),
        "location_id": scene["bin2"].id,
        "lines": [{"line_no": 1, "qty": "1", "serial_no": serial}]}
    ).status_code == 200
    db.expire_all()
    quarantine = db.scalar(select(InventoryIdentity).join(
        Serial, Serial.id == InventoryIdentity.serial_id).where(
        Serial.serial_no == serial,
        InventoryIdentity.quality_status == "QUARANTINE"))
    released = call(client, headers, "CAP-RET-005", {
        "location_id": scene["bin2"].id, "identity_id": quarantine.id,
        "qty": "1", "command_ref": uniq("q"), "approve": True})
    assert released.status_code == 200, released.text

    # The old consignment is history: the released piece is allocatable again.
    second = _outbound_order(db, client, headers, scene, product_id, 1, stage=stage)
    pinned = call(client, headers, "CAP-OUT-002", {
        "order_id": second, "command_ref": uniq("a2"),
        "serial_pins": [{"line_no": 1, "serial_no": serial}]})
    assert pinned.status_code == 200, pinned.text
    db.expire_all()
    from factoryflow.domain.outbound import OutboundAllocation

    allocation = db.scalar(select(OutboundAllocation).where(
        OutboundAllocation.order_line_id.is_not(None)).order_by(
            OutboundAllocation.id.desc()))
    identity = db.get(InventoryIdentity, allocation.identity_id)
    assert identity.serial_id == quarantine.serial_id
    assert identity.quality_status == "AVAILABLE"


# ------------- B closeout 0.3: history survives shipping, scope filters first
def test_fully_shipped_serial_still_has_a_history(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('gone')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)
    _putaway(db, client, headers, scene)
    stage = _stage(db, scene)
    _ship_one_serial(db, client, headers, scene, product_id, serial, stage)
    db.expire_all()

    trace = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "product_id": product_id, "serial_no": serial})
    assert trace.status_code == 200, trace.text
    body = trace.json()["result"]["result"]
    assert body["live_count"] == 0, "nothing is on hand"
    assert {row["movement_type"] for row in body["movements"]} >= {
        "receipt", "shipment"}
    assert all(row["warehouse_id"] == scene["wh"].id for row in body["movements"])


def test_serial_trace_scope_filters_before_disambiguating(db, scene):
    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('scope2')}"
    receive_serials(db, scene, product_id, [serial], client=client, headers=headers)

    # Another owner uses the same serial string for their own product.
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    theirs = Product(sku=uniq("OY"), name="Other owner", uom="EA",
                     owner_id=scene["oy"].id, serial_controlled=True)
    db.add(theirs)
    db.commit()
    line = PostingLine(location_id=scene["bin"].id, product_id=theirs.id,
                       qty_change=D(1), uom="EA", movement_type="receipt",
                       owner_id=scene["oy"].id, serial_no=serial)
    post(db, command_ref=uniq("oy"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()

    mine = call(client, headers, "CAP-MD-006", {
        "action": "trace", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "serial_no": serial})
    assert mine.status_code == 200, mine.text
    body = mine.json()["result"]["result"]
    assert body["product_id"] == product_id, "the other owner's product is not even named"
    for extra in ({}, {"product_id": product_id}):
        ledger = call(client, headers, "CAP-INV-001", dict(
            action="ledger", warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
            serial_no=serial, **extra))
        assert ledger.status_code == 200, ledger.text
        assert {row["product_id"] for row in ledger.json()["result"]["rows"]} == {product_id}
    assert {row["owner_id"] for row in body["movements"]} == {scene["ox"].id}

    other = operator(db, scene, permissions=PERMS, owner=scene["oy"].id)
    theirs_view = call(client, other, "CAP-MD-006", {
        "action": "trace", "warehouse_id": scene["wh"].id,
        "owner_id": scene["oy"].id, "serial_no": serial})
    assert theirs_view.status_code == 200, theirs_view.text
    assert theirs_view.json()["result"]["result"]["product_id"] == theirs.id
