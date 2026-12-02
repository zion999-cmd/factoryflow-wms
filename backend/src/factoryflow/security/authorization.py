"""Object authorisation and database scoping (RP-01 W3).

Two different questions, kept apart on purpose:

* **Action permission** - may this principal perform this kind of operation?  -> :func:`require_action`
* **Business scope** + **object authorisation** - is this *specific* object, and
  every object it references, inside the principal's warehouses and owners?  -> :func:`authorize_object(s)`

And one rule that must hold for reads: the restriction is applied **by the database**
(:class:`DataScope` predicates), never by removing rows after fetching everything.

Fail-closed defaults: an object type with no registered ownership rule is refused,
not waved through, and an empty scope is a refusal rather than "unrestricted".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.orm import Session

from factoryflow.security import (
    AuthorizationContext,
    PermissionDenied,
    ScopeViolation,
    Unauthenticated,
)


# ---------------------------------------------------------------------------
# action permissions
# ---------------------------------------------------------------------------
def require_action(context: AuthorizationContext | None, action: str) -> AuthorizationContext:
    """Assert the principal holds the permission for this action."""
    if context is None:
        raise Unauthenticated("no verified principal")
    context.require_permissions({action})
    return context


def require_warehouse_scope(context: AuthorizationContext | None, warehouse_id: int) -> None:
    if context is None:
        raise Unauthenticated("no verified principal")
    context.narrow_warehouses({int(warehouse_id)})


def require_owner_scope(context: AuthorizationContext | None, owner_id: int) -> None:
    if context is None:
        raise Unauthenticated("no verified principal")
    context.narrow_owners({int(owner_id)})


# ---------------------------------------------------------------------------
# data scope: bandwidth expressed as SQL predicates
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class DataScope:
    """The slice of data a principal may see, as SQL predicates."""

    warehouse_ids: frozenset[int]
    owner_ids: frozenset[int]
    is_global: bool = False

    @classmethod
    def from_context(cls, context: AuthorizationContext | None) -> "DataScope":
        if context is None:
            raise Unauthenticated("no verified principal")
        return cls(
            warehouse_ids=context.warehouse_ids,
            owner_ids=context.owner_ids,
            is_global=context.global_scope,
        )

    @classmethod
    def unrestricted_for(cls) -> "DataScope":
        """Explicit global scope. Only constructed where a `*.global` grant exists."""
        return cls(warehouse_ids=frozenset(), owner_ids=frozenset(), is_global=True)

    def __post_init__(self) -> None:
        if not self.is_global and not self.warehouse_ids and not self.owner_ids:
            raise ScopeViolation("empty data scope is a refusal, not 'unrestricted'")

    # -- per-model predicates -------------------------------------------
    def predicates(self, model: type) -> list[ColumnElement[bool]]:
        """SQL predicates restricting `model` to this scope, or a refusal."""
        registry = _predicates()
        builder = registry.get(model)
        if builder is None:
            raise ScopeViolation(f"{model.__name__} has no registered scope rule")
        return builder(self)

    def apply(self, stmt, model: type):
        return stmt.where(*self.predicates(model))

    # -- per-object assertions ------------------------------------------
    def assert_warehouse(self, warehouse_id: int | None) -> None:
        if warehouse_id is None or self.is_global:
            return
        if int(warehouse_id) not in self.warehouse_ids:
            raise ScopeViolation("warehouse outside the authorised scope")

    def assert_owner(self, owner_id: int | None) -> None:
        if owner_id is None or self.is_global:
            return
        if int(owner_id) not in self.owner_ids:
            raise ScopeViolation("owner outside the authorised scope")


# ---------------------------------------------------------------------------
# SQL predicate registry (one place that knows how each model is owned)
# ---------------------------------------------------------------------------
def _in(values: frozenset[int]):
    return list(values)


def _require_stock_scope(scope: DataScope, what: str) -> None:
    """Stock reads need **both** dimensions (W3-F01).

    Warehouse-only would read every owner's stock in that warehouse, and
    owner-only would read that owner's stock everywhere. Neither is a valid
    authorisation for inventory data, so both must be present.
    """
    if scope.is_global:
        return
    if not scope.warehouse_ids or not scope.owner_ids:
        raise ScopeViolation(f"{what} requires both a warehouse and an owner scope")


def _stock_balance_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.models import InventoryIdentity, StockBalance

    if scope.is_global:
        return []
    _require_stock_scope(scope, "stock balance queries")
    return [
        StockBalance.warehouse_id.in_(_in(scope.warehouse_ids)),
        StockBalance.identity_id.in_(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id.in_(_in(scope.owner_ids))
            )
        ),
    ]


def _identity_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.models import InventoryIdentity

    if scope.is_global:
        return []
    if not scope.owner_ids:
        raise ScopeViolation("identity queries need an owner scope")
    return [InventoryIdentity.owner_id.in_(_in(scope.owner_ids))]


def _location_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.models import Location

    if scope.is_global:
        return []
    if not scope.warehouse_ids:
        raise ScopeViolation("location queries need a warehouse scope")
    return [Location.warehouse_id.in_(_in(scope.warehouse_ids))]


def _hu_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.hu import HandlingUnit

    if scope.is_global:
        return []
    out: list[ColumnElement[bool]] = []
    if scope.warehouse_ids:
        out.append(HandlingUnit.warehouse_id.in_(_in(scope.warehouse_ids)))
    else:
        raise ScopeViolation("handling-unit queries need a warehouse scope")
    if scope.owner_ids:
        out.append(HandlingUnit.owner_id.in_(_in(scope.owner_ids)))
    else:
        raise ScopeViolation("handling-unit queries need an owner scope")
    return out


def _ledger_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.models import StockLedger

    if scope.is_global:
        return []
    _require_stock_scope(scope, "ledger queries")
    return [
        StockLedger.warehouse_id.in_(_in(scope.warehouse_ids)),
        StockLedger.owner_id.in_(_in(scope.owner_ids)),
    ]


def _task_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    """Task visibility mirrors :func:`authorize_task`, expressed in SQL (W4-1A.1).

    A task is visible only when all of the following hold, evaluated by the database:

    * its warehouse is in scope;
    * it has at least one line;
    * every line resolves a real inventory identity whose owner is in scope;
    * every existing source / suggested / actual location resolves and is in scope;
    * every non-empty HU reference resolves, belongs to the line's owner and sits in
      an authorised warehouse.

    Anything unprovable (no lines, dangling identity or location) is invisible, which
    is the same fail-closed rule ``authorize_task`` applies.
    """
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.task import TaskLine, WarehouseTask

    if scope.is_global:
        return []
    if not scope.warehouse_ids:
        raise ScopeViolation("task queries need a warehouse scope")
    if not scope.owner_ids:
        raise ScopeViolation("task queries need an owner scope")

    lines_of_task = (
        select(TaskLine.id).where(TaskLine.task_id == WarehouseTask.id).correlate(WarehouseTask)
    )
    has_line = lines_of_task.exists()

    def _identity_ok(line_alias=TaskLine):
        return (
            select(InventoryIdentity.id)
            .where(
                InventoryIdentity.id == line_alias.identity_id,
                InventoryIdentity.owner_id.in_(_in(scope.owner_ids)),
            )
            .correlate(line_alias)
            .exists()
        )

    def _location_ok(column):
        return (
            select(Location.id)
            .where(
                Location.id == column,
                Location.warehouse_id.in_(_in(scope.warehouse_ids)),
            )
            .correlate(TaskLine)
            .exists()
        )

    def _hu_ok():
        """HU exists, is in the task's own warehouse, is in scope, and agrees with the
        line identity's owner (RP-01 W4-1A.2 R01)."""
        identity_owner_matches = (
            select(InventoryIdentity.id)
            .where(
                InventoryIdentity.id == TaskLine.identity_id,
                InventoryIdentity.owner_id == HandlingUnit.owner_id,
            )
            .correlate(TaskLine, HandlingUnit)
            .exists()
        )
        return (
            select(HandlingUnit.id)
            .where(
                HandlingUnit.id == TaskLine.hu_id,
                # The task's warehouse, not merely some authorised warehouse.
                HandlingUnit.warehouse_id == WarehouseTask.warehouse_id,
                HandlingUnit.warehouse_id.in_(_in(scope.warehouse_ids)),
                HandlingUnit.owner_id.in_(_in(scope.owner_ids)),
                identity_owner_matches,
            )
            .correlate(TaskLine, WarehouseTask)
            .exists()
        )

    # A line is "bad" when any reference is dangling or outside the authorisation.
    bad_line = (
        select(TaskLine.id)
        .where(
            TaskLine.task_id == WarehouseTask.id,
            or_(
                TaskLine.identity_id.is_(None),
                ~_identity_ok(),
                ~_location_ok(TaskLine.from_location_id),
                and_(
                    TaskLine.suggested_location_id.is_not(None),
                    ~_location_ok(TaskLine.suggested_location_id),
                ),
                and_(
                    TaskLine.actual_to_location_id.is_not(None),
                    ~_location_ok(TaskLine.actual_to_location_id),
                ),
                and_(TaskLine.hu_id.is_not(None), ~_hu_ok()),
            ),
        )
        .correlate(WarehouseTask)
    )

    return [
        WarehouseTask.warehouse_id.in_(_in(scope.warehouse_ids)),
        has_line,
        ~bad_line.exists(),
    ]


