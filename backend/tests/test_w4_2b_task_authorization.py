"""RP-01 W4-2B — authorisation for four task-lifecycle write capabilities.

CAP-TASK-008 (assign), CAP-TASK-009 (cancel), CAP-TASK-010 (confirm line), CAP-TASK-004
(recover). All four reuse `authorize_task()`; they are scope-wired but **not admitted**, so
the isolated test-admission client drives them while the allowlist stays at 22.

Facts (task/line states, balances, ledger, executions) are asserted, not just exceptions.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
FOUR = ("CAP-TASK-004", "CAP-TASK-008", "CAP-TASK-009", "CAP-TASK-010")


@pytest.fixture()
def world(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh_a = Warehouse(code=f"WA{u}", name="A")
    wh_b = Warehouse(code=f"WB{u}", name="B")
    db.add_all([site, wh_a, wh_b])
    db.flush()
    ox = Owner(code=f"OX{u}", name="X")
    oy = Owner(code=f"OY{u}", name="Y")
    db.add_all([ox, oy])
    db.flush()
    box = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        db.add(zone)
        db.flush()
        box[wh.id] = dict(
            zone=zone,
            bin=Location(warehouse_id=wh.id, code=f"B{wh.id}", name="Bin", kind="bulk",
                         zone_id=zone.id, pick_sequence=1),
            bin2=Location(warehouse_id=wh.id, code=f"B2{wh.id}", name="Bin2", kind="bulk",
                          zone_id=zone.id, pick_sequence=2),
        )
        db.add_all([box[wh.id]["bin"], box[wh.id]["bin2"]])
        db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.flush()
    for owner, qty in ((ox, D(40)), (oy, D(30))):
        hu = HandlingUnit(code=f"HU{u}-{owner.id}", owner_id=owner.id,
                         warehouse_id=wh_a.id, hu_type="pallet", status="open")
        db.add(hu)
        db.flush()
        lines = [PostingLine(location_id=box[wh_a.id]["bin"].id, product_id=product.id,
                             qty_change=qty, uom="EA", movement_type="receipt",
                             owner_id=owner.id, hu_id=hu.id)]
        post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, ox=ox, oy=oy, product=product, box=box)


def _client(db, world, *, warehouses=None, owners=None,
            permissions=("task.read", "task.write", "task.execute", "task.post")):
    """Ordinary production client: the four are formally admitted (W4-2B-ADMIT)."""
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids=set(warehouses or {world["wh_a"].id}),
            owner_ids=set(owners or {world["ox"].id}),
        ),
        registry=build_registry(),
    )


def _task(db, world, *, owners, hu_ids=None, target=None, state="created", hu_free=False):
    from factoryflow.services.task_service import _now

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="putaway", warehouse_id=world["wh_a"].id,
        state=state,
    )
    # Keep the persisted invariants (I-B1) satisfiable for the states used here.
    if state in ("posted", "closed"):
        task.posted_at = _now()
    if state in ("confirmed", "posted", "closed"):
        task.confirmed_at = _now()
    db.add(task)
    db.flush()
    for i, owner in enumerate(owners, start=1):
        identity = db.execute(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id == owner.id,
                InventoryIdentity.hu_id.is_(None) if hu_free else InventoryIdentity.hu_id.is_not(None),
            )
        ).scalars().first()
        if hu_free and identity is None:
            # Loose stock (no HU) so a whole-pallet rule cannot mask the check.
            loose = [PostingLine(location_id=world["box"][world["wh_a"].id]["bin"].id,
                                 product_id=world["product"].id, qty_change=D(10),
                                 uom="EA", movement_type="receipt", owner_id=owner.id)]
            post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
                 payload_hash=compute_payload_hash(loose), lines=loose)
            db.flush()
            identity = db.execute(
                select(InventoryIdentity.id).where(
                    InventoryIdentity.owner_id == owner.id,
                    InventoryIdentity.hu_id.is_(None),
                )
            ).scalars().first()
        db.add(
            TaskLine(
                task_id=task.id, line_no=i, product_id=world["product"].id,
                identity_id=identity, hu_id=(hu_ids or {}).get(i),
                qty=D(5), uom="EA",
                from_location_id=world["box"][world["wh_a"].id]["bin"].id,
                suggested_location_id=target or world["box"][world["wh_a"].id]["bin2"].id,
            )
        )
    db.commit()
    return task


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return dict(
        tasks=count(WarehouseTask),
        lines=count(TaskLine),
        executions=count(TaskExecution),
        ledger=count(StockLedger),
        on_hand=D(db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))
                              ).scalar_one()),
    )


# ---------------------------------------------------------------- TASK-008
def test_assign_authorised_task(db, world):
    task = _task(db, world, owners=[world["ox"]])
    result = _client(db, world).invoke(
        "CAP-TASK-008", {"task_id": task.id, "assignee": "AGV-01", "device": "agv"}
    )
    db.commit()
    assert result["state"] == "assigned" and result["assignee"] == "AGV-01"


def test_assign_task_with_second_line_of_another_owner_is_refused(db, world):
    task = _task(db, world, owners=[world["ox"], world["oy"]])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke(
            "CAP-TASK-008", {"task_id": task.id, "assignee": "AGV-01"}
        )
    db.refresh(task)
    assert task.state == "created", "the task was not assigned"
    assert _facts(db) == before


def test_assign_task_with_hu_of_another_owner_is_refused(db, world):
    foreign_hu = db.execute(
        select(HandlingUnit).where(HandlingUnit.owner_id == world["oy"].id)
    ).scalars().first()
    task = _task(db, world, owners=[world["ox"]], hu_ids={1: foreign_hu.id})
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-TASK-008", {"task_id": task.id, "assignee": "AGV-01"}
        )
    assert _facts(db) == before


# ---------------------------------------------------------------- TASK-010
def test_confirm_authorised_line(db, world):
    task = _task(db, world, owners=[world["ox"]], state="assigned")
    client = _client(db, world)
    result = client.invoke("CAP-TASK-010", {
        "task_id": task.id, "line_no": 1,
        "to_location_id": world["box"][world["wh_a"].id]["bin2"].id,
    })
    db.commit()
    assert result["posted"] is False, "confirmation alone never posts"
    line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
    assert line.state == "confirmed"
    assert line.actual_to_location_id == world["box"][world["wh_a"].id]["bin2"].id


def test_confirm_with_target_outside_scope_is_refused(db, world):
    task = _task(db, world, owners=[world["ox"]], state="assigned")
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}).invoke("CAP-TASK-010", {
            "task_id": task.id, "line_no": 1,
            "to_location_id": world["box"][world["wh_b"].id]["bin"].id,
        })
    line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
    assert line.state != "confirmed"
    assert _facts(db) == before


def test_confirm_target_in_another_warehouse_is_refused_even_with_both_in_scope(db, world):
    """Both warehouses authorised, but the target must stay in the task's warehouse."""
    task = _task(db, world, owners=[world["ox"]], state="assigned")
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id, world["wh_b"].id}).invoke(
            "CAP-TASK-010", {
                "task_id": task.id, "line_no": 1,
                "to_location_id": world["box"][world["wh_b"].id]["bin"].id,
            }
        )
    assert _facts(db) == before


