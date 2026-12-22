"""P0004.2-F truth cases: S-12 (customer return), S-09 (compensation), S-17 (rejection)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.outbound import Shipment, ShipmentLine, StagingBinding
from factoryflow.domain.returns import ReturnLine, ReturnOrder, ReverseDocument
from factoryflow.services import (
    inbound_service,
    outbound_service,
    return_service,
    task_service,
)
from factoryflow.services.inbound_service import InboundLineInput
from factoryflow.services.return_service import ReturnError

D = Decimal


def uniq(p="x"):
    return f"{p}-{uuid4().hex[:10]}"


@pytest.fixture()
def wh(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    warehouse = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([site, warehouse]); db.flush(); warehouse.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner"); db.add(owner); db.flush()
    bulk = Zone(warehouse_id=warehouse.id, code=f"Z{u}", name="Bulk", kind="bulk")
    qz = Zone(warehouse_id=warehouse.id, code=f"ZQ{u}", name="Quarantine", kind="staging")
    db.add_all([bulk, qz]); db.flush()
    dock = Location(warehouse_id=warehouse.id, code=f"DOCK{u}", name="D", kind="dock")
    bin_a = Location(warehouse_id=warehouse.id, code=f"BIN{u}", name="B", kind="bulk", zone_id=bulk.id, pick_sequence=1)
    stage = Location(warehouse_id=warehouse.id, code=f"STG{u}", name="S", kind="staging", zone_id=qz.id)
    qloc = Location(warehouse_id=warehouse.id, code=f"QUAR{u}", name="Q", kind="quarantine", zone_id=qz.id)
    db.add_all([dock, bin_a, stage, qloc]); db.flush()
    product = Product(sku=f"SKU{u}", name="W", uom="EA", owner_id=owner.id)
    db.add(product); db.commit()
    return SimpleNamespace(warehouse=warehouse, owner=owner, zone=bulk, dock=dock,
                           bin_a=bin_a, stage=stage, quarantine=qloc, product=product)


def stock_into_bin(db, scene, qty=100, lot=None):
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id,
        lines=[InboundLineInput(product_id=scene.product.id, expected_qty=D(qty))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id, dock_location_id=scene.dock.id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty), command_ref=uniq("cmd"), lot_code=lot)
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=scene.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                       to_location_id=scene.bin_a.id)
    task_service.post_task(db, task.id); db.commit()
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene.product.id,
        InventoryIdentity.owner_id == scene.owner.id))


def ship_out(db, scene, qty=40, lot=None):
    identity = stock_into_bin(db, scene, 100, lot)
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=scene.warehouse.id,
        owner_id=scene.owner.id,
        lines=[{"product_id": scene.product.id, "qty": D(qty)}],
        staging_location_id=scene.stage.id)
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("a")); db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("r")); db.commit()
    task = outbound_service.create_pick_task(db, order_id=order.id, staging_location_id=scene.stage.id)
    task_service.assign_task(db, task.id, assignee="picker")
    outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1); db.commit()
    outbound_service.post_pick_task(db, task.id); db.commit()
    binding = db.scalar(select(StagingBinding).where(StagingBinding.outbound_line_id == order.lines[0].id))
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(qty)}])
    db.commit(); outbound_service.ship(db, shipment.id); db.commit()
    return shipment, identity


def on_hand(db, location_id, identity_id):
    b = db.scalar(select(StockBalance).where(
        StockBalance.location_id == location_id, StockBalance.identity_id == identity_id))
    return D(b.on_hand) if b else D(0)


def identity_for(db, scene, quality="QUARANTINE"):
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene.product.id,
        InventoryIdentity.quality_status == quality))


def test_s12_customer_return_lands_in_quarantine(db, wh):
    shipment, sold_identity = ship_out(db, wh, 40)
    assert on_hand(db, wh.bin_a.id, sold_identity.id) == D("60")

    order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id, shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(10),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()

    result = return_service.receive_return(
        db, return_order_id=order.id, receipt_no=uniq("RR"),
        location_id=wh.quarantine.id,
        lines=[{"line_no": 1, "qty": D(10)}], command_ref=uniq("rr"))
    db.commit()
    assert len(result["lines"]) == 1

    quarantine_identity = identity_for(db, wh, "QUARANTINE")
    assert quarantine_identity is not None
    assert on_hand(db, wh.quarantine.id, quarantine_identity.id) == D("10")
    assert on_hand(db, wh.bin_a.id, sold_identity.id) == D("60"), "AVAILABLE unchanged"

    # The original shipment still says it shipped 40 — nothing was rewritten.
    db.refresh(shipment)
    assert shipment.state == "shipped"
    assert on_hand(db, wh.stage.id, sold_identity.id) == D("0")

    # Quality decision: quarantine → available as a conserving transition.
    released = return_service.release_quarantine(
        db, location_id=wh.quarantine.id, identity_id=quarantine_identity.id,
        qty=D(10), command_ref=uniq("q"), reason="inspected ok")
    db.commit()
    assert released["quality_status"] == "AVAILABLE"
    available_identity = db.get(InventoryIdentity, released["to_identity_id"])
    assert available_identity.quality_status == "AVAILABLE"
    assert on_hand(db, wh.quarantine.id, available_identity.id) == D("10")
    assert on_hand(db, wh.quarantine.id, quarantine_identity.id) == D("0")

    rows = db.scalars(select(StockLedger).where(
        StockLedger.movement_type.in_(("return_receipt", "quality_release")),
        StockLedger.location_id == wh.quarantine.id)).all()
    assert len(rows) == 3  # +10 return, -10 / +10 quality release
    assert return_service.reverse_invariant_violations(db) == []


def test_s12_over_return_is_refused(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    with pytest.raises(ReturnError, match="remains returnable|exceeds"):
        return_service.create_return_order(
            db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
            shipment_id=shipment.id,
            lines=[{"product_id": wh.product.id, "qty": D(41),
                    "shipment_line_id": shipment.lines[0].id}])
    db.rollback()


def test_s12_duplicate_return_receipt_is_idempotent(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(10),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()
    ref = uniq("RR")
    first = return_service.receive_return(
        db, return_order_id=order.id, receipt_no=ref, location_id=wh.quarantine.id,
        lines=[{"line_no": 1, "qty": D(10)}], command_ref=uniq("c1"))
    db.commit()
    replay = return_service.receive_return(
        db, return_order_id=order.id, receipt_no=ref, location_id=wh.quarantine.id,
        lines=[{"line_no": 1, "qty": D(10)}], command_ref=uniq("c2"))
    db.commit()
    assert replay["replayed"] is True
    identity = identity_for(db, wh, "QUARANTINE")
    assert on_hand(db, wh.quarantine.id, identity.id) == D("10"), "counted once"


def test_s12_damaged_return_is_recorded_not_stocked(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(10),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()
    receipt = return_service.receive_return(
        db, return_order_id=order.id, receipt_no=uniq("RR"), location_id=wh.quarantine.id,
        lines=[{"line_no": 1, "qty": D(7)}], command_ref=uniq("c"))
    db.commit()
    variance = return_service.record_return_variance(
        db, receipt_id=receipt["receipt_id"], line_no=1, kind="damaged", qty=D(3),
        evidence_ref="photo:box-crushed")
    db.commit()
    assert variance.kind == "damaged"
    assert variance.qty == D("3")
    assert variance.evidence_ref == "photo:box-crushed"
    identity = identity_for(db, wh, "QUARANTINE")
    assert on_hand(db, wh.quarantine.id, identity.id) == D("7"), "only 7 arrived"


def test_s09_history_is_append_only(db, wh):
    """A posted receipt's ledger row cannot be edited or deleted."""
    identity = stock_into_bin(db, wh, 50)
    row = db.scalar(select(StockLedger).where(StockLedger.identity_id == identity.id))
    with pytest.raises(Exception):
        db.execute(text("UPDATE stock_ledger SET qty_change = 0 WHERE id = :i"), {"i": row.id})
        db.flush()
    db.rollback()
    with pytest.raises(Exception):
        db.execute(text("DELETE FROM stock_ledger WHERE id = :i"), {"i": row.id})
        db.flush()
    db.rollback()


