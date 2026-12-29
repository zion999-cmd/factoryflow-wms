"""P0006.1 console correctness: approval visibility/pagination and workbench scope.

These tests exist because the two screens share one rule each with the backend:

* the approval centre may only count what the caller can actually open, and its `total` must
  come from the *filtered* set - the previous implementation fetched the newest N rows and then
  dropped the invisible ones, so `total` under-reported and older visible approvals vanished;
* the workbench must attribute every metric through the caller's authority, the selected
  warehouse/owner, and the object's real owner - a task is attributed through its lines'
  inventory identity, not through `WarehouseTask.warehouse_id` alone.

They are executed against a real PostgreSQL session (see `tests/conftest.py`), not mocks.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from factoryflow.api import capability_api
from factoryflow.approvals import decide, request_approval
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    Warehouse,
)
from factoryflow.errors import ValidationError
from factoryflow.security import (
    PrincipalType,
    TrustedPrincipal,
    build_authorization_context,
)
from factoryflow.services import overview_service


# --------------------------------------------------------------------------- helpers
def _approval_task(db, structure, *owners):
    # 审批必须有真实可解析的任务行，不能借用全库编号 1。
    lines = []
    for owner in owners:
        product = structure.product
        if product.owner_id != owner:
            product = Product(sku=f"{product.sku}-owner{owner}", name="第二货主", uom="EA", owner_id=owner)
            db.add(product)
            db.flush()
        identity = db.scalar(select(InventoryIdentity).filter_by(product_id=product.id))
        if identity is None:
            identity = InventoryIdentity(product_id=product.id, owner_id=owner,
                                         quality_status="AVAILABLE", uom=product.uom)
            db.add(identity)
            db.flush()
        lines.append((identity, structure.loc_a, structure.loc_b))
    return _task_with_lines(db, structure, lines).id


def _approval(db, structure, *, requested_by: str, owner_id: int, ttl: timedelta | None = None,
              capability_id: str = "CAP-TASK-005"):
    row = request_approval(
        db,
        capability_id=capability_id,
        scope={"task_id": _approval_task(db, structure, owner_id), "quantity": "1"},
        requested_by=requested_by,
        warehouse_id=structure.warehouse.id,
        owner_id=owner_id,
        authorised_warehouse_ids={structure.warehouse.id},
        authorised_owner_ids={owner_id},
        ttl=ttl,
    )
    db.commit()
    return row


def _context_for(structure, *, principal: str, permissions: tuple[str, ...],
                 warehouses: tuple[int, ...] | None = None,
                 owners: tuple[int, ...] | None = None, global_scope: bool = False):
    return build_authorization_context(
        principal=TrustedPrincipal(principal_id=principal, principal_type=PrincipalType.USER),
        permissions=set(permissions),
        warehouse_ids=frozenset() if global_scope else frozenset(
            warehouses if warehouses is not None else (structure.warehouse.id,)
        ),
        owner_ids=frozenset() if global_scope else frozenset(
            owners if owners is not None else (structure.owner.id,)
        ),
        session_id="test-session",
        global_scope=global_scope,
    )


def _identity(db, structure, *, location: Location | None = None, sku_suffix: str = "",
              owner_id: int | None = None) -> InventoryIdentity:
    product = db.scalar(select(Product).where(Product.sku == f"{structure.product.sku}{sku_suffix}"))
    if product is None:
        product = Product(
            sku=f"{structure.product.sku}{sku_suffix}",
            name="Second product",
            uom="EA" if not sku_suffix else "KG",
            decimals_allowed=bool(sku_suffix),  # KG includes the 2.5 kg frozen quantity.
            owner_id=owner_id if owner_id is not None else structure.owner.id,
        )
        db.add(product)
        db.flush()
    identity = InventoryIdentity(
        product_id=product.id,
        owner_id=product.owner_id,
        quality_status="AVAILABLE",
        uom=product.uom,
    )
    db.add(identity)
    db.flush()
    target = location or structure.loc_a
    db.add(StockBalance(
        identity_id=identity.id,
        location_id=target.id,
        warehouse_id=target.warehouse_id,
        product_id=product.id,
        uom=product.uom,
        on_hand=Decimal("10"),
        reserved=Decimal(0),
        held=Decimal(0),
    ))
    db.commit()
    return identity


# ----------------------------------------------------------------- approvals: visibility
def test_approval_total_counts_only_visible_rows(db, structure):
    """`total` must come from the filtered set, and a page must never skip a visible row."""
    mine = [_approval(db, structure, requested_by="alice", owner_id=structure.owner.id)
            for _ in range(3)]
    for _ in range(4):
        _approval(db, structure, requested_by="bob", owner_id=structure.owner.id)

    alice = _context_for(structure, principal="alice", permissions=("approval.read",))
    seen, pages = [], []
    for offset in range(0, 3):
        page = capability_api.list_approvals(
            context=alice, db=db, status=None, capability_id=None, view="all",
            limit=1, offset=offset,
        )
        # The visible total is the three of alice, not the seven rows in the table.
        assert page["total"] == 3
        pages.append(page["count"])
        seen.extend(row["approval_id"] for row in page["approvals"])

    assert pages == [1, 1, 1]
    assert len(set(seen)) == 3, "pagination returned a duplicate or skipped a visible row"
    assert set(seen) == {row.approval_id for row in mine}


def test_independent_approver_needs_every_owner_in_pending_list(db, structure):
    from factoryflow.domain.masterdata import Owner

    other = Owner(code="OTHER-R", name="另一货主")
    db.add(other)
    db.flush()
    row = request_approval(
        db, capability_id="CAP-TASK-005",
        scope={"task_id": _approval_task(db, structure, structure.owner.id, other.id), "quantity": "1"},
        requested_by="alice", warehouse_id=structure.warehouse.id, owner_id=None,
        authorised_warehouse_ids={structure.warehouse.id},
        authorised_owner_ids={structure.owner.id, other.id})
    db.commit()
    limited = _context_for(structure, principal="carol", permissions=("approval.read", "approval.decide"))
    both = _context_for(structure, principal="carol", permissions=("approval.read", "approval.decide"),
                        owners=(structure.owner.id, other.id))
    for actor, ids in ((limited, []), (both, [row.approval_id])):
        result = capability_api.list_approvals(
            context=actor, db=db, status=None, capability_id=None, view="pending", limit=1, offset=0)
        assert result["total"] == len(ids)
        assert [item["approval_id"] for item in result["approvals"]] == ids


def test_approval_list_never_exposes_another_principals_request(db, structure):
    """Holding `approval.read` is not permission to see somebody else's request."""
    _approval(db, structure, requested_by="alice", owner_id=structure.owner.id)
    other = _approval(db, structure, requested_by="bob", owner_id=structure.owner.id)

    alice = _context_for(structure, principal="alice", permissions=("approval.read",))
    page = capability_api.list_approvals(
        context=alice, db=db, status=None, capability_id=None, view="all", limit=50, offset=0,
    )
    assert [row["approval_id"] for row in page["approvals"]] != [other.approval_id]
    assert all(row["requested_by"] == "alice" for row in page["approvals"])

    # Asking for it by id is refused the same way a missing one would be.
    with pytest.raises(Exception) as refused:
        capability_api.get_approval(other.approval_id, context=alice, db=db)
    assert getattr(refused.value, "status_code", None) == 404