def test_confirm_line_of_another_owner_task_is_refused(db, world):
    task = _task(db, world, owners=[world["oy"]], state="assigned")
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-TASK-010", {"task_id": task.id, "line_no": 1}
        )


def test_confirm_illegal_state_transition_still_refused(db, world):
    """Adding authorisation must not change the existing state machine."""
    from factoryflow.services.task_service import TaskStateError

    from factoryflow.services.task_service import _now

    task = _task(db, world, owners=[world["ox"]], state="posted")
    # A posted task must carry its posting time (I-B1), even in a negative test.
    task.posted_at = _now()
    db.commit()
    with pytest.raises(TaskStateError):
        _client(db, world).invoke("CAP-TASK-010", {"task_id": task.id, "line_no": 1})


# ---------------------------------------------------------------- TASK-009
def test_cancel_authorised_task(db, world):
    task = _task(db, world, owners=[world["ox"]], state="created")
    result = _client(db, world).invoke(
        "CAP-TASK-009", {"task_id": task.id, "reason": "no longer needed"}
    )
    db.commit()
    assert result["state"] == "cancelled"
    assert result["cancelled_from_state"] == "created"
    line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
    assert line.state == "cancelled"


def test_cancel_task_with_second_line_of_another_owner_is_refused(db, world):
    task = _task(db, world, owners=[world["ox"], world["oy"]])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke(
            "CAP-TASK-009", {"task_id": task.id, "reason": "should not happen"}
        )
    db.refresh(task)
    assert task.state == "created"
    assert _facts(db) == before


