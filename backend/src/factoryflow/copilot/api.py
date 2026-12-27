"""Authenticated jobs API. Never accept model selection, tool results or arguments from clients."""
import json
import time
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.api.deps import get_context, get_verifier
from factoryflow.db import get_engine, get_session
from .models import ACTIVE, Run, Thread, account, accessible, audit, boundary, owned, view
from .provider import SECRET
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
    module: str = Field(max_length=64)
    warehouse_id: int | None = Field(None, gt=0)
    owner_id: int | None = Field(None, gt=0)
    kind: str | None = Field(None, pattern=r"^[a-z_]{1,36}$")
    object_id: str | None = Field(None, max_length=64)


class Goal(Input):
    goal: str = Field(min_length=1, max_length=2000)
    client_ref: str = Field(pattern=r"^[a-zA-Z0-9._:-]{1,64}$")
    page: Context | None = None


class Control(Input):
    revision: int = Field(ge=1)


@router.get("/threads")
def threads(ctx=USER, db=DB):
    return [dict(id=t.id, title=t.title) for t in db.scalars(
        select(Thread).where(Thread.user_id == account(db, ctx)).order_by(Thread.created_at.desc()))]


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
    rows = list(db.scalars(stmt.order_by(Run.created_at.desc()).limit(21)))
    return dict(jobs=[view(row) for row in reversed(rows[:20])], more=len(rows)>20)


def enqueue(request, background, job):
    verify = get_verifier(request).verify
    bearer = request.headers["authorization"][7:].strip()
    background.add_task(work, job.id, job.revision, lambda: verify(bearer))


def check_busy(db, key, exclude=""):
    if db.scalar(select(Run.id).where(Run.thread_id == key, Run.state.in_(ACTIVE), Run.id != exclude)):
        raise HTTPException(409, "本会话仍有在办任务，请先处理或另开会话。")


@router.post("/threads/{key}/jobs")
def ask(key: str, body: Goal, request: Request, background: BackgroundTasks, ctx=USER, db=DB):
    owned(db, ctx, key, True)
    page = body.page.model_dump(exclude_none=True) if body.page else {}
    existing = db.scalar(select(Run).where(Run.thread_id == key, Run.client_ref == body.client_ref))
    if existing:
        if (existing.goal, existing.page, existing.boundary) != (body.goal, page, boundary(ctx)):
            raise HTTPException(409, "任务标识已占用。")
        return view(existing)
    check_busy(db, key)
    job = Run(thread_id=key, page=page, goal=body.goal, client_ref=body.client_ref,
              boundary=boundary(ctx))
    db.add(job)
    db.flush()
    audit(db, job, "requested")
    db.commit()
    enqueue(request, background, job)
    return view(job)


@router.get("/jobs/{key}")
def status(key: str, ctx=USER, db=DB):
    return view(accessible(db, ctx, key))


@router.post("/jobs/{key}/{action}")
def control(key: str, action: Literal["stop", "resume", "confirm"], body: Control,
            request: Request, background: BackgroundTasks, ctx=USER, db=DB):
    run = accessible(db, ctx, key, True)
    if body.revision != run.revision or run.state == "succeeded":
        raise HTTPException(409, "任务状态已变化，请刷新。")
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
            if run.state != "waiting_confirmation" or not run.pending:
                raise HTTPException(409, "当前无待确认提案。")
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
            time.sleep(.35)  # transport cadence only; never infers a business state
    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering":"no"})
