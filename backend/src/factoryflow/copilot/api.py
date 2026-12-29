"""Authenticated jobs API. Never accept model selection, tool results or arguments from clients."""

import json
import time
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Query, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.api.deps import get_context, get_verifier
from factoryflow.db import get_engine, get_session
from .models import (
    ACTIVE,
    Run,
    Thread,
    account,
    accessible,
    audit,
    boundary,
    owned,
    view, evidence_visible, visible_run,
)
from .provider import SECRET, ProviderError
from .plans import confirm, digest, install, steps
from .recipes import TEMPLATES
from factoryflow.api.tool_policy import is_agent
from .worker import work

router = APIRouter(prefix="/v1/copilot")
DB = Depends(get_session)
USER = Depends(get_context)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def no_credentials(cls, value):
        if isinstance(value, str) and SECRET.search(value):
            raise ValueError("禁止在助手输入中粘贴凭据")
        return value


class Title(Input):
    title: str = Field(min_length=1, max_length=100)


class Context(Input):
    remote_consent: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    module: str = Field(max_length=64)
    warehouse_id: int | None = Field(None, gt=0)
    owner_id: int | None = Field(None, gt=0)
    kind: str | None = Field(None, pattern=r"^[a-z_]{1,36}$")
    object_id: str | None = Field(None, max_length=64)


class Goal(Input):
    template: (
        Literal[
            "build_factory",
            "create_documents",
            "assign_pick",
            "check_order_stock",
            "propose_steps",
        ]
        | None
    ) = None
    goal: str = Field(min_length=1, max_length=2000)
    client_ref: str = Field(pattern=r"^[a-zA-Z0-9._:-]{1,64}$")
    page: Context | None = None


class Control(Input):
    revision: int = Field(ge=1)


@router.get("/threads")
def threads(ctx=USER, db=DB):
    return [
        dict(id=t.id, title=t.title)
        for t in db.scalars(
            select(Thread)
            .where(Thread.user_id == account(db, ctx))
            .order_by(Thread.created_at.desc())
        )
    ]


@router.post("/threads")
def start_thread(body: Title, ctx=USER, db=DB):
    thread = Thread(user_id=account(db, ctx), title=body.title)
    db.add(thread)
    db.commit()
    return dict(id=thread.id, title=thread.title)


@router.put("/threads/{key}")
def rename(key: str, body: Title, ctx=USER, db=DB):
    thread = owned(db, ctx, key, True)
    thread.title = body.title
    db.commit()
    return dict(id=thread.id, title=thread.title)


@router.get("/threads/{key}")
def history(key: str, before: str | None = None, ctx=USER, db=DB):
    owned(db, ctx, key)
    stmt = select(Run).where(Run.thread_id == key, Run.boundary == boundary(ctx))
    if before:
        earlier = accessible(db, ctx, before)
        if earlier.thread_id != key:
            raise HTTPException(404, "任务不属于本会话")
        stmt = stmt.where(Run.created_at < earlier.created_at)
    rows = []
    while len(rows) < 21:
        batch = list(db.scalars(stmt.order_by(Run.created_at.desc()).limit(21)))
        rows.extend(row for row in batch if evidence_visible(db, ctx, row))
        if len(batch) < 21:
            break
        stmt = stmt.where(Run.created_at < batch[-1].created_at)
    return dict(jobs=[view(row) for row in reversed(rows[:20])], more=len(rows) > 20)


def enqueue(request, background, job):
    verify = get_verifier(request).verify
    bearer = request.headers["authorization"][7:].strip()
    background.add_task(work, job.id, job.revision, lambda: verify(bearer))


def check_busy(db, key, exclude=""):
    if db.scalar(
        select(Run.id).where(
            Run.thread_id == key, Run.state.in_(ACTIVE), Run.id != exclude
        )
    ):
        raise HTTPException(409, "本会话仍有在办任务，请先处理或另开会话。")


@router.post("/threads/{key}/jobs")
def ask(
    key: str, body: Goal, request: Request, background: BackgroundTasks, ctx=USER, db=DB
):
    owned(db, ctx, key, True)
    page = body.page.model_dump(exclude_none=True) if body.page else {}
    if body.template:
        page["template"] = body.template
    existing = db.scalar(
        select(Run).where(Run.thread_id == key, Run.client_ref == body.client_ref)
    )
    if existing:
        if (
            existing.goal,
            {
                k: v
                for k, v in existing.page.items()
                if k not in {"plan", "plan_digest"}
            },
            existing.boundary,
        ) != (body.goal, page, boundary(ctx)):
            raise HTTPException(409, "任务标识已占用。")
        return view(visible_run(db,ctx,existing))
    check_busy(db, key)
    job = Run(
        thread_id=key,
        page=page,
        goal=body.goal,
        client_ref=body.client_ref,
        boundary=boundary(ctx),
    )
    db.add(job)
    db.flush()
    from . import publication
    from .knowledge import reference_request, READ
    if not body.template and reference_request(job.goal):
        from .worker import prepare
        ctx.require_permissions({"copilot.use"})
        job.record("reference","仅查阅本地产品资料，不办理业务。")
        prepare(ctx,job,READ.replace("-","_"),{"query":job.goal},{READ.replace("-","_")})
    else:
        publication.bind(db,ctx,job)
    audit(db, job, "requested")
    db.commit()
    enqueue(request, background, job)
    return view(job)