def test_s09_putaway_reversal_uses_conserving_move(db, wh):
    """Undoing a putaway adds a compensating pair; nothing is deleted."""
    identity = stock_into_bin(db, wh, 50)
    from factoryflow.services import transfer_service

    other = Location(
        warehouse_id=wh.warehouse.id, code=uniq("BIN2"), name="B2", kind="bulk",
        zone_id=wh.zone.id, pick_sequence=2,
    )
    db.add(other); db.commit()
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(50),
                "from_location_id": wh.bin_a.id, "to_location_id": other.id}])
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id); db.commit()

    result = transfer_service.compensate_transfer_task(db, task.id, reason="wrong bin")
    db.commit()
    assert result["compensated_lines"]
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")
    rows = db.scalars(select(StockLedger).where(
        StockLedger.identity_id == identity.id,
        StockLedger.movement_type.in_(("transfer", "transfer_compensate")))).all()
    assert len(rows) == 4 and sum(r.qty_change for r in rows) == D("0")


def test_s09_shipped_movement_cannot_be_cancelled(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    order_id = db.scalar(select(Shipment.outbound_order_id).where(Shipment.id == shipment.id))
    with pytest.raises(Exception, match="shipped quantity"):
        outbound_service.cancel_outbound_order(db, order_id, reason="too late")
    db.rollback()
    db.refresh(shipment)
    assert shipment.state == "shipped"



def latest_receipt(db, wh):
    """The receipt the fixture's stock actually arrived on."""
    from factoryflow.domain.inbound import Receipt

    return db.scalar(select(Receipt).where(Receipt.warehouse_id == wh.warehouse.id)
                     .order_by(Receipt.id.desc()))


def _scope(db, document, *, mode="approve"):
    """The approval subject of a persisted reverse document (W4-5 batch 2)."""
    scope = return_service.reverse_document_scope(
        doc_no=document.doc_no, action=document.kind,
        facts=return_service._document_facts(db, document),
    )
    scope["mode"] = mode
    return scope

def test_s17_supplier_return_needs_a_real_negative_movement(db, wh):
    identity = stock_into_bin(db, wh, 50)
    doc = return_service.create_reverse_document(
        db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=wh.warehouse.id,
        receipt_id=latest_receipt(db, wh).id,
        lines=[{"identity_id": identity.id, "location_id": wh.bin_a.id, "qty": D(20)}],
        source_ref=uniq("RCV"), reason="damaged in transit")
    db.commit()
    with pytest.raises(ReturnError, match="approval grant"):
        return_service.approve_reverse_document(db, doc.id, grant=None)
    db.rollback()

    grant = ApprovalGrant(grant_id=uniq("g"), capability_id="CAP-RET-002",
                          approver="qa-lead", scope=_scope(db, doc, mode="approve"))
    return_service.approve_reverse_document(db, doc.id, grant=grant)
    db.commit()
    result = return_service.post_reverse_document(db, doc.id)
    db.commit()
    assert result["state"] == "posted"
    assert on_hand(db, wh.bin_a.id, identity.id) == D("30")

    rows = db.scalars(select(StockLedger).where(
        StockLedger.movement_type == "supplier_return",
        StockLedger.identity_id == identity.id)).all()
    assert len(rows) == 1 and rows[0].qty_change == D("-20")
    assert return_service.reverse_invariant_violations(db) == []


def test_s17_rejected_goods_never_enter_available_stock(db, wh):
    """A receipt variance that was never accepted leaves no stock behind."""
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=wh.owner.id, warehouse_id=wh.warehouse.id,
        lines=[InboundLineInput(product_id=wh.product.id, expected_qty=D(100))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id, dock_location_id=wh.dock.id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(100), command_ref=uniq("c"))
    result = inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(20), command_ref=uniq("c2"))
    db.commit()
    variance_id = result.variance_id
    inbound_service.adjudicate_variance(db, variance_id, accept=False, grant=None,
                                       reason_code="damaged")
    db.commit()
    assert inbound_service.on_hand(db, warehouse_id=wh.warehouse.id,
                                   product_id=wh.product.id) == D("100"), (
        "the refused 20 never became stock")
    accepted_rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "receipt_over_accepted",
            StockLedger.identity_id.in_(
                select(InventoryIdentity.id).where(
                    InventoryIdentity.product_id == wh.product.id
                )
            ),
        )
    ).all()
    assert accepted_rows == [], "the refused 20 never became stock"


