"""Published product guidance. No customer facts, arbitrary file requests or model instructions."""

from importlib.resources import files
import json
import os
import re
import stat
from sqlalchemy import select
from factoryflow.approvals import digest_scope
from factoryflow.audit.security import audit_business
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.services.locks import acquire_config_lock
from .models import Publication
from .publication import admin, current
from .provider import SECRET

KIND = "knowledge"
READ = "CAP-KB-001"
ADMIN = ("admin.knowledge", "admin.identity")
BUILTIN = files(__package__).joinpath("manual.json")
EDITION = "V1-0075"
SOURCES = {
    a["source"]: a["category"]
    for a in json.loads(BUILTIN.read_text(encoding="utf8"))["articles"]
}


def validate(pack):
    def check(condition):
        if not condition:
            raise ValidationError("知识包结构、来源、内容或适用版本不符合要求。")

    check(isinstance(pack, dict) and set(pack) == {"edition", "release", "articles"})
    check(
        pack["edition"] == EDITION
        and isinstance(pack["release"], str)
        and re.fullmatch(r"[0-9]+(\.[0-9]+){0,3}", pack["release"])
        and len(pack["release"]) <= 32
    )
    articles = pack["articles"]
    check(isinstance(articles, list) and 1 <= len(articles) <= 100)
    titles = set()
    for item in articles:
        check(
            isinstance(item, dict)
            and set(item) == {"source", "category", "title", "keywords", "body"}
        )
        for field, limit in dict(
            source=96, category=12, title=80, keywords=160, body=900
        ).items():
            v = item[field]
            check(
                isinstance(v, str)
                and v.strip()
                and v.isprintable()
                and len(v) <= limit
                and not SECRET.search(v)
            )
        check(
            SOURCES.get(item["source"]) == item["category"]
            and item["title"] not in titles
        )
        titles.add(item["title"])
    return pack


def read_file(external):
    path = os.getenv("FFWMS_KNOWLEDGE_FILE") if external else None
    try:
        if path:
            with os.fdopen(
                os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
            ) as file:
                a = os.fstat(file.fileno())
                if (
                    not stat.S_ISREG(a.st_mode)
                    or a.st_mode & 0o022
                    or a.st_uid not in (os.geteuid(), 0)
                ):
                    raise ValueError
                raw = file.read(262145)
        else:
            raw = BUILTIN.read_bytes()
        if len(raw) > 262144:
            raise ValueError
        return validate(json.loads(raw))
    except (ValueError, OSError, RecursionError):
        raise ValidationError(
            "无法读取受信知识包，请核实 JSON、属主和文件权限。"
        ) from None


def preview(db, ctx, data):
    admin(ctx)
    row = current(db, KIND)
    version = row.version if row else 0
    history = db.scalars(
        select(Publication)
        .filter_by(kind=KIND)
        .order_by(Publication.version.desc())
        .offset(data.get("offset", 0))
        .limit(10)
    )
    pack = read_file(True)
    return dict(
        version=version,
        digest=digest_scope(pack),
        package=pack,
        history=[
            dict(
                version=h.version,
                release=h.document["package"]["release"],
                actor=h.actor,
                reason=h.document["reason"],
                at=h.created_at.isoformat(),
                digest=h.document["digest"],
            )
            for h in history
        ],
    )


def publish(db, ctx, data):
    from factoryflow.api.identity_review import locked_person

    actor = admin(ctx)
    if not data["reason"].strip() or SECRET.search(data["reason"]):
        raise ValidationError("请填写核实依据，勿输入凭据。")
    locked_person(db, ctx, ADMIN)
    acquire_config_lock(db)
    row = current(db, KIND)
    version = row.version if row else 0
    pack = read_file(True)
    digest = digest_scope(pack)
    if version != data["version"] or digest != data["digest"]:
        raise ConflictError("知识包或发布版本有变化，请重新核对。")

    def order(release):
        return tuple(map(int, release.split(".")))

    if (
        row
        and row.document["package"]["edition"] == EDITION
        and order(pack["release"]) <= order(row.document["package"]["release"])
    ):
        raise ConflictError("知识包的修订号必须递增。")
    db.add(
        Publication(
            kind=KIND,
            version=version + 1,
            actor=actor,
            document=dict(package=pack, reason=data["reason"], digest=digest),
        )
    )
    db.flush()
    audit_business(
        db,
        action="knowledge.published",
        actor=actor,
        entity="assistant_publication",
        entity_id=version + 1,
        metadata={"release": pack["release"], "digest": digest},
    )
    return dict(version=version + 1, release=pack["release"])