def test_cancel_refuses_demand_of_other_stock(db, world):
    """Releasing a demand that is not this line's stock would free foreign resources."""
    from factoryflow.domain.inbound import PutawayDemand

    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    task = _task(db, world, owners=[world["ox"]], state="created")
    line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
    # A real pending demand for the *other* owner, then claimed by this task's line:
    # the demand's stock is not this line's stock.
    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=world["oy"].id,
        warehouse_id=world["wh_a"].id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    dock = Location(warehouse_id=world["wh_a"].id, code=f"D{uuid4().hex[:6]}",
                    name="Dock", kind="dock", pick_sequence=9)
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
    demand = db.execute(
        select(PutawayDemand).where(PutawayDemand.state == "pending")
    ).scalars().first()
    assert demand is not None
    demand.state = "claimed"
    line.putaway_demand_id = demand.id
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke(
            "CAP-TASK-009", {"task_id": task.id, "reason": "demand mismatch probe",
                             "release_demand": True}
        )
    db.refresh(demand)
    assert demand.state == "claimed", "the foreign demand was not released"
    assert _facts(db) == before


# ---------------------------------------------------------------- TASK-004
def test_recover_pause_and_resume_authorised(db, world):
    task = _task(db, world, owners=[world["ox"]], state="in_progress")
    client = _client(db, world)
    paused = client.invoke("CAP-TASK-004", {
        "task_id": task.id, "action": "pause", "reason": "operator break",
    })
    assert paused["state"] == "paused"
    db.commit()
    resumed = client.invoke("CAP-TASK-004", {
        "task_id": task.id, "action": "resume", "reason": "back",
    })
    db.commit()
    assert resumed["state"] == "in_progress"


def test_recover_task_with_second_line_of_another_owner_is_refused(db, world):
    task = _task(db, world, owners=[world["ox"], world["oy"]], state="in_progress")
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-TASK-004", {
            "task_id": task.id, "action": "pause", "reason": "x",
        })
    db.refresh(task)
    assert task.state == "in_progress"
    assert _facts(db) == before


def test_recover_takeover_of_another_owner_task_is_refused(db, world):
    from factoryflow.services import transfer_service

    task = _task(db, world, owners=[world["oy"]], state="in_progress", hu_free=True)
    task.kind = "transfer"
    db.commit()
    transfer_service.start_transfer_task(db, task.id)
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke("CAP-TASK-004", {
            "task_id": task.id, "action": "takeover",
            "from_actor": "agv-1", "to_actor": "agv-2",
        })
    db.refresh(task)
    assert _facts(db) == before


def test_the_four_are_formally_admitted(db, world):
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
    for capability_id in FOUR:
        assert capability_id in ADMITTED_CAPABILITIES
    registry = {c.capability_id: c for c in build_registry().all()}
    assert registry["CAP-TASK-008"].permissions == ("task.write",)
    assert registry["CAP-TASK-010"].permissions == ("task.execute",)
    assert registry["CAP-TASK-009"].permissions == ("task.write",)
    assert registry["CAP-TASK-004"].permissions == ("task.execute",)


# ========== W4-2B.1: the demand claim must currently belong to this task =====
def _claim_source(db, world, *, owner):
    """Produce a real pending putaway demand for this owner (no task yet)."""
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=owner.id,
        warehouse_id=world["wh_a"].id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    dock = Location(warehouse_id=world["wh_a"].id, code=f"D{uuid4().hex[:6]}",
                    name="Dock", kind="dock", pick_sequence=9)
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


