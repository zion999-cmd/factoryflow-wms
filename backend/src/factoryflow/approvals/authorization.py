"""Which business objects an approval really covers (P0005.1 二次复审 §1).

An approval is not "for warehouse 7": it is for the concrete objects the capability will
touch, and those objects can span several owners (a rebuild) or several warehouses (a
return). This module reuses the RP-01 authorisation helpers to *prove* the objects inside
the requester's scope and returns the authorised sets - never a single scalar, never None.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from sqlalchemy import select

from factoryflow.errors import ValidationError

#: Capabilities that take an approval and the business objects they bind.
HIGH_RISK = {
    "CAP-IN-012": "receipt_short",
    "CAP-IN-011": "receipt_variance",
    "CAP-CNT-009": "count_variance",
    "CAP-MV-002": "transfer_compensation",
    "CAP-RET-002": "reverse_document",
    "CAP-RET-004": "reverse_document",
    "CAP-INV-016": "reservation_rebuild",
    # P0005.5: releasing quarantine/blocked stock, or blocking sellable stock, changes what
    # may be picked - it is a consequential decision and takes an approval.
    "CAP-IE-003": "quality_transition",
    # P0005.5 C: writing off lost stock is a consequential decision with a real posting.
    "CAP-TASK-005": "loss_write_off",
}


def select_balance(session, identity_id: int, location_id: int):
    from factoryflow.domain.models import StockBalance

    return session.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity_id,
        StockBalance.location_id == location_id))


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
        authorize_hu,
        authorize_receipt_variance,
        authorize_reservation_rebuild,
        authorize_reverse_document,
        authorize_transfer_compensation,
    )

    kind = HIGH_RISK.get(capability_id)
    if kind is None:
        raise ValidationError(f"{capability_id} does not take approvals")

    if kind == "quality_transition":
        # The subject is the stock identity and the location it sits at: the approval must
        # prove both inside the requester's scope, not just "a warehouse".
        from factoryflow.domain.models import InventoryIdentity, Location, StockBalance

        from factoryflow.security.authorization import authorize_object

        identity_id = payload.get("identity_id")
        location_id = payload.get("location_id")
        if identity_id is None or location_id is None:
            raise ValidationError(
                "a quality approval needs the stock identity and its location")
        identity = session.get(InventoryIdentity, int(identity_id))
        location = session.get(Location, int(location_id))
        if identity is None or location is None:
            raise ValidationError("the approved stock or location does not exist")
        authorize_object(session, scope, identity)
        authorize_object(session, scope, location)
        if identity.hu_id is not None:
            authorize_hu(session, scope, hu_id=identity.hu_id,
                         expected_owner=identity.owner_id,
                         expected_warehouse=location.warehouse_id)
        balance = select_balance(session, identity.id, location.id)
        if balance is None:
            raise ValidationError("the approved stock is not at that location")
        return {location.warehouse_id}, {identity.owner_id}

    if kind == "receipt_short":
        from factoryflow.services.receipt_settlement import authorize

        receipt, _ = authorize(session, payload["receipt_id"], scope)
        return {receipt.warehouse_id}, {receipt.owner_id}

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

    if kind == "loss_write_off":
        # The approval must prove the loss task and every owner whose stock it writes off.
        task_id = payload.get("task_id")
        if task_id is None:
            raise ValidationError("a task_id is required to authorise a loss write-off")
        from factoryflow.domain.task import TaskLine, WarehouseTask
        from factoryflow.domain.models import InventoryIdentity

        task = session.get(WarehouseTask, int(task_id))
        if task is None:
            raise ValidationError("the task is not resolvable")
        scope.assert_warehouse(task.warehouse_id)
        owners: set[int] = set()
        for line in session.scalars(select(TaskLine).where(
                TaskLine.task_id == task.id)).all():
            identity = session.get(InventoryIdentity, line.identity_id)
            if identity is None:
                raise ValidationError("a task line has no resolvable identity")
            scope.assert_owner(identity.owner_id)
            owners.add(identity.owner_id)
        if not owners:
            raise ValidationError("a task without lines cannot be written off")
        return {task.warehouse_id}, owners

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
