"""Which business objects an approval really covers (P0005.1 二次复审 §1).

An approval is not "for warehouse 7": it is for the concrete objects the capability will
touch, and those objects can span several owners (a rebuild) or several warehouses (a
return). This module reuses the RP-01 authorisation helpers to *prove* the objects inside
the requester's scope and returns the authorised sets - never a single scalar, never None.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from factoryflow.errors import ValidationError

#: Capabilities that take an approval and the business objects they bind.
HIGH_RISK = {
    "CAP-IN-011": "receipt_variance",
    "CAP-CNT-009": "count_variance",
    "CAP-MV-002": "transfer_compensation",
    "CAP-RET-002": "reverse_document",
    "CAP-RET-004": "reverse_document",
    "CAP-INV-016": "reservation_rebuild",
}


def approval_objects(
    session: Session, *, capability_id: str, payload: dict[str, Any], scope
) -> tuple[set[int], set[int]]:
    """Prove the objects inside `scope` and return (warehouse_ids, owner_ids).

    `scope` is the requester's verified `DataScope`; every helper below raises
    `ScopeViolation` for an object outside it, so a partially authorised subject is
    refused as a whole.
    """
    from factoryflow.security.authorization import (
        authorize_count_variance,
        authorize_receipt_variance,
        authorize_reservation_rebuild,
        authorize_reverse_document,
        authorize_transfer_compensation,
    )

    kind = HIGH_RISK.get(capability_id)
    if kind is None:
        raise ValidationError(f"{capability_id} does not take approvals")

    if kind == "receipt_variance":
        variance_id = payload.get("variance_id")
        if variance_id is None:
            raise ValidationError("a variance_id is required to authorise the approval")
        authorize_receipt_variance(session, scope, int(variance_id))
        from factoryflow.domain.inbound import Receipt, ReceiptVariance

        variance = session.get(ReceiptVariance, int(variance_id))
        receipt = session.get(Receipt, variance.receipt_id) if variance else None
        if receipt is None:
            raise ValidationError("the variance has no receipt")
        return {receipt.warehouse_id}, {receipt.owner_id}

    if kind == "count_variance":
        variance_id = payload.get("variance_id")
        if variance_id is None:
            raise ValidationError("a variance_id is required to authorise the approval")
        authorize_count_variance(session, scope, int(variance_id))
        from factoryflow.domain.models import InventoryIdentity, Location, StockBalance

        from factoryflow.domain.counting import CountPlan, CountScope, CountVariance

        variance = session.get(CountVariance, int(variance_id))
        plan = session.get(CountPlan, variance.plan_id) if variance else None
        if variance is None or plan is None:
            raise ValidationError("the count variance is not resolvable")
        warehouses = {plan.warehouse_id}
        owners: set[int] = set()
        for count_scope in session.query(CountScope).filter(
            CountScope.plan_id == plan.id
        ).all():
            location = session.get(Location, count_scope.location_id)
            if location is not None:
                warehouses.add(location.warehouse_id)
        for balance in session.query(StockBalance).filter(
            StockBalance.location_id.in_(
                [s.location_id for s in session.query(CountScope)
                 .filter(CountScope.plan_id == plan.id).all()]
            )
        ).all():
            identity = session.get(InventoryIdentity, balance.identity_id)
            if identity is not None:
                owners.add(identity.owner_id)
                scope.assert_owner(identity.owner_id)
        return warehouses, owners

    if kind == "transfer_compensation":
        task_id = payload.get("task_id")
        if task_id is None:
            raise ValidationError("a task_id is required to authorise the approval")
        from factoryflow.domain.task import WarehouseTask

        task = session.get(WarehouseTask, int(task_id))
        if task is None:
            raise ValidationError("the task is not resolvable")
        plan = authorize_transfer_compensation(session, scope, task)
        owners = {
            entry.identity.owner_id for entry in plan if entry.identity is not None
        }
        return {task.warehouse_id}, owners

    if kind == "reverse_document":
        # The document may not exist yet: the objects are the stock it names.
        from factoryflow.domain.models import InventoryIdentity, Location

        lines = payload.get("lines") or []
        if not lines:
            raise ValidationError("a reverse document needs its lines")
        warehouses = {int(payload["warehouse_id"])}
        owners: set[int] = set()
        for line in lines:
            identity = session.get(InventoryIdentity, int(line["identity_id"]))
            location = session.get(Location, int(line["location_id"]))
            if identity is None or location is None:
                raise ValidationError("the reverse line names an unknown object")
            scope.assert_warehouse(location.warehouse_id)
            scope.assert_owner(identity.owner_id)
            warehouses.add(location.warehouse_id)
            owners.add(identity.owner_id)
        receipt_id = payload.get("receipt_id")
        if receipt_id is not None:
            from factoryflow.domain.inbound import Receipt

            receipt = session.get(Receipt, int(receipt_id))
            if receipt is None:
                raise ValidationError("the originating receipt is unknown")
            scope.assert_warehouse(receipt.warehouse_id)
            scope.assert_owner(receipt.owner_id)
            warehouses.add(receipt.warehouse_id)
            owners.add(receipt.owner_id)
        return warehouses, owners

    # reservation rebuild: the whole warehouse, every owner taking part.
    from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
    from factoryflow.security.authorization import authorize_reservation_rebuild

    warehouse_id = payload.get("warehouse_id")
    if warehouse_id is None:
        raise ValidationError("a rebuild approval must name its warehouse")
    warehouse_id = int(warehouse_id)
    balances = session.query(StockBalance).filter(
        StockBalance.warehouse_id == warehouse_id
    ).all()
    keys = set()
    for balance in balances:
        keys.add((balance.location_id, balance.identity_id))
    seen = authorize_reservation_rebuild(
        session, scope, warehouse_id=warehouse_id, balances=balances, keys=keys
    )
    owners = {
        session.get(InventoryIdentity, identity_id).owner_id
        for identity_id in seen
        if session.get(InventoryIdentity, identity_id) is not None
    }
    warehouses = {warehouse_id}
    for location_id, _identity in keys:
        location = session.get(Location, location_id)
        if location is not None:
            warehouses.add(location.warehouse_id)
    return warehouses, owners