def _claimed_demand(db, world, *, owner):
    """A real pending demand for this owner, claimed by a freshly created task."""
    from factoryflow.services import inbound_service, task_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=owner.id,
        warehouse_id=world["wh_a"].id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    dock = Location(warehouse_id=world["wh_a"].id, code=f"D{uuid4().hex[:6]}",
                    name="Dock", kind="dock", pick_sequence=9)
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
    tasks = task_service.create_putaway_tasks(
        db, warehouse_id=world["wh_a"].id, demand_ids=None
    )
    db.commit()
    assert tasks, "the receiving flow produces a putaway task"
    line = db.execute(
        select(TaskLine).where(TaskLine.task_id == tasks[0].id)
    ).scalars().first()
    return tasks[0], line


def test_demand_claim_of_another_live_task_is_not_released(db, world):
    """Same warehouse, owner and identity - but the claim is another task's."""
    claimant_task, claimant_line = _claimed_demand(db, world, owner=world["ox"])
    # A second task on the same warehouse whose line points at the same demand:
    # this is the historical/stale reference the review describes.
    stale = _task(db, world, owners=[world["ox"]], state="created")
    stale_line = db.execute(
        select(TaskLine).where(TaskLine.task_id == stale.id)
    ).scalars().first()
    stale_line.putaway_demand_id = claimant_line.putaway_demand_id
    stale_line.identity_id = claimant_line.identity_id
    db.commit()

    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.services.task_service import TaskStateError

    demand = db.get(PutawayDemand, claimant_line.putaway_demand_id)
    before = _facts(db)
    # The handler refuses first (authorisation), before any service side effect.
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-TASK-009", {
            "task_id": stale.id, "reason": "should not release another claim",
        })
    db.refresh(demand)
    assert demand.state == "claimed", "the other task's claim survived"
    assert _facts(db) == before
    db.refresh(claimant_task)
    assert claimant_task.state in ("created", "assigned")

    # Defence in depth: the service itself refuses the same release.
    with pytest.raises(TaskStateError, match="currently claimed by task"):
        from factoryflow.services import task_service

        task_service.cancel_task(db, stale.id, reason="direct service call")
    db.rollback()
    db.refresh(demand)
    assert demand.state == "claimed"


def test_own_demand_is_released_on_a_legal_cancel(db, world):
    from factoryflow.domain.inbound import PutawayDemand

    task, line = _claimed_demand(db, world, owner=world["ox"])
    result = _client(db, world).invoke("CAP-TASK-009", {
        "task_id": task.id, "reason": "not needed after all",
    })
    db.commit()
    assert result["state"] == "cancelled"
    demand = db.get(PutawayDemand, line.putaway_demand_id)
    assert demand.state == "pending", "its own claim goes back to the pool"


