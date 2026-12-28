"""Server-owned destinations and immutable, credential-free model publications."""

from dataclasses import dataclass, field
from datetime import timedelta
import os
import re
import stat
import tomllib
from urllib.parse import urlsplit
from sqlalchemy import func, select, text

from factoryflow.approvals import ApiCommand, digest_scope
from factoryflow.audit.security import audit_business
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import PermissionDenied
from factoryflow.services.locks import acquire_config_lock
from .models import Publication
from .provider import Provider, ProviderError, SECRET

ADMIN = ("admin.model", "admin.identity")
USE = ("copilot.use",)
LEVELS = ("goal", "current", "history")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
DEFAULT = "deployment"
KIND = "model"


@dataclass(frozen=True)
class Destination:
    endpoint: str = field(repr=False)
    protocol: str
    models: list[str]
    ceiling: str
    key: str = field(repr=False, default="")

    @property
    def remote(self):
        return urlsplit(self.endpoint).hostname not in LOOPBACK

    def options(self):
        return dict(
            protocol=self.protocol,
            models=self.models,
            remote=self.remote,
            levels=list(LEVELS[: LEVELS.index(self.ceiling) + 1]),
            credential=bool(self.key),
        )

    def select(self, alias, model, sharing):
        if model not in self.models or sharing not in self.options()["levels"]:
            raise ValidationError("模型或发送范围超出部署许可。")
        profile = dict(
            connection=alias,
            model=model,
            protocol=self.protocol,
            sharing=sharing,
            remote=self.remote,
        )
        return dict(
            **profile, binding=digest_scope(dict(**profile, endpoint=self.endpoint))
        )

    def provider(self, model):
        client = Provider()
        client.model, client.endpoint, client.style, client.key = (
            model,
            self.endpoint,
            self.protocol,
            self.key,
        )
        return client


def destinations():
    try:
        env = Provider()
        result = {}
        path = os.getenv("FFWMS_AI_CONNECTIONS_FILE")
        if path:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                attr = os.fstat(f.fileno())
                if (
                    not stat.S_ISREG(attr.st_mode)
                    or attr.st_size > 65536
                    or attr.st_mode & 0o077
                    or attr.st_uid not in (os.geteuid(), 0)
                ):
                    raise ValueError
                items = tomllib.load(f)["connections"]
            for name, config in items.items():
                if name == DEFAULT or not re.fullmatch(
                    "[A-Za-z][A-Za-z0-9_-]{0,39}", name
                ):
                    raise ValueError
                result[name] = Destination(**config)
        if env.endpoint and env.model:
            level = "history" if urlsplit(env.endpoint).hostname in LOOPBACK else "goal"
            result[DEFAULT] = Destination(
                env.endpoint, env.style, [env.model], level, env.key
            )
        for item in result.values():
            u = urlsplit(item.endpoint)
            if (
                not u.hostname
                or u.username
                or u.password
                or u.query
                or u.fragment
                or u.port == 0
                or item.protocol not in ("ollama", "openai")
                or item.ceiling not in LEVELS
                or (item.remote and item.ceiling == "history")
                or not (u.scheme == "https" or (not item.remote and u.scheme == "http"))
                or not isinstance(item.models, list)
                or not 1 <= len(item.models) <= 50
                or not isinstance(item.key, str)
                or any(not 33 <= ord(ch) <= 126 for ch in item.key)
                or not item.endpoint.isascii()
                or any(not 33 <= ord(ch) <= 126 for ch in item.endpoint)
                or any(
                    not isinstance(m, str)
                    or not 1 <= len(m) <= 128
                    or m.strip() != m
                    or not m.isprintable()
                    or SECRET.search(m)
                    for m in item.models
                )
            ):
                raise ValueError
        return result
    except (AttributeError, KeyError, TypeError, ValueError, OSError, UnicodeError):
        raise ValidationError("请检查受信模型连接、文件权限与密钥格式。") from None


def current(db, kind=None):
    kind = kind or KIND
    return db.scalar(
        select(Publication)
        .where(Publication.kind == kind)
        .order_by(Publication.version.desc())
        .limit(1)
    )


