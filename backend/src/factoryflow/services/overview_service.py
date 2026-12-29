"""Operations overview: real aggregates, computed in the database, inside the caller's scope.

The console needs counts ("how many receipts are waiting, how much is on the road, which tasks are
stuck"). Two rules decide whether those numbers can be trusted:

1. **Scope and page filter are two different predicates.** The *authority* predicate comes from the
   caller's grants and mirrors the service layer's object authorisation (`authorize_task`: the task's
   warehouse, **every** line's inventory-identity owner, and every source/target location warehouse
   must be inside the scope). The *page filter* (selected warehouse/owner) only narrows what is
   displayed; it can never stand in for authority. A task with lines for two owners is therefore
   invisible to a single-owner principal in full - holding one of its lines is not permission to see
   the other - while a global principal that filters by one owner still sees it, because its
   authority already covers both.
2. **Aggregates come from `SELECT`, samples come after filtering.** Loading every balance into Python
   to sum it would be both slow and a second source of truth; the sample rows are taken from the
   already-filtered query with a LIMIT, so "top 20" can never show something the caller may not see.

Nothing here writes, and nothing here caches: a refresh re-reads the facts.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import Receipt
from factoryflow.domain.masterdata import PositionMismatch
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
)
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.reservation import StockHold, StockHoldAllocation
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit
from factoryflow.errors import ValidationError
from factoryflow.security import ScopeViolation

SAMPLE = 20

#: Task states that are still work in progress (as opposed to history).
OPEN_TASK_STATES = ("created", "assigned", "in_progress", "confirmed",
                    "partially_posted", "paused", "exception")

#: Receipt states where goods are expected or being received.
OPEN_RECEIPT_STATES = ("expected", "arrived", "receiving", "variance_pending")

#: Outbound states where an order is still being worked on.
OPEN_OUTBOUND_STATES = ("draft", "open", "allocated", "partially_allocated",
                        "reserved", "picking", "picked", "staged")


def _allowed(scope, requested: int | None, authorised) -> list[int]:
    """The concrete ids a query may use: the request may narrow, never widen.

    A global principal holds no explicit id list, so `requested` alone decides; a scoped
    principal must intersect with what it actually holds.
    """
    if scope.is_global:
        return [requested] if requested is not None else sorted(authorised)
    if requested is not None:
        if requested not in authorised:
            # Refuse, do not silently return an empty page: an empty page looks like a real
            # answer ("nothing here"), which would let a caller probe ids it may not see.
            raise ValidationError("所选仓库/货主不在你的授权范围内")
        return [requested]
    return sorted(authorised)


def _in_scope_warehouses(scope, column):
    """Authority predicate: this warehouse column must be inside the granted warehouses."""
    if scope.is_global:
        return None
    return column.in_(sorted(scope.warehouse_ids) or [-1])


def _lines_with_unprovable_owner(owners: list[int]):
    """Lines whose owner cannot be proven inside the authority (NULL identity included)."""
    return select(TaskLine.id).where(
        TaskLine.task_id == WarehouseTask.id,
        or_(
            TaskLine.identity_id.is_(None),
            TaskLine.identity_id.in_(
                select(InventoryIdentity.id).where(InventoryIdentity.owner_id.not_in(owners))
            ),
        ),
    )


def _lines_outside_warehouses(warehouses: list[int]):
    """Lines whose source or (either) target location sits outside the authority."""
    return (
        select(TaskLine.id)
        .where(
            TaskLine.task_id == WarehouseTask.id,
            or_(
                TaskLine.from_location_id.in_(
                    select(Location.id).where(Location.warehouse_id.not_in(warehouses))
                ),
                TaskLine.suggested_location_id.in_(
                    select(Location.id).where(Location.warehouse_id.not_in(warehouses))
                ),
                TaskLine.actual_to_location_id.in_(
                    select(Location.id).where(Location.warehouse_id.not_in(warehouses))
                ),
            ),
        )
    )


def _lines_with_unauthorised_hu(warehouses: list[int], owners: list[int]):
    """Lines whose handling unit is outside the authority (mirrors `authorize_hu`).

    `authorize_hu` skips an empty reference (loose stock) but otherwise requires the HU to exist,
    to sit inside the caller's warehouses, to belong to a caller's owner, and to agree with the
    line's identity owner and the task's warehouse. A reference that does not resolve is refused:
    "missing" is no evidence, not permission.
    """
    return (
        select(TaskLine.id)
        .where(
            TaskLine.task_id == WarehouseTask.id,
            TaskLine.hu_id.is_not(None),
            or_(
                # The HU must exist (a dangling reference is unprovable).
                ~TaskLine.hu_id.in_(select(HandlingUnit.id)),
                # ... and be inside the authority on both dimensions.
                TaskLine.hu_id.in_(
                    select(HandlingUnit.id).where(HandlingUnit.owner_id.not_in(owners))
                ),
                TaskLine.hu_id.in_(
                    select(HandlingUnit.id).where(
                        HandlingUnit.warehouse_id.not_in(warehouses))
                ),
                # ... and agree with the line's own identity owner and the task's warehouse.
                TaskLine.hu_id.in_(
                    select(HandlingUnit.id).join(
                        InventoryIdentity, InventoryIdentity.id == TaskLine.identity_id
                    ).where(HandlingUnit.owner_id != InventoryIdentity.owner_id)
                ),
                TaskLine.hu_id.in_(
                    select(HandlingUnit.id)
                    .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
                    .where(HandlingUnit.warehouse_id != WarehouseTask.warehouse_id)
                ),
            ),
        )
    )


def _task_authority(scope):
    """The SQL form of `authorize_task`: authorise through **all** referenced objects.

    A task is visible only when its own warehouse, every line's inventory identity owner, every
    location the lines touch **and every handling unit they reference** are inside the authority.
    `TaskLine.identity_id IS NULL` is treated as unprovable and denied, exactly like the service
    layer's "no evidence is not no restriction".
    """
    predicates = []
    if not scope.is_global:
        warehouses = sorted(scope.warehouse_ids)
        predicates.append(WarehouseTask.warehouse_id.in_(warehouses or [-1]))
        predicates.append(~_lines_outside_warehouses(warehouses or [-1]).exists())
        owners = sorted(scope.owner_ids)
        predicates.append(~_lines_with_unprovable_owner(owners or [-1]).exists())
        # HU authorisation is part of `authorize_task`, so it is part of what makes a task
        # visible. It never widens: an empty `hu_id` is skipped by the predicate itself.
        predicates.append(~_lines_with_unauthorised_hu(
            warehouses or [-1], owners or [-1]).exists())
    # A task without lines has no evidence either - refuse rather than assume.
    predicates.append(
        select(TaskLine.id).where(TaskLine.task_id == WarehouseTask.id).exists())
    return predicates


def _approval_visibility(session, *, principal: str, permissions: set[str], scope,
                         warehouses: list[int], owners: list[int]):
    """Use the same participant and independent reviewer visibility as the inbox."""
    from factoryflow.approvals import ApprovalRequest as ApprovalRow, IDENTITY_REVIEW
    from factoryflow.approvals.authorization import visible_to

    predicates = [visible_to(ApprovalRow, principal, permissions)]
    from sqlalchemy.dialects.postgresql import JSONB
    from factoryflow.approvals.authorization import task_visibility

    for field, single, allowed in ((ApprovalRow.warehouse_ids, ApprovalRow.warehouse_id, warehouses),
                                   (ApprovalRow.owner_ids, ApprovalRow.owner_id, owners)):
        if scope.is_global and not allowed:
            continue
        proof = field.cast(JSONB)
        predicates.append(or_(
            and_(func.jsonb_typeof(proof) == "array", proof != [], proof.contained_by(allowed)),
            and_(or_(field.is_(None), func.jsonb_typeof(proof) == "null"), single.in_(allowed))))
    predicates.append(task_visibility(ApprovalRow, scope, warehouses[0] if len(warehouses) == 1 else None))
    return ApprovalRow, and_(ApprovalRow.capability_id != IDENTITY_REVIEW, *predicates)


def overview(session: Session, *, scope, warehouse_id: int | None = None,
             owner_id: int | None = None, limit: int = SAMPLE,
             principal: str = "", permissions: set[str] | None = None) -> dict[str, Any]:
    """Counts and samples for the console's front page."""
    sample = max(1, min(int(limit), SAMPLE))
    permissions = set(permissions or ())
    if not scope.is_global and not (scope.warehouse_ids and scope.owner_ids):
        # Fail-closed on **either** dimension: a scoped principal needs both a warehouse and an
        # owner authority for the workbench to mean anything. Treating a missing dimension as
        # "all" would serve every warehouse (or every owner) to a principal that was granted
        # neither, so an incomplete scope is a refusal.
        raise ScopeViolation(
            "a scoped overview needs both warehouse and owner authority")
    warehouses = _allowed(scope, warehouse_id, scope.warehouse_ids)
    owners = _allowed(scope, owner_id, scope.owner_ids)
    # ---------------------------------------------------------------- stock
    stock_filters = [StockBalance.on_hand > 0]
    if warehouses:
        stock_filters.append(StockBalance.warehouse_id.in_(warehouses))
    if owners:
        stock_filters.append(InventoryIdentity.owner_id.in_(owners))
    stock_join = (select(StockBalance, Location, InventoryIdentity, Product)
                  .join(Location, Location.id == StockBalance.location_id)
                  .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
                  .join(Product, Product.id == StockBalance.product_id)
                  .where(*stock_filters))

    identities = session.scalar(
        select(func.count(func.distinct(StockBalance.identity_id)))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(*stock_filters)) or 0
    locations = session.scalar(
        select(func.count(func.distinct(StockBalance.location_id)))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(*stock_filters)) or 0
    by_uom_rows = session.execute(
        select(StockBalance.uom,
               func.count(func.distinct(StockBalance.identity_id)),
               func.sum(StockBalance.on_hand))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(*stock_filters)
        .group_by(StockBalance.uom)).all()
    stock_rows = session.execute(
        stock_join.order_by(StockBalance.updated_at.desc(), StockBalance.id.desc()).limit(sample)
    ).all()

    # ---------------------------------------------------------------- tasks
    # Two predicate families, kept apart on purpose (see the module docstring):
    #   authority - what the caller may see at all, mirroring `authorize_task`;
    #   filter    - what the page asked for (selected warehouse/owner), which only narrows.
    authority = _task_authority(scope)
    # Only work still in progress: a finished or cancelled task is history, not a pending task,
    # and counting it would overstate every "open"/"putaway"/"pick"/"exception" tile.
    task_filter = [WarehouseTask.state.in_(OPEN_TASK_STATES), *authority]
    if warehouses and not scope.is_global:
        # The selected warehouse is a display filter on the task's own warehouse; the authority
        # predicate above already checked every location the lines touch.
        task_filter.append(WarehouseTask.warehouse_id.in_(warehouses))
    elif warehouses and scope.is_global:
        task_filter.append(WarehouseTask.warehouse_id.in_(warehouses))
    if owners:
        # Display filter: show tasks that move this owner's stock. It is *not* the authority
        # rule - a multi-owner task stays hidden from a principal that only holds one owner.
        task_filter.append(
            select(TaskLine.id)
            .where(
                TaskLine.task_id == WarehouseTask.id,
                TaskLine.identity_id.in_(
                    select(InventoryIdentity.id).where(InventoryIdentity.owner_id.in_(owners))
                ),
            )
            .exists())
    open_tasks = session.scalar(
        select(func.count()).select_from(WarehouseTask).where(*task_filter)) or 0
    kind_rows = session.execute(
        select(WarehouseTask.kind, func.count())
        .select_from(WarehouseTask)
        .where(*task_filter)
        .group_by(WarehouseTask.kind)).all()
    by_kind = {kind: int(count) for kind, count in kind_rows}
    stalled = session.scalar(
        select(func.count()).select_from(WarehouseTask)
        .where(*task_filter, WarehouseTask.state.in_(("exception", "paused")))) or 0
    # No join, therefore no duplicate task row: ordering + LIMIT apply to tasks themselves.
    task_rows = session.scalars(
        select(WarehouseTask).where(*task_filter)
        .order_by(WarehouseTask.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- receipts
    receipt_filters = [Receipt.state.in_(OPEN_RECEIPT_STATES)]
    if warehouses:
        receipt_filters.append(Receipt.warehouse_id.in_(warehouses))
    if owners:
        receipt_filters.append(Receipt.owner_id.in_(owners))
    receipts_open = session.scalar(
        select(func.count()).select_from(Receipt).where(*receipt_filters)) or 0
    receipts = session.scalars(
        select(Receipt).where(*receipt_filters).order_by(Receipt.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- outbound
    outbound_filters = [OutboundOrder.state.in_(OPEN_OUTBOUND_STATES)]
    if warehouses:
        outbound_filters.append(OutboundOrder.warehouse_id.in_(warehouses))
    if owners:
        outbound_filters.append(OutboundOrder.owner_id.in_(owners))
    outbound_open = session.scalar(
        select(func.count()).select_from(OutboundOrder).where(*outbound_filters)) or 0
    outbound = session.scalars(
        select(OutboundOrder).where(*outbound_filters).order_by(
            OutboundOrder.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- in transit
    # Cross-warehouse contract (as implemented by `transfer_service.list_transits`): both ends
    # must be inside the caller's authority, because `authorize_task` authorises every location a
    # task touches. The page filter is the *existing* transit view rule - the goods are shown
    # from either end - and it never widens the authority set.
    transit_authority = [TaskTransit.state.in_(("PENDING", "LOST"))]
    if not scope.is_global:
        for column in (TaskTransit.from_location_id, TaskTransit.to_location_id):
            transit_authority.append(column.in_(
                select(Location.id).where(
                    Location.warehouse_id.in_(sorted(scope.warehouse_ids) or [-1]))))
    transit_filter = list(transit_authority)
    if warehouses:
        transit_filter.append(or_(
            TaskTransit.from_location_id.in_(
                select(Location.id).where(Location.warehouse_id.in_(warehouses))),
            TaskTransit.to_location_id.in_(
                select(Location.id).where(Location.warehouse_id.in_(warehouses))),
        ))
    if owners:
        transit_filter.append(TaskTransit.identity_id.in_(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id.in_(owners))))
    transit_count = session.scalar(
        select(func.count()).select_from(TaskTransit).where(*transit_filter)) or 0
    transits = session.execute(
        select(TaskTransit, TaskLine, WarehouseTask,
               select(Location.code).where(Location.id == TaskTransit.from_location_id).scalar_subquery(),
               select(Location.code).where(Location.id == TaskTransit.to_location_id).scalar_subquery(),
               select(InventoryIdentity.uom).where(InventoryIdentity.id == TaskTransit.identity_id).scalar_subquery())
        .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
        .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
        .where(*transit_filter).order_by(TaskTransit.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- discrepancies
    mismatch_filters = [PositionMismatch.state.in_(("open", "verified"))]
    if warehouses:
        mismatch_filters.append(PositionMismatch.warehouse_id.in_(warehouses))
    if owners:
        mismatch_filters.append(PositionMismatch.owner_id.in_(owners))
    mismatches_count = session.scalar(
        select(func.count()).select_from(PositionMismatch).where(*mismatch_filters)) or 0
    mismatches = session.scalars(
        select(PositionMismatch).where(*mismatch_filters).order_by(
            PositionMismatch.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- approvals
    approval_row, approval_predicate = _approval_visibility(
        session, principal=principal, permissions=permissions, scope=scope,
        warehouses=warehouses, owners=owners)
    pending_filters = [approval_row.status == "requested", approval_predicate]
    approvals_pending = session.scalar(
        select(func.count()).select_from(approval_row).where(*pending_filters)) or 0
    approvals = session.scalars(
        select(approval_row).where(*pending_filters).order_by(
            approval_row.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- protected
    # "Protected" is the quantity frozen *right now*, not the quantity somebody once asked
    # for: the materialised slices (`StockHoldAllocation`) are the truth, and a partial
    # release shrinks them. Summing `StockHold.qty` would keep reporting the original request
    # after 4 of 10 pieces were released.
    hold_filters = [StockHold.state != "released"]
    if owners:
        hold_filters.append(StockHoldAllocation.identity_id.in_(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id.in_(owners))))
    if warehouses:
        hold_filters.append(StockHoldAllocation.location_id.in_(
            select(Location.id).where(Location.warehouse_id.in_(warehouses))))
    # Grouped per unit of measure: adding 5 EA to 5 KG would be a number that means nothing.
    hold_rows = session.execute(
        select(StockHold.uom, func.sum(StockHoldAllocation.qty))
        .join(StockHoldAllocation, StockHoldAllocation.hold_id == StockHold.id)
        .where(*hold_filters)
        .group_by(StockHold.uom)).all()
    protected_by_uom = [{"uom": uom, "qty": str(qty or 0)} for uom, qty in hold_rows]

    return {
        "warehouse_id": warehouse_id, "owner_id": owner_id,
        "stock": {
            "identities": int(identities),
            "locations": int(locations),
            "units": sorted({row[0] for row in by_uom_rows}),
            "by_uom": [{"uom": uom, "identities": int(count), "on_hand": str(total or 0)}
                       for uom, count, total in by_uom_rows],
            "sample": [
                {"identity_id": identity.id, "product_id": product.id, "sku": product.sku,
                 "product_name": product.name, "location_id": location.id,
                 "location_code": location.code, "warehouse_id": location.warehouse_id,
                 "owner_id": identity.owner_id, "uom": balance.uom,
                 "on_hand": str(balance.on_hand), "reserved": str(balance.reserved),
                 "held": str(balance.held),
                 "quality_status": identity.quality_status}
                for balance, location, identity, product in stock_rows
            ],
        },
        "receipts": {
            "open": int(receipts_open),
            "sample": [{"receipt_id": row.id, "receipt_no": row.receipt_no,
                        "state": row.state, "warehouse_id": row.warehouse_id,
                        "owner_id": row.owner_id} for row in receipts],
        },
        "tasks": {
            "open": int(open_tasks),
            "by_kind": by_kind,
            "putaway": by_kind.get("putaway", 0),
            "pick": by_kind.get("pick", 0),
            "transfer": by_kind.get("transfer", 0),
            "exception": int(stalled),
            "sample": [{"task_id": row.id, "task_no": row.task_no, "kind": row.kind,
                        "state": row.state, "warehouse_id": row.warehouse_id,
                        "assigned_to": row.assigned_to} for row in task_rows],
        },
        "outbound": {
            "open": int(outbound_open),
            "sample": [{"order_id": row.id, "order_no": row.order_no, "state": row.state,
                        "warehouse_id": row.warehouse_id, "owner_id": row.owner_id}
                       for row in outbound],
        },
        "in_transit": {
            "open": int(transit_count),
            "sample": [{"transit_id": transit.id, "task_id": task.id,
                        "task_no": task.task_no, "qty": str(transit.qty),
                        "state": transit.state, "uom": unit,
                        "from_location_code": source_code, "to_location_code": destination_code,
                        "from_location_id": transit.from_location_id,
                        "to_location_id": transit.to_location_id,
                        "started_at": None if transit.started_at is None
                        else transit.started_at.isoformat()}
                       for transit, line, task, source_code, destination_code, unit in transits],
        },
        "exceptions": {
            "position_mismatches": int(mismatches_count),
            "stalled_tasks": int(stalled),
            "sample": [{"id": row.id, "kind": row.kind, "state": row.state,
                        "hu_id": row.hu_id, "identity_id": row.identity_id,
                        "warehouse_id": row.warehouse_id, "owner_id": row.owner_id}
                       for row in mismatches],
        },
        "approvals": {
            "pending": int(approvals_pending),
            "sample": [{"approval_id": row.approval_id,
                        "capability_id": row.capability_id,
                        "requested_by": row.requested_by,
                        "requested_at": None if row.requested_at is None
                        else row.requested_at.isoformat()}
                       for row in approvals],
        },
        "protected": {
            "by_uom": protected_by_uom,
            "total": " | ".join(f"{item['qty']} {item['uom']}" for item in protected_by_uom),
        },
    }
