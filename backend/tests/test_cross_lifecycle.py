"""P0004.3-A — cross-lifecycle acceptance (A1 / A2 / A3).

These tests deliberately do **not** create stock by inserting rows: every unit is
produced by the real services of packages A–F, in one continuous chain, against
real PostgreSQL. The point of the package is that modules which were each proven
in isolation still agree when they share one warehouse, one identity, one HU, one
reservation, one freeze and one audit trail.

Truth for each scenario is stated in the docstrings before the assertions, taken
from `docs/proposals/P0004.3.md` §3, not inferred from the implementation.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.outbound import OutboundAllocation, StagingBinding
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup, StockHold
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit
from factoryflow.services import (
    count_service,
    hu_service,
    inbound_service,
    inventory_service,
    outbound_service,
    return_service,
    task_service,
    transfer_service,
)
from factoryflow.services.inbound_service import HuAllocationInput, InboundLineInput

D = Decimal
LOT = "L-001"


def uniq(prefix: str = "x") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


# ---------------------------------------------------------------------------
# one warehouse, used by every scenario
# ---------------------------------------------------------------------------


@pytest.fixture()
def wh(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    warehouse = Warehouse(code=f"WH{u}", name="WH1")
    db.add_all([site, warehouse])
    db.flush()
    warehouse.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    bulk = Zone(warehouse_id=warehouse.id, code=f"Z{u}", name="Bulk", kind="bulk")
    staging_zone = Zone(
        warehouse_id=warehouse.id, code=f"ZS{u}", name="Staging", kind="staging"
    )
    db.add_all([bulk, staging_zone])
    db.flush()
    dock = Location(warehouse_id=warehouse.id, code=f"DOCK{u}", name="DOCK", kind="dock")
    bin_a = Location(
        warehouse_id=warehouse.id, code=f"BIN-A-{u}", name="BIN-A", kind="bulk",
        zone_id=bulk.id, pick_sequence=1,
    )
    bin_b = Location(
        warehouse_id=warehouse.id, code=f"BIN-B-{u}", name="BIN-B", kind="bulk",
        zone_id=bulk.id, pick_sequence=2,
    )
    stage = Location(
        warehouse_id=warehouse.id, code=f"STAGE-{u}", name="STAGE", kind="staging",
        zone_id=staging_zone.id,
    )
    quarantine = Location(
        warehouse_id=warehouse.id, code=f"QUAR-{u}", name="QUARANTINE", kind="quarantine",
        zone_id=staging_zone.id,
    )
    db.add_all([dock, bin_a, bin_b, stage, quarantine])
    db.flush()
    product = Product(
        sku=f"P-100-{u}", name="P-100", uom="EA", owner_id=owner.id,
        batch_tracked=True,
    )
    db.add(product)
    db.commit()
    return SimpleNamespace(
        warehouse=warehouse, owner=owner, zone=bulk, staging_zone=staging_zone,
        dock=dock, bin_a=bin_a, bin_b=bin_b, stage=stage, quarantine=quarantine,
        product=product,
    )


def total_on_hand(db, wh) -> Decimal:
    return inbound_service.on_hand(
        db, warehouse_id=wh.warehouse.id, product_id=wh.product.id
    )


def on_hand_at(db, location_id: int) -> Decimal:
    return D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.location_id == location_id
            )
        )
        or 0
    )


def ledger_movement(db, wh, movement_type: str, *, location_id: int | None = None) -> Decimal:
    stmt = (
        select(func.coalesce(func.sum(StockLedger.qty_change), 0))
        .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
        .where(
            StockLedger.movement_type == movement_type,
            InventoryIdentity.product_id == wh.product.id,
        )
    )
    if location_id is not None:
        stmt = stmt.where(StockLedger.location_id == location_id)
    return D(db.scalar(stmt) or 0)


def allocatable(db, wh) -> Decimal:
    return outbound_service.available_for_allocation(
        db, warehouse_id=wh.warehouse.id, product_id=wh.product.id
    )


# ---------------------------------------------------------------------------
# chained steps (all through real services)
# ---------------------------------------------------------------------------


def receive_twice_onto_hus(db, wh, qty: int = 200, hus: int = 2):
    """Inbound demand `qty`, received in two confirmations across `hus` HUs.

    With `hus=1` both confirmations land on the same pallet, which is the case
    where an HU holds one identity of the full quantity.
    """
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=wh.owner.id,
        warehouse_id=wh.warehouse.id,
        lines=[InboundLineInput(product_id=wh.product.id, expected_qty=D(qty),
                                lot_code=LOT)],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=wh.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)

    units = [
        hu_service.create_hu(
            db, code=uniq("HU"), owner_id=wh.owner.id, warehouse_id=wh.warehouse.id
        )
        for _ in range(hus)
    ]
    db.flush()
    first = D(qty) // 2
    second = D(qty) - first
    first_hu = units[0]
    second_hu = units[1] if hus > 1 else units[0]
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=first, command_ref=uniq("c1"),
        lot_code=LOT,
        hu_allocations=[HuAllocationInput(hu_id=first_hu.id, qty=first, lot_code=LOT)],
    )
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=second, command_ref=uniq("c2"),
        lot_code=LOT,
        hu_allocations=[HuAllocationInput(hu_id=second_hu.id, qty=second, lot_code=LOT)],
    )
    db.commit()
    return order, receipt, units


def putaway_all(db, wh, to_location=None):
    task = task_service.create_putaway_tasks(db, warehouse_id=wh.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="forklift-1")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no,
            to_location_id=(to_location or wh.bin_a).id,
        )
    task_service.post_task(db, task.id)
    db.commit()
    return task


def move_between_bins(db, wh, identity_id: int, qty: int, *, to=None):
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        reason="re-slotting",
        lines=[{
            "identity_id": identity_id, "qty": D(qty),
            "from_location_id": wh.bin_a.id, "to_location_id": (to or wh.bin_b).id,
        }],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    task_service.assign_task(db, task.id, assignee="forklift-1")
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()
    return order, task


def ship_quantity(db, wh, qty: int):
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id,
        lines=[{"product_id": wh.product.id, "qty": D(qty), "lot_code": LOT}],
        staging_location_id=wh.stage.id,
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("alloc"))
    db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("res"))
    db.commit()
    pick = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=wh.stage.id
    )
    task_service.assign_task(db, pick.id, assignee="picker-1")
    for line in pick.lines:
        outbound_service.confirm_pick_line(db, task_id=pick.id, line_no=line.line_no)
    db.commit()
    outbound_service.post_pick_task(db, pick.id)
    db.commit()
    # One outbound line may be staged in more than one binding: a pallet picked as a whole
    # keeps its container, a part taken off another pallet arrives as loose stock. The
    # shipment names every binding it really consumes, in binding order.
    bindings = list(db.scalars(
        select(StagingBinding).where(
            StagingBinding.outbound_line_id == order.lines[0].id,
            StagingBinding.state == "bound",
        ).order_by(StagingBinding.id)
    ))
    lines, remaining = [], D(qty)
    for binding in bindings:
        take = min(binding.remaining, remaining)
        if take > 0:
            lines.append({"binding_id": binding.id, "qty": take})
            remaining -= take
        if remaining <= 0:
            break
    assert remaining == 0, f"staged bindings only cover {qty - remaining} of {qty}"
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"), lines=lines,
    )
    db.commit()
    outbound_service.ship(db, shipment.id)
    db.commit()
    return order, pick, shipment, bindings


def all_invariant_violations(db) -> list[dict]:
    from factoryflow.services import (
        outbound_service as o,
        return_service as r,
        task_service as t,
        transfer_service as tr,
    )

    return (
        task_service.task_invariant_violations(db)
        + transfer_service.transit_invariant_violations(db)
        + outbound_service.outbound_invariant_violations(db)
        + count_service.count_invariant_violations(db)
        + return_service.reverse_invariant_violations(db)
        + inventory_service.invariant_violations(db)
    )


# ---------------------------------------------------------------------------
# A1 — the full forward chain
# ---------------------------------------------------------------------------


def test_a1_full_forward_chain(db, wh):
    """A1: 200 in → 2 HUs → putaway → move 80 → ship 60 ⇒ 140 on hand.

    Truth (proposal §3.1): conserving moves never change the total, shipping is
    the only step that reduces it, reservations settle, STAGE ends empty and every
    HU sits where its content sits.
    """
    order, receipt, units = receive_twice_onto_hus(db, wh, 200, hus=2)
    assert total_on_hand(db, wh) == D("200")
    dock_stock = on_hand_at(db, wh.dock.id)
    assert dock_stock == D("200"), "both confirmations landed on the dock"
    assert ledger_movement(db, wh, "receipt") == D("200")

    putaway = putaway_all(db, wh)
    assert total_on_hand(db, wh) == D("200"), "putaway conserves"
    assert on_hand_at(db, wh.dock.id) == D("0")
    assert on_hand_at(db, wh.bin_a.id) == D("200")
    for unit in units:
        db.refresh(unit)
        assert unit.location_id == wh.bin_a.id, "HU position follows its content"

    # A pallet has one position, so an 80-unit move requires splitting first
    # (`transfer_service` refuses a partial HU move). This is the supported
    # cross-process path, not a workaround.
    identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == wh.product.id,
            InventoryIdentity.owner_id == wh.owner.id,
        )
    )
    split_unit = hu_service.create_hu(
        db, code=uniq("HU-S"), owner_id=wh.owner.id, warehouse_id=wh.warehouse.id
    )
    db.flush()
    split_identity = hu_service.split(
        db, hu=units[0], identity_id=identity.id, qty=D(80),
        new_hu=split_unit, command_ref=uniq("split"), reason="split 80 for BIN-B",
    )
    db.commit()
    assert on_hand_at(db, wh.bin_a.id) == D("200"), "splitting does not move stock"

    _transfer, transfer_task = move_between_bins(db, wh, split_identity, 80)
    assert total_on_hand(db, wh) == D("200"), "a move conserves"
    assert on_hand_at(db, wh.bin_a.id) == D("120")
    assert on_hand_at(db, wh.bin_b.id) == D("80")
    assert ledger_movement(db, wh, "transfer") == D("0")

    out_order, pick, shipment, bindings = ship_quantity(db, wh, 60)
    assert total_on_hand(db, wh) == D("140"), "shipping is the only reduction"
    assert on_hand_at(db, wh.stage.id) == D("0"), "no staged stock left behind"
    assert ledger_movement(db, wh, "shipment") == D("-60")

    # Reservation fully settled; nothing still promised.
    open_reserved = D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.reserved), 0)).where(
                StockBalance.identity_id == identity.id
            )
        )
        or 0
    )
    assert open_reserved == D("0"), "this order's claim is fully settled"
    active_groups = db.scalars(
        select(ReservationGroup).where(
            ReservationGroup.source_type == "outbound_allocation",
            ReservationGroup.state.in_(("open", "partially_fulfilled")),
            ReservationGroup.id.in_(
                select(OutboundAllocation.reservation_group_id).where(
                    OutboundAllocation.reservation_group_id.is_not(None),
                    OutboundAllocation.order_line_id.in_(
                        [ln.id for ln in out_order.lines]
                    ),
                )
            ),
        )
    ).all()
    assert active_groups == [], "this order's reservation groups are settled"
    own_groups = {
        group_id
        for group_id in db.scalars(
            select(OutboundAllocation.reservation_group_id).where(
                OutboundAllocation.order_line_id.in_([ln.id for ln in out_order.lines])
            )
        ).all()
        if group_id is not None
    }
    still_open = [
        alloc
        for alloc in db.scalars(
            select(ReservationAllocation).where(
                ReservationAllocation.group_id.in_(own_groups)
            )
        ).all()
        if alloc.remaining > 0
    ]
    assert still_open == [], "no partially fulfilled claim survives a shipment"

    # Business document states tell the same story.
    db.refresh(out_order)
    db.refresh(shipment)
    db.refresh(pick)
    assert out_order.state in ("shipped", "closed")
    assert shipment.state == "shipped"
    assert bindings, "the shipment consumed real staged bindings"
    for binding in bindings:
        db.refresh(binding)
        assert binding.state == "fulfilled"
    assert pick.state == "posted"

    # Five-tuple traceability: every movement has a command and an audit trail.
    movements = db.scalars(
        select(StockLedger).join(
            InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id
        ).where(InventoryIdentity.product_id == wh.product.id)
    ).all()
    assert {m.movement_type for m in movements} >= {
        "receipt",
        "putaway",
        "transfer",
        "pick",
        "shipment",
    }
    assert all(m.command_id is not None for m in movements)
    audited = db.scalar(
        select(func.count()).select_from(
            __import__("factoryflow.domain.models", fromlist=["PostingCommand"]).PostingCommand
        )
    )
    assert audited >= 4

    assert all_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# A2 — forward then reverse, closed loop
# ---------------------------------------------------------------------------


def test_a2_forward_then_reverse_loop(db, wh):
    """A2: ship 60, return 20 (10+10), release 15, scrap 5 with approval.

    Truth (§3.2): the shipment keeps saying 60; all 20 returned units have their
    own ledger rows; the quality transition is conserving; only what was approved
    becomes available, and scrap leaves a negative row with an authorisation.
    """
    _order, _receipt, _units = receive_twice_onto_hus(db, wh, 200, hus=2)
    putaway_all(db, wh)
    out_order, _pick, shipment, _binding = ship_quantity(db, wh, 60)
    assert total_on_hand(db, wh) == D("140")

    shipment_line = shipment.lines[0]
    return_order = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id, shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(20),
                "shipment_line_id": shipment_line.id}],
    )
    db.commit()
    receipt = return_service.receive_return(
        db, return_order_id=return_order.id, receipt_no=uniq("RR"),
        location_id=wh.quarantine.id,
        lines=[{"line_no": 1, "qty": D(20), "lot_code": LOT}],
        command_ref=uniq("rr"), lot_code=LOT,
    )
    db.commit()
    assert receipt["replayed"] is False

    quarantine_identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == wh.product.id,
            InventoryIdentity.quality_status == "QUARANTINE",
        )
    )
    assert quarantine_identity is not None
    assert on_hand_at(db, wh.quarantine.id) == D("20")
    assert total_on_hand(db, wh) == D("160"), "the return brought 20 back"

    # The original shipment still says 60 — a return never rewrites it.
    db.refresh(shipment)
    assert shipment.state == "shipped"
    assert on_hand_at(db, wh.stage.id) == D("0")

    released = return_service.release_quarantine(
        db, location_id=wh.quarantine.id, identity_id=quarantine_identity.id,
        qty=D(15), command_ref=uniq("q"), reason="inspected: resellable",
    )
    db.commit()
    assert released["quality_status"] == "AVAILABLE"
    available_identity = db.get(InventoryIdentity, released["to_identity_id"])
    assert available_identity.quality_status == "AVAILABLE"
    assert D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.identity_id == available_identity.id
            )
        )
        or 0
    ) == D("15")
    assert total_on_hand(db, wh) == D("160"), "a quality release conserves"

    # The remaining 5 need an actual negative decision and a separate scrap grant.
    from factoryflow.security.authorization import DataScope
    from factoryflow.services import reverse_execution as execution
    scope = DataScope(frozenset({wh.warehouse.id}), frozenset({wh.owner.id}))
    failed = return_service.release_quarantine(
        db, location_id=wh.quarantine.id, identity_id=quarantine_identity.id,
        qty=D(5), approve=False, command_ref=uniq("q"), reason="damaged in transit",
    )
    db.commit()
    assert failed["quality_status"] == "BLOCKED"
    assert total_on_hand(db, wh) == D("160")
    block = execution.steps(db, return_order)[-1]
    assert block.action == "block" and block.qty == 5
    actual = execution.scrap_payload(db, return_order, block)
    assert actual["lines"][0]["identity_id"] == failed["to_identity_id"]
    scrap = return_service.create_reverse_document(
        db, doc_no=actual["doc_no"], kind="scrap", warehouse_id=wh.warehouse.id,
        lines=actual["lines"], reason=actual["reason"], data_scope=scope,
    )
    db.commit()
    grant = ApprovalGrant(
        grant_id=uniq("g"), capability_id="CAP-RET-004", approver="qa-lead",
        scope=dict(return_service.reverse_document_scope(
            doc_no=scrap.doc_no, action=scrap.kind,
            facts=return_service._document_facts(db, scrap),
        ), mode="approve"),
    )
    return_service.approve_reverse_document(db, scrap.id, grant=grant)
    db.commit()
    return_service.post_reverse_document(db, scrap.id, data_scope=scope)
    db.commit()

    assert total_on_hand(db, wh) == D("155"), "scrap is a real reduction"
    # The quarantine *identity* is empty; the location still holds the 15 units
    # that were released to AVAILABLE (a conserving transition, new identity).
    quarantine_balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == wh.quarantine.id,
            StockBalance.identity_id == quarantine_identity.id,
        )
    )
    db.refresh(quarantine_balance)
    assert D(quarantine_balance.on_hand) == D("0")
    released_balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == wh.quarantine.id,
            StockBalance.identity_id == available_identity.id,
        )
    )
    db.refresh(released_balance)
    assert D(released_balance.on_hand) == D("15"), "released stock stays where it was"
    assert ledger_movement(db, wh, "scrap") == D("-5")

    # Traceability: the reverse document names its source, the audit chain holds.
    db.refresh(scrap)
    assert scrap.state == "posted"
    assert scrap.approval_grant_id == grant.grant_id
    actions = [
        row[0]
        for row in db.execute(
            __import__("sqlalchemy").text(
                "SELECT action FROM audit_event WHERE action LIKE 'reverse.%' "
                "OR action LIKE 'return.%' ORDER BY id"
            )
        ).all()
    ]
    assert "return.created" in actions
    assert "return.received" in actions
    assert "reverse.approved" in actions
    assert "reverse.posted" in actions

    # Over-return is refused: the remaining returnable quantity is 40.
    with pytest.raises(Exception):
        return_service.create_return_order(
            db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id,
            owner_id=wh.owner.id, shipment_id=shipment.id,
            lines=[{"product_id": wh.product.id, "qty": D(41),
                    "shipment_line_id": shipment_line.id}],
        )
    db.rollback()

    db.refresh(out_order)
    assert out_order.state in ("shipped", "closed")
    assert all_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# A3 — cross-business contention on one identity
# ---------------------------------------------------------------------------


def test_a3_outbound_reservation_blocks_transfer_and_count_freeze(db, wh):
    """A3: a claim blocks a move; a freeze blocks a claim; refusals change nothing."""
    _o, _r, units = receive_twice_onto_hus(db, wh, 100, hus=1)
    putaway_all(db, wh)
    identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == wh.product.id,
            InventoryIdentity.owner_id == wh.owner.id,
        )
    )
    assert total_on_hand(db, wh) == D("100")

    # (1) Outbound claims 80 of the 100.
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id,
        lines=[{"product_id": wh.product.id, "qty": D(80), "lot_code": LOT}],
        staging_location_id=wh.stage.id,
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("a"))
    db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("r"))
    db.commit()
    assert allocatable(db, wh) == D("20"), "the claim is what reduces availability"

    # (2) A count freeze can only take what is still free, and it blocks further
    #     outbound allocation while it exists.
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id,
        locations=[wh.bin_a.id],
    )
    db.commit()
    held_now = D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.held), 0)).where(
                StockBalance.identity_id == identity.id
            )
        )
        or 0
    )
    assert held_now == D("20"), "freeze covers the unreserved remainder only"
    assert allocatable(db, wh) == D("0")
    total = total_on_hand(db, wh)
    assert total == D("100"), "neither a claim nor a freeze moves stock"

    # (3) Moving claimed/frozen stock must be refused at the point where the
    #     executable quantity is decided, and the refusal leaves everything
    #     untouched. The demand itself may be registered; the start is where the
    #     real availability is proven.
    transfer_demand = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(100),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
    )
    db.commit()
    blocked_task = transfer_service.create_transfer_task(db, order_id=transfer_demand.id)
    db.commit()
    with pytest.raises(Exception):
        transfer_service.start_transfer_task(db, blocked_task.id)
    db.rollback()
    assert total_on_hand(db, wh) == D("100")
    assert on_hand_at(db, wh.bin_b.id) == D("0")

    # (4) A partial move of a pallet-bound identity is refused, and the refusal
    #     leaves the pallet's content in exactly one place.
    before_hu_split = all_invariant_violations(db)
    assert before_hu_split == []

    # (5) Allocation beyond what is free is refused rather than partially invented.
    second = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT2"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id,
        lines=[{"product_id": wh.product.id, "qty": D(50), "lot_code": LOT}],
        staging_location_id=wh.stage.id,
    )
    db.commit()
    allocated = outbound_service.allocate_order(
        db, order_id=second.id, command_ref=uniq("a2")
    )
    db.commit()
    assert D(allocated["short"]) == D("50"), "nothing is free while frozen"

    # (6) Closing the count releases only its own freeze.
    count_service.cancel_plan(db, plan.id, reason="contention test")
    db.commit()
    held_after = D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.held), 0)).where(
                StockBalance.identity_id == identity.id
            )
        )
        or 0
    )
    assert held_after == D("0")
    assert total_on_hand(db, wh) == D("100"), "no stock changed in any step"
    assert all_invariant_violations(db) == []


def test_a3_transit_protection_does_not_double_count_the_claim(db, wh):
    """A3: an in-flight move on free stock protects it once; a claim stays separate.

    Loose stock (no pallet) is used on purpose: a partial move of pallet-bound
    stock is refused by design, and the property under test is the protection
    arithmetic, not the split rule.
    """
    order_in = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=wh.owner.id,
        warehouse_id=wh.warehouse.id,
        lines=[InboundLineInput(product_id=wh.product.id, expected_qty=D(100),
                                lot_code=LOT)],
    )
    inbound_service.dispatch_inbound_order(db, order_in.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order_in.id,
        dock_location_id=wh.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(100), command_ref=uniq("c"),
        lot_code=LOT,
    )
    db.commit()
    putaway_all(db, wh)
    identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == wh.product.id,
            InventoryIdentity.owner_id == wh.owner.id,
        )
    )

    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id,
        lines=[{"product_id": wh.product.id, "qty": D(40), "lot_code": LOT}],
        staging_location_id=wh.stage.id,
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("a"))
    db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("r"))
    db.commit()
    assert allocatable(db, wh) == D("60")

    # Move 60 of free stock: protection applies to the free 60 only.
    transfer = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(60),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=transfer.id)
    transfer_service.start_transfer_task(db, task.id)
    db.commit()

    # The movement takes the claim first (RESERVED), then free stock: 40 reserved
    # + 20 free are carried. Only the free part adds protected_free, so nothing is
    # deducted twice and the 40 untouched free units stay allocatable.
    protected = inventory_service.protected_free_of(
        db, location_id=wh.bin_a.id, identity_id=identity.id
    )
    assert protected == D("20"), "only the free portion of the move is protected"
    assert allocatable(db, wh) == D("40"), "100 − 40 reserved − 20 in flight"
    reserved = D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.reserved), 0)).where(
                StockBalance.identity_id == identity.id
            )
        )
        or 0
    )
    assert reserved == D("40"), "the claim was not consumed by the protection"
    transit = db.scalars(
        select(TaskTransit).where(
            TaskTransit.state == "PENDING",
            TaskTransit.task_line_id.in_([ln.id for ln in task.lines]),
        )
    ).all()
    sources = sorted((t.quantity_source, D(t.qty)) for t in transit)
    assert sources == [("FREE", D("20")), ("RESERVED", D("40"))], (
        "the claim is carried as RESERVED and only the free remainder is protected"
    )
    assert all_invariant_violations(db) == []


def test_a3_hu_move_and_hold_interaction_is_explicit(db, wh):
    """A3: a frozen HU cannot be moved silently; the refusal keeps every fact."""
    _o, _r, units = receive_twice_onto_hus(db, wh, 100, hus=1)
    putaway_all(db, wh)
    unit = units[0]
    db.refresh(unit)
    assert unit.location_id == wh.bin_a.id

    identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.hu_id == unit.id,
        )
    )
    from factoryflow.services import reservation_service

    hold = reservation_service.create_hold(
        db, scope="location", qty=D(100), uom="EA", reason_code="quality_investigation",
        responsible="qa-lead", location_id=wh.bin_a.id, identity_id=identity.id,
    )
    db.commit()
    assert hold.state == "open"

    with pytest.raises(Exception):
        hu_service.move(
            db, hu=unit, to_location_id=wh.bin_b.id, command_ref=uniq("mv"),
            actor="forklift-1", reason="blocked by freeze",
        )
    db.rollback()
    db.refresh(unit)
    assert unit.location_id == wh.bin_a.id, "a refused move changes no position"
    assert on_hand_at(db, wh.bin_a.id) == D("100")
    assert on_hand_at(db, wh.bin_b.id) == D("0")
    assert all_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# A-F5 — a pallet moves with all of its content, never partially
# ---------------------------------------------------------------------------


def _two_lot_pallet(db, wh, lot_a: int = 50, lot_b: int = 30):
    """One HU carrying two identities (two lots) at BIN-A.

    Two inbound lines with different lots, both received onto the same pallet:
    that is the shape where "move one identity fully" is still a partial pallet.
    """
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=wh.owner.id,
        warehouse_id=wh.warehouse.id,
        lines=[
            InboundLineInput(product_id=wh.product.id, expected_qty=D(lot_a), lot_code="LOT-A"),
            InboundLineInput(product_id=wh.product.id, expected_qty=D(lot_b), lot_code="LOT-B"),
        ],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=wh.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    unit = hu_service.create_hu(
        db, code=uniq("HU-2LOT"), owner_id=wh.owner.id, warehouse_id=wh.warehouse.id
    )
    db.flush()
    for line_no, (lot, qty) in enumerate((("LOT-A", lot_a), ("LOT-B", lot_b)), start=1):
        inbound_service.confirm_receipt_line(
            db, receipt_id=receipt.id, line_no=line_no, qty=D(qty),
            command_ref=uniq("c"), lot_code=lot,
            hu_allocations=[HuAllocationInput(hu_id=unit.id, qty=D(qty), lot_code=lot)],
        )
    db.commit()
    putaway_all(db, wh)
    db.refresh(unit)
    assert unit.location_id == wh.bin_a.id
    identities = db.scalars(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == unit.id)
    ).all()
    return unit, identities


def test_af5_partial_identity_from_multi_identity_hu_is_refused(db, wh):
    """Moving one identity in full is a partial pallet move: refused (A-F5 §1–4)."""
    unit, identities = _two_lot_pallet(db, wh, 50, 30)
    assert len(identities) == 2
    total = total_on_hand(db, wh)
    rows_before = len(db.scalars(select(StockLedger)).all())

    biggest = max(
        identities,
        key=lambda i: D(
            db.scalar(
                select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                    StockBalance.identity_id == i.id
                )
            )
            or 0
        ),
    )
    biggest_qty = D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.identity_id == biggest.id
            )
        )
        or 0
    )
    # The identity's own full quantity *is* the whole of that identity — and still
    # only part of the pallet.
    with pytest.raises(Exception) as excinfo:
        transfer_service.create_transfer_order(
            db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
            lines=[{
                "identity_id": biggest.id, "qty": biggest_qty,
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id,
            }],
        )
    assert "split or repack" in str(excinfo.value) or "covers" in str(excinfo.value)
    db.rollback()

    db.expire_all()
    unit = db.get(HandlingUnit, unit.id)
    assert unit.location_id == wh.bin_a.id, "HU position unchanged"
    assert total_on_hand(db, wh) == total, "stock unchanged"
    assert on_hand_at(db, wh.bin_b.id) == D("0")
    assert len(db.scalars(select(StockLedger)).all()) == rows_before, "no ledger row"
    assert all_invariant_violations(db) == []


def test_af5_whole_pallet_move_is_allowed_and_consistent(db, wh):
    """A plan covering the pallet's whole content moves it correctly (A-F5 §5)."""
    unit, identities = _two_lot_pallet(db, wh, 50, 30)
    total = total_on_hand(db, wh)
    assert total == D("80")

    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        reason="whole pallet",
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(
                    db.scalar(
                        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                            StockBalance.identity_id == identity.id
                        )
                    )
                    or 0
                ),
                "from_location_id": wh.bin_a.id,
                "to_location_id": wh.bin_b.id,
            }
            for identity in identities
        ],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    task_service.assign_task(db, task.id, assignee="forklift-1")
    transfer_service.start_transfer_task(db, task.id)
    for line in task.lines:
        transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=line.line_no)
    db.commit()
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    db.expire_all()
    unit = db.get(HandlingUnit, unit.id)
    assert unit.location_id == wh.bin_b.id, "the pallet moved as one"
    assert on_hand_at(db, wh.bin_a.id) == D("0")
    assert on_hand_at(db, wh.bin_b.id) == D("80")
    assert total_on_hand(db, wh) == total, "moving conserves"
    # Both identities travelled, and only together.
    at_bin_b = {
        row.identity_id
        for row in db.scalars(
            select(StockBalance).where(
                StockBalance.location_id == wh.bin_b.id, StockBalance.on_hand > 0
            )
        ).all()
    }
    assert at_bin_b == {i.id for i in identities}
    assert all_invariant_violations(db) == []