def test_scrap_requires_approval_and_reduces_stock(db, wh):
    identity = stock_into_bin(db, wh, 50)
    doc = return_service.create_reverse_document(
        db, doc_no=uniq("SCR"), kind="scrap", warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "location_id": wh.bin_a.id, "qty": D(5)}],
        reason="broken")
    db.commit()

    wrong = ApprovalGrant(grant_id=uniq("g"), capability_id="CAP-RET-002",
                          approver="qa", scope=_scope(db, doc, mode="approve"))
    with pytest.raises(ReturnError, match="does not cover"):
        return_service.approve_reverse_document(db, doc.id, grant=wrong)
    db.rollback()
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50"), "rejection changes nothing"

    grant = ApprovalGrant(grant_id=uniq("g"), capability_id="CAP-RET-004",
                          approver="qa-lead", scope=_scope(db, doc, mode="approve"))
    return_service.approve_reverse_document(db, doc.id, grant=grant)
    db.commit()
    return_service.post_reverse_document(db, doc.id)
    db.commit()
    assert on_hand(db, wh.bin_a.id, identity.id) == D("45")
    scrape_rows = db.scalars(select(StockLedger).where(
        StockLedger.movement_type == "scrap",
        StockLedger.identity_id == identity.id,
    )).all()
    assert len(scrape_rows) == 1 and scrape_rows[0].qty_change == D("-5")
    assert return_service.reverse_invariant_violations(db) == []


