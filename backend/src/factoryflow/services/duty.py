"""到期票据在原业务事务中消费。调度无权替代审批、过账或实物确认。"""

from datetime import timedelta
from decimal import Decimal
import hashlib
import json
from sqlalchemy import func, select
from factoryflow.audit.service import record_audit
from factoryflow.domain.schedules import Schedule, Record
from factoryflow.services import alert_service, risk_facts, production_service
from factoryflow.domain.alerts import Rule as AlertRule
from factoryflow.domain.masterdata import ReplenishmentRule as Rule
from factoryflow.domain.models import Location, Product
from factoryflow.errors import AppError, ConflictError
from factoryflow.identity import AppPrincipal, principal_permissions, principal_scopes
from factoryflow.security import PermissionDenied, ScopeViolation, SecurityError
from factoryflow.services import cycle_advice
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock
from factoryflow.services.locked_access import require_current
from factoryflow.services.report_sources import SOURCES

KINDS = {"replenish": {"stock.read", "task.read", "task.write"}}
KINDS["cycle"] = {"stock.read", "count.read", "outbound.read"}
KINDS.update(
    {
        "risk." + topic: alert_service.required(dict(action="scan", kind=topic))
        for topic in risk_facts.CATALOG
    }
)

REPORTS = {"r."+k: set(v["permissions"]) for k,v in SOURCES.items() if k!="review"}
KINDS.update(REPORTS)
PAGE = 30


def rights(n, p):
    base = {
        1: "schedule.read",
        2: "schedule.manage",
        3: "schedule.run",
        4: "schedule.run",
        5: "count.write",
    }[n]
    extra = (
        {"schedule.read", "strategy.manage"}
        if n == 2 or (n == 1 and p.get("action") == "preview")
        else set()
    )
    if extra and p["kind"].startswith("risk."):
        extra = {"schedule.read", "alert.configure"}
    if p["kind"] == "cycle" and (extra or n == 5):
        extra = {"schedule.read", "schedule.manage", "count.write"}
    return KINDS[p["kind"]] | {base} | extra


def gate(ctx, n):
    if ctx.delegation or ctx.principal.principal_type.value != (
        "service" if n in (3, 4) else "user"
    ):
        raise PermissionDenied("仅允许指定值守服务或本人管理岗位操作。")
    if n in (3, 4) and "*.global" in ctx.permissions:
        raise PermissionDenied("请使用明确限定范围的专用服务。")


def person(db, a, kind, required, wh, owner):
    if not a or a.status != "active" or a.kind != kind:
        raise PermissionDenied("责任主体不可用。")
    have = principal_permissions(db, a)
    if not required <= have or kind == "service" and "*.global" in have:
        raise PermissionDenied("责任主体授权不足。")
    warehouses, owners = principal_scopes(db, a)
    if "*.global" not in have and (wh not in warehouses or owner not in owners):
        raise ScopeViolation()
    return a


def bound(p):
    return dict(warehouse_id=p["warehouse_id"], owner_id=p["owner_id"])


def within(p):
    return dict(**bound(p), kind=p["kind"])


def sources(p):
    if p["kind"] == "cycle":
        return cycle_advice.locations(p)
    if p["kind"].startswith("risk."):
        return (
            select(AlertRule)
            .filter_by(**bound(p), enabled=True, kind=p["kind"][5:])
            .order_by(AlertRule.id)
        )
    return select(Rule).filter_by(**bound(p), enabled=True).order_by(Rule.id)


def source(db, row):
    if isinstance(row, Location):
        return dict(source_id=row.id, label=row.code)
    if isinstance(row, AlertRule):
        sku = (
            production_service.product_for(
                db, row.owner_id, row.product_id, active=False
            ).sku
            if row.product_id
            else "全仓当前货主"
        )
        recipient = alert_service._target(
            db,
            dict(warehouse_id=row.warehouse_id, owner_id=row.owner_id, kind=row.kind),
            row.recipient,
        )
        unit = risk_facts.CATALOG[row.kind][2]
        threshold = "固定条件" if unit == "固定" else f"{row.threshold} {unit}"
        return dict(
            source_id=row.id,
            label=f"{sku} · {threshold} → {recipient}",
            recipient=row.recipient,
            topic=row.kind,
            revision=row.version,
            product=row.product_id,
            threshold=str(row.threshold),
            severity=row.severity,
        )

    target = db.get(Location, row.to_location_id)
    start = db.get(Location, row.from_location_id) if row.from_location_id else None
    if (
        not target
        or target.warehouse_id != row.warehouse_id
        or (
            row.from_location_id
            and (not start or start.warehouse_id != row.warehouse_id)
        )
    ):
        raise ScopeViolation()
    sku = db.get(Product, row.product_id).sku
    return dict(
        source_id=row.id,
        label=f"{sku} · {start.code if start else '自动选源'} → {target.code}",
        product=row.product_id,
        origin=row.from_location_id,
        target=target.id,
        minimum=str(row.min_level),
        level=str(row.target_level),
        safety=str(row.safety_stock),
        batch=str(row.batch_qty) if row.batch_qty else None,
        uom=row.uom,
    )