def test_expired_approval_is_presented_consistently(db, structure):
    """List, detail and execution agree that an elapsed grant is not executable."""
    row = _approval(db, structure, requested_by="alice", owner_id=structure.owner.id)
    decide(db, approval_id=row.approval_id, approver="carol", approve=True)
    # Age the grant past its expiry without touching its recorded status.
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    alice = _context_for(structure, principal="alice", permissions=("approval.read",))
    listed = capability_api.list_approvals(
        context=alice, db=db, status=None, capability_id=None, view="all", limit=50, offset=0,
    )
    presented = next(item for item in listed["approvals"] if item["approval_id"] == row.approval_id)
    assert presented["status"] == "expired"
    assert presented["executable"] is False

    detail = capability_api.get_approval(row.approval_id, context=alice, db=db)
    assert detail["status"] == presented["status"] == "expired"
    assert detail["executable"] == presented["executable"] is False

    # And it is not offered as something still waiting to be executed.
    pending = capability_api.list_approvals(
        context=alice, db=db, status=None, capability_id=None, view="pending", limit=50, offset=0,
    )
    assert row.approval_id not in {item["approval_id"] for item in pending["approvals"]}


def test_approval_scope_filters_before_pagination(db, structure):
    """A grant bound to another warehouse is invisible, not merely late in the list."""
    foreign = Warehouse(code="WH-FOREIGN", name="Other warehouse", site_id=structure.site.id)
    db.add(foreign)
    db.commit()
    row = request_approval(
        db,
        capability_id="CAP-TASK-005",
        scope={"task_id": _approval_task(db, structure, structure.owner.id), "quantity": "1"},
        requested_by="alice",
        warehouse_id=foreign.id,
        owner_id=structure.owner.id,
        authorised_warehouse_ids={foreign.id},
        authorised_owner_ids={structure.owner.id},
    )
    db.commit()

    alice = _context_for(structure, principal="alice", permissions=("approval.read",))
    page = capability_api.list_approvals(
        context=alice, db=db, status=None, capability_id=None, view="all", limit=50, offset=0,
    )
    assert row.approval_id not in {item["approval_id"] for item in page["approvals"]}
    assert page["total"] == 0


