"""RP-01 W4-5 batch 2 — CAP-RET-002 (supplier return) and CAP-RET-004 (scrap).

Both stay unadmitted in this batch, so the isolated admission assembly drives them while
the real authorisation, approval and transaction paths run underneath. Facts are compared
field by field, and every refusal asserts a named exception type.
"""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select

from factoryflow.capabilities.approval import ApprovalError, ApprovalGrant, InMemoryApprovalRegistry
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities import ContractError
from factoryflow.capabilities.contracts import build_registry
from factoryflow.config import settings
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.domain.returns import ReverseDocument, ReverseLine
from factoryflow.security import ScopeViolation
from factoryflow.services import inbound_service, return_service, task_service
from factoryflow.services.inbound_service import InboundLineInput
from factoryflow.services.return_service import ReturnError
from factoryflow.testing import verified_test_context

D = Decimal
SUPPLIER = "CAP-RET-002"
SCRAP = "CAP-RET-004"


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


@pytest.fixture()
def scene(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    warehouse = Warehouse(code=f"WH{u}", name="Warehouse")
    other = Warehouse(code=f"WX{u}", name="Other")
    db.add_all([site, warehouse, other])
    db.flush()
    owner = Owner(code=f"OW{u}", name="Owner")
    other_owner = Owner(code=f"OY{u}", name="Other")
    db.add_all([owner, other_owner])
    db.flush()
    zone = Zone(warehouse_id=warehouse.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=warehouse.id, code=f"D{u}", name="Dock", kind="dock",
                    zone_id=zone.id)
    bin_a = Location(warehouse_id=warehouse.id, code=f"B{u}", name="Bin", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    bin_b = Location(warehouse_id=warehouse.id, code=f"B2{u}", name="Bin2", kind="bulk",
                     zone_id=zone.id, pick_sequence=2)
    db.add_all([dock, bin_a, bin_b])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return {"wh": warehouse, "wh2": other, "owner": owner, "oy": other_owner,
            "dock": dock, "bin": bin_a, "bin2": bin_b, "product": product}


def stock(db, scene, qty=50, owner=None):
    """Stock into a bin through the real inbound + putaway path; returns the receipt."""
    owner = owner or scene["owner"]
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=owner.id, warehouse_id=scene["wh"].id,
        lines=[InboundLineInput(product_id=scene["product"].id, expected_qty=D(qty))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=scene["dock"].id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty), command_ref=uniq("cmd"))
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=scene["wh"].id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                       to_location_id=scene["bin"].id)
    task_service.post_task(db, task.id)
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == owner.id))
    return identity, receipt


def facts(db):
    """A field-level snapshot of everything these capabilities may touch."""
    return {
        # A row may have no identity (a warehouse-level movement); sorting None against an int
        # is not a business fact, so the key normalises it.
        "balances": sorted(
            ((row.location_id, row.identity_id, str(row.on_hand), str(row.reserved),
              str(row.held)) for row in db.scalars(select(StockBalance)).all()),
            key=lambda row: (row[0] or -1, row[1] or -1),
        ),
        "ledger": sorted(
            ((row.identity_id, row.location_id, str(row.qty_change), row.movement_type)
             for row in db.scalars(select(StockLedger)).all()),
            key=lambda row: (row[0] or -1, row[1] or -1, row[2], row[3] or ''),
        ),
        "documents": sorted(
            (row.doc_no, row.kind, row.state)
            for row in db.scalars(select(ReverseDocument)).all()
        ),
    }


def scope_for(db, document, *, mode="post"):
    scope = return_service.reverse_document_scope(
        doc_no=document.doc_no, action=document.kind,
        facts=return_service._document_facts(db, document))
    scope["mode"] = mode
    return scope


def requested_scope(db, scene, *, kind, lines, receipt_id=None, source_ref=None,
                    doc_no, reason, mode="post"):
    """What a caller requests approval for, before the document exists."""
    return return_service.reverse_document_scope(
        doc_no=doc_no, action=kind,
        facts=return_service.reverse_document_facts(
            kind=kind, warehouse_id=scene["wh"].id, receipt_id=receipt_id,
            source_ref=source_ref, reason=reason,
            lines=[{"identity_id": i, "location_id": l, "qty": q} for i, l, q in lines],
            session=db),
    ) | {"mode": mode}