def admin(ctx):
    if (
        not ctx.global_scope
        or ctx.delegation
        or ctx.principal.principal_type.value != "user"
    ):
        raise PermissionDenied("需要全局管理岗位本人操作。")
    return ctx.principal.principal_id


def catalog(db, ctx, data):
    admin(ctx)
    note = ""
    try:
        options = [dict(connection=k, **v.options()) for k, v in destinations().items()]
    except ValidationError:
        options = []
        note = "连接登记不可用，请联系部署人员。仍可发布停用版。"
    row = current(db)
    version = row.version if row else 0
    records = db.scalars(
        select(Publication)
        .where(Publication.kind == KIND)
        .order_by(Publication.version.desc())
        .offset(data.get("offset", 0))
        .limit(10)
    )
    history = [
        dict(
            version=r.version,
            actor=r.actor,
            at=r.created_at.isoformat(),
            **{k: v for k, v in r.document.items() if k != "binding"},
        )
        for r in records
    ]
    # No prompts, receipts or personnel data in diagnostics.
    stats = (
        db.execute(
            text("""
        select count(distinct r.id) as jobs,
          count(distinct r.id) filter(where r.state='failed') as failed,
          count(*) filter(where event->>'kind'='usage') as responses,
          coalesce(sum((event->>'reported')::bigint) filter(where event->>'kind'='usage'),0) as reported,
          count(*) filter(where event->>'kind'='usage' and event->>'reported' is null) as unmetered
        from assistant_run r cross join lateral jsonb_array_elements(r.events) event
        where r.created_at >= now()-interval '24 hours'
          and event->>'kind' in ('model','usage')
    """)
        )
        .mappings()
        .one()
    )
    return dict(
        version=version,
        connections=options,
        history=history,
        note=note,
        stats={key: int(value) for key, value in stats.items()},
    )


def checked_version(db, body):
    row = current(db)
    if (row.version if row else 0) != body["version"]:
        raise ConflictError("模型发布版本已变化，请刷新后重新检测。")


def selected(body):
    item = destinations().get(body["connection"])
    if not item:
        raise ValidationError("未登记此连接。")
    return item, item.select(body["connection"], body["model"], body["sharing"])


def probe(db, ctx, body):
    actor = admin(ctx)
    checked_version(db, body)
    item, profile = selected(body)
    provider = item.provider(body["model"])
    tool = dict(
        type="function",
        function=dict(
            name="check_connection",
            description="仅测试连接。传入字符串 OK。",
            parameters=dict(
                type="object",
                properties=dict(value=dict(type="string", enum=["OK"])),
                required=["value"],
                additionalProperties=False,
            ),
        ),
    )
    reported = None
    try:
        _, calls, usage = provider.chat(
            [dict(role="user", content="请只调用一次 check_connection，value 填 OK。")],
            [tool],
            lambda _: None,
        )
        reported = usage if provider.metered else None
        state = (
            "compatible"
            if calls == [("check_connection", {"value": "OK"})]
            else "incompatible"
        )
    except ProviderError:
        state = "unavailable"
    # Probe traffic carries no user context. Never hold an IAM lock during inference.
    from factoryflow.api.identity_review import locked_person

    locked_person(db, ctx, ADMIN)
    checked_version(db, body)
    if selected(body)[1] != profile:
        raise ConflictError("连接已变化，请重新检测。")
    audit_business(
        db,
        action="model.probed",
        entity="assistant_publication",
        entity_id=body["version"],
        actor=actor,
        metadata=dict(connection=body["connection"], state=state),
    )
    return dict(
        state=state, version=body["version"], profile=profile, reported=reported
    )