def _document_predicates(warehouse_col, owner_col):
    def build(scope: DataScope) -> list[ColumnElement[bool]]:
        if scope.is_global:
            return []
        out: list[ColumnElement[bool]] = []
        if not scope.warehouse_ids:
            raise ScopeViolation("document queries need a warehouse scope")
        out.append(warehouse_col.in_(_in(scope.warehouse_ids)))
        if not scope.owner_ids:
            raise ScopeViolation("document queries need an owner scope")
        out.append(owner_col.in_(_in(scope.owner_ids)))
        return out

    return build


def _inbound_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.inbound import InboundOrder

    return _document_predicates(InboundOrder.warehouse_id, InboundOrder.owner_id)(scope)


def _receipt_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.inbound import Receipt

    return _document_predicates(Receipt.warehouse_id, Receipt.owner_id)(scope)


def _outbound_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.outbound import OutboundOrder

    return _document_predicates(OutboundOrder.warehouse_id, OutboundOrder.owner_id)(scope)


def _putaway_demand_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    """Pending demand is owned through its inventory identity (W4-1A)."""
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.domain.models import InventoryIdentity

    if scope.is_global:
        return []
    _require_stock_scope(scope, "putaway demand queries")
    return [
        PutawayDemand.warehouse_id.in_(_in(scope.warehouse_ids)),
        PutawayDemand.identity_id.in_(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id.in_(_in(scope.owner_ids))
            )
        ),
    ]


