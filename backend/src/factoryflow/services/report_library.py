"""Author-owned versions, scope-bound sharing and private, reauthorised exports."""

import base64
import hashlib
from datetime import timedelta
from sqlalchemy import func, select, or_
from factoryflow.audit.service import record_audit
from factoryflow.domain.reporting import ReportRevision as Edition, ReportRun
from factoryflow.domain.schedules import Schedule
from factoryflow.errors import ConflictError
from factoryflow.security import ScopeViolation, PermissionDenied
from factoryflow.services import duty, report_design
from factoryflow.services.report_design import check, SOURCES
from factoryflow.services.locked_access import require_current
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

READ = "CAP-RPT-024"
WRITE = "CAP-RPT-025"
MANAGED = {"preview", "publish", "pause", "resume", "workers", "schedule", "attempts"}
CHANGES = {"save", "generate", "publish", "pause", "resume"}


def rights(action, topic, share=False):
    need = set(SOURCES[topic]["permissions"])
    if action != "library":
        need.add("report.design")
    if action in MANAGED:
        need.update({"schedule.read", "schedule.manage"})
    if share:
        need.add("report.publish")
    return need


def authorize(db, ctx, p, *, private=False):
    wh, own = p["warehouse_id"], p["owner_id"]
    action = p["action"]
    if action != "library" and not private and (
        ctx.delegation or ctx.principal.principal_type.value != "user"
    ):
        raise PermissionDenied("模板维护与运行证据限本人岗位。")
    need = rights(action, p["topic"], p.get("shared", False))
    ctx.require_permissions(need)
    require_current(db, ctx, need, wh, own)
    return need


def lock(db, wh):
    acquire_admin_lock(db)
    acquire_scope_lock(db, wh)
    db.flush()
    db.expire_all()


def cohort(p):
    return select(Edition).filter_by(**duty.bound(p), topic=p["topic"])


def latest(db, p, actor, title):
    return db.scalar(
        cohort(p)
        .filter_by(author=actor, title=title)
        .order_by(Edition.version.desc())
        .limit(1)
    )


def visible(p, actor):
    # Rank before testing the sharing flag. A withdrawn version stays withdrawn.
    ids = (
        cohort(p)
        .with_only_columns(func.max(Edition.id))
        .group_by(Edition.author, Edition.title)
    )
    return cohort(p).where(
        Edition.id.in_(ids),
        ~Edition.archived,
        or_(Edition.author == actor, Edition.shared),
    )


def version(db, p, actor, *, own=True, current=True):
    row = db.scalar(cohort(p).filter_by(id=p["revision_id"]))
    if not row or (actor != row.author and (own or not row.shared)):
        raise ScopeViolation()
    if current and (row.archived or row.id != latest(db, p, row.author, row.title).id):
        raise ConflictError("版本已更新或归档，请重新选择。")
    return row


def describe(row):
    return dict(
        title=row.title,
        version=row.version,
        author=row.author,
        revision_id=row.id,
        days=row.days,
        archived=row.archived,
        shared=row.shared,
        design=row.design,
        at=row.at.isoformat(),
    )


def save(db, p, actor, *, delegate=None):
    title = p["title"].strip()
    check(title and not any(ord(c) < 32 for c in title), "请输入有效报表名称。")
    old = latest(db, p, actor, title)
    if p["version"] != (old.version if old else 0):
        raise ConflictError("名称已存在或版本变化，请重新选择。")
    check(p["design"]["topic"] == p["topic"], "数据集与模板不一致。")
    report_design.validate(p["design"])
    if p["archived"]:
        check(old and not old.archived and not p["shared"], "仅可归档有效版本。")
    if old:
        previous = db.scalar(
            select(Schedule).filter_by(
                **duty.bound(p), kind="r." + old.topic, source_id=old.id
            )
        )
        if previous and previous.state != "paused":
            raise ConflictError("请先停止此版本的值守计划。")
    row = Edition(
        **duty.bound(p),
        author=actor,
        title=title,
        topic=p["topic"],
        version=p["version"] + 1,
        days=old.days if p["archived"] else p["days"],
        archived=p["archived"],
        shared=p["shared"],
        design=old.design if p["archived"] else p["design"],
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        action="report.saved",
        entity_type="report_revision",
        entity_id=row.id,
        actor_type="user",
        actor_id=actor,
        metadata=dict(version=row.version, shared=row.shared, archived=row.archived,
                      **({"executed_by":delegate} if delegate else {})),
    )
    return describe(row)


def produce(db, row, actor, fmt):
    data = dict(
        design=row.design,
        warehouse_id=row.warehouse_id,
        owner_id=row.owner_id,
        format=fmt,
    )
    if row.topic != "balance":
        end = db.scalar(select(func.clock_timestamp()))
        data.update(
            since=(end - timedelta(days=row.days)).isoformat(), until=end.isoformat()
        )
    report = report_design.execute(db, actor, data, generate=True)
    content = base64.b64decode(report["file"], validate=True)
    proof = {
        k: report[k]
        for k in (
            "as_of",
            "since",
            "until",
            "snapshot",
            "order",
            "columns",
            "total",
            "matched",
            "business_day",
        )
    }
    proof["sha256"] = hashlib.sha256(content).hexdigest()
    return dict(
        revision_id=row.id, actor=actor, format=fmt, evidence=proof, content=content
    )