# ----------------------------------------------------------------- workbench: scope
def test_overview_attributes_tasks_through_task_lines(db, structure):
    """A task is attributed through the owner of the stock its lines move."""
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.task import TaskLine, WarehouseTask

    own = _identity(db, structure)
    outside = Owner(code="OW-OUT", name="Other owner")
    db.add(outside)
    db.flush()
    foreign = _identity(db, structure, sku_suffix="-F", owner_id=outside.id)
    assert foreign.owner_id == outside.id

    mine = WarehouseTask(warehouse_id=structure.warehouse.id, kind="putaway", state="created",
                         task_no="T-MINE")
    theirs = WarehouseTask(warehouse_id=structure.warehouse.id, kind="putaway", state="created",
                           task_no="T-THEIRS")
    db.add_all([mine, theirs])
    db.flush()
    db.add_all([
        TaskLine(task_id=mine.id, line_no=1, identity_id=own.id, product_id=own.product_id,
                 uom=own.uom, qty=Decimal("1"), from_location_id=structure.loc_a.id,
                 suggested_location_id=structure.loc_b.id),
        TaskLine(task_id=theirs.id, line_no=1, identity_id=foreign.id,
                 product_id=foreign.product_id, uom=foreign.uom, qty=Decimal("1"),
                 from_location_id=structure.loc_a.id,
                 suggested_location_id=structure.loc_b.id),
    ])
    db.commit()

    owned = _context_for(structure, principal="alice", permissions=("stock.read",))
    from factoryflow.security.authorization import DataScope

    payload = overview_service.overview(
        db,
        scope=DataScope.from_context(owned),
        warehouse_id=structure.warehouse.id,
        owner_id=structure.owner.id,
        principal="alice",
        permissions={"stock.read"},
    )
    # Same warehouse, but only the task whose line moves this owner's stock is counted.
    assert payload["tasks"]["open"] == 1
    assert [row["task_no"] for row in payload["tasks"]["sample"]] == ["T-MINE"]


def test_overview_refuses_a_warehouse_outside_the_callers_authority(db, structure):
    """A restricted caller cannot widen its scope by asking for another warehouse id."""
    foreign = Warehouse(code="WH-OTHER", name="Other", site_id=structure.site.id)
    db.add(foreign)
    db.commit()

    context = _context_for(structure, principal="alice", permissions=("stock.read",))
    from factoryflow.security.authorization import DataScope

    with pytest.raises(ValidationError):
        overview_service.overview(
            db,
            scope=DataScope.from_context(context),
            warehouse_id=foreign.id,
            owner_id=None,
            principal="alice",
            permissions={"stock.read"},
        )