@router.get("/jobs/{key}")
def status(key: str, ctx=USER, db=DB):
    return view(accessible(db, ctx, key))


@router.post("/jobs/{key}/{action}")
def control(
    key: str,
    action: Literal["stop", "resume", "confirm"],
    body: Control,
    request: Request,
    background: BackgroundTasks,
    ctx=USER,
    db=DB,
):
    run = accessible(db, ctx, key, True)
    if body.revision != run.revision or run.state == "succeeded":
        raise HTTPException(409, "任务状态已变化，请刷新。")
    if any(e["kind"] == "declined" for e in run.events):
        raise HTTPException(409, "已拒绝的计划不能继续。")
    if action == "stop":
        if run.state not in ACTIVE:
            raise HTTPException(409, "任务已暂停或结束。")
        run.transition("stopped")
        run.record("stop", "后续动作已停止，已提交业务不撤销。")
        if run.pending and not run.pending.get("attempted"):
            run.pending = dict(run.pending, confirmed=False)
    else:
        check_busy(db, run.thread_id, run.id)
        if action == "confirm":
            if is_agent(ctx):
                raise HTTPException(403, "请由委托人独立确认计划。")
            if run.state != "waiting_confirmation" or not (run.pending or steps(run)):
                raise HTTPException(409, "当前无待确认提案。")
            if steps(run):
                confirm(run, ctx.principal.principal_id)
            if run.pending:
                run.pending = dict(run.pending, confirmed=True)
                run.record("confirmation", "发起人已确认本步。", ref=run.pending["ref"])
        elif run.state in ("running", "waiting_confirmation"):
            raise HTTPException(409, "请先确认，或停止运行后继续。")
        run.transition("running")
    audit(db, run, action)
    db.commit()
    if run.state == "running":
        enqueue(request, background, run)
    return view(run)


@router.get("/jobs/{key}/stream")
def stream(key: str, request: Request, ctx=USER):
    verify = get_verifier(request).verify
    bearer = request.headers["authorization"][7:].strip()
    with Session(get_engine()) as db:
        accessible(db, ctx, key)

    def events():
        last = None
        for _ in range(100):
            try:
                with Session(get_engine()) as db:
                    item = view(accessible(db, verify(bearer), key))
            except Exception:
                yield '{"reauth":true}\n'
                return
            if last != item:
                yield json.dumps(jsonable_encoder(item), ensure_ascii=False) + "\n"
                last = item
            if item["state"] != "running":
                return
            time.sleep(0.35)  # transport cadence only; never infers a business state

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class Proposal(Input):
    goal: str = Field(min_length=1, max_length=2000)
    client_ref: str = Field(pattern=r"^[a-zA-Z0-9._:-]{1,64}$")
    template: str
    arguments: dict


@router.get("/planning")
def planning(ctx=USER, db=DB):
    from factoryflow.api.tool_policy import ACTIONS, mode, model_schema
    from .tools import catalog, allowed_template

    account(db, ctx, plans=True)
    index = catalog(ctx)
    return {
        "templates": {
            name: dict(description=label, input_schema=cls.model_json_schema())
            for name, (cls, label) in TEMPLATES.items()
            if allowed_template(index, name)
        },
        "operations": [
            dict(
                key=k,
                name=c.name,
                version=c.contract_version,
                policy=mode(c),
                actions=sorted(ACTIONS.get(k, ())),
                input_schema=model_schema(c),
                output_schema=c.output_schema,
            )
            for k, c in catalog(ctx).items()
        ],
    }


@router.post("/plans")
def offer(
    body: Proposal, request: Request, background: BackgroundTasks, ctx=USER, db=DB
):
    # A stable client key is unique per initiating principal, including on transport retries.
    from factoryflow.identity import AppPrincipal

    actor = account(db, ctx, plans=True)
    db.scalar(select(AppPrincipal.id).where(AppPrincipal.id == actor).with_for_update())
    fingerprint = digest(body.model_dump())
    previous = db.scalar(
        select(Run)
        .join(Thread)
        .where(
            Thread.user_id == actor,
            Run.client_ref == body.client_ref,
            Run.page["offer"].astext.is_not(None),
        )
    )
    if previous:
        if previous.boundary != boundary(ctx) or previous.page["offer"] != fingerprint:
            raise HTTPException(409, "计划引用已使用，请核实原计划。")
        return view(visible_run(db,ctx,previous))
    thread = Thread(user_id=actor, title=body.goal[:72])
    db.add(thread)
    db.flush()
    job = Run(
        thread_id=thread.id,
        goal=body.goal,
        client_ref=body.client_ref,
        page={"offer": fingerprint},
        events=[],
        state="running",
        revision=1,
        boundary=boundary(ctx),
    )
    try:
        from .preflight import review as precheck
        install(ctx, job, body.template, body.arguments)
        precheck(db,ctx,job)
    except (ProviderError, TypeError, ValueError) as exc:
        raise HTTPException(
            422, str(exc) if isinstance(exc, ProviderError) else "计划参数不合法"
        ) from None
    db.add(job)
    db.flush()
    audit(db, job, "offered")
    db.commit()
    if job.state == "running":
        enqueue(request, background, job)
    return view(job)