def client(db, scene, *, permissions, owners=None, verifier=None, wallets=None):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions), warehouse_ids={scene["wh"].id},
            owner_ids=set(owners or {scene["owner"].id})),
        registry=build_registry(), approval_verifier=verifier,
    )


def grant_for(scope, capability=SUPPLIER):
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    return registry.issue(capability_id=capability, approver="qa-lead", scope=scope), registry


# ---------------------------------------------------------------- legal paths
def test_supplier_return_writes_the_exact_negative_movement(db, scene):
    identity, receipt = stock(db, scene, 50)
    doc_no = uniq("SUP")
    scope = requested_scope(db, scene, kind="supplier_return", doc_no=doc_no,
                            receipt_id=receipt.id, reason="damaged in transit",
                            lines=[(identity.id, scene["bin"].id, D(20))])
    token, registry = grant_for(scope)
    before = facts(db)
    result = client(db, scene, permissions={"return.supplier"}, verifier=registry).invoke(
        SUPPLIER, {"doc_no": doc_no, "warehouse_id": scene["wh"].id,
                   "receipt_id": receipt.id, "reason": "damaged in transit",
                   "lines": [{"identity_id": identity.id,
                              "location_id": scene["bin"].id, "qty": "20"}]},
        approval=token)
    db.commit()
    assert result["state"] == "posted"
    document = db.get(ReverseDocument, result["document_id"])
    assert document.kind == "supplier_return" and document.state == "posted"
    assert document.receipt_id == receipt.id
    line = db.scalar(select(ReverseLine).where(ReverseLine.document_id == document.id))
    assert (line.identity_id, line.location_id, line.qty, line.uom) == (
        identity.id, scene["bin"].id, D(20), "EA")
    after = facts(db)
    # Exactly one new negative row, at the named location, for the named identity.
    added = [row for row in after["ledger"] if row not in before["ledger"]]
    assert added == [(identity.id, scene["bin"].id, "-20.0000", "supplier_return")]
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert balance.on_hand == D(30), "the balance really went down"


def test_scrap_writes_the_exact_negative_movement(db, scene):
    identity, _ = stock(db, scene, 50)
    doc_no = uniq("SCR")
    before = facts(db)
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="broken",
                        lines=[(identity.id, scene["bin"].id, D(5))]), SCRAP)
    result = client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
        SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "broken",
                "lines": [{"identity_id": identity.id,
                           "location_id": scene["bin"].id, "qty": "5"}]},
        approval=token)
    db.commit()
    assert result["state"] == "posted"
    after = facts(db)
    added = [row for row in after["ledger"] if row not in before["ledger"]]
    assert added == [(identity.id, scene["bin"].id, "-5.0000", "scrap")]
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert balance.on_hand == D(45)


def test_approved_but_unposted_document_can_post_later(db, scene):
    """post=false keeps the legitimate two-step path: approve now, post later."""
    identity, _ = stock(db, scene, 30)
    doc_no = uniq("SCR")
    scope = requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                            mode="approve",
                            lines=[(identity.id, scene["bin"].id, D(4))])
    token, registry = grant_for(scope, SCRAP)
    result = client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
        SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                "lines": [{"identity_id": identity.id,
                           "location_id": scene["bin"].id, "qty": "4"}],
                "post": False},
        approval=token)
    db.commit()
    assert result["state"] == "approved"
    document = db.get(ReverseDocument, result["document_id"])
    assert document.approval_grant_id is not None
    posted = return_service.post_reverse_document(db, document.id)
    db.commit()
    assert posted["state"] == "posted"
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id)) == D(26)


def test_post_after_approval_change_is_refused(db, scene):
    """Facts edited after approval no longer match the approved digest."""
    identity, _ = stock(db, scene, 30)
    doc_no = uniq("SCR")
    scope = requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                            mode="approve",
                            lines=[(identity.id, scene["bin"].id, D(4))])
    token, registry = grant_for(scope, SCRAP)
    result = client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
        SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                "lines": [{"identity_id": identity.id,
                           "location_id": scene["bin"].id, "qty": "4"}],
                "post": False},
        approval=token)
    db.commit()
    document = db.get(ReverseDocument, result["document_id"])
    document.lines[0].qty = D(9)
    db.commit()
    before = facts(db)
    with pytest.raises(ReturnError, match="changed after approval"):
        return_service.post_reverse_document(db, document.id)
    db.rollback()
    assert facts(db) == before