def test_recreating_a_task_after_cancel_is_not_blocked(db, world):
    """A cancelled task's historical line must not block the new claim."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.services import task_service

    task, line = _claimed_demand(db, world, owner=world["ox"])
    _client(db, world).invoke("CAP-TASK-009", {
        "task_id": task.id, "reason": "redo it",
    })
    db.commit()

    # Regenerating for the same receipt now yields a new number (F-02 fixed in
    # W4-2B.2), so the ordinary path is used with no prefix override.
    recreated = task_service.create_putaway_tasks(db, warehouse_id=world["wh_a"].id)
    db.commit()
    assert recreated, "the demand can be claimed again"
    new_line = db.execute(
        select(TaskLine).where(TaskLine.task_id == recreated[0].id)
    ).scalars().first()
    assert new_line.putaway_demand_id == line.putaway_demand_id

    # Cancelling the *new* task releases it normally; the old line is history only.
    _client(db, world).invoke("CAP-TASK-009", {
        "task_id": recreated[0].id, "reason": "cancel the redo",
    })
    db.commit()
    assert db.get(PutawayDemand, line.putaway_demand_id).state == "pending"


def test_refused_release_leaves_every_fact_untouched(db, world):
    from factoryflow.domain.inbound import PutawayDemand

    claimant, claimant_line = _claimed_demand(db, world, owner=world["ox"])
    stale = _task(db, world, owners=[world["ox"]], state="created")
    stale_line = db.execute(
        select(TaskLine).where(TaskLine.task_id == stale.id)
    ).scalars().first()
    stale_line.putaway_demand_id = claimant_line.putaway_demand_id
    stale_line.identity_id = claimant_line.identity_id
    db.commit()

    from factoryflow.services.task_service import demand_claiming_tasks

    before = _facts(db)
    demand = db.get(PutawayDemand, claimant_line.putaway_demand_id)
    state_before = demand.state
    claimants_before = demand_claiming_tasks(db, demand.id)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-TASK-009", {
            "task_id": stale.id, "reason": "no side effects please",
        })
    assert _facts(db) == before
    db.refresh(demand)
    assert demand.state == state_before
    assert demand_claiming_tasks(db, demand.id) == claimants_before


# ================= W4-2B.2 F01/F02: claim states and task numbers ===========
def _claim(db, world, *, owner, state="created"):
    """Create a real task that claims a real pending demand, in `state`."""
    from factoryflow.services import task_service

    task, line = _claimed_demand(db, world, owner=owner)
    if state != "created":
        from factoryflow.services.task_service import _now

        task.state = state
        if state in ("confirmed", "posted", "closed"):
            task.confirmed_at = _now()
        if state in ("posted", "closed"):
            task.posted_at = _now()
        db.commit()
    return task, line


def _stale_reference(db, world, *, owner, demand_id, identity_id, state="created"):
    """A second task whose line points at a demand somebody else claims."""
    stale = _task(db, world, owners=[owner], state=state)
    line = db.execute(
        select(TaskLine).where(TaskLine.task_id == stale.id)
    ).scalars().first()
    line.putaway_demand_id = demand_id
    line.identity_id = identity_id
    db.commit()
    return stale, line


@pytest.mark.parametrize("claimant_state", ["paused", "exception", "partially_posted"])
def test_f01_open_claimant_states_keep_their_demand(db, world, claimant_state):
    """paused / exception / partially_posted claimants must not lose the claim."""
    from factoryflow.domain.inbound import PutawayDemand

    claimant, claimant_line = _claim(db, world, owner=world["ox"], state=claimant_state)
    stale, _ = _stale_reference(
        db, world, owner=world["ox"],
        demand_id=claimant_line.putaway_demand_id,
        identity_id=claimant_line.identity_id,
    )
    demand = db.get(PutawayDemand, claimant_line.putaway_demand_id)
    before = _facts(db)
    # The handler refuses; the service refuses too, and neither needs a rollback.
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke(
            "CAP-TASK-009", {"task_id": stale.id, "reason": "stale cancel attempt"}
        )
    assert _facts(db) == before
    db.refresh(demand)
    assert demand.state == "claimed", f"a {claimant_state} task keeps its claim"
    db.refresh(claimant)
    assert claimant.state == claimant_state


def test_f01_service_refusal_leaves_facts_unrolled_back(db, world):
    """Direct service call: refusal happens before any side effect, no rollback needed."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.services import task_service
    from factoryflow.services.task_service import TaskStateError

    claimant, claimant_line = _claim(db, world, owner=world["ox"], state="paused")
    stale, stale_line = _stale_reference(
        db, world, owner=world["ox"],
        demand_id=claimant_line.putaway_demand_id,
        identity_id=claimant_line.identity_id,
    )
    demand = db.get(PutawayDemand, claimant_line.putaway_demand_id)
    before = _facts(db)
    with pytest.raises(TaskStateError, match="currently claimed by task"):
        task_service.cancel_task(db, stale.id, reason="direct call")
    # No explicit rollback: the guard ran before any cancellation side effect.
    assert _facts(db) == before
    db.refresh(stale)
    assert stale.state == "created", "the stale task was not cancelled"
    assert stale.cancelled_from_state is None
    db.refresh(stale_line)
    assert stale_line.state == "pending"
    db.refresh(demand)
    assert demand.state == "claimed"