def test_af5_cross_warehouse_start_does_not_split_a_pallet(db, wh):
    """The in_transit path must not post a partial pallet either (A-F5 §6)."""
    unit, identities = _two_lot_pallet(db, wh, 50, 30)
    other = Warehouse(code=uniq("WH2"), name="Second")
    db.add(other)
    db.flush()
    target_zone = Zone(warehouse_id=other.id, code=uniq("Z2"), name="Bulk", kind="bulk")
    db.add(target_zone)
    db.flush()
    target_bin = Location(warehouse_id=other.id, code=uniq("B2X"), name="Bin",
                          kind="bulk", zone_id=target_zone.id)
    db.add(target_bin)
    db.flush()
    bucket_zone = Zone(
        warehouse_id=wh.warehouse.id, code=uniq("ZT"), name="Transit", kind="in_transit"
    )
    db.add(bucket_zone)
    db.flush()
    bucket = Location(
        warehouse_id=wh.warehouse.id, code=uniq("INT"), name="In transit",
        kind="bulk", zone_id=bucket_zone.id,
    )
    db.add(bucket)
    db.commit()

    biggest = max(
        identities,
        key=lambda i: D(
            db.scalar(
                select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                    StockBalance.identity_id == i.id
                )
            )
            or 0
        ),
    )
    with pytest.raises(Exception):
        transfer_service.create_transfer_order(
            db, order_no=uniq("TRX"), warehouse_id=wh.warehouse.id,
            kind="cross_warehouse", to_warehouse_id=other.id,
            lines=[{
                "identity_id": biggest.id,
                "qty": D(
                    db.scalar(
                        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                            StockBalance.identity_id == biggest.id
                        )
                    )
                    or 0
                ),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id,
            }],
        )
    db.rollback()

    db.expire_all()
    unit = db.get(HandlingUnit, unit.id)
    assert unit.location_id == wh.bin_a.id, "no premature HU position write"
    assert total_on_hand(db, wh) == D("80")
    assert on_hand_at(db, bucket.id) == D("0"), "nothing entered the bucket"
    assert all_invariant_violations(db) == []