def test_overview_sums_protected_quantity_per_uom(db, structure):
    """EA and KG must never be added together in one number."""
    from factoryflow.services import freeze_service

    ea = _identity(db, structure)
    kg = _identity(db, structure, sku_suffix="-KG")
    assert kg.uom != ea.uom

    for identity, qty in ((ea, "3"), (kg, "2.5")):
        balance = db.scalar(select(StockBalance).where(StockBalance.identity_id == identity.id))
        freeze_service.create_freeze(
            db, identity_id=identity.id, location_id=balance.location_id, qty=qty,
            reason_code="QUALITY_HOLD", responsible="alice")
    db.commit()

    context = _context_for(structure, principal="alice", permissions=("stock.read",))
    from factoryflow.security.authorization import DataScope

    payload = overview_service.overview(
        db,
        scope=DataScope.from_context(context),
        warehouse_id=structure.warehouse.id,
        owner_id=structure.owner.id,
        principal="alice",
        permissions={"stock.read"},
    )
    by_uom = {row["uom"]: Decimal(row["qty"]) for row in payload["protected"]["by_uom"]}
    assert by_uom == {"EA": Decimal("3"), "KG": Decimal("2.5")}
    assert sorted(by_uom) == sorted({"EA", "KG"})


def test_overview_counts_an_identity_once_across_locations(db, structure):
    """Two balance rows for one identity are one identity, not two."""
    identity = _identity(db, structure)
    db.add(StockBalance(
        identity_id=identity.id,
        location_id=structure.loc_b.id,
        warehouse_id=structure.loc_b.warehouse_id,
        product_id=identity.product_id,
        uom=identity.uom,
        on_hand=Decimal("4"),
        reserved=Decimal(0),
        held=Decimal(0),
    ))
    db.commit()

    context = _context_for(structure, principal="alice", permissions=("stock.read",))
    from factoryflow.security.authorization import DataScope

    payload = overview_service.overview(
        db,
        scope=DataScope.from_context(context),
        warehouse_id=structure.warehouse.id,
        owner_id=None,
        principal="alice",
        permissions={"stock.read"},
    )
    assert payload["stock"]["identities"] == 1
    assert payload["stock"]["locations"] == 2


def test_overview_denies_another_principals_approval(db, structure):
    """Workbench numbers reuse the approval visibility rule instead of bypassing it."""
    _approval(db, structure, requested_by="bob", owner_id=structure.owner.id)

    context = _context_for(structure, principal="alice", permissions=("stock.read",))
    from factoryflow.security.authorization import DataScope

    payload = overview_service.overview(
        db,
        scope=DataScope.from_context(context),
        warehouse_id=structure.warehouse.id,
        owner_id=structure.owner.id,
        principal="alice",
        permissions={"stock.read"},
    )
    assert payload["approvals"]["pending"] == 0
    assert payload["approvals"]["sample"] == []


def test_overview_empty_scope_is_a_refusal(db, structure):
    """A principal with no granted warehouse/owner is refused, not shown the whole plant.

    The empty context is buildable (a verifier may legitimately produce one for a principal
    whose grants were all revoked) but it cannot be turned into a data scope: the refusal
    happens at query time, before any row is read.
    """
    from factoryflow.security import ScopeViolation
    from factoryflow.security.authorization import DataScope

    empty = build_authorization_context(
        principal=TrustedPrincipal(principal_id="nobody", principal_type=PrincipalType.USER),
        permissions={"stock.read"}, warehouse_ids=frozenset(), owner_ids=frozenset(),
        session_id="test-session",
    )
    with pytest.raises(ScopeViolation):
        DataScope.from_context(empty)


# ------------------------------------------------------------------ final close-out
def _second_owner(db, structure):
    from factoryflow.domain.masterdata import Owner

    owner = Owner(code="OW-SECOND-P61", name="Second owner")
    db.add(owner)
    db.flush()
    return owner