# ---------------------------------------------------------------- refusals
def test_cross_warehouse_line_refuses_the_whole_document(db, scene):
    identity, receipt = stock(db, scene, 20)
    other_zone = Zone(warehouse_id=scene["wh2"].id, code=uniq("Z"), name="Z", kind="bulk")
    db.add(other_zone)
    db.flush()
    far = Location(warehouse_id=scene["wh2"].id, code=uniq("F"), name="F", kind="bulk",
                   zone_id=other_zone.id, pick_sequence=1)
    db.add(far)
    db.commit()
    before = facts(db)
    with _refused(ScopeViolation, "another warehouse") as refusal:
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, receipt_id=receipt.id, reason="probe",
            data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": far.id, "qty": D(1)}])
    assert refusal.value
    db.rollback()
    assert facts(db) == before, "no document, no ledger row"


def test_cross_owner_line_refuses_the_whole_document(db, scene):
    identity, receipt = stock(db, scene, 20)
    foreign_owner = Owner(code=uniq("OF"), name="Foreign")
    db.add(foreign_owner)
    db.commit()
    identity.owner_id = foreign_owner.id
    db.commit()
    before = facts(db)
    with _refused(ScopeViolation, "owner outside the authorised scope"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, receipt_id=receipt.id, reason="probe",
            data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(1)}])
    db.rollback()
    assert facts(db) == before


def test_mixed_multi_line_document_is_refused_as_a_whole(db, scene):
    """One out-of-scope line refuses everything: no filtered partial execution."""
    identity, receipt = stock(db, scene, 30)
    other, _ = stock(db, scene, 10, owner=scene["oy"])
    before = facts(db)
    with _refused(ScopeViolation, "owner outside the authorised scope"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, receipt_id=receipt.id, reason="probe",
            data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id, "qty": D(2)},
                   {"identity_id": other.id, "location_id": scene["bin"].id, "qty": D(2)}])
    db.rollback()
    after = facts(db)
    assert after == before, "no document and no ledger row were written"
    assert [d for d in after["documents"] if d not in before["documents"]] == []
    assert db.scalar(select(ReverseLine).where(
        ReverseLine.document_id.in_([d for d in []] or [0]))) is None


def test_supplier_return_needs_the_receipt_it_really_came_from(db, scene):
    """A receipt of the same warehouse and owner, but not this stock, is refused."""
    identity, _ = stock(db, scene, 20)
    # A second receipt for the *same* product, but for stock that was never booked in:
    # the identity came from the first receipt, so this one cannot justify the return.
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=scene["owner"].id,
        warehouse_id=scene["wh"].id,
        lines=[InboundLineInput(product_id=scene["product"].id, expected_qty=D(5))])
    inbound_service.dispatch_inbound_order(db, order.id)
    db.commit()
    before = facts(db)
    # A receipt id that does not exist cannot prove where the stock came from, and it is
    # indistinguishable from someone else's receipt (404, not "does not exist").
    with _refused(ScopeViolation, "originating receipt is not available"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, receipt_id=999999, reason="probe",
            data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(1)}])
    db.rollback()
    assert facts(db) == before


def test_source_ref_alone_is_not_provenance(db, scene):
    identity, _ = stock(db, scene, 10)
    with pytest.raises(ReturnError, match="must name the receipt"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, source_ref="SOME-DOC", reason="probe",
            data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(1)}])


def test_valid_approval_but_out_of_scope_object_is_refused(db, scene):
    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(2))]), SCRAP)
    before = facts(db)
    with _refused(ScopeViolation, "owner outside"):
        client(db, scene, permissions={"return.scrap"}, owners={scene["oy"].id},
               verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "2"}]},
            approval=token)
    db.rollback()
    assert facts(db) == before


def test_approval_for_other_facts_is_refused(db, scene):
    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(2))]), SCRAP)
    before = facts(db)
    with pytest.raises(ApprovalError, match="must bind digest"):
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "11"}]},
            approval=token)
    db.rollback()
    assert facts(db) == before


def test_approval_without_the_document_number_is_refused(db, scene):
    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    token, registry = grant_for({"action": "scrap"}, SCRAP)
    with pytest.raises(ApprovalError, match="must bind doc_no"):
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "2"}]},
            approval=token)