class SearchPage(dict):
    """The gateway persists dependencies separately from the public JSON page."""

    sources: list[str]


def articles(ctx, pack):
    from factoryflow.api.capability_api import _registry
    from factoryflow.api.tool_policy import mode, is_agent, ACTIONS
    from factoryflow.identity.permissions import ROLE_TEMPLATES
    from factoryflow.security import ADMITTED_CAPABILITIES

    for item in pack["articles"]:
        yield item, None, ()
    for role in ROLE_TEMPLATES:
        if set(role.permissions) <= ctx.permissions:
            yield dict(
                category="岗位模板",
                title=role.name,
                source="identity/permissions.py · " + role.code,
                keywords=role.code,
                body=role.description
                + "。模板权限 "
                + "、".join(role.permissions)
                + "。具体范围以正式授权为准。",
            ), "role:" + role.code, role.permissions
    for c in _registry().all():
        key = c.capability_id
        if (
            key not in ADMITTED_CAPABILITIES
            or not set(c.permissions) <= ctx.permissions
            or (
                key.startswith(("CAP-AIM-00", "CAP-KB-00"))
                and "admin.identity" in c.permissions
                and not ctx.global_scope
            )
        ):
            continue
        if is_agent(ctx) and mode(c) == "human":
            continue
        verbs = []
        for variant in c.input_schema.get("oneOf", [c.input_schema]):
            schema = variant.get("properties", {}).get("action", {})
            verbs.extend(schema.get("enum", []))
            if "const" in schema:
                verbs.append(schema["const"])
        policy = {
            "query": "授权查询",
            "approval": "需独立审批",
            "proposal": "需本人确认提案",
            "human": "仅限人工岗位",
        }[mode(c)]
        if key in ACTIONS:
            policy += "，助手仅支持 " + "、".join(sorted(ACTIONS[key]))
        yield dict(
            category="能力契约",
            title=c.name,
            keywords=key + " " + " ".join(verbs),
            source=key + " · " + c.contract_version,
            body=c.description
            + "。"
            + policy
            + "。仍须核实参数、范围、业务状态及审批要求。"
            + ("动作 " + "、".join(dict.fromkeys(verbs)) if verbs else ""),
        ), key, c.permissions


def receipt_rights(ctx, sources):
    from factoryflow.security import PermissionDenied

    # All matches contribute to the total, including those outside this page.
    if not sources:
        return set()
    visible = {k: rights for _, k, rights in articles(ctx, {"articles": []})}
    if not set(sources) <= visible.keys():
        raise PermissionDenied("知识回执涉及的岗位或能力已不可见。")
    return {right for key in sources for right in visible[key]}


def search(db, ctx, data):
    row = current(db, KIND)
    pack = validate(row.document["package"]) if row else read_file(False)
    if row and row.document["digest"] != digest_scope(pack):
        raise ConflictError("发布内容未通过校验，请联系知识管理员。")
    query = data["query"].strip().casefold()
    if not query or SECRET.search(query):
        raise ValidationError("请提供业务关键词，勿输入凭据。")
    words = {
        m.group(1) or m.group()
        for m in re.finditer(r"[a-z0-9_-]+|(?=([一-鿿]{2}))", query)
    }
    # Chinese bigrams support natural questions. Exact contract lookups must not
    # return seemingly similar names from roles outside this user's authority.
    if re.fullmatch(r"cap-[a-z]+-[0-9]{3}", query):
        words.clear()
    words.add(query)
    matches = []
    sources = set()
    for item, key, _ in articles(ctx, pack):
        if data.get("category") and item["category"] != data["category"]:
            continue
        title = (item["title"] + " " + item["keywords"]).casefold()
        content = item["body"].casefold()
        score = sum(8 if w in title else 1 if w in content else 0 for w in words)
        if score:
            if key:
                sources.add(key)
            matches.append((score, {k: v for k, v in item.items() if k != "keywords"}))
    offset = data.get("offset", 0)
    matches.sort(key=lambda pair: -pair[0])
    page = SearchPage(
        version=row.version if row else 0,
        edition=pack["edition"],
        release=pack["release"],
        total=len(matches),
        offset=offset,
        rows=[item for _, item in matches[offset : offset + 5]],
    )
    page.sources = sorted(sources)
    return page


def reference_request(goal):
    return bool(
        1 <= len(goal) <= 160
        and re.match(
            r"^(请问)?(如何|怎么|怎样|什么是|为什么要|查手册|查规则|请解释|操作指南)",
            goal.strip(),
        )
    )