def publish(db, ctx, body):
    from factoryflow.api.identity_review import locked_person

    actor = admin(ctx)
    locked_person(db, ctx, ADMIN)
    acquire_config_lock(db)
    checked_version(db, body)
    next_version = body["version"] + 1
    doc = dict(enabled=body["enabled"])
    ref = body.get("probe_ref")
    if not body["reason"].strip() or SECRET.search(body["reason"]):
        raise ValidationError("请填写发布依据，不要填写凭证。")
    if doc["enabled"]:
        test = db.scalar(
            select(ApiCommand).where(
                ApiCommand.command_ref == ref,
                ApiCommand.principal_id == actor,
                ApiCommand.capability_id == "CAP-AIM-002",
                ApiCommand.status == "succeeded",
                ApiCommand.created_at >= func.clock_timestamp() - timedelta(minutes=15),
            )
        )
        proof = test.result if test else {}
        if proof.get("state") != "compatible" or proof["version"] != body["version"]:
            raise ConflictError(
                "请先由本人在当前版本完成连接与工具检测，检测有效期为十五分钟。"
            )
        profile = proof["profile"]
        if selected(profile)[1] != profile:
            raise ConflictError("连接已变化，请重新检测。")
        doc.update(profile, probe_ref=ref)
    elif ref:
        raise ValidationError("停用无需携带连接检测记录。")
    doc["reason"] = body["reason"]
    db.add(Publication(kind=KIND, version=next_version, actor=actor, document=doc))
    db.flush()
    audit_business(
        db,
        action="model.published",
        entity="assistant_publication",
        entity_id=next_version,
        actor=actor,
        metadata=dict(
            enabled=doc["enabled"], connection=doc.get("connection"), probe=ref
        ),
    )
    return dict(version=next_version, enabled=doc["enabled"])


def active(db):
    row = current(db)
    if row and not row.document["enabled"]:
        raise ProviderError("管理员已停用模型。")
    try:
        if not row:
            default = destinations().get(DEFAULT)
            if not default:
                return Provider(), dict(
                    version=0, binding="none", remote=False, sharing="history", model=""
                )
            profile = default.select(DEFAULT, default.models[0], default.ceiling)
            return default.provider(profile["model"]), dict(version=0, **profile)
        item, profile = selected(row.document)
        if profile["binding"] == row.document["binding"]:
            return item.provider(profile["model"]), dict(version=row.version, **profile)
    except ValidationError:
        pass
    raise ProviderError("连接登记已变化，请管理员重新检测并发布。")


def notice_rights(ctx, remote):
    if ctx.delegation or ctx.principal.principal_type.value != "user":
        raise PermissionDenied("请由本人查看发送范围。")
    return set(USE) | ({"copilot.remote"} if remote else set())


def notice(db, ctx, data):
    notice_rights(ctx, False)
    try:
        _, profile = active(db)
    except ProviderError as exc:
        return dict(available=False, reason=str(exc))
    if "expected_version" in data and data["expected_version"] != profile["version"]:
        raise ConflictError("模型版本已变化，请刷新后重新核对。")
    if not profile["model"]:
        return dict(available=False, unconfigured=True, reason="尚未配置模型。")
    if not notice_rights(ctx, profile["remote"]) <= ctx.permissions:
        return dict(available=False, reason="当前模型需远程发送授权。")
    return dict(
        available=True,
        consent=consent(profile),
        **{k: v for k, v in profile.items() if k != "binding"},
    )


def identity(profile):
    return {k: profile[k] for k in ("version", "binding")}


def bind(db, ctx, run):
    if not set(USE) <= set(ctx.permissions):
        raise PermissionDenied("未授予模型使用权限。")
    try:
        _, profile = active(db)
    except ProviderError as exc:
        raise ConflictError(str(exc)) from None
    if profile["remote"] and (
        "copilot.remote" not in ctx.permissions
        or run.page.get("remote_consent") != consent(profile)
    ):
        raise PermissionDenied("请核对远程授权与模型发送范围，确认后再发送。")
    run.record("model", "本次任务已绑定模型配置。", **identity(profile))


def consent(profile):
    return digest_scope(identity(profile))


def binding(run):
    return next((identity(e) for e in run.events if e["kind"] == "model"), None)


def runtime(db, ctx, run):
    client, profile = active(db)
    if not set(USE) <= set(ctx.permissions) or (
        profile["remote"]
        and (
            "copilot.remote" not in ctx.permissions
            or run.page.get("remote_consent") != consent(profile)
        )
    ):
        raise ProviderError("当前账号未获准使用此模型或发送本次任务。")
    if binding(run) != identity(profile):
        raise ProviderError("推理版本已变化。请先核对已有回执，再新建任务。")
    return client, profile