def policy(db, p):
    options = {}
    if p["kind"] == "cycle":
        options["cycle"] = cycle_advice.settings(p)
    elif "cycle" in p:
        raise ConflictError("非盘点排程不接受盘点周期。")
    if p["kind"].startswith("risk.") and p["dispatch"]:
        raise ConflictError("风险巡检只通知责任人，不能派工作业。")
    row = db.scalar(sources(p).filter_by(id=p["source_id"]))
    if not row:
        raise ConflictError("策略不可用，请重新核实。")
    a = person(
        db,
        db.get(AppPrincipal, p["worker_id"]),
        "service",
        rights(4, p),
        p["warehouse_id"],
        p["owner_id"],
    )
    return dict(
        **within(p),
        worker_id=a.id,
        worker=a.code,
        minutes=p["minutes"],
        dispatch=p["dispatch"],
        source=source(db, row),
        **options,
    )


def digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def view(s):
    return dict(
        schedule_id=s.id,
        version=s.version,
        state=s.state,
        due=s.due_at.isoformat(),
        failures=s.failures,
        **s.settings,
    )


def record(db, s, actor, due, outcome, evidence, actor_type):
    db.flush()
    db.add(
        Record(
            schedule_id=s.id,
            version=s.version,
            due_at=due,
            actor=actor,
            outcome=outcome,
            evidence=evidence,
        )
    )
    record_audit(
        db,
        action="duty.recorded",
        entity_type="duty_schedule",
        entity_id=s.id,
        actor_id=actor,
        actor_type=actor_type,
        metadata=dict(outcome=outcome, version=s.version),
    )
    return dict(**view(s), outcome=outcome, evidence=evidence)


def page(db, q, p, convert):
    batch = list(db.scalars(q.offset(p.get("offset", 0)).limit(PAGE + 1)))
    return dict(rows=[convert(x) for x in batch[:PAGE]], more=len(batch) > PAGE)


def read(db, p, q):
    act = p["action"]
    if act == "sources":
        return page(
            db,
            sources(p),
            p,
            lambda r: dict(
                **source(db, r),
                version=db.scalar(
                    select(Schedule.version).filter_by(**within(p), source_id=r.id)
                )
                or 0,
            ),
        )
    if act == "workers":
        workers = []
        for a in db.scalars(
            select(AppPrincipal)
            .filter_by(kind="service", status="active")
            .order_by(AppPrincipal.id)
        ):
            try:
                person(db, a, "service", rights(4, p), p["warehouse_id"], p["owner_id"])
            except SecurityError:
                continue
            workers.append(dict(worker_id=a.id, label=a.code))
        i = p.get("offset", 0)
        return dict(rows=workers[i : i + PAGE], more=len(workers) > i + PAGE)
    if act == "history":
        stmt = (
            select(Record)
            .where(
                Record.schedule_id.in_(
                    q.filter_by(id=p["schedule_id"]).with_only_columns(Schedule.id)
                )
            )
            .order_by(Record.version.desc())
        )
        return page(
            db,
            stmt,
            p,
            lambda r: dict(
                version=r.version,
                due=r.due_at.isoformat(),
                time=r.recorded_at.isoformat(),
                actor=r.actor,
                outcome=r.outcome,
                evidence=r.evidence,
            ),
        )

    def overview(row):
        data = view(row)
        if row.kind == "cycle":
            last = db.scalar(
                select(Record).filter_by(schedule_id=row.id, version=row.version)
            )
            if last and last.outcome in ("suggested", "checked", "opened"):
                data["inspection"] = last.evidence
        return data

    return page(db, q.order_by(Schedule.due_at, Schedule.id), p, overview)


def verify(db, s):
    p = dict(**s.settings, source_id=s.source_id)
    person(
        db,
        db.get(AppPrincipal, s.issuer_id),
        "user",
        rights(2, p),
        s.warehouse_id,
        s.owner_id,
    )
    if policy(db, p) != s.settings:
        raise ConflictError("来源已变更，请重新预览发布。")


def execute(db, ctx, s):
    if s.kind == "cycle":
        return cycle_advice.check(db, s)
    from factoryflow.api.capability_api import _registry
    from factoryflow.capabilities.client import CapabilityClient

    client = CapabilityClient(db, context=ctx, registry=_registry())
    if s.kind.startswith("risk."):
        rule = s.settings["source"]
        payload = dict(
            action="scan",
            warehouse_id=s.warehouse_id,
            owner_id=s.owner_id,
            kind=rule["topic"],
            version=rule["revision"],
        )
        if rule["product"]:
            payload["product_id"] = rule["product"]
        token = alert_service._scheduled.set((ctx, payload.copy()))
        try:
            return "scanned", dict(scan=client.invoke("CAP-ALR-003", payload))
        finally:
            alert_service._scheduled.reset(token)
    verdict = client.invoke("CAP-IE-001", dict(action="evaluate", rule_id=s.source_id))[
        "evaluation"
    ]
    if s.settings["dispatch"] and Decimal(verdict["suggested_qty"]) > 0:
        task = client.invoke(
            "CAP-IE-001",
            dict(
                action="create_task",
                rule_id=s.source_id,
                qty=verdict["suggested_qty"],
                from_location_id=verdict["source_location_id"],
                reason="值守补货",
            ),
        )["task"]
        return "dispatched", dict(evaluation=verdict, task=task)
    return "evaluated", dict(evaluation=verdict)


