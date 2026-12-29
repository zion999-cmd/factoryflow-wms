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
    "CAP-OPEN-002": "opening",
    "CAP-RES-015": "strategy",
    "CAP-KIT-002": "kit",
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

    if kind == "strategy":
        wh, owner = payload["warehouse_id"], payload["owner_id"]
        scope.assert_warehouse(wh)
        scope.assert_owner(owner)
        return {wh}, {owner}

    if kind == "opening":
        from factoryflow.services.opening import verify
        verify(session, scope, payload)
        return {payload["warehouse_id"]}, {payload["owner_id"]}

    if kind == "kit":
        from factoryflow.services import kitting

        kitting.inspect(session, scope, payload)
        return {payload["warehouse_id"]}, {payload["owner_id"]}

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
        if payload.get("action") == "restore_loss":
            from factoryflow.domain.models import Location

            location = session.get(Location, payload["location_id"]) if payload.get("location_id") else None
            if location is None or location.warehouse_id != task.warehouse_id:
                raise ValidationError("找回库存须核实原仓实际恢复库位。")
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
        warehouses = task_warehouses(session, task)
        for warehouse_id in warehouses:
            scope.assert_warehouse(warehouse_id)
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
        warehouses = task_warehouses(session, task)
        for warehouse_id in warehouses:
            scope.assert_warehouse(warehouse_id)
        return warehouses, owners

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


TASK_APPROVALS = ("CAP-TASK-005", "CAP-MV-002")


def task_warehouses(session, task):
    """完整任务范围。建议目标与实际目标都参与，不用其中一个覆盖另一个。"""
    from factoryflow.domain.models import Location
    from factoryflow.domain.task import TaskLine

    lines = session.execute(select(TaskLine.from_location_id, TaskLine.suggested_location_id,
                                   TaskLine.actual_to_location_id).filter_by(task_id=task.id)).all()
    ids = {value for line in lines for value in line if value is not None}
    sites = session.scalars(select(Location.warehouse_id).where(Location.id.in_(ids))).all()
    if not ids or len(sites) != len(ids):
        raise ValidationError("任务库位无法完整核实，请核查调拨实绩。")
    return {task.warehouse_id, *sites}


def task_visibility(row, scope, warehouse_id=None):
    """申请时的范围证明与当前任务同时成立。历史单只有发起仓时也按两端核对。"""
    from sqlalchemy import String, func, or_, true
    from factoryflow.domain.models import Location
    from factoryflow.domain.task import TaskLine, WarehouseTask

    if scope.is_global and warehouse_id is None:
        return true()
    ordinary = row.capability_id.not_in(TASK_APPROVALS)
    if not scope.is_global and not (scope.warehouse_ids and scope.owner_ids):
        return ordinary
    tasks = select(WarehouseTask.id.cast(String)).where(*scope.predicates(WarehouseTask))
    if warehouse_id is not None:
        outside = select(Location.id).where(Location.warehouse_id != warehouse_id)
        tasks = tasks.where(WarehouseTask.warehouse_id == warehouse_id,
            ~select(TaskLine.id).where(TaskLine.task_id == WarehouseTask.id, or_(
                TaskLine.from_location_id.in_(outside), TaskLine.suggested_location_id.in_(outside),
                TaskLine.actual_to_location_id.in_(outside))).exists())
    task_id = func.coalesce(row.scope["task_id"].as_string(), row.subject_facts["task_id"].as_string())
    return or_(ordinary, task_id.in_(tasks))


def task_proof_matches(session, row, *, review=None):
    """按实作范围核对历史批准，无完整证据时不得继续执行。"""
    from factoryflow.domain.task import WarehouseTask

    if row.capability_id not in TASK_APPROVALS:
        return True
    subject = row.scope or {}
    facts = row.subject_facts or {}
    task_id = subject.get("task_id") or facts.get("task_id")
    task = session.get(WarehouseTask, task_id) if task_id else None
    if task is None:
        return False
    try:
        if task_warehouses(session, task) != set(row.warehouse_ids or []):
            return False
        if row.capability_id == "CAP-TASK-005":
            from factoryflow.services.transfer_service import loss_scope, restore_scope

            action = subject.get("action")
            facts = loss_scope(session, task, include_pending=action == "mark_lost")
            if subject.get("loss_digest") != facts["loss_digest"]:
                return False
            if review is not None:
                review["quantities"] = [{"qty": f["qty"], "uom": f["uom"]} for f in facts["loss_facts"]]
            if action == "restore_loss":
                current = restore_scope(session, task, location_id=subject.get("location_id"),
                                        qty=(row.subject_facts or {}).get("qty"))
                if subject.get("restore_digest") != current["restore_digest"]:
                    return False
                from factoryflow.domain.models import Location

                code = session.scalar(select(Location.code).where(
                    Location.id == subject.get("location_id"), Location.warehouse_id == task.warehouse_id))
                if review is not None:
                    review["restore_location"] = code
                return code is not None
        return True
    except ValidationError:
        return False

def visible_to(row, principal, permissions):
    """Approval inbox predicate before aggregation, shared with the workbench."""
    from sqlalchemy import and_, or_

    participant = or_(
        row.requested_by == principal,
        row.decided_by == principal,
        row.approved_for == principal,
        row.requester_delegator == principal,
    )
    if not {"approval.read", "approval.decide"} <= set(permissions):
        return participant
    return or_(participant, and_(
        row.status.in_(("requested", "approved")),
        row.requested_by != principal,
        or_(row.requester_delegator.is_(None), row.requester_delegator != principal),
    ))