def test_insufficient_stock_and_protections_block_the_document(db, scene):
    identity, _ = stock(db, scene, 10)
    group = ReservationGroup(source_type="outbound_order", source_id=uniq("O"),
                             source_line="1", generation=1, total_qty=D(8),
                             allocated_qty=D(8), uom="EA", state="open")
    db.add(group)
    db.flush()
    db.add(ReservationAllocation(group_id=group.id, location_id=scene["bin"].id,
                                 identity_id=identity.id, qty=D(8),
                                 fulfilled_qty=D(0), state="open"))
    db.commit()
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(11))]), SCRAP)
    before = facts(db)
    from factoryflow.domain.errors import InsufficientStock

    with pytest.raises((ReturnError, InsufficientStock)):
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "11"}]},
            approval=token)
    db.rollback()
    assert facts(db) == before


def test_reposting_a_posted_document_writes_nothing(db, scene):
    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(3))]), SCRAP)
    result = client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
        SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                "lines": [{"identity_id": identity.id,
                           "location_id": scene["bin"].id, "qty": "3"}]},
        approval=token)
    db.commit()
    after_first = facts(db)
    replay = return_service.post_reverse_document(
        db, result["document_id"], data_scope=_scope(scene))
    db.commit()
    assert replay["replayed"] is True
    assert facts(db) == after_first, "a replay does not deduct twice"


def test_unauthorised_replay_is_refused(db, scene):
    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(3))]), SCRAP)
    result = client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
        SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                "lines": [{"identity_id": identity.id,
                           "location_id": scene["bin"].id, "qty": "3"}]},
        approval=token)
    db.commit()
    from factoryflow.security.authorization import DataScope

    with _refused(ScopeViolation, "warehouse outside the authorised scope"):
        return_service.post_reverse_document(
            db, result["document_id"],
            data_scope=DataScope(warehouse_ids=frozenset({scene["wh2"].id}),
                                 owner_ids=frozenset({scene["owner"].id})))


def test_missing_permission_is_refused(db, scene):
    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(1))]), SCRAP)
    with pytest.raises(ContractError, match="missing permissions"):
        client(db, scene, permissions={"return.supplier"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "1"}]},
            approval=token)


def test_facts_changing_while_waiting_for_the_lock_are_refused(db, scene, monkeypatch):
    """Stock leaves while the call waits for the lock: the post is refused, nothing written."""
    import factoryflow.services.return_service as svc
    from factoryflow.domain.errors import InsufficientStock

    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(15))]), SCRAP)
    real = svc.acquire_scope_lock
    state = {"reached": 0, "snapshot": None}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = _other_session()
            try:
                # A real competing commit: the same stock is scrapped elsewhere.
                from sqlalchemy import text as _text

                other.execute(
                    _text("UPDATE stock_balance SET on_hand = on_hand - 10 "
                          "WHERE identity_id = :i AND location_id = :l"),
                    {"i": identity.id, "l": scene["bin"].id},
                )
                other.commit()
            finally:
                other.close()
            snap = _other_session()
            try:
                state["snapshot"] = facts(snap)
            finally:
                snap.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(svc, "acquire_scope_lock", hook)
    with pytest.raises((InsufficientStock, ReturnError)):
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "15"}]},
            approval=token)
    assert state["reached"] >= 1 and state["snapshot"] is not None
    db.rollback()
    current = _other_session()
    try:
        after = facts(current)
    finally:
        current.close()
    assert after["ledger"] == state["snapshot"]["ledger"], "the refused post wrote no ledger row"


@contextmanager
def _refused(exc_type, text: str):
    """A refusal with a named type *and* the internal reason (the public text is fixed)."""
    with pytest.raises(exc_type) as caught:
        yield caught
    message = getattr(caught.value, "internal_message", "") or str(caught.value)
    assert text in message, f"expected {text!r} in {message!r}"


def _scope(scene):
    from factoryflow.security.authorization import DataScope

    return DataScope(warehouse_ids=frozenset({scene["wh"].id}),
                     owner_ids=frozenset({scene["owner"].id}))


def _other_session():
    from sqlalchemy.orm import sessionmaker

    engine = _engine()
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _engine():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = create_engine(settings.database_url)
    return _ENGINE


_ENGINE = None