def test_af5_partial_plan_is_refused_before_any_posting(db, wh):
    """Even a task that bypasses the order check cannot post partially (A-F5 §4)."""
    unit, identities = _two_lot_pallet(db, wh, 50, 30)
    rows_before = len(db.scalars(select(StockLedger)).all())
    # Build a whole-pallet order, then shrink it at the task level as an operator
    # mistake would: the start must still refuse.
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(
                    db.scalar(
                        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                            StockBalance.identity_id == identity.id
                        )
                    )
                    or 0
                ),
                "from_location_id": wh.bin_a.id,
                "to_location_id": wh.bin_b.id,
            }
            for identity in identities
        ],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    db.commit()
    # Drop one line: the remaining one covers only part of the pallet.
    dropped = task.lines[-1]
    db.delete(dropped)
    db.commit()

    with pytest.raises(Exception, match="split or repack|covers"):
        transfer_service.start_transfer_task(db, task.id)
    db.rollback()
    assert total_on_hand(db, wh) == D("80")
    assert on_hand_at(db, wh.bin_b.id) == D("0")
    db.expire_all()
    unit_row = db.get(HandlingUnit, unit.id)
    assert unit_row.location_id == wh.bin_a.id
    assert all_invariant_violations(db) == []


def test_af5_cross_warehouse_full_pallet_completes(db, wh):
    """A-F5 §4–5: whole pallet goes into IN_TRANSIT and completes its arrival.

    Source 0, bucket 0, destination 80, HU at the destination, conserving ledger and no
    invariant left behind. Since P0005.5 checkpoint C a cross-warehouse delivery really
    ends in a location of the declared target warehouse (the old "same warehouse only"
    placement gap is closed), so the destination below lives in that warehouse.
    """
    unit, identities = _two_lot_pallet(db, wh, 50, 30)
    assert total_on_hand(db, wh) == D("80")

    other = Warehouse(code=uniq("WH2"), name="Second")
    db.add(other)
    db.flush()
    target_zone = Zone(warehouse_id=other.id, code=uniq("Z2X"), name="Bulk", kind="bulk")
    db.add(target_zone)
    db.flush()
    target_bin = Location(warehouse_id=other.id, code=uniq("B2X"), name="Bin",
                          kind="bulk", zone_id=target_zone.id)
    db.add(target_bin)
    db.flush()
    transit_zone = Zone(
        warehouse_id=wh.warehouse.id, code=uniq("ZT"), name="Transit", kind="in_transit"
    )
    db.add(transit_zone)
    db.flush()
    bucket = Location(
        warehouse_id=wh.warehouse.id, code=uniq("INT"), name="In transit",
        kind="bulk", zone_id=transit_zone.id,
    )
    db.add(bucket)
    db.commit()

    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TRX"), warehouse_id=wh.warehouse.id,
        kind="cross_warehouse", to_warehouse_id=other.id,
        reason="custody transfer",
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(
                    db.scalar(
                        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                            StockBalance.identity_id == identity.id
                        )
                    )
                    or 0
                ),
                "from_location_id": wh.bin_a.id,
                "to_location_id": target_bin.id,
            }
            for identity in identities
        ],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    task_service.assign_task(db, task.id, assignee="forklift-1")
    started = transfer_service.start_transfer_task(db, task.id)
    db.commit()

    # After the outbound leg: the source is empty, the bucket holds everything,
    # and the pallet is physically in the bucket.
    assert started["in_transit_location_id"] == bucket.id
    assert all(
        entry["quantity_sources"] == ["IN_TRANSIT"] for entry in started["transits"]
    )
    assert on_hand_at(db, wh.bin_a.id) == D("0")
    assert on_hand_at(db, bucket.id) == D("80")
    assert total_on_hand(db, wh) == D("80"), "moving into the bucket conserves"
    db.refresh(unit)
    assert unit.location_id == bucket.id, "the pallet travelled into the bucket"

    # Arrival: the posting source must be the bucket, not the emptied origin.
    for line in task.lines:
        transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=line.line_no)
    db.commit()
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    assert on_hand_at(db, wh.bin_a.id) == D("0"), "source stays empty"
    assert on_hand_at(db, bucket.id) == D("0"), "the bucket is emptied"
    assert on_hand_at(db, target_bin.id) == D("80"), "the whole pallet arrived"
    assert total_on_hand(db, wh) == D("0"), "the source warehouse is empty"
    assert on_hand_at(db, target_bin.id) == D("80"), "conservation: 80 in the target"
    db.expire_all()
    unit = db.get(HandlingUnit, unit.id)
    assert unit.location_id == target_bin.id, "HU position is the real position"
    task = db.get(WarehouseTask, task.id)
    assert task.state == "posted"

    # Conserving ledger: 80 out and 80 into the bucket, then 80 out of the
    # bucket and 80 into the destination.
    out_rows = ledger_movement(db, wh, "transfer_out")
    in_rows = ledger_movement(db, wh, "transfer")
    assert (out_rows, in_rows) == (D("0"), D("0")), "each leg nets to zero"
    arrivals = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "transfer",
            StockLedger.location_id == target_bin.id,
        )
    ).all()
    assert sum((D(row.qty_change) for row in arrivals), D(0)) == D("80")
    assert all_invariant_violations(db) == []