def test_reverse_posting_requires_approval_first(db, wh):
    identity = stock_into_bin(db, wh, 10)
    doc = return_service.create_reverse_document(
        db, doc_no=uniq("SUP"), kind="scrap", warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "location_id": wh.bin_a.id, "qty": D(5)}])
    db.commit()
    with pytest.raises(ReturnError, match="approval is required"):
        return_service.post_reverse_document(db, doc.id)
    db.rollback()
    assert on_hand(db, wh.bin_a.id, identity.id) == D("10")


# ---------------------------------------------------------------------------
# F01 — concurrency cap on returns per shipment line
# ---------------------------------------------------------------------------


def test_f01_two_sessions_cannot_over_return_one_shipment_line(engine, wh):
    import threading

    from sqlalchemy.orm import Session as OrmSession

    setup = OrmSession(engine)
    scene = SimpleNamespace(
        warehouse=setup.get(Warehouse, wh.warehouse.id),
        owner=setup.get(Owner, wh.owner.id),
        zone=setup.get(Zone, wh.zone.id),
        dock=setup.get(Location, wh.dock.id),
        bin_a=setup.get(Location, wh.bin_a.id),
        stage=setup.get(Location, wh.stage.id),
        quarantine=setup.get(Location, wh.quarantine.id),
        product=setup.get(Product, wh.product.id),
    )
    shipment, _ = ship_out(setup, scene, 40)
    shipment_id = shipment.id
    shipment_line_id = shipment.lines[0].id
    warehouse_id = scene.warehouse.id
    owner_id = scene.owner.id
    product_id = scene.product.id
    setup.close()

    barrier = threading.Barrier(2)
    outcomes: dict[int, str] = {}
    errors: list[str] = []

    def worker(index: int) -> None:
        session = OrmSession(engine)
        try:
            barrier.wait(timeout=10)
            return_service.create_return_order(
                session, order_no=uniq(f"RET{index}"), warehouse_id=warehouse_id,
                owner_id=owner_id, shipment_id=shipment_id,
                lines=[{"product_id": product_id, "qty": D(30),
                        "shipment_line_id": shipment_line_id}],
            )
            session.commit()
            outcomes[index] = "created"
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            outcomes[index] = "refused"
            if "remains returnable" not in str(exc) and "exceeds" not in str(exc):
                errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, errors
    assert sorted(outcomes.values()) == ["created", "refused"], outcomes

    check = OrmSession(engine)
    total = check.scalar(
        select(func.coalesce(func.sum(ReturnLine.expected_qty), 0)).where(
            ReturnLine.shipment_line_id == shipment_line_id
        )
    )
    assert D(total) == D("30"), f"returns must not exceed the shipped 40: {total}"
    # The refused transaction left nothing behind.
    assert check.scalar(
        select(func.count()).select_from(ReturnOrder).where(
            ReturnOrder.order_no.like("RET%"),
            ReturnOrder.warehouse_id == warehouse_id,
        )
    ) == check.scalar(
        select(func.count()).select_from(ReturnOrder).where(
            ReturnOrder.shipment_id == shipment_id
        )
    )
    orders = check.scalars(
        select(ReturnOrder).where(ReturnOrder.shipment_id == shipment_id)
    ).all()
    assert len(orders) == 1
    assert len(orders[0].lines) == 1
    assert return_service.reverse_invariant_violations(check) == []
    check.close()


