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

from sqlalchemy import ColumnElement, select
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


def _stock_balance_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.models import InventoryIdentity, StockBalance

    out: list[ColumnElement[bool]] = []
    if not scope.is_global:
        if scope.warehouse_ids:
            out.append(StockBalance.warehouse_id.in_(_in(scope.warehouse_ids)))
        else:
            out.append(StockBalance.warehouse_id.is_(None) & StockBalance.id.is_(None))
        if scope.owner_ids:
            out.append(
                StockBalance.identity_id.in_(
                    select(InventoryIdentity.id).where(
                        InventoryIdentity.owner_id.in_(_in(scope.owner_ids))
                    )
                )
            )
        else:
            out.append(StockBalance.identity_id.in_(select(InventoryIdentity.id)))
    return out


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
    out: list[ColumnElement[bool]] = []
    if not scope.warehouse_ids:
        raise ScopeViolation("ledger queries need a warehouse scope")
    out.append(StockLedger.warehouse_id.in_(_in(scope.warehouse_ids)))
    if scope.owner_ids:
        out.append(StockLedger.owner_id.in_(_in(scope.owner_ids)))
    return out


def _task_predicates(scope: DataScope) -> list[ColumnElement[bool]]:
    from factoryflow.domain.task import WarehouseTask

    if scope.is_global:
        return []
    if not scope.warehouse_ids:
        raise ScopeViolation("task queries need a warehouse scope")
    return [WarehouseTask.warehouse_id.in_(_in(scope.warehouse_ids))]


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


def _build_registry() -> dict[type, Callable[[DataScope], list[ColumnElement[bool]]]]:
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.inbound import InboundOrder, Receipt
    from factoryflow.domain.models import InventoryIdentity, Location, StockBalance, StockLedger
    from factoryflow.domain.outbound import OutboundOrder
    from factoryflow.domain.task import WarehouseTask

    return {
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
        return obj.warehouse_id, _owner_of_task_lines(session, obj.id)
    if isinstance(obj, TaskLine):
        return None, _owner_of_identity(session, obj.identity_id)
    raise KeyError(type(obj).__name__)


def _owner_of_task_lines(session: Session, task_id: int | None) -> int | None:
    from factoryflow.domain.task import TaskLine

    if task_id is None:
        return None
    return session.execute(
        select(TaskLine.identity_id).where(TaskLine.task_id == task_id).limit(1)
    ).scalar_one_or_none() and _owner_of_identity(
        session,
        session.execute(
            select(TaskLine.identity_id).where(TaskLine.task_id == task_id).limit(1)
        ).scalar_one_or_none(),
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


def scoped_query(stmt, model: type, scope: DataScope):
    """Apply the scope to a SELECT so the database, not the caller, filters."""
    return scope.apply(stmt, model)