def _task_with_lines(db, structure, lines):
    from factoryflow.domain.task import TaskLine, WarehouseTask

    task = WarehouseTask(warehouse_id=structure.warehouse.id, kind="putaway",
                         state="created", task_no=f"T-{uuid4().hex[:16]}")
    db.add(task)
    db.flush()
    for index, (identity, source, target) in enumerate(lines, start=1):
        db.add(TaskLine(
            task_id=task.id, line_no=index, identity_id=identity.id,
            product_id=identity.product_id, uom=identity.uom, qty=Decimal("1"),
            from_location_id=source.id, suggested_location_id=target.id,
        ))
    db.commit()
    return task


def _overview(db, context, *, warehouse_id=None, owner_id=None):
    from factoryflow.security.authorization import DataScope

    return overview_service.overview(
        db,
        scope=DataScope.from_context(context),
        warehouse_id=warehouse_id,
        owner_id=owner_id,
        principal="alice",
        permissions={"stock.read"},
    )


def test_multi_owner_task_is_not_granted_from_one_line(db, structure):
    """Holding one line's owner is not permission for the whole task (mirrors authorize_task)."""
    other = _second_owner(db, structure)
    mine = _identity(db, structure)
    theirs = _identity(db, structure, sku_suffix="-O2", owner_id=other.id)
    mixed = _task_with_lines(db, structure, [
        (mine, structure.loc_a, structure.loc_b),
        (theirs, structure.loc_a, structure.loc_b),
    ])

    # A principal that only holds the first owner must not receive the mixed task at all.
    single = _context_for(structure, principal="alice", permissions=("stock.read",))
    payload = _overview(db, single, warehouse_id=structure.warehouse.id)
    assert mixed.task_no not in [row["task_no"] for row in payload["tasks"]["sample"]]
    assert payload["tasks"]["open"] == 0

    # A principal holding both owners does see it, once (no duplicate row from the join).
    both = _context_for(structure, principal="alice", permissions=("stock.read",),
                        owners=(structure.owner.id, other.id))
    payload = _overview(db, both, warehouse_id=structure.warehouse.id)
    assert [row["task_no"] for row in payload["tasks"]["sample"]] == [mixed.task_no]
    assert payload["tasks"]["open"] == 1

    # The page filter narrows a global principal's view; it never stands in for authority.
    glob = _context_for(structure, principal="alice", permissions=("stock.read",),
                        global_scope=True)
    payload = _overview(db, glob, warehouse_id=structure.warehouse.id,
                        owner_id=structure.owner.id)
    assert [row["task_no"] for row in payload["tasks"]["sample"]] == [mixed.task_no]


def test_task_without_lines_is_refused(db, structure):
    """`no evidence` is a refusal, never an implicit grant.

    A line's `identity_id` is NOT NULL in the schema, so "a line with no resolvable identity"
    cannot exist as a row; the service-level check stays as defence in depth, and what is
    testable here is the line-less task.
    """
    from factoryflow.domain.task import WarehouseTask

    db.add(WarehouseTask(warehouse_id=structure.warehouse.id, kind="putaway",
                         state="created", task_no="T-NO-LINES"))
    db.commit()

    payload = _overview(db, _context_for(structure, principal="alice",
                                         permissions=("stock.read",)),
                        warehouse_id=structure.warehouse.id)
    assert payload["tasks"]["open"] == 0