def test_f01_cancelled_return_releases_its_claim_on_the_quantity(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    first = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(40),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()

    # A cancelled return no longer holds the quantity.
    first.state = "cancelled"
    for line in first.lines:
        line.state = "cancelled"
    db.commit()

    second = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(40),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()
    assert second.lines[0].expected_qty == D("40")


# ---------------------------------------------------------------------------
# F02 — receipt idempotency includes the request payload
# ---------------------------------------------------------------------------


def test_f02_same_receipt_no_with_different_request_is_refused(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(20),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()
    receipt_no = uniq("RR")
    return_service.receive_return(
        db, return_order_id=order.id, receipt_no=receipt_no,
        location_id=wh.quarantine.id, lines=[{"line_no": 1, "qty": D(10)}],
        command_ref=uniq("c"))
    db.commit()
    identity = identity_for(db, wh, "QUARANTINE")
    before = on_hand(db, wh.quarantine.id, identity.id)

    with pytest.raises(ReturnError, match="different request"):
        return_service.receive_return(
            db, return_order_id=order.id, receipt_no=receipt_no,
            location_id=wh.stage.id,  # different location
            lines=[{"line_no": 1, "qty": D(10)}], command_ref=uniq("c2"))
    db.rollback()

    with pytest.raises(ReturnError, match="different request"):
        return_service.receive_return(
            db, return_order_id=order.id, receipt_no=receipt_no,
            location_id=wh.quarantine.id,
            lines=[{"line_no": 1, "qty": D(5)}], command_ref=uniq("c3"))
    db.rollback()

    # Facts unchanged: same balance, same ledger count.
    assert on_hand(db, wh.quarantine.id, identity.id) == before
    rows = db.scalars(select(StockLedger).where(
        StockLedger.movement_type == "return_receipt",
        StockLedger.identity_id == identity.id)).all()
    assert len(rows) == 1


# ---------------------------------------------------------------------------
# F03 — quality transition boundaries
# ---------------------------------------------------------------------------


def test_f03_blocked_stock_cannot_be_released_through_inspection(db, wh):
    identity = stock_into_bin(db, wh, 50)
    blocked = InventoryIdentity(
        product_id=wh.product.id, owner_id=wh.owner.id, uom="EA",
        quality_status="BLOCKED",
    )
    db.add(blocked)
    db.flush()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    # Real posting keeps INV-A3 (ledger sum == balance) true for the fixture too.
    stock_lines = [
        PostingLine(
            location_id=wh.bin_a.id, product_id=wh.product.id, qty_change=D(10),
            uom="EA", movement_type="receipt", identity_id=blocked.id,
            owner_id=wh.owner.id, batch=None,
        )
    ]
    post(db, command_ref=uniq("fx"), payload_hash=compute_payload_hash(stock_lines),
         lines=stock_lines)
    db.commit()

    rows_before = len(db.scalars(select(StockLedger)).all())
    with pytest.raises(ReturnError, match="only applies to QUARANTINE"):
        return_service.release_quarantine(
            db, location_id=wh.bin_a.id, identity_id=blocked.id, qty=D(10),
            command_ref=uniq("q"))
    db.rollback()
    assert on_hand(db, wh.bin_a.id, blocked.id) == D("10"), "identity untouched"
    assert len(db.scalars(select(StockLedger)).all()) == rows_before, "no posting"


def test_f03_available_stock_is_not_inspection_stock(db, wh):
    identity = stock_into_bin(db, wh, 50)
    rows_before = len(db.scalars(select(StockLedger)).all())
    with pytest.raises(ReturnError, match="only applies to QUARANTINE"):
        return_service.release_quarantine(
            db, location_id=wh.bin_a.id, identity_id=identity.id, qty=D(5),
            command_ref=uniq("q"))
    db.rollback()
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")
    assert len(db.scalars(select(StockLedger)).all()) == rows_before


# ---------------------------------------------------------------------------
# F04 — warehouse / owner / source consistency
# ---------------------------------------------------------------------------


def test_f04_return_must_match_the_shipments_warehouse_and_owner(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    other_owner = Owner(code=uniq("OW2"), name="Other")
    db.add(other_owner)
    db.commit()

    with pytest.raises(ReturnError, match="belongs to owner"):
        return_service.create_return_order(
            db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id,
            owner_id=other_owner.id, shipment_id=shipment.id,
            lines=[{"product_id": wh.product.id, "qty": D(10),
                    "shipment_line_id": shipment.lines[0].id}])
    db.rollback()

    other_wh = Warehouse(code=uniq("WH2"), name="Other")
    db.add(other_wh)
    db.commit()
    with pytest.raises(ReturnError, match="dispatched from warehouse"):
        return_service.create_return_order(
            db, order_no=uniq("RET"), warehouse_id=other_wh.id,
            owner_id=wh.owner.id, shipment_id=shipment.id,
            lines=[{"product_id": wh.product.id, "qty": D(10),
                    "shipment_line_id": shipment.lines[0].id}])
    db.rollback()


def test_f04_return_line_must_reference_its_own_shipment(db, wh):
    shipment, _ = ship_out(db, wh, 40)
    other_shipment, _ = ship_out(db, wh, 20)
    with pytest.raises(ReturnError, match="another shipment"):
        return_service.create_return_order(
            db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
            shipment_id=shipment.id,
            lines=[{"product_id": wh.product.id, "qty": D(5),
                    "shipment_line_id": other_shipment.lines[0].id}])
    db.rollback()


def test_f04_reverse_document_location_must_be_in_its_warehouse(db, wh):
    identity = stock_into_bin(db, wh, 50)
    other_wh = Warehouse(code=uniq("WH3"), name="Other")
    db.add(other_wh)
    db.flush()
    foreign = Location(warehouse_id=other_wh.id, code=uniq("BINF"), name="F", kind="bulk")
    db.add(foreign)
    db.commit()

    with pytest.raises(ReturnError, match="belongs to warehouse"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=wh.warehouse.id,
            lines=[{"identity_id": identity.id, "location_id": foreign.id, "qty": D(5)}])
    db.rollback()


# ---------------------------------------------------------------------------
# F02 final — effective lot in the digest, and one-shot iterators
# ---------------------------------------------------------------------------


def test_f02_final_changed_effective_lot_conflicts(db, wh):
    """Lot-A then Lot-B under one receipt number: refused, nothing moves."""
    shipment, _ = ship_out(db, wh, 40, lot="LOT-A")
    order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(20),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()
    receipt_no = uniq("RR")
    return_service.receive_return(
        db, return_order_id=order.id, receipt_no=receipt_no,
        location_id=wh.quarantine.id,
        lines=[{"line_no": 1, "qty": D(10), "lot_code": "LOT-A"}],
        command_ref=uniq("c"))
    db.commit()

    identity_a = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == wh.product.id,
        InventoryIdentity.quality_status == "QUARANTINE",
    ))
    before_balance = on_hand(db, wh.quarantine.id, identity_a.id)
    rows_before = db.scalars(select(StockLedger).where(
        StockLedger.movement_type == "return_receipt")).all()

    with pytest.raises(ReturnError, match="different request"):
        return_service.receive_return(
            db, return_order_id=order.id, receipt_no=receipt_no,
            location_id=wh.quarantine.id,
            lines=[{"line_no": 1, "qty": D(10), "lot_code": "LOT-B"}],
            command_ref=uniq("c2"))
    db.rollback()

    assert on_hand(db, wh.quarantine.id, identity_a.id) == before_balance
    assert len(db.scalars(select(StockLedger).where(
        StockLedger.movement_type == "return_receipt")).all()) == len(rows_before)


def test_f02_final_request_level_lot_is_the_effective_lot(db, wh):
    """A request-level lot and a per-line lot describe the same request."""
    shipment, _ = ship_out(db, wh, 40, lot="LOT-A")
    order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(20),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()
    receipt_no = uniq("RR")
    return_service.receive_return(
        db, return_order_id=order.id, receipt_no=receipt_no,
        location_id=wh.quarantine.id, lot_code="LOT-A",
        lines=[{"line_no": 1, "qty": D(5)}], command_ref=uniq("c"))
    db.commit()

    # Identical effective request (line inherits the request lot) replays.
    replay = return_service.receive_return(
        db, return_order_id=order.id, receipt_no=receipt_no,
        location_id=wh.quarantine.id, lot_code="LOT-A",
        lines=[{"line_no": 1, "qty": D(5)}], command_ref=uniq("c2"))
    db.commit()
    assert replay["replayed"] is True

    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == wh.product.id,
        InventoryIdentity.quality_status == "QUARANTINE",
    ))
    assert on_hand(db, wh.quarantine.id, identity.id) == D("5")