def receipt(run):
    return dict(
        run_id=run.id,
        revision_id=run.revision_id,
        worker=run.worker,
        format=run.format,
        at=run.at.isoformat(),
        **run.evidence,
    )


def persist(db, data, worker=None, schedule=None):
    row = ReportRun(
        **data,
        worker=worker,
        schedule_id=schedule.id if schedule else None,
        ticket=schedule.version if schedule else None,
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        action="report.generated",
        entity_type="report_run",
        entity_id=row.id,
        actor_type="service" if worker else "user",
        actor_id=worker or row.actor,
        metadata=dict(
            revision_id=row.revision_id, issuer=row.actor, sha256=row.evidence["sha256"]
        ),
    )
    return receipt(row)


def handle(db, ctx, p):
    from factoryflow.services import report_jobs

    action = p["action"]
    actor = ctx.principal.principal_id
    delegate = None
    if ctx.delegation and action == "save":
        from factoryflow.api.tool_policy import confirmed_delegator

        owner = confirmed_delegator(ctx, WRITE, p)
        if not owner:
            raise PermissionDenied("新个人方案须由本人确认。")
        delegate, actor = actor, owner

    authorize(db, ctx, p, private=bool(delegate))
    if action in CHANGES:
        if action == "generate":
            data = produce(db, version(db, p, actor, own=False), actor, p["format"])
        lock(db, p["warehouse_id"])
        authorize(db, ctx, p, private=bool(delegate))
    if action == "library":
        result = duty.page(
            db, visible(p, actor).order_by(Edition.id.desc()), p, describe
        )
    elif action == "versions":
        result = duty.page(
            db,
            cohort(p).filter_by(author=actor).order_by(Edition.id.desc()),
            p,
            describe,
        )
    elif action == "save":
        result = save(db, p, actor, delegate=delegate)
    elif action == "generate":
        version(db, p, actor, own=False)
        result = persist(db, data)
    elif action in ("runs", "download"):
        q = select(ReportRun).where(
            ReportRun.revision_id.in_(cohort(p).with_only_columns(Edition.id)),
            ReportRun.actor == actor,
        )
        if action == "download":
            run = db.scalar(q.filter_by(id=p["run_id"]))
            if not run:
                raise ScopeViolation()
            if hashlib.sha256(run.content).hexdigest() != run.evidence["sha256"]:
                raise ConflictError("文件摘要不符，请重新生成。")
            result = dict(
                **receipt(run), file=base64.b64encode(run.content).decode("ascii")
            )
        else:
            result = duty.page(db, q.order_by(ReportRun.id.desc()), p, receipt)
    else:
        result = report_jobs.manage(db, ctx, p, actor)
    authorize(db, ctx, p, private=bool(delegate))
    return dict(**duty.bound(p), action=action, topic=p["topic"], data=result)


def recheck(db, record, ctx, payload):
    result = record.result
    if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
        raise PermissionDenied("缺少报表证据。")
    action = result.get("action")
    p = dict(
        action=action,
        topic=result.get("topic"),
        warehouse_id=record.warehouse_id,
        owner_id=record.owner_id,
        shared=action == "save" and result["data"].get("shared"),
    )
    if (
        not isinstance(action, str)
        or action not in CHANGES | MANAGED | {"library", "versions", "runs", "download"}
        or (action in CHANGES) != (record.capability_id == WRITE)
        or p["topic"] not in SOURCES
        or any(type(p[k]) is not int or result.get(k) != p[k] for k in duty.bound(p))
        or type(p["shared"]) is not bool
    ):
        raise PermissionDenied("无法证明报表授权依据。")
    if payload is not None:
        if not all(payload.get(k, False) == v for k, v in p.items()):
            raise PermissionDenied("报表请求与回执不符。")
        record.receipt_basis = p
    if record.receipt_basis != p:
        raise PermissionDenied("缺少原始授权依据。")
    private = False
    if ctx.delegation and action == "save":
        data = result["data"]
        private = (ctx.principal.principal_type.value == "agent"
                   and record.delegation_id == ctx.delegation.delegation_id
                   and record.delegated_by == data.get("author") == ctx.delegation.delegator_id
                   and data.get("version") == 1 and data.get("archived") is False and not p["shared"])
        if not private:
            raise PermissionDenied("无法核实受托人或方案归属。")
    need = authorize(db, ctx, p, private=private)
    if action == "library":
        ids = {r["revision_id"] for r in result["data"]["rows"]}
        if (
            ids
            and set(
                db.scalars(
                    visible(p, ctx.principal.principal_id)
                    .with_only_columns(Edition.id)
                    .where(Edition.id.in_(ids))
                )
            )
            != ids
        ):
            raise PermissionDenied("共享版本已撤回，请刷新。")
    return need
