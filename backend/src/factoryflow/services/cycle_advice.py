"""按整库位提出盘点建议。业务事实变化后，旧建议不得直接开盘。"""

from datetime import timedelta
from sqlalchemy import func, select
from factoryflow.domain.models import Location, StockBalance, InventoryIdentity
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.domain.counting import CountScope, CountPlan, CountItem
from factoryflow.domain.schedules import Record
from factoryflow.services import abc_service
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation


def locations(p):
    return (
        select(Location)
        .filter_by(warehouse_id=p["warehouse_id"], active=True)
        .order_by(Location.code, Location.id)
    )


def settings(p):
    cfg = p.get("cycle")
    if not cfg or p["dispatch"]:
        raise ValidationError("请指定各级间隔，开盘必须人工确认。")
    return cfg


def inspect_location(db, s):
    from factoryflow.services.duty import digest

    site = s.source_id
    # Never freeze another owner's material by endorsing a single-owner suggestion.
    balance = (
        select(StockBalance, InventoryIdentity)
        .outerjoin(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == site)
        .order_by(StockBalance.id)
    )
    active = db.scalar(
        select(CountScope.id).filter_by(location_id=site, state="active").limit(1)
    )
    if active:
        return dict(status="busy")
    raw = list(db.execute(balance))
    if any(not i or i.owner_id != s.owner_id for b, i in raw):
        raise ScopeViolation("整库位范围不符，需人工核实。")
    inventory = [(b, i) for b, i in raw if b.on_hand or b.held or b.reserved]
    keys = {i.product_id for _, i in inventory}
    last = db.scalar(
        select(func.max(CountPlan.closed_at))
        .join(CountScope, CountScope.plan_id == CountPlan.id)
        .where(
            CountPlan.warehouse_id == s.warehouse_id,
            CountScope.location_id == site,
            CountPlan.state == "closed",
            CountPlan.recovery_issue.is_(None),
            CountPlan.scope_kind != "product",
            select(CountItem.id)
            .filter_by(location_id=site)
            .where(CountItem.plan_id == CountPlan.id)
            .exists(),
        )
    )
    cfg = s.settings["cycle"]
    events = []
    if cfg["short"]:
        stmt = (
            select(TaskExecution, WarehouseTask.task_no)
            .join(TaskLine, TaskExecution.task_line_id == TaskLine.id)
            .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
            .join(InventoryIdentity, InventoryIdentity.id == TaskLine.identity_id)
            .where(
                WarehouseTask.warehouse_id == s.warehouse_id,
                WarehouseTask.kind == "pick",
                InventoryIdentity.owner_id == s.owner_id,
                TaskLine.from_location_id == site,
                TaskExecution.kind == "confirm",
                TaskExecution.short_reason.is_not(None),
            )
        )
        if last:
            stmt = stmt.where(TaskExecution.at > last)
        event = db.execute(
            stmt.order_by(TaskExecution.at.desc(), TaskExecution.id.desc()).limit(1)
        ).first()
        if event:
            e, no = event
            events.append(
                dict(id=e.id, task=no, at=e.at.isoformat(), reason=e.short_reason)
            )
    if not keys and not events:
        return dict(status="empty")
    classes = {
        abc_service.class_of(
            db, warehouse_id=s.warehouse_id, owner_id=s.owner_id, product_id=k
        )["class"]
        for k in keys
    }
    days = min((cfg[category] for category in classes), default=None)
    now = db.scalar(select(func.clock_timestamp()))
    status = (
        "short"
        if events
        else "due"
        if not last or last + timedelta(days=days) <= now
        else "current"
    )
    result = dict(
        status=status,
        classes=sorted(classes),
        days=days,
        previous=last.isoformat() if last else None,
        events=events,
        identities=len(inventory),
    )
    result["digest"] = digest(
        dict(
            settings=s.settings,
            facts=result,
            stock=[
                (i.id, str(b.on_hand), str(b.held), str(b.reserved))
                for b, i in inventory
            ],
        )
    )
    return result


def check(db, s):
    facts = inspect_location(db, s)
    if facts["status"] not in ("short", "due"):
        return "checked", dict(count=facts)
    previous = db.scalar(select(Record).filter_by(schedule_id=s.id, version=s.version))
    prior = (previous.evidence.get("count") or {}) if previous else {}
    facts["since"] = (
        prior["since"]
        if previous
        and previous.outcome == "suggested"
        and prior.get("digest") == facts["digest"]
        else s.version + 1
    )
    return "suggested", dict(count=facts)


def open_plan(db, ctx, s, p):
    from factoryflow.api.capability_api import _registry
    from factoryflow.capabilities.client import CapabilityClient

    if s.state != "active":
        raise ConflictError("请先完成值守复核。")
    record = db.scalar(
        select(Record).filter_by(
            schedule_id=s.id, version=s.version, outcome="suggested"
        )
    )
    if not record or record.evidence["count"]["digest"] != p["digest"]:
        raise ConflictError("需选择当前有效的盘点建议。")
    facts = inspect_location(db, s)
    if facts["status"] not in ("short", "due") or facts["digest"] != p["digest"]:
        raise ConflictError("库位、库存、分级或盘点状态变化，请重新检查。")
    result = CapabilityClient(db, context=ctx, registry=_registry()).invoke(
        "CAP-CNT-001",
        dict(
            warehouse_id=s.warehouse_id,
            plan_no=p["plan_no"],
            scope_kind="locations",
            locations=[s.source_id],
            policy="full" if facts["status"] == "short" else "cycle",
            note=p["reason"],
        ),
    )
    return "opened", dict(
        plan=result, count=record.evidence["count"], reason=p["reason"]
    )