def test_f01_multi_line_task_failing_on_the_last_line_changes_nothing(db, world):
    """A later line's claim conflict must leave the earlier lines untouched."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.services import task_service
    from factoryflow.services.task_service import TaskStateError

    claimant, claimant_line = _claim(db, world, owner=world["ox"], state="paused")
    # Own demand for line 1 (legitimately the task's), foreign claim on line 2.
    own = _claim(db, world, owner=world["ox"])
    victim = _task(db, world, owners=[world["ox"]], state="in_progress")
    lines = db.execute(
        select(TaskLine).where(TaskLine.task_id == victim.id).order_by(TaskLine.line_no)
    ).scalars().all()
    extra = TaskLine(
        task_id=victim.id, line_no=len(lines) + 1, product_id=world["product"].id,
        identity_id=claimant_line.identity_id, qty=D(5), uom="EA",
        from_location_id=world["box"][world["wh_a"].id]["bin"].id,
        putaway_demand_id=claimant_line.putaway_demand_id, state="pending",
    )
    db.add(extra)
    db.flush()
    lines[0].putaway_demand_id = own[1].putaway_demand_id
    db.commit()

    before = _facts(db)
    executions_before = db.execute(
        select(func.count()).select_from(TaskExecution).where(
            TaskExecution.task_line_id.in_([ln.id for ln in lines] + [extra.id])
        )
    ).scalar_one()
    with pytest.raises(TaskStateError):
        task_service.cancel_task(db, victim.id, reason="multi line probe")
    assert _facts(db) == before
    executions_after = db.execute(
        select(func.count()).select_from(TaskExecution).where(
            TaskExecution.task_line_id.in_([ln.id for ln in lines] + [extra.id])
        )
    ).scalar_one()
    assert executions_after == executions_before, "no cancel execution was written"
    db.refresh(victim)
    assert victim.state == "in_progress"
    for line in lines:
        db.refresh(line)
        assert line.state != "cancelled", "line 1 was not cancelled either"
    assert db.get(PutawayDemand, own[1].putaway_demand_id).state == "claimed"


def test_f02_capability_round_trip_without_a_prefix_override(db, world):
    """generate → cancel → regenerate → cancel again, all through the capability."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.services import task_service

    client = _client(db, world)
    # A real pending demand for this warehouse/owner first.
    _claim_source(db, world, owner=world["ox"])
    first = client.invoke("CAP-PA-004", {"warehouse_id": world["wh_a"].id})["tasks"][0]
    first_id = first["task_id"]
    client.invoke("CAP-TASK-009", {"task_id": first_id, "reason": "start over"})
    db.commit()

    # Regeneration uses the ordinary path: no custom task_no_prefix.
    regenerated = client.invoke("CAP-PA-004", {"warehouse_id": world["wh_a"].id})["tasks"]
    assert regenerated, "the demand can be claimed again"
    second = regenerated[0]
    assert second["task_no"] != first["task_no"], "the new task gets its own number"
    assert second["task_no"].startswith(first["task_no"].rsplit("-", 1)[0] + "-")
    # History is preserved.
    db.refresh(db.get(WarehouseTask, first_id))
    assert db.get(WarehouseTask, first_id).task_no == first["task_no"]
    assert db.get(WarehouseTask, first_id).state == "cancelled"

    # Cancelling the new task releases the demand normally.
    client.invoke("CAP-TASK-009", {"task_id": second["task_id"], "reason": "again"})
    db.commit()
    demands = db.execute(
        select(PutawayDemand).where(PutawayDemand.warehouse_id == world["wh_a"].id)
    ).scalars().all()
    assert all(d.state != "claimed" for d in demands)