def test_cross_warehouse_transit_needs_both_ends_in_scope(db, structure):
    """The transit view follows the transfer contract: authority on both ends, filter on either."""
    from factoryflow.domain.task import TaskLine
    from factoryflow.domain.transfer import TaskTransit

    target_wh = Warehouse(code="WH-REMOTE-P61", name="Remote", site_id=structure.site.id)
    db.add(target_wh)
    db.flush()
    remote = Location(warehouse_id=target_wh.id, code="REMOTE-BIN", name="Remote bin",
                      kind="bulk")
    db.add(remote)
    db.flush()
    identity = _identity(db, structure)
    task = _task_with_lines(db, structure, [(identity, structure.loc_a, structure.loc_b)])
    line = db.scalars(select(TaskLine).where(TaskLine.task_id == task.id)).first()
    db.add(TaskTransit(task_line_id=line.id, identity_id=identity.id, qty=Decimal("2"),
                       quantity_source="FREE", from_location_id=structure.loc_a.id,
                       to_location_id=remote.id, state="PENDING"))
    db.commit()

    # Authority covers the source warehouse only: the cross-warehouse trip is not visible,
    # because `authorize_task` authorises every location the task touches.
    source_only = _context_for(structure, principal="alice", permissions=("stock.read",))
    payload = _overview(db, source_only, warehouse_id=structure.warehouse.id)
    assert payload["in_transit"]["open"] == 0

    # Authority covers both ends: the transit is visible from either end (the existing view
    # rule), and the page filter decides which end is being looked from.
    both_ends = _context_for(structure, principal="alice", permissions=("stock.read",),
                            warehouses=(structure.warehouse.id, target_wh.id))
    from_source = _overview(db, both_ends, warehouse_id=structure.warehouse.id)
    assert from_source["in_transit"]["open"] == 1
    from_target = _overview(db, both_ends, warehouse_id=target_wh.id)
    assert from_target["in_transit"]["open"] == 1
    assert not payload["in_transit"]["sample"]
    for view in (from_target, from_source):
        trip, = view["in_transit"]["sample"]
        assert (trip["from_location_code"], trip["to_location_code"]) == (structure.loc_a.code, remote.code)
        assert trip["uom"] == identity.uom and Decimal(trip["qty"]) == 2
    # A warehouse the caller does not hold at all is still refused, not answered with zero.
    with pytest.raises(ValidationError):
        _overview(db, source_only, warehouse_id=target_wh.id)


def test_protected_quantity_is_the_remaining_freeze_not_the_original_request(db, structure):
    """10 frozen, 4 released -> the workbench reports 6."""
    from factoryflow.services import freeze_service

    identity = _identity(db, structure)
    balance = db.scalar(select(StockBalance).where(StockBalance.identity_id == identity.id))
    balance.on_hand = Decimal("20")
    db.commit()
    frozen = freeze_service.create_freeze(
        db, identity_id=identity.id, location_id=balance.location_id, qty="10",
        reason_code="QUALITY_HOLD", responsible="alice")
    db.commit()

    context = _context_for(structure, principal="alice", permissions=("stock.read",))
    before = _overview(db, context, warehouse_id=structure.warehouse.id)
    assert {row["uom"]: Decimal(row["qty"]) for row in before["protected"]["by_uom"]} \
        == {"EA": Decimal("10")}

    freeze_service.release_freeze(db, hold_id=frozen["hold_id"] if "hold_id" in frozen
                                  else frozen["id"], qty="4")
    db.commit()

    after = _overview(db, context, warehouse_id=structure.warehouse.id)
    assert {row["uom"]: Decimal(row["qty"]) for row in after["protected"]["by_uom"]} \
        == {"EA": Decimal("6")}


# ------------------------------------------------------------------ close-out follow-ups
def test_finished_and_cancelled_tasks_are_not_open_work(db, structure):
    """A verified/cancelled task is history: it must not inflate any active-task tile."""
    from factoryflow.domain.task import TaskLine, WarehouseTask

    from datetime import datetime, timezone

    identity = _identity(db, structure)
    stamp = datetime.now(timezone.utc)
    # The fixture keeps the task-state invariants (I-B1/I-B2) true: a posted/closed task has
    # timestamps, a cancelled one has a reason and never posted anything.
    states = (
        ("created", "T-OPEN", {}),
        ("posted", "T-POSTED", {"confirmed_at": stamp, "posted_at": stamp}),
        ("cancelled", "T-CANCELLED", {"cancelled_at": stamp, "cancel_reason": "p00061 test",
                                      "cancelled_from_state": "created"}),
        ("closed", "T-CLOSED", {"confirmed_at": stamp, "posted_at": stamp, "closed_at": stamp}),
    )
    for state, task_no, extra in states:
        task = WarehouseTask(warehouse_id=structure.warehouse.id, kind="putaway",
                             state=state, task_no=task_no, **extra)
        db.add(task)
        db.flush()
        db.add(TaskLine(
            task_id=task.id, line_no=1, identity_id=identity.id,
            product_id=identity.product_id, uom=identity.uom, qty=Decimal("1"),
            from_location_id=structure.loc_a.id, suggested_location_id=structure.loc_b.id))
    db.commit()

    payload = _overview(db, _context_for(structure, principal="alice",
                                         permissions=("stock.read",)),
                        warehouse_id=structure.warehouse.id)
    assert payload["tasks"]["open"] == 1
    assert payload["tasks"]["by_kind"].get("putaway") == 1
    assert [row["task_no"] for row in payload["tasks"]["sample"]] == ["T-OPEN"]