def current_delegation(db, ctx, run):
    from factoryflow.identity import (
        active_delegation,
        AppPrincipal,
        principal_permissions,
        principal_scopes,
    )

    b = run.boundary
    if not b.get("delegation_id") or b.get("delegator") != ctx.principal.principal_id:
        return False
    link = active_delegation(db, agent_code=b["actor"])
    if (
        not link
        or link.id != b["delegation_id"]
        or link.delegator_code != b["delegator"]
    ):
        return False
    agent = db.scalar(
        select(AppPrincipal).filter_by(code=b["actor"], status="active", kind="agent")
    )
    if not agent:
        return False
    permissions = principal_permissions(db, agent) & ctx.permissions
    wh, owners = principal_scopes(db, agent)
    return (
        set(b["permissions"]) == permissions
        and b["unrestricted"] == ("*.global" in permissions)
        and (
            b["unrestricted"]
            or (
                set(b["warehouses"]) == wh & ctx.warehouse_ids
                and set(b["owners"]) == owners & ctx.owner_ids
            )
        )
    )


@router.get("/reviews")
def reviews(ctx=USER, db=DB):
    account(db, ctx)
    items = db.scalars(
        select(Run)
        .where(
            Run.boundary["delegator"].astext == ctx.principal.principal_id,
            Run.state == "waiting_confirmation",
        )
        .order_by(Run.created_at)
    )
    return [
        dict(
            id=r.id,
            agent=r.boundary["actor"],
            goal=r.goal,
            revision=r.revision,
            steps=steps(r),
            digest=r.page["plan_digest"],
        )
        for r in items
        if steps(r) and current_delegation(db, ctx, r)
    ]


class ReviewPlan(Control):
    digest: str
    accept: bool


@router.post("/reviews/{key}")
def review(key: str, body: ReviewPlan, ctx=USER, db=DB):
    account(db, ctx)
    job = db.get(Run, key, with_for_update=True, populate_existing=True)
    if not job or not steps(job) or not current_delegation(db, ctx, job):
        raise HTTPException(404, "未找到有效的委托计划。")
    if (
        job.state != "waiting_confirmation"
        or job.revision != body.revision
        or body.digest != job.page["plan_digest"]
    ):
        raise HTTPException(409, "计划已变化，请重新核对。")
    if body.accept:
        confirm(job, ctx.principal.principal_id)
        if job.pending:
            job.pending = dict(job.pending, confirmed=True)
        job.transition("stopped")
        job.record("release", "委托人已确认，等待原代理继续。")
    else:
        job.transition("stopped")
        job.record(
            "declined", "委托人拒绝，计划不能继续。", by=ctx.principal.principal_id
        )
    from factoryflow.audit.security import audit_business

    audit_business(
        db,
        action="copilot.review",
        entity="assistant_run",
        entity_id=job.id,
        actor=ctx.principal.principal_id,
        metadata=dict(
            agent=job.boundary["actor"],
            plan=body.digest,
            accepted=body.accept,
            revision=job.revision,
        ),
    )
    db.commit()
    return {"id": job.id, "state": job.state, "revision": job.revision}


@router.get("/jobs/{key}/receipts/{ref}")
def receipt(
    key: str,
    ref: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(40, gt=0, le=200),
    section: str = Query("", max_length=80),
    ctx=USER,
    db=DB,
):
    job = accessible(db, ctx, key)
    event = next(
        (e for e in job.events if e["kind"] == "tool" and e.get("ref") == ref), None
    )
    if not event or not event.get("has_receipt"):
        raise HTTPException(404, "完整回执不可用，请重新查询原业务。")
    data = event["result"]
    if not section:
        return {
            "key": event["key"],
            "ref": ref,
            "result": data,
            "payload": event["payload"],
        }
    container = data
    for name in section.split("."):
        container = container.get(name) if isinstance(container, dict) else None
    if not isinstance(container, list):
        raise HTTPException(422, "请选择本次回执的列表字段。")
    return dict(
        key=event["key"],
        ref=ref,
        section=section,
        offset=offset,
        limit=limit,
        total=len(container),
        rows=container[offset : offset + limit],
    )