def tick(db, ctx, s, now):
    if s.state not in ("active", "retry") or now < s.due_at:
        raise ConflictError("票据未到期或已停用。")
    step = timedelta(minutes=s.settings["minutes"])
    missed = (now - s.due_at) // step
    try:
        verify(db, s)
    except AppError as exc:
        s.state = "attention"
        return s.state, dict(code=exc.code, review=True)
    try:
        with db.begin_nested():
            outcome, evidence = execute(db, ctx, s)
            db.flush()
    except AppError as exc:
        s.failures += 1
        s.state = (
            "attention"
            if s.failures >= 3 or isinstance(exc, SecurityError)
            else "retry"
        )
        s.due_at = now + timedelta(minutes=2 ** min(s.failures - 1, 6))
        return s.state, dict(code=exc.code, failures=s.failures)
    s.state = "active"
    s.failures = 0
    s.due_at += (missed + 1) * step
    return outcome, dict(**evidence, missed=missed)


def authorize(ctx, n, p):
    if p["kind"] in REPORTS and n not in (3,4):
        raise PermissionDenied("报表计划通过个人模板管理。")
    gate(ctx, n)
    need = rights(n, p)
    ctx.require_permissions(need)
    return need


def handle(db, scope, ctx, n, p):
    wh, owner = p["warehouse_id"], p["owner_id"]
    need = authorize(ctx, n, p)
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    act = p.get("action", "poll" if n == 3 else "tick")
    q = select(Schedule).filter_by(**within(p))
    if n == 5:
        act = "open_count"
    if n == 4 and p["kind"] in REPORTS:
        from factoryflow.services.report_jobs import consume
        return consume(db, ctx, p)
    if n in (2, 4, 5):
        acquire_admin_lock(db)
        acquire_scope_lock(db, wh)
        db.flush()
        db.expire_all()
        require_current(db, ctx, need, wh, owner)
        q = q.with_for_update().execution_options(populate_existing=True)
    now = db.scalar(select(func.clock_timestamp()))
    actor = ctx.principal.principal_id
    a = person(
        db,
        db.scalar(select(AppPrincipal).filter_by(code=actor)),
        "service" if n in (3, 4) else "user",
        need,
        wh,
        owner,
    )
    if n == 3:
        row = db.scalar(
            q.filter_by(worker_id=a.id)
            .where(Schedule.state.in_(("active", "retry")), Schedule.due_at <= now)
            .order_by(Schedule.due_at, Schedule.id)
            .limit(1)
        )
        return dict(
            action=act,
            data=dict(schedule_id=row.id, version=row.version) if row else {},
        )
    if n == 1 and act != "preview":
        return dict(action=act, data=read(db, p, q))
    if act in ("preview", "publish"):
        s = db.scalar(q.filter_by(source_id=p["source_id"]))
        if (s.version if s else 0) != p["version"]:
            raise ConflictError("排程已变化，请刷新。")
        plan = policy(db, p)
        fingerprint = digest(dict(plan=plan, version=p["version"], issuer=actor))
        if act == "preview":
            return dict(action=act, data=dict(**plan, digest=fingerprint))
        if p["digest"] != fingerprint:
            raise ConflictError("发布影响已变化，请重新预览。")
        if not s:
            s = Schedule(**within(p), source_id=p["source_id"], version=0)
            db.add(s)
        s.worker_id = p["worker_id"]
        s.issuer_id = a.id
        s.settings = plan
        s.state = "active"
        s.failures = 0
        s.due_at = now
        due = now
        outcome, evidence = (
            "published",
            dict(plan=plan, digest=fingerprint, reason=p["reason"]),
        )
    else:
        s = db.scalar(q.filter_by(id=p["schedule_id"]))
        if not s or n == 4 and a.id != s.worker_id:
            raise ScopeViolation()
        if s.version != p["version"]:
            raise ConflictError("票据已消费或排程已变化，请刷新。")
        due = s.due_at
        if n == 4:
            outcome, evidence = tick(db, ctx, s, now)
        elif n == 5:
            verify(db, s)
            outcome, evidence = cycle_advice.open_plan(db, ctx, s, p)
        else:
            if act == "pause":
                s.state = "paused"
            else:
                verify(db, s)
                s.state = "active"
                s.due_at = now
            outcome, evidence = act, dict(reason=p["reason"])
    s.version += 1
    return dict(action=act, data=record(db, s, actor, due, outcome, evidence, a.kind))