def test_f02_final_one_shot_iterator_is_consumed_once(db, wh):
    """A generator must produce exactly one receipt, not an empty one."""
    shipment, _ = ship_out(db, wh, 40, lot="LOT-G")
    order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(20),
                "shipment_line_id": shipment.lines[0].id}])
    db.commit()

    def once():
        yield {"line_no": 1, "qty": D(8), "lot_code": "LOT-G"}

    result = return_service.receive_return(
        db, return_order_id=order.id, receipt_no=uniq("RR"),
        location_id=wh.quarantine.id, lines=once(), command_ref=uniq("c"))
    db.commit()
    assert len(result["lines"]) == 1

    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == wh.product.id,
        InventoryIdentity.quality_status == "QUARANTINE",
        InventoryIdentity.lot_id.is_not(None),
    ))
    assert identity is not None
    assert on_hand(db, wh.quarantine.id, identity.id) == D("8")
    rows = db.scalars(select(StockLedger).where(
        StockLedger.movement_type == "return_receipt",
        StockLedger.identity_id == identity.id)).all()
    assert len(rows) == 1 and rows[0].qty_change == D("8")
    assert return_service.reverse_invariant_violations(db) == []


def test_fractional_batch_returns_never_cross_lots(db, wh):
    from factoryflow.domain.masterdata import Lot

    wh.product.decimals_allowed = True
    wh.product.uom = "KG"
    db.commit()
    for lot, amount, other in (("B1", "2.125", "B2"), ("B2", "1.0625", "B1")):
        shipment, _ = ship_out(db, wh, 100, lot=lot)
        order = return_service.create_return_order(
            db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
            shipment_id=shipment.id, lines=[dict(product_id=wh.product.id, qty=D(amount),
                                                shipment_line_id=shipment.lines[0].id, uom="KG")])
        db.commit()
        def receive(batch):
            return return_service.receive_return(db, return_order_id=order.id, receipt_no=uniq("RR"),
                location_id=wh.quarantine.id, command_ref=uniq("rcv"),
                lines=[dict(line_no=1, qty=D(amount), lot_code=batch)])
        with pytest.raises(ReturnError, match="批次"):
            receive(other)
        db.rollback()
        assert order.lines[0].received_qty == 0
        receive(lot)
        db.commit()
    rows = db.execute(select(Lot.code, InventoryIdentity.uom, StockBalance.on_hand)
        .select_from(StockBalance).join(InventoryIdentity).join(Lot, Lot.id == InventoryIdentity.lot_id)
        .where(StockBalance.location_id == wh.quarantine.id,
               InventoryIdentity.quality_status == "QUARANTINE")).all()
    assert set(rows) == {("B1", "KG", D("2.125")), ("B2", "KG", D("1.0625"))}