def test_a_scoped_principal_needs_both_authority_dimensions(db, structure):
    """A missing dimension is a refusal, not "all owners" (or "all warehouses")."""
    from factoryflow.security import ScopeViolation
    from factoryflow.security.authorization import DataScope

    cases = (
        (frozenset({structure.warehouse.id}), frozenset()),      # warehouse only
        (frozenset(), frozenset({structure.owner.id})),          # owner only
    )
    for warehouses, owners in cases:
        context = build_authorization_context(
            principal=TrustedPrincipal(principal_id="alice", principal_type=PrincipalType.USER),
            permissions={"stock.read"},
            warehouse_ids=warehouses,
            owner_ids=owners,
            session_id="test-session",
        )
        scope = DataScope(warehouse_ids=context.warehouse_ids,
                          owner_ids=context.owner_ids,
                          is_global=context.global_scope)
        with pytest.raises(ScopeViolation):
            overview_service.overview(
                db, scope=scope,
                warehouse_id=structure.warehouse.id, owner_id=None,
                principal="alice", permissions={"stock.read"},
            )


def test_task_with_a_foreign_handling_unit_is_not_visible(db, structure):
    """HU authorisation is part of `authorize_task`, so it decides task visibility too."""
    from factoryflow.domain.hu import HandlingUnit, HuType
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.task import TaskLine

    other = Owner(code="OW-HU-P61", name="HU owner")
    db.add(other)
    db.flush()
    db.add(HuType(code="PALLET-P61", name="Pallet", mixing_policy="MIXED_PRODUCT"))
    db.flush()
    identity = _identity(db, structure)

    foreign_hu = HandlingUnit(code="HU-FOREIGN-P61", owner_id=other.id,
                              warehouse_id=structure.warehouse.id, hu_type="pallet",
                              hu_type_code="PALLET-P61", status="loaded")
    # Same warehouse, same product, but the HU belongs to somebody outside the authority.
    db.add(foreign_hu)
    db.flush()
    foreign_task = _task_with_lines(db, structure, [
        (identity, structure.loc_a, structure.loc_b)])
    line = db.scalars(select(TaskLine).where(TaskLine.task_id == foreign_task.id)).first()
    line.hu_id = foreign_hu.id
    db.commit()

    context = _context_for(structure, principal="alice", permissions=("stock.read",))
    payload = _overview(db, context, warehouse_id=structure.warehouse.id)
    assert foreign_task.task_no not in [row["task_no"] for row in payload["tasks"]["sample"]]
    assert payload["tasks"]["open"] == 0

    # The same task with a HU inside the authority is visible: HU checks narrow nothing else.
    own_hu = HandlingUnit(code="HU-OWN-P61", owner_id=structure.owner.id,
                          warehouse_id=structure.warehouse.id, hu_type="pallet",
                          hu_type_code="PALLET-P61", status="loaded")
    db.add(own_hu)
    db.flush()
    line.hu_id = own_hu.id
    db.commit()
    payload = _overview(db, context, warehouse_id=structure.warehouse.id)
    assert [row["task_no"] for row in payload["tasks"]["sample"]] == [foreign_task.task_no]
