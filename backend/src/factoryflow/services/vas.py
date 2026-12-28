"""Warehouse value-added work. Task evidence and actual HU postings remain distinct."""

from decimal import Decimal as D
from types import SimpleNamespace
from sqlalchemy import func, select
from factoryflow.audit import record_audit
from factoryflow.domain.task import (
    WarehouseTask as Task,
    TaskLine,
    TaskExecution,
    TaskEvidence,
    TASK_OPEN,
)
from factoryflow.domain.models import (
    Location,
    Product,
    Warehouse,
    InventoryIdentity as Item,
    StockLedger,
    PostingCommand,
)
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation, PermissionDenied
from factoryflow.security.authorization import authorize_task
from factoryflow.services import (
    task_service as tasks,
    hu_service,
    incident_repack,
    resource_service,
    transfer_service,
    inventory_service as inventory,
    shelf_life,
    printing,
)
from factoryflow.services.document_review_service import _lock, _author

READ = ("task.read", "stock.read")
BOOK = (*READ, "task.write")
WORK = (*READ, "task.execute")
PACK = (*WORK, "task.post", "hu.write")
PACKING = ("bundle", "repack")


def require(test, msg):
    if not test:
        raise ConflictError(msg)


def _scope(scope, b):
    scope.assert_warehouse(b["warehouse_id"])
    scope.assert_owner(b["owner_id"])


def _base(scope, b):
    _scope(scope, b)
    return select(Task).where(
        *scope.predicates(Task),
        Task.kind == "vas",
        Task.warehouse_id == b["warehouse_id"],
        Task.params["owner_id"].as_integer() == b["owner_id"],
    )


def _detail(db, task):
    return dict(
        task_id=task.id,
        number=task.task_no,
        operation=task.params["operation"],
        instruction=task.note,
        state=task.state,
        assignee=task.assigned_to,
        location=task.params["location"],
        target=task.params.get("target"),
        proof=task.params.get("proof"),
        reason=task.cancel_reason,
        problem=task.params.get("problem"),
        rows=task.params["planned"],
        version=task.params["version"],
    )


def page(db, scope, b):
    stmt = _base(scope, b)
    if b.get("open_only"):
        stmt = stmt.where(Task.state.in_(TASK_OPEN))
    if b.get("search"):
        stmt = stmt.where(Task.task_no.icontains(b["search"], autoescape=True))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    tasks_page = db.scalars(
        stmt.order_by(Task.id.desc())
        .offset(b.get("offset", 0))
        .limit(b.get("limit", 20))
    )
    return dict(total=total, rows=[_detail(db, t) for t in tasks_page])


def _material(db, scope, b, location, operation, target_id, rows, *, task_id=None):
    wh, owner = b["warehouse_id"], b["owner_id"]
    site = SimpleNamespace(warehouse_id=wh, owner_id=owner, location_id=location)
    loc = db.get(Location, location)
    if not loc or loc.warehouse_id != wh:
        raise ScopeViolation("请核实作业库位。")
    account = db.get(Owner, owner)
    if not account:
        raise ScopeViolation("请核实作业货主。")
    tasks._lock_target_locations(db, [loc.id])
    db.refresh(loc)
    require(
        loc.active
        and not resource_service.stack_of(db, location_id=loc.id)
        and loc.kind in tasks.STORAGE_KINDS
        and db.get(Warehouse, wh).active
        and account.active,
        "请核实仓库、货主及存储库位。",
    )
    packing = operation in PACKING
    target = None
    if packing:
        if not target_id:
            raise ValidationError("请选同位空容器。")
        target = incident_repack._container(db, scope, site, target_id)
        require(
            target.status == "empty"
            and not hu_service.contents(db, target, include_nested=True)
            and not hu_service._open_holds_for(db, [target_id], []),
            "目标必须为空且未受保护。",
        )
    elif target_id:
        raise ValidationError("贴标和检查不换装。")
    require(len({r["identity_id"] for r in rows}) == len(rows), "同一身份请合为一行。")
    if operation != "bundle":
        require(len(rows) == 1, "单项作业请仅选一条库存。")
    planned = []
    for n, r in enumerate(rows, 1):
        item = db.get(Item, r["identity_id"])
        if not item or item.owner_id != owner:
            raise ScopeViolation("请核实来源货主。")
        p = db.get(Product, item.product_id)
        require(
            p.active
            and p.owner_id in (None, owner)
            and item.quality_status == "AVAILABLE",
            "请核实物料及质量。",
        )
        qty = D(r["qty"])
        validate_stock_quantity(p, qty, item.uom)
        require(
            qty > 0
            and inventory.available(
                db, identity_id=item.id, location_id=loc.id
            ).allocatable
            >= qty,
            "可用库存不足，核对位置、冻结、在途及占用。",
        )
        shelf_life.require_identity(db, item.id, wh)
        if item.hu_id:
            source = incident_repack._container(db, scope, site, item.hu_id)
            require(
                source.location_id == loc.id
                and source.id != target_id
                and operation != "bundle",
                "请核对原容器，简单组合使用同位散件。",
            )
        labels = inventory.identity_labels(db, item)
        planned.append(
            dict(
                line=n,
                identity_id=item.id,
                sku=p.sku,
                qty=str(qty),
                uom=item.uom,
                **labels,
            )
        )
    if operation == "bundle":
        require(len({r["sku"] for r in planned}) >= 2, "简单组合应包含至少两种物料。")
    conflicts = (
        select(Task.id)
        .join(TaskLine)
        .where(
            Task.kind == "vas",
            Task.state.in_(TASK_OPEN),
            Task.warehouse_id == wh,
            (
                (TaskLine.from_location_id == loc.id)
                & TaskLine.identity_id.in_([r["identity_id"] for r in rows])
            )
            | (
                Task.params["target_id"].as_integer() == target_id
                if target_id
                else False
            ),
        )
    )
    if task_id:
        conflicts = conflicts.where(Task.id != task_id)
    require(not db.scalar(conflicts), "已有在办增值任务，请核对来源和目标。")
    return loc, target, planned