def _receipt_variance_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    """A variance is owned through its receipt document."""
    from factoryflow.domain.inbound import Receipt, ReceiptVariance

    if scope.is_global:
        return []
    if not scope.warehouse_ids or not scope.owner_ids:
        raise ScopeViolation("variance queries require both a warehouse and an owner scope")
    return [
        ReceiptVariance.receipt_id.in_(
            select(Receipt.id).where(
                Receipt.warehouse_id.in_(_in(scope.warehouse_ids)),
                Receipt.owner_id.in_(_in(scope.owner_ids)),
            )
        )
    ]


def _return_order_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.returns import ReturnOrder

    return _document_predicates(ReturnOrder.warehouse_id, ReturnOrder.owner_id)(scope)


def _reverse_document_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.returns import ReverseDocument, ReverseLine

    if scope.is_global:
        return []
    _require_stock_scope(scope, "reverse document queries")
    # A document is visible only if *every* line identity is in the owner scope:
    # a mixed-owner document must not leak as a partial view.
    foreign = select(ReverseLine.id).where(
        ReverseLine.document_id == ReverseDocument.id,
        ReverseLine.identity_id.in_(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id.notin_(_in(scope.owner_ids))
            )
        ),
    )
    return [
        ReverseDocument.warehouse_id.in_(_in(scope.warehouse_ids)),
        ~foreign.exists(),
    ]