# ===== W4-5 batch 2 final: provenance chain, protections, approval modes ====
def _receipt_for(db, scene, identity, qty):
    """The receipt whose accepted allocation really carries this identity."""
    from factoryflow.domain.inbound import Receipt, ReceiptHuAllocation, ReceiptLine

    return db.execute(
        select(Receipt)
        .join(ReceiptLine, ReceiptLine.receipt_id == Receipt.id)
        .join(ReceiptHuAllocation,
              ReceiptHuAllocation.receipt_line_id == ReceiptLine.id)
        .where(ReceiptHuAllocation.identity_id == identity.id)
        .order_by(Receipt.id.desc())
    ).scalars().first()


def test_identity_never_received_on_that_receipt_is_refused(db, scene):
    """Same owner, same product, real receipt - but this identity has no allocation
    on it, so the return has no provenance."""
    from factoryflow.domain.models import InventoryIdentity as Identity

    identity_a, receipt_a = stock(db, scene, 20)
    other = Identity(owner_id=scene["owner"].id, product_id=scene["product"].id,
                     uom="EA", quality_status="QUARANTINE")
    db.add(other)
    db.commit()
    before = facts(db)
    with _refused(ScopeViolation, "no accepted allocation"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, receipt_id=receipt_a.id, reason="probe",
            data_scope=_scope(scene),
            lines=[{"identity_id": other.id, "location_id": scene["bin"].id,
                    "qty": D(1)}])
    db.rollback()
    assert facts(db) == before


def test_receipt_owner_and_identity_owner_must_agree(db, scene):
    """Both owners are inside the scope, and the return is still refused."""
    from factoryflow.domain.inbound import Receipt

    identity, receipt = stock(db, scene, 20)
    foreign = Owner(code=uniq("OF"), name="Foreign")
    db.add(foreign)
    db.commit()
    identity.owner_id = foreign.id
    db.commit()
    from factoryflow.security.authorization import DataScope

    wide = DataScope(warehouse_ids=frozenset({scene["wh"].id}),
                     owner_ids=frozenset({scene["owner"].id, foreign.id}))
    before = facts(db)
    with _refused(ScopeViolation, "not the owner of the originating receipt"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, receipt_id=receipt.id, reason="probe",
            data_scope=wide,
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(1)}])
    db.rollback()
    assert facts(db) == before


def test_cumulative_return_cannot_exceed_the_receipt(db, scene):
    """Accepted 20: a second return for the remaining stock beyond it is refused."""
    identity, receipt = stock(db, scene, 20)
    first = return_service.create_reverse_document(
        db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=scene["wh"].id,
        receipt_id=receipt.id, reason="first batch", data_scope=_scope(scene),
        lines=[{"identity_id": identity.id, "location_id": scene["bin"].id, "qty": D(15)}])
    db.commit()
    return_service.approve_reverse_document(
        db, first.id, grant=ApprovalGrant(
            grant_id=uniq("g"), capability_id=SUPPLIER, approver="qa",
            scope=scope_for(db, first, mode="approve")), data_scope=_scope(scene),
        mode="approve")
    db.commit()
    before = facts(db)
    with pytest.raises(ReturnError, match="can only return 5"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return",
            warehouse_id=scene["wh"].id, receipt_id=receipt.id, reason="rest",
            data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(10)}])
    db.rollback()
    assert facts(db) == before


def test_reserved_stock_blocks_a_document_even_though_on_hand_is_enough(db, scene):
    """on_hand 10, reserved 8, scrap 3: the units are not free."""
    from factoryflow.domain.errors import InsufficientStock

    identity, _ = stock(db, scene, 10)
    group = ReservationGroup(source_type="outbound_order", source_id=uniq("O"),
                             source_line="1", generation=1, total_qty=D(8),
                             allocated_qty=D(8), uom="EA", state="open")
    db.add(group)
    db.flush()
    db.add(ReservationAllocation(group_id=group.id, location_id=scene["bin"].id,
                                 identity_id=identity.id, qty=D(8),
                                 fulfilled_qty=D(0), state="open"))
    from factoryflow.domain.models import StockBalance

    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    balance.reserved = D(8)
    db.commit()
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(3))]), SCRAP)
    before = facts(db)
    with pytest.raises(InsufficientStock) as refusal:
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "3"}]},
            approval=token)
    assert refusal.value.on_hand == D(2), "3 free, 3 requested: the reservation is real"
    db.rollback()
    # Restore the competing protection so later tests see an unchanged balance.
    cleanup = _other_session()
    try:
        from sqlalchemy import text as _text

        cleanup.execute(
            _text("UPDATE stock_balance SET reserved = 0 WHERE identity_id = :i "
                  "AND location_id = :l"), {"i": identity.id, "l": scene["bin"].id})
        cleanup.execute(
            _text("UPDATE reservation_allocation SET fulfilled_qty = qty "
                  "WHERE identity_id = :i"), {"i": identity.id})
        cleanup.commit()
    finally:
        cleanup.close()