def _book(db, scope, b):
    op = b["operation"]
    loc, target, planned = _material(
        db, scope, b, b["location_id"], op, b.get("target_id"), b["rows"]
    )
    note = b["instruction"].strip()
    require(note and b["number"].strip(), "请填写作业号和现场指令。")
    wh = b["warehouse_id"]
    number = f"VAS-{wh}-{b['number'].strip()}"
    require(
        not db.scalar(select(Task.id).where(Task.task_no == number)),
        "作业号已使用，请核对原任务。",
    )
    task = Task(
        task_no=number,
        kind="vas",
        source_type="vas",
        warehouse_id=wh,
        note=note,
        params=dict(
            operation=op,
            version=1,
            location=loc.code,
            owner_id=b["owner_id"],
            target_id=b.get("target_id"),
            target=target.code if target else None,
            planned=planned,
        ),
    )
    task.lines = [
        TaskLine(
            line_no=r["line"],
            identity_id=r["identity_id"],
            product_id=(item := db.get(Item, r["identity_id"])).product_id,
            hu_id=item.hu_id,
            qty=D(r["qty"]),
            uom=r["uom"],
            from_location_id=loc.id,
            suggested_location_id=loc.id,
        )
        for r in planned
    ]
    db.add(task)
    db.flush()
    authorize_task(db, scope, task)
    return task


def _move(db, scope, t, loc, target, line, actor, note):
    source = db.get(Item, line.identity_id)
    ref = f"vas-{t.id}-{line.id}"
    params = dict(
        identity_id=source.id, qty=line.qty, command_ref=ref, actor=actor, reason=note
    )
    if source.hu_id:
        site = SimpleNamespace(
            warehouse_id=t.warehouse_id,
            owner_id=t.params["owner_id"],
            location_id=loc.id,
        )
        old = incident_repack._container(db, scope, site, source.hu_id)
        target.location_id = loc.id
        db.flush()
        new = hu_service.repack(db, from_hu=old, to_hu=target, **params)
        if not hu_service.contents(db, old):
            old.status = "empty"
        target.status = "loading"
        ref += ":repack"
    else:
        new = hu_service.load(db, hu=target, location_id=loc.id, **params)
        ref += ":load"
    db.flush()
    command = db.scalar(
        select(PostingCommand.id).where(PostingCommand.command_ref == ref)
    )
    ledger = db.execute(
        select(StockLedger.identity_id, StockLedger.qty_change).where(
            StockLedger.command_id == command, StockLedger.location_id == loc.id
        )
    ).all()
    item = db.get(Item, new)
    require(
        command
        and target.location_id == loc.id
        and item.hu_id == target.id
        and incident_repack._facts_of_identity(source)
        == incident_repack._facts_of_identity(item)
        and len(ledger) == 2
        and dict(ledger) == {source.id: -line.qty, new: line.qty},
        "换装位置、实物身份或流水未能对账。",
    )
    return dict(command_id=command, identity_id=new)