def _build_registry() -> dict[type, Callable[[DataScope], list[ColumnElement[bool]]]]:
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.inbound import InboundOrder, Receipt
    from factoryflow.domain.models import InventoryIdentity, Location, StockBalance, StockLedger
    from factoryflow.domain.outbound import OutboundOrder
    from factoryflow.domain.inbound import PutawayDemand, ReceiptVariance
    from factoryflow.domain.returns import ReturnOrder, ReverseDocument
    from factoryflow.domain.task import WarehouseTask

    return {
        PutawayDemand: _putaway_demand_predicates,
        ReceiptVariance: _receipt_variance_predicates,
        ReturnOrder: _return_order_predicates,
        ReverseDocument: _reverse_document_predicates,
        StockBalance: _stock_balance_predicates,
        InventoryIdentity: _identity_predicates,
        Location: _location_predicates,
        StockLedger: _ledger_predicates,
        HandlingUnit: _hu_predicates,
        WarehouseTask: _task_predicates,
        InboundOrder: _inbound_predicates,
        Receipt: _receipt_predicates,
        OutboundOrder: _outbound_predicates,
    }


_PREDICATES: dict[type, Callable[[DataScope], list[ColumnElement[bool]]]] = {}


def _predicates() -> dict[type, Callable[[DataScope], list[ColumnElement[bool]]]]:
    """Built on first use: the domain modules import this package lazily."""
    if not _PREDICATES:
        _PREDICATES.update(_build_registry())
    return _PREDICATES


# ---------------------------------------------------------------------------
# object authorisation
# ---------------------------------------------------------------------------
def _owner_of_identity(session: Session, identity_id: int | None) -> int | None:
    from factoryflow.domain.models import InventoryIdentity

    if identity_id is None:
        return None
    return session.execute(
        select(InventoryIdentity.owner_id).where(InventoryIdentity.id == identity_id)
    ).scalar_one_or_none()


def _object_ownership(session: Session, obj: Any) -> tuple[int | None, int | None]:
    """(warehouse_id, owner_id) for a business object; KeyError if unregistered."""
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.inbound import InboundOrder, Receipt, ReceiptLine
    from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
    from factoryflow.domain.outbound import OutboundOrder
    from factoryflow.domain.task import TaskLine, WarehouseTask

    if isinstance(obj, StockBalance):
        return obj.warehouse_id, _owner_of_identity(session, obj.identity_id)
    if isinstance(obj, InventoryIdentity):
        return None, obj.owner_id
    if isinstance(obj, Location):
        return obj.warehouse_id, None
    if isinstance(obj, HandlingUnit):
        return obj.warehouse_id, obj.owner_id
    if isinstance(obj, (InboundOrder, Receipt)):
        return obj.warehouse_id, obj.owner_id
    if isinstance(obj, ReceiptLine):
        parent = obj.receipt
        return parent.warehouse_id, parent.owner_id
    if isinstance(obj, OutboundOrder):
        return obj.warehouse_id, obj.owner_id
    if isinstance(obj, WarehouseTask):
        # A task's owner is not inferable from one line: use authorize_task().
        raise KeyError("WarehouseTask requires authorize_task()")
    if isinstance(obj, TaskLine):
        return None, _owner_of_identity(session, obj.identity_id)
    raise KeyError(type(obj).__name__)


def _task_lines(session: Session, task_id: int | None):
    from factoryflow.domain.task import TaskLine

    if task_id is None:
        return []
    return list(
        session.execute(select(TaskLine).where(TaskLine.task_id == task_id)).scalars()
    )