def test_f02_repeated_cancel_of_the_old_task_does_not_touch_the_new_one(db, world):
    """The old (already cancelled) task keeps its idempotent behaviour."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.services import task_service

    client = _client(db, world)
    _claim_source(db, world, owner=world["ox"])
    first = client.invoke("CAP-PA-004", {"warehouse_id": world["wh_a"].id})["tasks"][0]
    client.invoke("CAP-TASK-009", {"task_id": first["task_id"], "reason": "first"})
    db.commit()
    second = client.invoke("CAP-PA-004", {"warehouse_id": world["wh_a"].id})["tasks"][0]

    demand_id = db.execute(
        select(TaskLine.putaway_demand_id).where(TaskLine.task_id == second["task_id"])
    ).scalar_one()
    before = _facts(db)
    executions_before = db.execute(
        select(func.count()).select_from(TaskExecution)
    ).scalar_one()
    # Re-cancelling through the **capability** keeps the idempotent behaviour and
    # must not release the new task's claim (F01.3).
    repeated = client.invoke(
        "CAP-TASK-009", {"task_id": first["task_id"], "reason": "again please"}
    )
    db.commit()
    assert repeated["state"] == "cancelled"
    assert _facts(db) == before
    assert db.execute(
        select(func.count()).select_from(TaskExecution)
    ).scalar_one() == executions_before, "no new cancel execution was written"
    assert db.get(PutawayDemand, demand_id).state == "claimed", "the new claim survived"
    db.refresh(db.get(WarehouseTask, second["task_id"]))
    assert db.get(WarehouseTask, second["task_id"]).state != "cancelled"
    assert db.get(PutawayDemand, demand_id).state == "claimed"
    db.refresh(db.get(WarehouseTask, second["task_id"]))
    assert db.get(WarehouseTask, second["task_id"]).state != "cancelled"


def test_f01_idempotent_path_does_not_bypass_authorisation(db, world):
    """The cancelled-task shortcut still runs authorize_task first."""
    client = _client(db, world)
    _claim_source(db, world, owner=world["ox"])
    first = client.invoke("CAP-PA-004", {"warehouse_id": world["wh_a"].id})["tasks"][0]
    client.invoke("CAP-TASK-009", {"task_id": first["task_id"], "reason": "first"})
    db.commit()

    # A principal outside the owner scope must not reach the idempotent path.
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["oy"].id}).invoke(
            "CAP-TASK-009", {"task_id": first["task_id"], "reason": "again"}
        )
    # Nor may a caller without the action permission.
    from factoryflow.capabilities import ContractError

    with pytest.raises(ContractError, match="missing permissions"):
        _client(db, world, permissions=("task.read",)).invoke(
            "CAP-TASK-009", {"task_id": first["task_id"], "reason": "again"}
        )


def test_f01_release_demand_false_is_not_blocked_by_the_claim_check(db, world):
    """With release_demand=false nothing is released, so a foreign claim is no block."""
    from factoryflow.domain.inbound import PutawayDemand

    claimant, claimant_line = _claim(db, world, owner=world["ox"], state="paused")
    stale, _ = _stale_reference(
        db, world, owner=world["ox"],
        demand_id=claimant_line.putaway_demand_id,
        identity_id=claimant_line.identity_id,
    )
    demand = db.get(PutawayDemand, claimant_line.putaway_demand_id)
    result = _client(db, world).invoke("CAP-TASK-009", {
        "task_id": stale.id, "reason": "cancel without releasing", "release_demand": False,
    })
    db.commit()
    assert result["state"] == "cancelled"
    db.refresh(demand)
    assert demand.state == "claimed", "the other task still holds it"


def test_f02_task_no_sequence_is_unique_and_traceable(db, world):
    from factoryflow.services import task_service
    from factoryflow.services.task_service import _next_task_no

    receipt_no = f"RC-{uuid4().hex[:8]}"
    numbers = []
    for _ in range(3):
        number = _next_task_no(db, "PUT", receipt_no)
        numbers.append(number)
        db.add(WarehouseTask(task_no=number, kind="putaway",
                             warehouse_id=world["wh_a"].id, state="created"))
        db.commit()
    assert numbers == [f"PUT-{receipt_no}-1", f"PUT-{receipt_no}-2", f"PUT-{receipt_no}-3"]
    assert len(set(numbers)) == 3
    assert all(receipt_no in n for n in numbers), "the receipt stays traceable"
