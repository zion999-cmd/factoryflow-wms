"""Use existing duty tickets. Never hold the admin lock during file generation."""

from datetime import timedelta
from sqlalchemy import select, func
from factoryflow.domain.schedules import Schedule, Record
from factoryflow.errors import ConflictError, AppError
from factoryflow.identity import AppPrincipal
from factoryflow.security import ScopeViolation, SecurityError
from factoryflow.services import duty, report_library as library
from factoryflow.services.locked_access import require_grants


def plan(db, p, row):
    wh, owner = row.warehouse_id, row.owner_id
    kind = "r." + row.topic
    a = duty.person(
        db,
        db.get(AppPrincipal, p["worker_id"]),
        "service",
        duty.rights(4, {"kind": kind}),
        wh,
        owner,
    )
    return dict(
        warehouse_id=wh,
        owner_id=owner,
        kind=kind,
        worker_id=a.id,
        worker=a.code,
        minutes=p["minutes"],
        format=p["format"],
        author=row.author,
        revision_id=row.id,
        edition=row.version,
    )


def manage(db, ctx, p, actor):
    act = p["action"]
    kind = "r." + p["topic"]
    library.check(kind in duty.KINDS, "此主题仅能本人运行。")
    q = select(Schedule).filter_by(**duty.bound(p), kind=kind)
    if act == "workers":
        return duty.read(db, {**p, "kind": kind}, q)
    row = library.version(db, p, actor, current=act != "attempts")
    record = db.scalar(q.filter_by(source_id=row.id))
    if act == "schedule":
        return duty.view(record) if record else dict(version=0)
    if act == "attempts":
        if not record:
            return dict(rows=[], more=False)
        return duty.page(
            db,
            select(Record)
            .filter_by(schedule_id=record.id)
            .order_by(Record.version.desc()),
            p,
            lambda r: dict(
                at=r.recorded_at.isoformat(),
                version=r.version,
                outcome=r.outcome,
                actor=r.actor,
                evidence=r.evidence,
            ),
        )
    if (record.version if record else 0) != p["version"]:
        raise ConflictError("排程已变化，请刷新。")
    now = db.scalar(select(func.clock_timestamp()))
    if act in ("preview", "publish"):
        policy = plan(db, p, row)
        digest = duty.digest(dict(plan=policy, version=p["version"]))
        if act == "preview":
            return dict(**policy, digest=digest)
        if p["digest"] != digest:
            raise ConflictError("计划已变化，请重新预览。")
        if not record:
            record = Schedule(
                **duty.bound(p),
                source_id=row.id,
                version=0,
                kind=kind,
                issuer_id=db.scalar(select(AppPrincipal.id).filter_by(code=actor)),
            )
            db.add(record)
        record.settings = policy
        record.worker_id = policy["worker_id"]
        record.state = "active"
        record.due_at = now
        record.failures = 0
    elif not record:
        raise ScopeViolation()
    elif act == "pause":
        library.check(record.state != "paused", "计划已经停止。")
        record.state = "paused"
    else:
        library.check(
            record.state in ("paused", "attention", "retry"),
            "仅允许恢复已停、失败或待核实计划。",
        )
        if plan(db, record.settings, row) != record.settings:
            raise ConflictError("请重新预览计划。")
        record.failures = 0
        record.state = "active"
        record.due_at = now
    record.version += 1
    return duty.record(
        db,
        record,
        actor,
        record.due_at,
        act,
        dict(reason=p["reason"], plan=record.settings),
        "user",
    )


def verify(db, ctx, p):
    wh, owner = p["warehouse_id"], p["owner_id"]
    rights = duty.authorize(ctx, 4, p)
    require_grants(db, ctx, rights, {wh}, {owner}, restricted_service=True)
    job = db.scalar(
        select(Schedule)
        .filter_by(**duty.within(p), id=p["schedule_id"])
        .execution_options(populate_existing=True)
    )
    if (
        not job
        or db.get(AppPrincipal, job.worker_id).code != ctx.principal.principal_id
    ):
        raise ScopeViolation()
    now = db.scalar(select(func.clock_timestamp()))
    if (
        job.version != p["version"]
        or job.state not in ("active", "retry")
        or job.due_at > now
    ):
        raise ConflictError("票据未到期、已取消或已消费。")
    return job, now


def owner_check(db, job):
    topic = job.kind[2:]
    issuer = duty.person(
        db,
        db.get(AppPrincipal, job.issuer_id),
        "user",
        library.rights("publish", topic),
        job.warehouse_id,
        job.owner_id,
    )
    row = library.version(
        db,
        dict(
            warehouse_id=job.warehouse_id,
            owner_id=job.owner_id,
            topic=topic,
            revision_id=job.source_id,
        ),
        issuer.code,
    )
    if (
        plan(db, job.settings, row) != job.settings
        or job.worker_id != job.settings["worker_id"]
    ):
        raise ConflictError("值守计划已变化。")
    return row


def consume(db, ctx, p):
    job, _ = verify(db, ctx, p)
    failed = None
    try:
        with db.begin_nested():
            row = owner_check(db, job)
            data = library.produce(db, row, row.author, job.settings["format"])
    except AppError as exc:
        failed = exc
    library.lock(db, p["warehouse_id"])
    job, now = verify(db, ctx, p)
    due = job.due_at
    actor = ctx.principal.principal_id
    try:
        owner_check(db, job)
    except AppError as exc:
        failed = exc
    if failed is not None:
        job.failures += 1
        job.state = (
            "attention"
            if isinstance(failed, SecurityError) or job.failures >= 3
            else "retry"
        )
        job.due_at = now + timedelta(minutes=2 ** min(6, job.failures - 1))
        outcome = job.state
        evidence = dict(code=failed.code, failures=job.failures)
    else:
        run = library.persist(db, data, actor, job)
        outcome = "generated"
        job.failures = 0
        interval = job.settings["minutes"]
        step = timedelta(minutes=interval or 1)
        missed = (now - due) // step if interval else 0
        job.state = "active" if interval else "paused"
        job.due_at = due + step * (missed + 1) if interval else now
        evidence = dict(run_id=run["run_id"], missed=missed)
    job.version += 1
    return dict(
        action="tick",
        data=duty.record(db, job, actor, due, outcome, evidence, "service"),
    )