def authorize_hu(
    session: Session,
    scope: DataScope,
    *,
    hu_id: int | None,
    expected_owner: int | None = None,
    expected_warehouse: int | None = None,
) -> None:
    """Authorise a HU reference and its consistency with its row (W3-R02).

    An empty reference is legitimate loose stock and is skipped. A present
    reference must exist, be inside the caller's scope, and agree with the
    identity's owner and the business object's warehouse - otherwise the caller
    would be moving a HU that belongs to someone else.
    """
    from factoryflow.domain.hu import HandlingUnit

    if hu_id is None:
        return
    hu = session.get(HandlingUnit, hu_id)
    if hu is None:
        raise ScopeViolation("handling unit does not exist")
    scope.assert_owner(hu.owner_id)
    scope.assert_warehouse(hu.warehouse_id)
    if expected_owner is not None and hu.owner_id != expected_owner:
        raise ScopeViolation("handling unit owner disagrees with the row identity")
    if expected_warehouse is not None and hu.warehouse_id != expected_warehouse:
        raise ScopeViolation("handling unit is not in the business object's warehouse")


def authorize_task(session: Session, scope: DataScope, task) -> None:
    """Authorise a task through **every** object its lines reference (W3-F03).

    Not a sample of the task: all lines, all identities' owners, all source and
    already-determined target locations and all handling units take part. An
    empty task or a line without a resolvable identity is refused - `None` here
    means "no evidence", not "no restriction".
    """
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity, Location

    scope.assert_warehouse(task.warehouse_id)
    lines = _task_lines(session, task.id)
    if not lines:
        raise ScopeViolation("task has no lines: owner cannot be established")

    for line in lines:
        identity = (
            session.get(InventoryIdentity, line.identity_id)
            if line.identity_id is not None
            else None
        )
        if identity is None:
            raise ScopeViolation("task line has no resolvable inventory identity")
        scope.assert_owner(identity.owner_id)

        source = session.get(Location, line.from_location_id)
        if source is None:
            raise ScopeViolation("task line source location does not exist")
        scope.assert_warehouse(source.warehouse_id)

        # Both target references are authorised independently: `actual or
        # suggested` would let a foreign suggestion ride along unchecked (W3-R01).
        # Which one the task service actually uses stays the service's decision.
        for target_id, label in (
            (line.actual_to_location_id, "actual target"),
            (line.suggested_location_id, "suggested target"),
        ):
            if target_id is None:
                continue
            target = session.get(Location, target_id)
            if target is None:
                raise ScopeViolation(f"task line {label} location does not exist")
            scope.assert_warehouse(target.warehouse_id)

        authorize_hu(
            session,
            scope,
            hu_id=line.hu_id,
            expected_owner=identity.owner_id,
            expected_warehouse=task.warehouse_id,
        )


def authorize_transfer_order(session: Session, scope: DataScope, order) -> None:
    """Authorise a transfer order through its real fields and lines (W3-F04)."""
    from factoryflow.domain.models import InventoryIdentity, Location

    scope.assert_warehouse(order.warehouse_id)
    if order.to_warehouse_id is not None:
        scope.assert_warehouse(order.to_warehouse_id)
    lines = list(order.lines)
    if not lines:
        raise ScopeViolation("transfer order has no lines: owner cannot be established")
    for line in lines:
        identity = (
            session.get(InventoryIdentity, line.identity_id)
            if line.identity_id is not None
            else None
        )
        if identity is None:
            raise ScopeViolation("transfer line has no resolvable inventory identity")
        scope.assert_owner(identity.owner_id)
        for location_id in (line.from_location_id, line.to_location_id):
            if location_id is None:
                continue
            location = session.get(Location, location_id)
            if location is None:
                raise ScopeViolation("transfer line location does not exist")
            scope.assert_warehouse(location.warehouse_id)
        # The HU's current warehouse is the *source* warehouse of the order; the
        # destination is where it is going, not where it is now.
        authorize_hu(
            session,
            scope,
            hu_id=line.hu_id,
            expected_owner=identity.owner_id,
            expected_warehouse=order.warehouse_id,
        )