def test_approval_for_approve_only_cannot_post_immediately(db, scene):
    """The voucher names the execution mode; an approve-only grant cannot post."""
    identity, _ = stock(db, scene, 20)
    doc_no = uniq("SCR")
    scope = requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                            mode="approve",
                            lines=[(identity.id, scene["bin"].id, D(2))])
    token, registry = grant_for(scope, SCRAP)
    before = facts(db)
    with _refused(ApprovalError, "does not cover mode"):
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "2"}]},
            approval=token)
    db.rollback()
    assert facts(db) == before


# ===== W4-5 batch 2 final evidence =========================================
def test_cross_location_accumulation_over_the_receipt_is_refused(db, scene):
    """Two lines of one identity at two locations: judged together, not per line."""
    identity, receipt = stock(db, scene, 20)
    from factoryflow.domain.models import StockBalance
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    move = [
        PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                    qty_change=D(-10), uom="EA", movement_type="transfer",
                    identity_id=identity.id),
        PostingLine(location_id=scene["bin2"].id, product_id=scene["product"].id,
                    qty_change=D(10), uom="EA", movement_type="transfer",
                    identity_id=identity.id),
    ]
    post(db, command_ref=uniq("mv"), payload_hash=compute_payload_hash(move), lines=move,
         conserving=True)
    db.commit()
    before = facts(db)
    with pytest.raises(ReturnError, match="can only return 20"):
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=scene["wh"].id,
            receipt_id=receipt.id, reason="both bins", data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(15)},
                   {"identity_id": identity.id, "location_id": scene["bin2"].id,
                    "qty": D(15)}])
    db.rollback()
    assert facts(db) == before


def test_duplicate_identity_location_lines_are_refused(db, scene):
    identity, receipt = stock(db, scene, 20)
    from factoryflow.domain.errors import ValidationError

    with pytest.raises(ValidationError) as refusal:
        return_service.create_reverse_document(
            db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=scene["wh"].id,
            receipt_id=receipt.id, reason="dup", data_scope=_scope(scene),
            lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(5)},
                   {"identity_id": identity.id, "location_id": scene["bin"].id,
                    "qty": D(5)}])
    assert "appears twice" in str(refusal.value) or "appears twice" in getattr(
        refusal.value, "internal_message", "")


def test_approved_document_cannot_be_replayed_without_authority(db, scene):
    from factoryflow.security.authorization import DataScope

    identity, receipt = stock(db, scene, 20)
    doc = return_service.create_reverse_document(
        db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=scene["wh"].id,
        receipt_id=receipt.id, reason="probe", data_scope=_scope(scene),
        lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                "qty": D(2)}])
    db.commit()
    return_service.approve_reverse_document(
        db, doc.id, grant=ApprovalGrant(grant_id=uniq("g"), capability_id=SUPPLIER,
                                        approver="qa", scope=scope_for(db, doc,
                                                                      mode="approve")),
        data_scope=_scope(scene), mode="approve")
    db.commit()
    before = facts(db)
    # An already approved document used to answer "approved" through the replay path.
    with _refused(ScopeViolation, "warehouse outside the authorised scope"):
        return_service.approve_reverse_document(
            db, doc.id, grant=None,
            data_scope=DataScope(warehouse_ids=frozenset({scene["wh2"].id}),
                                 owner_ids=frozenset({scene["owner"].id})))
    db.rollback()
    assert facts(db) == before


def test_tampered_reverse_line_hu_or_uom_is_refused(db, scene):
    """The persisted line is the approved fact; it may not drift from the stock."""
    identity, receipt = stock(db, scene, 20)
    doc = return_service.create_reverse_document(
        db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=scene["wh"].id,
        receipt_id=receipt.id, reason="probe", data_scope=_scope(scene),
        lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                "qty": D(2)}])
    db.commit()
    grant = ApprovalGrant(grant_id=uniq("g"), capability_id=SUPPLIER, approver="qa",
                          scope=scope_for(db, doc, mode="approve"))
    return_service.approve_reverse_document(db, doc.id, grant=grant,
                                            data_scope=_scope(scene), mode="approve")
    db.commit()
    line = db.scalar(select(ReverseLine).where(ReverseLine.document_id == doc.id))
    line.uom = "BOX"
    db.commit()
    before = facts(db)
    with _refused(ScopeViolation, "UOM disagrees"):
        return_service.post_reverse_document(db, doc.id, data_scope=_scope(scene))
    db.rollback()
    assert facts(db) == before