def _complete(db, scope, t, b, actor, packing):
    p = t.params
    op = p["operation"]
    require((op in PACKING) == packing, "请通过对应岗位办理。")
    lines = t.lines
    loc, target, planned = _material(
        db,
        scope,
        b,
        lines[0].from_location_id,
        op,
        p.get("target_id"),
        [dict(identity_id=l.identity_id, qty=str(l.qty)) for l in lines],
        task_id=t.id,
    )
    require(
        len(lines) == len(p["planned"]) == len(b["observed"])
        and b["location"] == loc.code == p["location"]
        and (target.code if target else None) == p.get("target") == b.get("target"),
        "任务明细、库位或容器不符。",
    )
    note = b["evidence"].strip()
    require(note, "请提供现场完成依据。")
    require(op == "label" or "label" not in b, "非贴标作业不登记标签。")
    for line, r, old, actual in zip(
        lines, planned, p["planned"], b["observed"], strict=True
    ):
        require(
            line.from_location_id == loc.id
            and line.hu_id == db.get(Item, line.identity_id).hu_id
            and {**r, "qty": old["qty"]} == old
            and D(old["qty"]) == line.qty
            and D(actual["qty"]) == line.qty
            and all(
                (actual.get(k) or None) == r[k] for k in ("sku", "lot", "serial", "hu")
            ),
            "请逐行核实原批次、序列、容器和实数。",
        )
        if op == "label":
            require(
                b.get("label") == printing._label("", "product", r["sku"]),
                "请复扫实物上的标准物料标签。",
            )
    tasks._transition(t, "confirmed")
    t.confirmed_at = tasks._now()
    proof = dict(
        evidence=note, label=b.get("label"), observed=b["observed"], commands=[]
    )
    for line in lines:
        line.state = "confirmed"
        line.confirmed_qty = line.qty
        line.confirmed_at = t.confirmed_at
        line.actual_to_location_id = loc.id
        event = TaskExecution(
            task_line_id=line.id, actor=actor, kind="confirm", qty=line.qty, note=note
        )
        db.add(event)
        db.flush()
        db.add(
            TaskEvidence(execution_id=event.id, kind="manual", value=note, actor=actor)
        )
        if op == "label":
            db.add(
                TaskEvidence(
                    # Store decoded SKU here. The complete FF1 scan remains in the proof.
                    execution_id=event.id,
                    kind="scan",
                    value=planned[0]["sku"],
                    actor=actor,
                )
            )
        if target:
            proof["commands"].append(
                _move(db, scope, t, loc, target, line, actor, note)
            )
    t.params = {**p, "proof": proof}
    tasks._transition(t, "posted")
    t.posted_at = tasks._now()
    for line in lines:
        line.state = "posted"
        line.posted_at = t.posted_at
        line.posted_qty = line.qty
        db.add(
            TaskExecution(
                task_line_id=line.id,
                actor=actor,
                kind="post",
                qty=line.qty,
                note="实物转换" if packing else "作业登记，无库存变动",
            )
        )
    db.flush()
    tasks.close_task(db, t.id, actor=actor)


def execute(db, scope, context, b, rights):
    from factoryflow.api.identity_review import locked_person

    actor = locked_person(db, context, rights)
    _scope(scope, b)
    wh = b["warehouse_id"]
    _lock(db, wh)
    for right in rights:
        _author(db, actor, right, wh, b["owner_id"])
    action = b["action"]
    if action == "book":
        task = _book(db, scope, b)
    else:
        task = db.scalar(
            _base(scope, b).where(Task.id == b["task_id"]).with_for_update()
        )
        if not task:
            raise ScopeViolation("无法取得此任务。")
        authorize_task(db, scope, task)
        require(
            task.params["version"] == b["version"] and task.state in TASK_OPEN,
            "任务已更新，请重新核对。",
        )
        if action == "cancel":
            tasks.cancel_task(
                db,
                task.id,
                reason=b["reason"].strip(),
                actor=actor,
                scope=scope,
                release_demand=False,
            )
        elif action == "claim":
            require(task.state == "created", "任务已被认领。")
            if task.params["operation"] in PACKING:
                for right in PACK:
                    _author(db, actor, right, wh, b["owner_id"])
            tasks.assign_task(db, task.id, assignee=actor, actor=actor, scope=scope)
            tasks.start_task(db, task.id, actor=actor)
        else:
            if task.assigned_to != actor:
                raise PermissionDenied("仅认领人可办理。")
            require(task.state == "in_progress", "请先认领未完成任务。")
            if action == "problem":
                reason = b["reason"].strip()
                require(reason, "请说明异常。")
                task.params = {**task.params, "problem": reason}
                transfer_service.mark_exception(
                    db, task.id, reason_code="vas_problem", note=reason, actor=actor
                )
            else:
                _complete(db, scope, task, b, actor, rights == PACK)
        task.params = {**task.params, "version": task.params["version"] + 1}
    db.flush()
    record_audit(
        db,
        action="vas." + action,
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={
            "number": task.task_no,
            "operation": task.params["operation"],
            "version": task.params["version"],
            "state": task.state,
            "reason": b.get("reason"),
        },
    )
    return _detail(db, task)