def authorize_putaway_demand_rows(session: Session, scope: DataScope, demands) -> None:
    """Authorise an explicit set of demand rows with the same rules (W4-2B.4).

    Used under the generation lock, so the set that is authorised is exactly the set
    that is about to be claimed - not a snapshot taken before the lock was held.
    """
    from factoryflow.domain.models import InventoryIdentity, Location

    for demand in demands:
        identity = (
            session.get(InventoryIdentity, demand.identity_id)
            if demand.identity_id is not None
            else None
        )
        if identity is None:
            raise ScopeViolation("putaway demand has no resolvable inventory identity")
        scope.assert_owner(identity.owner_id)
        scope.assert_warehouse(demand.warehouse_id)
        location = session.get(Location, demand.location_id)
        if location is None:
            raise ScopeViolation("putaway demand location does not exist")
        scope.assert_warehouse(location.warehouse_id)
        authorize_hu(
            session, scope, hu_id=demand.hu_id,
            expected_owner=identity.owner_id,
            expected_warehouse=demand.warehouse_id,
        )


def authorize_putaway_demands(
    session: Session, scope: DataScope, *, warehouse_id: int, demand_ids: list[int] | None
) -> None:
    """Authorise every putaway demand that would be turned into a task (W3-F04).

    The demands carry an identity and a target location, so ownership is real
    evidence rather than a guess; a demand of another owner therefore blocks the
    whole call instead of silently producing a foreign task.
    """
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.domain.models import InventoryIdentity, Location

    scope.assert_warehouse(warehouse_id)
    # The candidate set must be *exactly* what create_putaway_tasks would claim:
    # always warehouse + pending, and `demand_ids is None` means "everything here"
    # while an empty list means "nothing" (never a widened default).
    query = select(PutawayDemand).where(
        PutawayDemand.warehouse_id == warehouse_id,
        PutawayDemand.state == "pending",
    )
    if demand_ids is not None:
        query = query.where(PutawayDemand.id.in_(list(demand_ids)))
    demands = list(session.execute(query.order_by(PutawayDemand.id)).scalars())
    if not demands:
        return  # nothing to authorise, nothing to create
    for demand in demands:
        identity = (
            session.get(InventoryIdentity, demand.identity_id)
            if demand.identity_id is not None
            else None
        )
        if identity is None:
            raise ScopeViolation("putaway demand has no resolvable inventory identity")
        scope.assert_owner(identity.owner_id)
        scope.assert_warehouse(demand.warehouse_id)
        location = session.get(Location, demand.location_id)
        if location is None:
            raise ScopeViolation("putaway demand location does not exist")
        scope.assert_warehouse(location.warehouse_id)
        authorize_hu(
            session,
            scope,
            hu_id=demand.hu_id,
            expected_owner=identity.owner_id,
            expected_warehouse=demand.warehouse_id,
        )


def authorize_object(
    session: Session, scope: DataScope, obj: Any, *, context: AuthorizationContext | None = None
) -> None:
    """Refuse unless the object's warehouse and owner are inside the scope."""
    try:
        warehouse_id, owner_id = _object_ownership(session, obj)
    except KeyError:
        # No ownership rule -> deny. Never "unknown means unrestricted".
        raise ScopeViolation(f"{type(obj).__name__} has no registered ownership rule") from None
    scope.assert_warehouse(warehouse_id)
    scope.assert_owner(owner_id)


def authorize_objects(session: Session, scope: DataScope, objects: list[Any]) -> None:
    """All objects must be authorised; any single refusal rejects the whole batch."""
    for obj in objects:
        authorize_object(session, scope, obj)


def assert_related_owner(session: Session, scope: DataScope, identity_ids, *, expected_owner: int) -> None:
    """Every related stock identity must belong to the document's owner (W4-1A).

    A composite view (order + allocations + bindings, return + reverse lines) cannot
    be safely trimmed: if one related identity belongs elsewhere the whole view is
    refused rather than silently shortened.
    """
    from factoryflow.domain.models import InventoryIdentity

    ids = [int(i) for i in identity_ids if i is not None]
    if not ids:
        return
    owners = set(
        session.execute(
            select(InventoryIdentity.owner_id).where(InventoryIdentity.id.in_(ids))
        ).scalars()
    )
    if owners != {expected_owner}:
        raise ScopeViolation("related stock belongs to another owner; whole view refused")


def scoped_query(stmt, model: type, scope: DataScope):
    """Apply the scope to a SELECT so the database, not the caller, filters."""
    return scope.apply(stmt, model)
