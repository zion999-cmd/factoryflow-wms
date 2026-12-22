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


def _warehouse_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.models import Warehouse

    if scope.is_global:
        return []
    if not scope.warehouse_ids:
        raise ScopeViolation("warehouse queries need a warehouse scope")
    return [Warehouse.id.in_(_in(scope.warehouse_ids))]


def _zone_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.masterdata import Zone

    if scope.is_global:
        return []
    if not scope.warehouse_ids:
        raise ScopeViolation("zone queries need a warehouse scope")
    return [Zone.warehouse_id.in_(_in(scope.warehouse_ids))]


def _owner_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.masterdata import Owner

    if scope.is_global:
        return []
    if not scope.owner_ids:
        raise ScopeViolation("owner queries need an owner scope")
    return [Owner.id.in_(_in(scope.owner_ids))]


def _product_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    """A product belongs to its owner. A product with no owner is not "everybody's".

    It is a shared record: only a global scope may list it, and a scoped caller must name the
    product by id to read it (which the object authorisation then allows or refuses).
    """
    from factoryflow.domain.models import Product

    if scope.is_global:
        return []
    if not scope.owner_ids:
        raise ScopeViolation("product queries need an owner scope")
    return [Product.owner_id.in_(_in(scope.owner_ids))]


def _partner_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    """Partners are visible through an owner link, never through a guessed code."""
    from factoryflow.domain.partner import Partner, PartnerOwner

    if scope.is_global:
        return []
    if not scope.owner_ids:
        raise ScopeViolation("partner queries need an owner scope")
    return [Partner.id.in_(
        select(PartnerOwner.partner_id).where(
            PartnerOwner.owner_id.in_(_in(scope.owner_ids))))]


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
    from factoryflow.domain.outbound import OutboundOrder, PackingUnit, Shipment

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



def _transfer_order_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    """A transfer is one fact with two warehouses and every line's real resources (W3-F04).

    Both ends must be authorised **and** every line's identity, locations and handling unit must be
    provable: `source OR destination` would let a caller see one end of a movement it cannot see the
    other end of, and an unprovable line would leak a mixed-owner document.
    """
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.transfer import TransferLine, TransferOrder

    if scope.is_global:
        return []
    warehouses = _in(scope.warehouse_ids)
    if not scope.warehouse_ids:
        raise ScopeViolation("transfer queries need a warehouse scope")
    if not scope.owner_ids:
        raise ScopeViolation("transfer queries need an owner scope")
    owners = _in(scope.owner_ids)

    # Both warehouses of the order must be in scope (NULL destination is an internal move).
    ends = [
        TransferOrder.warehouse_id.in_(warehouses),
        or_(TransferOrder.to_warehouse_id.is_(None),
            TransferOrder.to_warehouse_id.in_(warehouses)),
    ]
    # Every line must resolve an identity whose owner is in scope: one unprovable line hides the
    # whole order rather than presenting a partial view.
    unprovable = select(TransferLine.id).where(
        TransferLine.order_id == TransferOrder.id,
        or_(
            TransferLine.identity_id.is_(None),
            TransferLine.identity_id.notin_(
                select(InventoryIdentity.id).where(InventoryIdentity.owner_id.in_(owners))),
        ),
    )
    # Every location a line names must exist and be in an authorised warehouse.
    bad_location = select(TransferLine.id).where(
        TransferLine.order_id == TransferOrder.id,
        or_(
            TransferLine.from_location_id.notin_(
                select(Location.id).where(Location.warehouse_id.in_(warehouses))),
            and_(TransferLine.to_location_id.is_not(None),
                 TransferLine.to_location_id.notin_(
                     select(Location.id).where(Location.warehouse_id.in_(warehouses)))),
        ),
    )
    # A handling unit on a line must belong to an authorised owner and warehouse.
    bad_hu = select(TransferLine.id).where(
        TransferLine.order_id == TransferOrder.id,
        TransferLine.hu_id.is_not(None),
        TransferLine.hu_id.notin_(
            select(HandlingUnit.id).where(
                HandlingUnit.owner_id.in_(owners),
                HandlingUnit.warehouse_id.in_(warehouses))),
    )
    return [*ends, ~unprovable.exists(), ~bad_location.exists(), ~bad_hu.exists()]


def _count_plan_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    """A count plan is visible only when its whole frozen area is (RP-01 W4-1A discipline).

    Plans carry no owner column, so ownership is proven through the frozen scope's inventory
    identities: every scope row must resolve an identity in the caller's owners. A plan over a
    location holding another owner's stock is therefore *not* visible - a filtered view of a count
    would misreport what was counted.
    """
    from factoryflow.domain.counting import (
        CountAdjustment, CountItem, CountPlan, CountResult, CountScope, CountVariance,
    )
    from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
    from factoryflow.domain.reservation import StockHold

    if scope.is_global:
        return []
    if not scope.warehouse_ids:
        raise ScopeViolation("count plan queries need a warehouse scope")
    if not scope.owner_ids:
        raise ScopeViolation("count plan queries need an owner scope")
    # Whole-location scopes carry no identity (identity_id IS NULL): visibility is decided by
    # everything the plan really touches - its scopes/items/results/variances/adjustments/holds
    # and the *current* stock in its active scope locations. A plan that touches another
    # owner's stock is hidden as a whole rather than shown trimmed.
    in_scope_identity = select(InventoryIdentity.id).where(
        InventoryIdentity.owner_id.in_(_in(scope.owner_ids)))
    foreign_scope_identity = select(CountScope.id).where(
        CountScope.plan_id == CountPlan.id,
        CountScope.identity_id.is_not(None),
        CountScope.identity_id.notin_(in_scope_identity),
    )
    foreign_item = select(CountItem.id).where(
        CountItem.plan_id == CountPlan.id,
        CountItem.identity_id.is_not(None),
        CountItem.identity_id.notin_(in_scope_identity),
    )
    foreign_persisted = [
        select(model.id).where(
            model.plan_id == CountPlan.id,
            model.identity_id.is_not(None),
            model.identity_id.notin_(in_scope_identity),
        )
        for model in (CountResult, CountVariance, CountAdjustment)
    ]
    active_scope_locations = select(CountScope.location_id).where(
        CountScope.plan_id == CountPlan.id, CountScope.state == "active"
    ).correlate(CountPlan)
    foreign_stock = select(StockBalance.identity_id).where(
        StockBalance.location_id.in_(active_scope_locations),
        StockBalance.identity_id.notin_(in_scope_identity),
    ).correlate(CountPlan)
    scope_ids_of_plan = select(CountScope.id).where(
        CountScope.plan_id == CountPlan.id).correlate(CountPlan)
    foreign_hold = select(StockHold.id).where(
        StockHold.count_scope_id.in_(scope_ids_of_plan),
        StockHold.identity_id.is_not(None),
        StockHold.identity_id.notin_(in_scope_identity),
    ).correlate(CountPlan)
    foreign_location = select(CountScope.id).where(
        CountScope.plan_id == CountPlan.id,
        CountScope.location_id.notin_(
            select(Location.id).where(
                Location.warehouse_id.in_(_in(scope.warehouse_ids)))),
    )
    return [
        CountPlan.warehouse_id.in_(_in(scope.warehouse_ids)),
        ~foreign_location.exists(),
        ~foreign_scope_identity.exists(),
        ~foreign_item.exists(),
        *[~sub.exists() for sub in foreign_persisted],
        ~foreign_stock.exists(),
        ~foreign_hold.exists(),
    ]