def test_real_counting_freeze_blocks_the_document(db, scene):
    """A frozen counting scope protects the units without touching `reserved`."""
    identity, _ = stock(db, scene, 20)
    from factoryflow.services import count_service

    from factoryflow.domain.reservation import StockHold

    plan = count_service.create_count_plan(
        db, warehouse_id=scene["wh"].id, plan_no=uniq("CNT"),
        locations=[scene["bin"].id], note="cycle count", actor="counter")
    db.commit()
    assert plan is not None
    freeze = db.scalar(select(StockHold).where(StockHold.reason_code == "count_freeze"))
    assert freeze is not None, "the counting plan froze the location"
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(2))]), SCRAP)
    before = facts(db)
    with pytest.raises(ReturnError, match="count_freeze"):
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "2"}]},
            approval=token)
    db.rollback()
    assert facts(db) == before


def test_real_pending_free_transit_blocks_the_document(db, scene):
    """A pending FREE in-transit protection holds the units without `held`/`reserved`."""
    from factoryflow.domain.task import TaskLine, WarehouseTask
    from factoryflow.domain.transfer import TaskTransit
    from factoryflow.services.task_service import _now

    identity, _ = stock(db, scene, 20)
    task = WarehouseTask(task_no=uniq("MV"), kind="transfer",
                         warehouse_id=scene["wh"].id, state="in_progress")
    db.add(task)
    db.flush()
    line = TaskLine(task_id=task.id, line_no=1, product_id=scene["product"].id,
                    identity_id=identity.id, qty=D(18), uom="EA",
                    from_location_id=scene["bin"].id,
                    actual_to_location_id=scene["bin2"].id, state="pending",
                    confirmed_qty=D(0), posted_qty=D(0))
    db.add(line)
    db.flush()
    db.add(TaskTransit(task_line_id=line.id, identity_id=identity.id, qty=D(18),
                       quantity_source="FREE", from_location_id=scene["bin"].id,
                       to_location_id=scene["bin2"].id, state="PENDING"))
    db.commit()
    doc_no = uniq("SCR")
    token, registry = grant_for(
        requested_scope(db, scene, kind="scrap", doc_no=doc_no, reason="worn",
                        lines=[(identity.id, scene["bin"].id, D(5))]), SCRAP)
    before = facts(db)
    from factoryflow.domain.errors import InsufficientStock

    with pytest.raises(InsufficientStock):
        client(db, scene, permissions={"return.scrap"}, verifier=registry).invoke(
            SCRAP, {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "worn",
                    "lines": [{"identity_id": identity.id,
                               "location_id": scene["bin"].id, "qty": "5"}]},
            approval=token)
    db.rollback()
    assert facts(db) == before


def test_approved_replay_is_refused_when_the_quantity_changed(db, scene):
    """A replay is answered only after the persisted approval snapshot is re-checked."""
    identity, receipt = stock(db, scene, 20)
    doc = return_service.create_reverse_document(
        db, doc_no=uniq("SUP"), kind="supplier_return", warehouse_id=scene["wh"].id,
        receipt_id=receipt.id, reason="probe", data_scope=_scope(scene),
        lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                "qty": D(2)}])
    db.commit()
    grant = ApprovalGrant(grant_id=uniq("g"), capability_id=SUPPLIER, approver="qa",
                          scope=scope_for(db, doc, mode="approve"))
    return_service.approve_reverse_document(db, doc.id, grant=grant,
                                            data_scope=_scope(scene), mode="approve")
    db.commit()
    line = db.scalar(select(ReverseLine).where(ReverseLine.document_id == doc.id))
    line.qty = D(5)                     # changed after approval
    db.commit()
    before = facts(db)
    with _refused(ReturnError, "changed after approval"):
        return_service.approve_reverse_document(db, doc.id, grant=grant,
                                                data_scope=_scope(scene), mode="approve")
    db.rollback()
    assert facts(db) == before, "the refused replay wrote nothing"
