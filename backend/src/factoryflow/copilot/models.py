"""Private persisted state. Business evidence remains owned by the gateway."""

from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import ForeignKey, select, func, String, CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.audit.security import audit_business
from factoryflow.db import Base
from factoryflow.identity import AppPrincipal
from factoryflow.security.authorization import DataScope

ACTIVE = ("running", "waiting_confirmation", "waiting_approval", "unknown")


def uid():
    return str(uuid4())


class Publication(Base):
    """Append-only versions. Store only allowlisted references, never provider keys."""
    __tablename__ = "assistant_publication"
    __table_args__ = (CheckConstraint("version>0", name="ck_assistant_publication_version"),)
    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    document: Mapped[dict] = mapped_column(JSONB)
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Thread(Base):
    __tablename__ = "assistant_thread"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_principal.id"))
    title: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Run(Base):
    __tablename__ = "assistant_run"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    thread_id: Mapped[str] = mapped_column(ForeignKey("assistant_thread.id"))
    client_ref: Mapped[str]
    state: Mapped[str] = mapped_column(default="running")
    revision: Mapped[int] = mapped_column(default=1)
    boundary: Mapped[dict] = mapped_column(JSONB)
    goal: Mapped[str]
    page: Mapped[dict] = mapped_column(JSONB)
    events: Mapped[list] = mapped_column(JSONB, default=list)
    pending: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    draft: Mapped[str] = mapped_column(default="")
    attempts: Mapped[int] = mapped_column(default=0)
    tokens: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    def record(self, kind, message, **details):
        self.events = [*self.events, dict(kind=kind, message=message, **details)]

    def transition(self, state):
        self.state = state
        self.revision += 1


def boundary(ctx):
    scope = DataScope.from_context(ctx)
    extra = (
        dict(
            delegator=ctx.delegation.delegator_id,
            delegation_id=ctx.delegation.delegation_id,
        )
        if ctx.delegation
        else {}
    )
    return dict(
        **extra,
        actor=ctx.principal.principal_id,
        permissions=sorted(ctx.permissions),
        warehouses=sorted(scope.warehouse_ids),
        owners=sorted(scope.owner_ids),
        unrestricted=scope.is_global,
    )


def account(db, ctx, *, plans=False):
    if plans and ctx.principal.principal_type.value == "agent" and ctx.delegation:
        pk = db.scalar(
            select(AppPrincipal.id).where(
                AppPrincipal.kind == "agent",
                AppPrincipal.status == "active",
                AppPrincipal.code == ctx.principal.principal_id,
            )
        )
        if pk is not None:
            return pk
    if ctx.principal.principal_type.value == "user" and not ctx.delegation:
        pk = db.scalar(
            select(AppPrincipal.id).where(
                AppPrincipal.kind == "user",
                AppPrincipal.status == "active",
                AppPrincipal.code == ctx.principal.principal_id,
            )
        )
        if pk is not None:
            return pk
    raise HTTPException(403, "仅在用的个人账号可使用助手。")


def owned(db, ctx, key, lock=False):
    stmt = select(Thread).where(Thread.user_id == account(db, ctx), Thread.id == key)
    thread = db.scalar(stmt.with_for_update() if lock else stmt)
    if not thread:
        raise HTTPException(404, "未找到会话")
    return thread


def evidence_visible(db, ctx, run):
    """A shared definition or partner link can disappear without a change in grants."""
    from factoryflow.api.capability_api import get_command
    from factoryflow.errors import AppError

    for event in run.events:
        if event.get("kind") != "tool" or event.get("key") not in {"CAP-RPT-024", "CAP-RPT-026"}:
            continue
        if not event.get("has_receipt") or not event.get("ref"):
            return False
        try:
            receipt = get_command(event["ref"],ctx,db)
        except (HTTPException, AppError):
            return False
        if (receipt["status"] != "succeeded" or receipt["capability_id"] != event["key"]
                or receipt["result"] != event.get("result")):
            return False
    return True


def visible_run(db,ctx,run):
    if not evidence_visible(db,ctx,run):
        raise HTTPException(403,"原始证据已不可见，请核实当前授权并重新查询。")
    return run


def accessible(db, ctx, key, lock=False):
    stmt = (
        select(Run)
        .join(Thread)
        .where(Thread.user_id == account(db, ctx, plans=True), Run.id == key)
    )
    run = db.scalar(stmt.with_for_update() if lock else stmt)
    if not run:
        raise HTTPException(404, "未找到任务")
    if run.boundary != boundary(ctx):
        raise HTTPException(403, "授权已变化，旧任务不可访问。请新建任务。")
    return visible_run(db,ctx,run)


def view(run):
    from .provider import minimize
    from fastapi.encoders import jsonable_encoder

    result = {
        name: getattr(run, name)
        for name in (
            "id",
            "thread_id",
            "state",
            "revision",
            "goal",
            "pending",
            "draft",
            "attempts",
            "tokens",
            "created_at",
        )
    }
    events = []
    for e in run.events:
        if e["kind"] == "tool" and e.get("has_receipt"):
            e = dict(e, result=minimize(e["result"]))
        elif e["kind"] == "tool":
            e = dict(e, partial=True, message="旧版摘要，不能确认完整范围。")
        events.append(e)
    plan = run.page.get("plan", [])
    done = {e.get("number") for e in events if e["kind"] == "tool"}
    next_step = next((s["number"] for s in plan if s["number"] not in done), None)
    result["steps"] = [
        dict(
            s,
            status="succeeded"
            if s["number"] in done
            else run.state
            if s["number"] == next_step
            else "pending",
        )
        for s in plan
    ]
    result["events"] = events
    result["page"] = {
        k: v for k, v in run.page.items() if k not in {"plan", "plan_digest", "source", "remote_consent"}
    }
    return jsonable_encoder(result)


def audit(db, run, action):
    audit_business(
        db,
        action="copilot." + action,
        entity="assistant_run",
        entity_id=run.id,
        actor=run.boundary["actor"],
        metadata=dict(
            thread=run.thread_id,
            version=run.revision,
            state=run.state,
            command=(run.pending or {}).get("ref"),
        ),
    )