def _build_registry() -> dict[type, Callable[[DataScope], list[ColumnElement[bool]]]]:
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.inbound import InboundOrder, Receipt
    from factoryflow.domain.incident import StockIncident
    from factoryflow.domain.production import ProductionOrder
    from factoryflow.domain.models import InventoryIdentity, Location, StockBalance, StockLedger
    from factoryflow.domain.outbound import OutboundOrder, PackingUnit, Shipment
    from factoryflow.domain.inbound import PutawayDemand, ReceiptVariance
    from factoryflow.domain.counting import CountPlan
    from factoryflow.domain.returns import ReturnOrder, ReverseDocument
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.domain.transfer import TransferOrder

    from factoryflow.domain.masterdata import Owner, Zone
    from factoryflow.domain.models import Product, Warehouse
    from factoryflow.domain.partner import Partner, PartnerOwner

    return {
        Warehouse: _warehouse_predicates,
        Zone: _zone_predicates,
        Owner: _owner_predicates,
        Product: _product_predicates,
        Partner: _partner_predicates,
        CountPlan: _count_plan_predicates,
        TransferOrder: _transfer_order_predicates,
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
        StockIncident: _document_predicates(StockIncident.warehouse_id, StockIncident.owner_id),
        ProductionOrder: _document_predicates(ProductionOrder.warehouse_id, ProductionOrder.owner_id),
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
    from factoryflow.domain.outbound import OutboundOrder, PackingUnit, Shipment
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
    if isinstance(obj, PackingUnit):
        # A packing unit carries no owner of its own: it is a shipping instance over an
        # HU, so its authority is the HU's (warehouse + owner). Missing HU = deny.
        hu = session.get(HandlingUnit, obj.hu_id) if obj.hu_id else None
        if hu is None:
            raise KeyError("PackingUnit without an HU cannot be authorised")
        return hu.warehouse_id, hu.owner_id
    if isinstance(obj, Shipment):
        # Shipments belong to an outbound order; the order carries the owner.
        order = session.get(OutboundOrder, obj.outbound_order_id)
        if order is None:
            raise KeyError("Shipment without an order cannot be authorised")
        return obj.warehouse_id, order.owner_id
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

    Resolves the candidate set exactly as `create_putaway_tasks` does, then delegates
    the per-row checks to :func:`authorize_putaway_demand_rows` so one rule set serves
    both the pre-check and the lock-time re-check (RP-01 W4-2B-ADMIT 2.1).
    """
    from factoryflow.domain.inbound import PutawayDemand

    scope.assert_warehouse(warehouse_id)
    query = select(PutawayDemand).where(
        PutawayDemand.warehouse_id == warehouse_id,
        PutawayDemand.state == "pending",
    )
    if demand_ids is not None:
        query = query.where(PutawayDemand.id.in_(list(demand_ids)))
    demands = list(session.execute(query.order_by(PutawayDemand.id)).scalars())
    if not demands:
        return
    authorize_putaway_demand_rows(session, scope, demands)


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


# ---------------------------------------------------------------------------
# outbound resource authorisation (RP-01 W4-3.1 F03)
# ---------------------------------------------------------------------------
def authorize_outbound_resources(session: Session, scope: DataScope, *, order_id: int):
    """Authorise every resource an outbound operation can touch, and return them.

    One function serves reserve, pick and cancel, so the three callers cannot drift
    into different rules. The chain verified is

        OutboundOrder → OutboundLine → OutboundAllocation → ReservationGroup
                      → ReservationAllocation, plus StagingBinding

    with identity ownership, location warehouse and the claim's *business origin*
    (`group.source_type == "outbound_allocation"` and `source_id == allocation.id`)
    all checked. Same warehouse, same owner and same identity is **not** enough: two
    orders can share all three and still own separate claims.
    """
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.outbound import (
        OutboundAllocation,
        OutboundLine,
        OutboundOrder,
        StagingBinding,
    )
    from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
    from factoryflow.services.staging_pack_service import valid_binding, valid_slice

    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ScopeViolation("outbound order is not available")
    scope.assert_warehouse(order.warehouse_id)
    scope.assert_owner(order.owner_id)

    lines = list(
        session.execute(
            select(OutboundLine).where(OutboundLine.order_id == order.id)
        ).scalars()
    )
    line_ids = [line.id for line in lines]

    allocations = list(
        session.execute(
            select(OutboundAllocation).where(
                OutboundAllocation.order_line_id.in_(line_ids) if line_ids else False
            )
        ).scalars()
    )
    groups: list[ReservationGroup] = []
    reservations: list[ReservationAllocation] = []
    for allocation in allocations:
        identity = session.get(InventoryIdentity, allocation.identity_id)
        if identity is None or identity.owner_id != order.owner_id:
            raise ScopeViolation("allocation holds another owner's stock")
        scope.assert_owner(identity.owner_id)
        location = session.get(Location, allocation.location_id)
        if location is None or location.warehouse_id != order.warehouse_id:
            raise ScopeViolation("allocation location is not in this order's warehouse")
        from factoryflow.domain.outbound import OutboundLine as _OutLine

        _line = session.get(_OutLine, allocation.order_line_id)
        if _line is None or _line.order_id != order.id:
            raise ScopeViolation("allocation does not belong to this order")
        if allocation.hu_id is not None:
            authorize_hu(
                session, scope, hu_id=allocation.hu_id,
                expected_owner=identity.owner_id,
                expected_warehouse=order.warehouse_id,
            )
        if allocation.reservation_group_id is not None:
            group = session.get(ReservationGroup, allocation.reservation_group_id)
            if group is None:
                raise ScopeViolation("reservation group of this allocation does not exist")
            # The claim must *be* this allocation's claim, not merely look similar.
            if group.source_type != "outbound_allocation" or str(group.source_id) != str(allocation.id):
                raise ScopeViolation("reservation group belongs to another order")
            groups.append(group)
            for slice_row in session.execute(
                select(ReservationAllocation).where(ReservationAllocation.group_id == group.id)
            ).scalars():
                if not valid_slice(session, allocation, slice_row):
                    raise ScopeViolation("reservation slice holds other stock")
                slice_location = session.get(Location, slice_row.location_id)
                if slice_location is None or slice_location.warehouse_id != order.warehouse_id:
                    raise ScopeViolation("reservation slice is not in this order's warehouse")
                reservations.append(slice_row)

    bindings = list(
        session.execute(
            select(StagingBinding).where(
                StagingBinding.outbound_line_id.in_(line_ids) if line_ids else False
            )
        ).scalars()
    )
    for binding in bindings:
        allocation = session.get(OutboundAllocation, binding.allocation_id)
        if allocation is None or allocation.order_line_id not in line_ids:
            raise ScopeViolation("staging binding belongs to another order")
        if not valid_binding(session, allocation, binding):
            raise ScopeViolation("staging binding disagrees with its allocation")
        # F01: the binding must describe the *same* outbound line as its allocation.
        if binding.outbound_line_id != allocation.order_line_id:
            raise ScopeViolation("staging binding is for another outbound line")
        if binding.hu_id is not None:
            authorize_hu(
                session, scope, hu_id=binding.hu_id,
                expected_owner=order.owner_id,
                expected_warehouse=order.warehouse_id,
            )
        staging = session.get(Location, binding.staging_location_id)
        if staging is None or staging.warehouse_id != order.warehouse_id:
            raise ScopeViolation("staging location is outside this order's warehouse")

    return {
        "order": order,
        "lines": lines,
        "allocations": allocations,
        "groups": groups,
        "reservations": reservations,
        "bindings": bindings,
    }


def authorize_task_outbound_resources(session: Session, scope: DataScope, task):
    """Authorise the outbound resources a pick task actually operates on (W4-3.1 F02 / 3.2).

    The task's own business origin is checked first: a pick task must name a real,
    authorised `OutboundOrder` as its source, in the task's warehouse, and every line's
    allocation must belong to that order. "All allocations happen to share one order" is
    not sufficient evidence of lineage.
    """
    from factoryflow.domain.outbound import OutboundAllocation, OutboundOrder
    from factoryflow.domain.task import TaskLine

    zone_task = task.source_type == "wave_zone"
    if not zone_task and task.source_type != "outbound_order":
        raise ScopeViolation("task is not an outbound pick task")
    source_order_id = None
    if not zone_task:
        if task.source_id is None:
            raise ScopeViolation("task has no outbound source")
        try:
            source_order_id = int(task.source_id)
        except (TypeError, ValueError):
            raise ScopeViolation(
                "task source is not an outbound order reference") from None
        source_order = session.get(OutboundOrder, source_order_id)
        if source_order is None:
            raise ScopeViolation("task source order does not exist")
        if source_order.warehouse_id != task.warehouse_id:
            raise ScopeViolation("task warehouse disagrees with its source order")

    # A zone task groups lines from several orders: its authority is proven per line
    # through each line's own allocation, not through a single source reference.
    order_ids: set[int] = set() if zone_task else {source_order_id}
    for line in session.execute(
        select(TaskLine).where(TaskLine.task_id == task.id)
    ).scalars():
        if line.outbound_allocation_id is None:
            raise ScopeViolation("pick task line has no outbound allocation")
        allocation = session.get(OutboundAllocation, line.outbound_allocation_id)
        if allocation is None:
            raise ScopeViolation("pick task line allocation does not exist")
        if allocation.identity_id != line.identity_id:
            raise ScopeViolation("pick task line disagrees with its allocation")
        if allocation.location_id != line.from_location_id:
            raise ScopeViolation("pick task line source is not the allocation's location")
        if line.hu_id != allocation.hu_id:
            raise ScopeViolation("pick task line HU disagrees with its allocation")
        from factoryflow.domain.outbound import OutboundLine

        out_line = session.get(OutboundLine, allocation.order_line_id)
        if out_line is None:
            raise ScopeViolation("pick task line allocation has no outbound line")
        if not zone_task and out_line.order_id != source_order_id:
            raise ScopeViolation("pick task line allocation belongs to another order")
        order_ids.add(out_line.order_id)
    if not order_ids:
        raise ScopeViolation("pick task has no outbound resources")
    if not zone_task and len(order_ids) != 1:
        raise ScopeViolation("pick task spans several outbound orders")
    if zone_task:
        # Every order the zone task touches must be authorised, not just the first.
        for order_id in order_ids:
            authorize_outbound_resources(session, scope, order_id=order_id)
        return
    return authorize_outbound_resources(session, scope, order_id=next(iter(order_ids)))


# ---------------------------------------------------------------------------
# counting range and return resources (RP-01 W4-4)
# ---------------------------------------------------------------------------
def authorize_count_range(session: Session, scope: DataScope, *, warehouse_id: int, location_ids):
    """Authorise a whole counting range: every location and every stock object in it.

    The plan freezes a location as a whole, so the authorised set is "all stock in these
    locations", not "the holds that happen to be created". Empty locations are refused
    for an unscoped principal: an empty object set is not evidence of authority.
    """
    from factoryflow.domain.models import InventoryIdentity, Location, StockBalance

    scope.assert_warehouse(warehouse_id)
    ids = list(dict.fromkeys(int(x) for x in location_ids))
    if not ids:
        raise ScopeViolation("a counting plan needs at least one location")

    locations = []
    for location_id in ids:
        location = session.get(Location, location_id)
        if location is None or location.warehouse_id != warehouse_id:
            raise ScopeViolation("counting location is not available")
        scope.assert_warehouse(location.warehouse_id)
        locations.append(location)

    rows = session.execute(
        select(StockBalance.identity_id, StockBalance.location_id).where(
            StockBalance.location_id.in_(ids)
        )
    ).all()
    identities = {identity_id for identity_id, _ in rows}
    if identities:
        owners = set(
            session.execute(
                select(InventoryIdentity.owner_id).where(
                    InventoryIdentity.id.in_(identities)
                )
            ).scalars()
        )
        for owner in owners:
            scope.assert_owner(owner)
    # Holds and reservations already present are part of the same range.
    for identity_id, _location_id in rows:
        identity = session.get(InventoryIdentity, identity_id)
        if identity is not None:
            scope.assert_owner(identity.owner_id)
    return locations


def authorize_count_plan(session: Session, scope: DataScope, plan_id: int):
    """Authorise a whole counting plan from its **persisted** facts (W4-4.1 F01).

    A whole-location plan leaves `CountScope.identity_id` empty, so the scope must be
    derived from everything the plan persisted - its scopes' locations, the identities on
    its results, variances and adjustments, and the freezes it opened - not from the
    current stock in the location, which may since have changed. Anything unauthorised
    refuses the whole plan; nothing is filtered out.
    """
    from factoryflow.domain.counting import (
        CountAdjustment,
        CountPlan,
        CountResult,
        CountScope,
        CountVariance,
    )
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.reservation import StockHold, StockHoldAllocation

    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ScopeViolation("count plan is not available")
    scope.assert_warehouse(plan.warehouse_id)

    scopes = list(
        session.execute(select(CountScope).where(CountScope.plan_id == plan.id)).scalars()
    )
    if not scopes:
        raise ScopeViolation("count plan has no scope: ownership unprovable")

    scope_ids = [row.id for row in scopes]
    locations: dict[int, Location] = {}
    for scope_row in scopes:
        location = session.get(Location, scope_row.location_id)
        if location is None or location.warehouse_id != plan.warehouse_id:
            raise ScopeViolation("count scope location is not available")
        scope.assert_warehouse(location.warehouse_id)
        locations[location.id] = location
        if scope_row.identity_id is not None:
            _assert_identity_owner(session, scope, scope_row.identity_id)

    from factoryflow.domain.counting import CountItem
    for identity_id in session.scalars(select(CountItem.identity_id).where(
            CountItem.plan_id == plan_id, CountItem.identity_id.is_not(None)).distinct()):
        _assert_identity_owner(session, scope, identity_id)

    # Persisted counting facts: results, variances and adjustments all name an identity.
    for model in (CountResult, CountVariance, CountAdjustment):
        for row in session.execute(
            select(model).where(model.plan_id == plan.id)
        ).scalars():
            if row.identity_id is not None:
                _assert_identity_owner(session, scope, row.identity_id)
            row_location = session.get(Location, row.location_id)
            if row_location is None or row_location.warehouse_id != plan.warehouse_id:
                raise ScopeViolation("counting record points at a foreign location")

    # Active scopes also cover the *current* stock in their locations (whole-location
    # counting), so an object set that grew after the plan was opened cannot escape the
    # authorisation (W4-4.1 batch 2, close-out 1).
    active_locations = [
        row.location_id for row in scopes if row.state == "active"
    ]
    if active_locations:
        authorize_count_range(session, scope, warehouse_id=plan.warehouse_id,
                              location_ids=active_locations)

    # Freezes this plan opened are part of the authorised set, including their slices.
    for hold in session.execute(
        select(StockHold).where(StockHold.count_scope_id.in_(scope_ids))
    ).scalars():
        location = session.get(Location, hold.location_id)
        if location is None or location.warehouse_id != plan.warehouse_id:
            raise ScopeViolation("count hold is not in this plan's warehouse")
        _assert_identity_owner(session, scope, hold.identity_id)
        # The hold must be a *counting* hold of this plan's scope, not merely tagged.
        if hold.count_scope_id is None:
            raise ScopeViolation("count hold has no counting scope")
        for slice_row in session.execute(
            select(StockHoldAllocation).where(StockHoldAllocation.hold_id == hold.id)
        ).scalars():
            _assert_identity_owner(session, scope, slice_row.identity_id)
            if slice_row.identity_id != hold.identity_id:
                raise ScopeViolation("hold allocation identity disagrees with its hold")
            slice_location = session.get(Location, slice_row.location_id)
            if slice_location is None or slice_location.warehouse_id != plan.warehouse_id:
                raise ScopeViolation("count hold allocation is in another warehouse")
    return plan


def _assert_identity_owner(session: Session, scope: DataScope, identity_id: int) -> None:
    from factoryflow.domain.models import InventoryIdentity

    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ScopeViolation("counting identity is not available")
    scope.assert_owner(identity.owner_id)


def authorize_count_freezes(session: Session, scope: DataScope, plan_id: int):
    """Authorise the freezes a close/cancel/adjustment would release (W4-4.1 F03).

    Each open hold must belong to this plan's own scope, sit in the scope's location and
    warehouse, and its slices must carry authorised identities. Anything else refuses the
    operation - unrelated quality holds are never released.
    """
    from factoryflow.domain.counting import CountPlan, CountScope
    from factoryflow.domain.models import Location
    from factoryflow.domain.reservation import StockHold, StockHoldAllocation

    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ScopeViolation("count plan is not available")
    scope.assert_warehouse(plan.warehouse_id)
    scopes = list(
        session.execute(select(CountScope).where(CountScope.plan_id == plan.id)).scalars()
    )
    holds = []
    for scope_row in scopes:
        for hold in session.execute(
            select(StockHold).where(
                StockHold.count_scope_id == scope_row.id, StockHold.state == "open"
            )
        ).scalars():
            if hold.location_id != scope_row.location_id:
                raise ScopeViolation("count hold is not at its scope's location")
            if hold.count_scope_id != scope_row.id:
                raise ScopeViolation("count hold belongs to another counting scope")
            # Only a counting freeze may be released here: a quality or manual hold
            # that happens to be tagged with this scope is not ours to release.
            if (hold.reason_code or "") != "count_freeze":
                raise ScopeViolation("stock hold is not a counting freeze")
            _assert_identity_owner(session, scope, hold.identity_id)
            for slice_row in session.execute(
                select(StockHoldAllocation).where(StockHoldAllocation.hold_id == hold.id)
            ).scalars():
                _assert_identity_owner(session, scope, slice_row.identity_id)
                if slice_row.identity_id != hold.identity_id:
                    raise ScopeViolation("hold allocation identity disagrees with its hold")
                slice_location = session.get(Location, slice_row.location_id)
                if slice_location is None or slice_location.id != scope_row.location_id:
                    raise ScopeViolation("count hold allocation is at another location")
            holds.append(hold)
    return holds


def authorize_return_resources(session: Session, scope: DataScope, *, order_id: int):
    """Authorise a return order and the stock its receipts and quality steps touch."""
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.returns import ReturnOrder, ReturnReceipt

    order = session.get(ReturnOrder, order_id)
    if order is None:
        raise ScopeViolation("return order is not available")
    scope.assert_warehouse(order.warehouse_id)
    scope.assert_owner(order.owner_id)
    for receipt in session.execute(
        select(ReturnReceipt).where(ReturnReceipt.return_order_id == order.id)
    ).scalars():
        if receipt.warehouse_id != order.warehouse_id:
            raise ScopeViolation("return receipt is in another warehouse")
        location = session.get(Location, receipt.location_id)
        if location is None or location.warehouse_id != order.warehouse_id:
            raise ScopeViolation("return receipt location is not available")
    return order


def authorize_reverse_document(session: Session, scope: DataScope, *, document_id: int):
    """Authorise a reverse document through **every** line (RP-01 W4-5 batch 2).

    The document, its warehouse, the originating receipt and each line's identity,
    owner, location, quantity and handling unit are facts of the authorisation: one
    out-of-scope line refuses the whole document, because nothing here may be trimmed
    and posted partially.
    """
    from factoryflow.domain.inbound import Receipt
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.returns import ReverseDocument, ReverseLine

    document = session.get(ReverseDocument, document_id)
    if document is None:
        raise ScopeViolation("reverse document is not available")
    scope.assert_warehouse(document.warehouse_id)
    if document.kind == "supplier_return" or document.receipt_id is not None:
        if document.receipt_id is None:
            raise ScopeViolation(
                "a supplier return must name the receipt the stock arrived on"
            )
        receipt = session.get(Receipt, document.receipt_id)
        if receipt is None:
            raise ScopeViolation("originating receipt is not available")
        if receipt.warehouse_id != document.warehouse_id:
            raise ScopeViolation("originating receipt belongs to another warehouse")
        scope.assert_owner(receipt.owner_id)
    elif document.source_ref is not None:
        raise ScopeViolation(
            "a source reference alone does not prove provenance for this document kind"
        )
    lines = session.scalars(
        select(ReverseLine).where(ReverseLine.document_id == document.id)
        .order_by(ReverseLine.line_no)
    ).all()
    if not lines:
        raise ScopeViolation("reverse document has no lines: ownership unprovable")
    for line in lines:
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise ScopeViolation("reverse line has no resolvable identity")
        scope.assert_owner(identity.owner_id)
        location = session.get(Location, line.location_id)
        if location is None:
            raise ScopeViolation("reverse line location does not exist")
        scope.assert_warehouse(location.warehouse_id)
        if location.warehouse_id != document.warehouse_id:
            raise ScopeViolation("reverse line location is in another warehouse")
        if line.hu_id is not None and line.hu_id != identity.hu_id:
            raise ScopeViolation("reverse line HU disagrees with its identity")
        if identity.hu_id is not None:
            authorize_hu(
                session,
                scope,
                hu_id=identity.hu_id,
                expected_owner=identity.owner_id,
                expected_warehouse=document.warehouse_id,
            )
        if _dec(line.qty) <= 0:
            raise ScopeViolation("reverse line quantity is not positive")
        if line.uom != identity.uom:
            raise ScopeViolation("reverse line UOM disagrees with its identity")
    return document


def authorize_reservation_rebuild(
    session: Session,
    scope: DataScope,
    *,
    warehouse_id: int,
    balances,
    keys,
):
    """Authorise a whole-warehouse reservation rebuild (RP-01 W4-5 batch 3).

    The rebuild recomputes `reserved` for every balance key and every active
    reservation of the warehouse, so the authorisation is the whole warehouse: the
    warehouse itself, every balance row taking part (including zero and matching
    keys), and every identity behind both the balances and the reservation keys.
    One out-of-scope object refuses the entire rebuild; nothing is filtered down to
    the keys that merely disagree.
    """
    from factoryflow.domain.models import InventoryIdentity, Location

    scope.assert_warehouse(warehouse_id)
    seen: set[int] = set()
    for balance in balances:
        if balance.location_id is not None:
            location = session.get(Location, balance.location_id)
            if location is None:
                raise ScopeViolation("balance location does not exist")
            scope.assert_warehouse(location.warehouse_id)
            if location.warehouse_id != warehouse_id:
                raise ScopeViolation("balance is outside the rebuilt warehouse")
        if balance.identity_id is None:
            continue
        identity = session.get(InventoryIdentity, balance.identity_id)
        if identity is None:
            raise ScopeViolation("balance identity does not exist")
        scope.assert_owner(identity.owner_id)
        seen.add(identity.id)
    for location_id, identity_id in keys:
        location = session.get(Location, location_id)
        if location is None:
            raise ScopeViolation("reservation key location does not exist")
        scope.assert_warehouse(location.warehouse_id)
        if location.warehouse_id != warehouse_id:
            raise ScopeViolation("reservation key is outside the rebuilt warehouse")
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            raise ScopeViolation("reservation key identity does not exist")
        scope.assert_owner(identity.owner_id)
        seen.add(identity.id)
    return seen


# ---------------------------------------------------------------------------
# counting relation chain (RP-01 W4-4.1 F02)
# ---------------------------------------------------------------------------
def authorize_count_recording(session: Session, scope: DataScope, *, plan_id: int,
                              location_id: int, identity_id: int | None) -> None:
    """CNT-002: the location must be an active scope of this plan (W4-4.1 F02).

    Stock that the book does not know about is legitimate (`stock not found`), so a
    missing StockBalance is not a refusal - the identity and owner still must be
    authorised. `identity_id is None` is the explicit empty-location verification item:
    it must really be an expected item of this plan (no owner to check, the range is the
    plan's own authorised scope).
    """
    from factoryflow.domain.counting import CountItem, CountScope
    from factoryflow.domain.models import Location

    plan = authorize_count_plan(session, scope, plan_id)
    location = session.get(Location, location_id)
    if location is None or location.warehouse_id != plan.warehouse_id:
        raise ScopeViolation("count location is not in this plan's warehouse")
    scope_ids = [
        row.location_id for row in session.execute(
            select(CountScope).where(
                CountScope.plan_id == plan.id, CountScope.state == "active"
            )
        ).scalars()
    ]
    if location_id not in scope_ids:
        raise ScopeViolation("count location is not an active scope of this plan")
    if identity_id is None:
        if session.scalar(select(CountItem.id).where(
                CountItem.plan_id == plan.id, CountItem.location_id == location_id,
                CountItem.identity_id.is_(None))) is None:
            raise ScopeViolation("location has no expected empty-location check item")
        return
    _assert_identity_owner(session, scope, identity_id)


def authorize_count_variance(session: Session, scope: DataScope, variance_id: int):
    """CNT-003 / CNT-009: the variance must match its own result and plan."""
    from factoryflow.domain.counting import CountResult, CountScope, CountVariance

    variance = session.get(CountVariance, variance_id)
    if variance is None:
        raise ScopeViolation("count variance is not available")
    result = session.get(CountResult, variance.count_result_id)
    if result is None:
        raise ScopeViolation("count variance has no result")
    # The chain must be internally consistent: same plan, location, identity and delta.
    if result.plan_id != variance.plan_id:
        raise ScopeViolation("count variance and its result disagree on the plan")
    if (result.location_id, result.identity_id) != (variance.location_id, variance.identity_id):
        raise ScopeViolation("count variance disagrees with its result")
    if _dec(variance.delta) != _dec(result.counted_qty) - _dec(result.book_qty):
        raise ScopeViolation("count variance does not match its result quantities")
    # The result must point at a real scope of this same plan and location.
    if result.scope_id is None:
        raise ScopeViolation("count result has no scope")
    scope_row = session.get(CountScope, result.scope_id)
    if scope_row is None:
        raise ScopeViolation("count result scope does not exist")
    if scope_row.plan_id != result.plan_id:
        raise ScopeViolation("count result scope belongs to another plan")
    if scope_row.location_id != result.location_id:
        raise ScopeViolation("count result scope is at another location")
    # Quantities and unit must agree between the variance and its own result.
    if variance.uom != result.uom:
        raise ScopeViolation("count variance and its result disagree on the unit")
    if _dec(variance.book_qty) != _dec(result.book_qty):
        raise ScopeViolation("count variance disagrees with the result's book quantity")
    if _dec(variance.counted_qty) != _dec(result.counted_qty):
        raise ScopeViolation("count variance disagrees with the result's counted quantity")
    authorize_count_plan(session, scope, variance.plan_id)
    _assert_identity_owner(session, scope, variance.identity_id)
    return variance


def authorize_count_adjustment(session: Session, scope: DataScope, adjustment_id: int):
    """CNT-010: adjustment → variance → plan, plus the freeze it will release."""
    from factoryflow.domain.counting import CountAdjustment

    adjustment = session.get(CountAdjustment, adjustment_id)
    if adjustment is None:
        raise ScopeViolation("count adjustment is not available")
    variance = authorize_count_variance(session, scope, adjustment.variance_id)
    if adjustment.plan_id != variance.plan_id:
        raise ScopeViolation("count adjustment and its variance disagree on the plan")
    if (adjustment.location_id, adjustment.identity_id) != (
        variance.location_id,
        variance.identity_id,
    ):
        raise ScopeViolation("count adjustment disagrees with its variance")
    if _dec(adjustment.qty_delta) != _dec(variance.delta):
        raise ScopeViolation("count adjustment quantity does not match its variance")
    if adjustment.uom != variance.uom:
        raise ScopeViolation("count adjustment unit does not match its variance")
    # The approval recorded on the adjustment must be the approval of *this* variance.
    if not adjustment.approval_grant_id or not variance.approval_grant_id:
        raise ScopeViolation("count adjustment has no recorded approval")
    if adjustment.approval_grant_id != variance.approval_grant_id:
        raise ScopeViolation("count adjustment approval does not match its variance")
    authorize_count_freezes(session, scope, adjustment.plan_id)
    return adjustment


def _dec(value) -> "Decimal":
    from decimal import Decimal

    return Decimal(str(value or 0))


def authorize_return_receipt_resources(session: Session, scope: DataScope, *, order_id: int,
                                     lines, location_id: int) -> None:
    """RET-003: authorise a return receipt through its real business chain (W4-4.1 F04).

    ReturnOrder → ReturnLine → (Shipment → OutboundOrder when the return references one),
    plus the receiving location, the stock identities and any HUs on those lines. A return
    without an originating shipment stays legal - the absence of a reference is simply
    nothing to check, not a reason to refuse.
    """
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.outbound import OutboundOrder, PackingUnit, Shipment, Shipment, ShipmentLine
    from factoryflow.domain.returns import ReturnLine, ReturnOrder

    order = session.get(ReturnOrder, order_id)
    if order is None:
        raise ScopeViolation("return order is not available")
    scope.assert_warehouse(order.warehouse_id)
    scope.assert_owner(order.owner_id)

    target = session.get(Location, location_id)
    if target is None or target.warehouse_id != order.warehouse_id:
        raise ScopeViolation("return receipt location is not in this order's warehouse")

    order_lines = {
        row.line_no: row
        for row in session.execute(
            select(ReturnLine).where(ReturnLine.order_id == order.id)
        ).scalars()
    }
    if not order_lines:
        raise ScopeViolation("return order has no lines")

    if order.shipment_id is not None:
        shipment = session.get(Shipment, order.shipment_id)
        if shipment is None:
            raise ScopeViolation("return order shipment does not exist")
        origin = session.get(OutboundOrder, shipment.outbound_order_id)
        if origin is None:
            raise ScopeViolation("return order shipment has no outbound order")
        # The shipment's own warehouse must agree with its order, not only with the
        # return (W4-4.1 final).
        if shipment.warehouse_id != origin.warehouse_id:
            raise ScopeViolation("shipment disagrees with its outbound order warehouse")
        if origin.warehouse_id != order.warehouse_id or origin.owner_id != order.owner_id:
            raise ScopeViolation("return order shipment belongs elsewhere")
        scope.assert_warehouse(origin.warehouse_id)
        scope.assert_owner(origin.owner_id)

    for item in lines:
        line = order_lines.get(item["line_no"])
        if line is None:
            raise ScopeViolation("return line does not belong to this order")
        if order.shipment_id is not None and line.shipment_line_id is None:
            # The order names a shipment but this line does not name a shipment line:
            # the lineage is incomplete, which must not be silently skipped.
            raise ScopeViolation("return line has no shipment line for its shipment")
        if order.shipment_id is not None and line.shipment_line_id is not None:
            from factoryflow.domain.outbound import StagingBinding

            shipment_line = session.get(ShipmentLine, line.shipment_line_id)
            if shipment_line is None or shipment_line.shipment_id != order.shipment_id:
                raise ScopeViolation("return line references another shipment")
            identity = session.get(InventoryIdentity, shipment_line.identity_id)
            if identity is None:
                raise ScopeViolation("shipment line has no resolvable inventory identity")
            if identity.owner_id != order.owner_id:
                raise ScopeViolation("shipment line holds another owner's stock")
            if identity.product_id != line.product_id:
                raise ScopeViolation("shipment line does not match the return line")
            scope.assert_owner(identity.owner_id)
            # The original staging binding must still describe this shipment line, and
            # its own chain must lead back to the same outbound order (W4-4.1 final).
            from factoryflow.domain.models import Location as _Loc
            from factoryflow.domain.outbound import OutboundAllocation, OutboundLine

            binding = session.get(StagingBinding, shipment_line.binding_id)
            if binding is None:
                raise ScopeViolation("shipment line has no staging binding")
            if binding.identity_id != shipment_line.identity_id:
                raise ScopeViolation("shipment line disagrees with its staging binding")
            out_line = session.get(OutboundLine, binding.outbound_line_id)
            if out_line is None or out_line.order_id != origin.id:
                raise ScopeViolation("staging binding belongs to another outbound order")
            allocation = session.get(OutboundAllocation, binding.allocation_id)
            if allocation is None or allocation.order_line_id != out_line.id:
                raise ScopeViolation("staging binding allocation belongs elsewhere")
            from factoryflow.services.staging_pack_service import valid_binding

            if allocation.identity_id != binding.identity_id and not valid_binding(session, allocation, binding):
                raise ScopeViolation("staging binding disagrees with its allocation")
            staging = session.get(_Loc, binding.staging_location_id)
            if staging is None or staging.warehouse_id != origin.warehouse_id:
                raise ScopeViolation("staging location is outside the origin warehouse")
            # HU lineage: identity, binding and allocation must agree, and a non-empty
            # HU must be authorised on its own (W4-4.1 final).
            if shipment_line.hu_id != binding.hu_id:
                raise ScopeViolation("shipment line HU disagrees with its binding")
            if allocation.identity_id == binding.identity_id and allocation.hu_id != binding.hu_id:
                raise ScopeViolation("allocation HU disagrees with its binding")
            if identity.hu_id != binding.hu_id:
                raise ScopeViolation("staging binding HU disagrees with its identity")
            if binding.hu_id is not None:
                authorize_hu(session, scope, hu_id=binding.hu_id,
                             expected_owner=identity.owner_id,
                             expected_warehouse=origin.warehouse_id)


def authorize_quality_release(session: Session, scope: DataScope, *, identity_id: int,
                              location_id: int) -> None:
    """RET-005: authorise a quarantine release through its real stock (W4-4.1 F05)."""
    from factoryflow.domain.models import InventoryIdentity, Location

    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ScopeViolation("quality identity is not available")
    scope.assert_owner(identity.owner_id)
    location = session.get(Location, location_id)
    if location is None:
        raise ScopeViolation("quality location is not available")
    scope.assert_warehouse(location.warehouse_id)
    if identity.hu_id is not None:
        authorize_hu(session, scope, hu_id=identity.hu_id,
                     expected_owner=identity.owner_id,
                     expected_warehouse=location.warehouse_id)


def authorize_receipt_variance(session: Session, scope: DataScope, variance_id: int):
    """Authorise a receipt variance through its real business chain (W4-5).

    ReceiptVariance → ReceiptLine → Receipt → InboundLine → InboundOrder, plus the
    receiving dock, the identity the excess arrived with and any HU on it. Same
    warehouse and owner is not enough: the links themselves must hold.
    """
    from factoryflow.domain.inbound import (
        InboundLine,
        InboundOrder,
        Receipt,
        ReceiptLine,
        ReceiptVariance,
    )
    from factoryflow.domain.models import InventoryIdentity, Location

    variance = session.get(ReceiptVariance, variance_id)
    if variance is None:
        raise ScopeViolation("receipt variance is not available")
    receipt = session.get(Receipt, variance.receipt_id)
    if receipt is None:
        raise ScopeViolation("receipt variance has no receipt")
    scope.assert_warehouse(receipt.warehouse_id)
    scope.assert_owner(receipt.owner_id)

    receipt_line = session.get(ReceiptLine, variance.receipt_line_id)
    if receipt_line is None:
        raise ScopeViolation("receipt variance has no receipt line")
    if receipt_line.receipt_id != receipt.id:
        raise ScopeViolation("receipt variance line belongs to another receipt")
    if variance.kind == "over_receipt" and receipt_line.product_id is None:
        raise ScopeViolation("receipt variance line has no product")

    if receipt_line.inbound_line_id is not None:
        inbound_line = session.get(InboundLine, receipt_line.inbound_line_id)
        if inbound_line is None:
            raise ScopeViolation("receipt line has no inbound line")
        order = session.get(InboundOrder, inbound_line.order_id)
        if order is None:
            raise ScopeViolation("inbound line has no order")
        if order.id != receipt.inbound_order_id:
            raise ScopeViolation("receipt line belongs to another inbound order")
        if (order.warehouse_id, order.owner_id) != (receipt.warehouse_id, receipt.owner_id):
            raise ScopeViolation("inbound order disagrees with its receipt")
        if inbound_line.product_id != receipt_line.product_id:
            raise ScopeViolation("receipt line product disagrees with its inbound line")

    if receipt.dock_location_id is not None:
        dock = session.get(Location, receipt.dock_location_id)
        if dock is None or dock.warehouse_id != receipt.warehouse_id:
            raise ScopeViolation("receipt dock is not in this warehouse")

    # The excess keeps the identity it arrived with; that stock is part of the object.
    if variance.identity_id is not None:
        identity = session.get(InventoryIdentity, variance.identity_id)
        if identity is None:
            raise ScopeViolation("variance identity is not available")
        if identity.owner_id != receipt.owner_id:
            raise ScopeViolation("variance identity belongs to another owner")
        if identity.product_id != receipt_line.product_id:
            raise ScopeViolation("variance identity product disagrees with the line")
        if identity.uom != receipt_line.uom:
            raise ScopeViolation("variance identity unit disagrees with the line")
        # What will be posted must be the identity the variance recorded.
        # Batch agreement is decided on the *real* lot row, not just on a null check:
        # a variance with lot "L1" must not post against an identity in lot "L2", and
        # having a lot versus having none is likewise a mismatch.
        from factoryflow.domain.masterdata import Lot

        lot = session.get(Lot, identity.lot_id) if identity.lot_id is not None else None
        lot_code = lot.code if lot is not None else None
        if lot_code != (variance.lot_code or None):
            raise ScopeViolation(
                f"variance lot {variance.lot_code!r} disagrees with its identity lot "
                f"{lot_code!r}"
            )
        if variance.quality_status and variance.quality_status != identity.quality_status:
            raise ScopeViolation("variance quality status disagrees with its identity")
        if variance.hu_id != identity.hu_id:
            raise ScopeViolation("variance HU disagrees with its identity")
        scope.assert_owner(identity.owner_id)
    if variance.hu_id is not None:
        authorize_hu(session, scope, hu_id=variance.hu_id,
                     expected_owner=receipt.owner_id,
                     expected_warehouse=receipt.warehouse_id)
    return variance


def authorize_transfer_compensation(session: Session, scope: DataScope, task, *, plan=None):
    """Authorise a posted movement before it is compensated (W4-5 final).

    A task id, the current task state or "the objects happen to be in my warehouse"
    is not evidence of the compensation's scope. The caller passes the set that will
    actually be reversed (built under the lock); every object that set touches is
    authorised, and each object must **really belong** to the line it is stated for:

    - the posted line, its identity and its handling unit;
    - the CONFIRMED_ARRIVAL transit rows (identity, source and target location);
    - the original ledger rows of that task (evidence that something was posted);
    - the reservations that moved with the stock and are relocated back;
    - for the unposted remainder: the PENDING protection and the TransferLine.
    """
    from factoryflow.domain.models import InventoryIdentity, Location, StockLedger
    from factoryflow.domain.task import TaskLine
    from factoryflow.domain.transfer import TaskTransit, TransferLine

    authorize_task(session, scope, task)

    # The relationship between a transit row and its line is an authorisation fact,
    # not a bookkeeping detail: a row that names another identity/location set is a
    # different business object, so it is refused as out of scope (before any deeper
    # compensability check, which would report a rule error instead).
    from factoryflow.domain.task import TaskLine as _TaskLine

    for line in session.scalars(
        select(_TaskLine).where(_TaskLine.task_id == task.id).order_by(_TaskLine.line_no)
    ):
        if line.state != "posted":
            continue
        for transit in session.scalars(
            select(TaskTransit).where(TaskTransit.task_line_id == line.id)
        ):
            if transit.identity_id != line.identity_id:
                raise ScopeViolation("transit row identity disagrees with its line")
            for location_id in (transit.from_location_id, transit.to_location_id):
                if location_id is None:
                    raise ScopeViolation("transit row has no source/target location")
                location = session.get(Location, location_id)
                if location is None:
                    raise ScopeViolation("transit row location does not exist")
                scope.assert_warehouse(location.warehouse_id)

    if plan is None:
        from factoryflow.services.transfer_service import _compensation_plan

        plan = _compensation_plan(session, task)
    if not plan:
        raise ScopeViolation("task has no posted line to compensate")

    for entry in plan:
        line = entry.line
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise ScopeViolation("posted line has no resolvable identity")
        scope.assert_owner(identity.owner_id)
        if entry.identity.id != identity.id:
            raise ScopeViolation("compensation entry identity disagrees with its line")
        # The stock comes back *from* where it was posted *to*, so both ends and the
        # line's own source/target must agree with the transit set.
        for location_id in (
            entry.reverse_source_location_id,
            entry.reverse_target_location_id,
        ):
            if location_id is None:
                raise ScopeViolation("compensation location is missing")
            location = session.get(Location, location_id)
            if location is None:
                raise ScopeViolation("compensation location does not exist")
            scope.assert_warehouse(location.warehouse_id)
        if entry.reverse_source_location_id == entry.reverse_target_location_id:
            raise ScopeViolation("compensation source and target are the same location")
        if (
            line.from_location_id is not None
            and line.from_location_id != entry.reverse_target_location_id
        ):
            raise ScopeViolation("compensation target disagrees with the line's source")
        if (
            line.actual_to_location_id is not None
            and line.actual_to_location_id != entry.reverse_source_location_id
        ):
            raise ScopeViolation("compensation source disagrees with the line's target")

        confirmed = {t.id for t in entry.confirmed}
        if not confirmed:
            raise ScopeViolation("posted line has no confirmed arrival to compensate")
        for transit in entry.transits:
            if transit.task_line_id != line.id:
                raise ScopeViolation("transit row belongs to another line")
            if transit.identity_id != line.identity_id:
                raise ScopeViolation("transit row identity disagrees with its line")
            transit_identity = session.get(InventoryIdentity, transit.identity_id)
            if transit_identity is None:
                raise ScopeViolation("transit row has no resolvable identity")
            scope.assert_owner(transit_identity.owner_id)
            for location_id in (transit.from_location_id, transit.to_location_id):
                if location_id is None:
                    raise ScopeViolation("transit row has no source/target location")
                location = session.get(Location, location_id)
                if location is None:
                    raise ScopeViolation("transit row location does not exist")
                scope.assert_warehouse(location.warehouse_id)
            if transit.id in confirmed:
                if transit.state != "CONFIRMED_ARRIVAL":
                    raise ScopeViolation("confirmed transit row changed state")
                # The arrival put the pallet at the target, and the reverse move takes
                # it back: the transit's destination HU must be the line's HU.
                if line.hu_id is not None and transit.to_hu_id != line.hu_id:
                    raise ScopeViolation(
                        "confirmed transit HU disagrees with its line"
                    )
                if (
                    line.hu_id is None
                    and (transit.from_hu_id is not None or transit.to_hu_id is not None)
                ):
                    raise ScopeViolation("confirmed transit carries a HU but its line names none")
                if (
                    transit.from_location_id != entry.reverse_target_location_id
                    or transit.to_location_id != entry.reverse_source_location_id
                ):
                    raise ScopeViolation(
                        "confirmed transit endpoints disagree with the compensation pair"
                    )
            elif transit.state == "PENDING" and line.state == "posted":
                raise ScopeViolation(
                    "posted line still carries a PENDING transit; the set is ambiguous"
                )
        total = sum((_dec(t.qty) for t in entry.confirmed), _dec(0))
        if total != _dec(entry.qty):
            raise ScopeViolation(
                f"confirmed transit quantity {total} disagrees with compensation {entry.qty}"
            )
        if entry.hu_id is not None:
            authorize_hu(
                session,
                scope,
                hu_id=entry.hu_id,
                expected_owner=identity.owner_id,
                expected_warehouse=task.warehouse_id,
            )
        # The reservations relocated back are objects too: they must sit where the
        # stock is now, for this identity, and remain authorisable.
        for allocation in entry.pinned_allocations:
            if allocation.identity_id != identity.id:
                raise ScopeViolation("reservation allocation identity disagrees with its line")
            if allocation.location_id != entry.reverse_source_location_id:
                raise ScopeViolation(
                    "reservation allocation is not at the compensated destination"
                )
            allocation_location = session.get(Location, allocation.location_id)
            if allocation_location is None:
                raise ScopeViolation("reservation allocation location does not exist")
            scope.assert_warehouse(allocation_location.warehouse_id)
        if not entry.ledger_row_ids:
            raise ScopeViolation("posted line has no original movement in the ledger")
        ledger_rows = session.scalars(
            select(StockLedger).where(StockLedger.id.in_(entry.ledger_row_ids))
        ).all()
        if len(ledger_rows) != len(entry.ledger_row_ids):
            raise ScopeViolation("original ledger rows disappeared before compensation")
        for row in ledger_rows:
            if row.identity_id != line.identity_id:
                raise ScopeViolation(
                    "ledger row does not belong to this movement's identity"
                )
            if row.task_ref not in (None, "", task.task_no):
                raise ScopeViolation("ledger row names another task")
            row_location = session.get(Location, row.location_id)
            if row_location is None:
                raise ScopeViolation("ledger row location does not exist")
            scope.assert_warehouse(row_location.warehouse_id)

    # Unposted remainder: the PENDING protection and its TransferLine also change, and
    # both are objects in their own right - "same warehouse" is not their authorisation
    # (§2). Everything below runs on the *same* locked set the caller executes.
    from factoryflow.services.transfer_service import _order_for_task

    order = _order_for_task(session, task)
    if order is not None:
        scope.assert_warehouse(order.warehouse_id)
    for line in session.scalars(
        select(TaskLine).where(TaskLine.task_id == task.id).order_by(TaskLine.line_no)
    ):
        if line.state == "posted":
            continue
        for transit in session.scalars(
            select(TaskTransit).where(
                TaskTransit.task_line_id == line.id, TaskTransit.state == "PENDING"
            )
        ):
            if transit.task_line_id != line.id:
                raise ScopeViolation("pending transit belongs to another line")
            if transit.identity_id != line.identity_id:
                raise ScopeViolation(
                    "pending transit identity disagrees with its line (a same-owner "
                    "identity is still a different object)"
                )
            transit_identity = session.get(InventoryIdentity, transit.identity_id)
            if transit_identity is None:
                raise ScopeViolation("pending transit has no resolvable identity")
            scope.assert_owner(transit_identity.owner_id)
            if transit.from_location_id != line.from_location_id:
                raise ScopeViolation(
                    "pending transit source disagrees with the line it protects"
                )
            if (
                line.actual_to_location_id is not None
                and transit.to_location_id != line.actual_to_location_id
            ):
                raise ScopeViolation(
                    "pending transit target disagrees with the line it protects"
                )
            for location_id in (transit.from_location_id, transit.to_location_id):
                if location_id is None:
                    raise ScopeViolation("pending transit has no source/target location")
                location = session.get(Location, location_id)
                if location is None:
                    raise ScopeViolation("pending transit location does not exist")
                scope.assert_warehouse(location.warehouse_id)
                if location.warehouse_id != task.warehouse_id:
                    raise ScopeViolation(
                        "pending transit leaves the task's warehouse; the release is "
                        "not a same-warehouse compensation"
                    )
            # The transit records the HU actually carried on each side
            # (`from_hu_id` / `to_hu_id`); a pending release hands the claim back to
            # the line's HU, so both ends must be that HU when the line names one.
            if line.hu_id is not None:
                for transit_hu_id in (transit.from_hu_id, transit.to_hu_id):
                    if transit_hu_id != line.hu_id:
                        raise ScopeViolation(
                            "pending transit HU disagrees with its line"
                        )
            elif transit.from_hu_id is not None or transit.to_hu_id is not None:
                raise ScopeViolation(
                    "pending transit carries a HU but its line names none"
                )
        if line.hu_id is not None:
            authorize_hu(
                session,
                scope,
                hu_id=line.hu_id,
                expected_owner=session.get(InventoryIdentity, line.identity_id).owner_id,
                expected_warehouse=task.warehouse_id,
            )
        if line.transfer_line_id is not None:
            transfer_line = session.get(TransferLine, line.transfer_line_id)
            if transfer_line is None:
                raise ScopeViolation("cancelled task line names a missing transfer line")
            if order is None or transfer_line.order_id != order.id:
                raise ScopeViolation(
                    "task line names a transfer line of another transfer order"
                )
            if transfer_line.identity_id != line.identity_id:
                raise ScopeViolation(
                    "transfer line identity disagrees with the task line it cancelled"
                )
            if transfer_line.from_location_id != line.from_location_id:
                raise ScopeViolation("transfer line source disagrees with the task line")
            for transfer_location_id in (
                transfer_line.from_location_id,
                transfer_line.to_location_id,
            ):
                transfer_location = session.get(Location, transfer_location_id)
                if transfer_location is None:
                    raise ScopeViolation("transfer line location does not exist")
                scope.assert_warehouse(transfer_location.warehouse_id)
    return plan
