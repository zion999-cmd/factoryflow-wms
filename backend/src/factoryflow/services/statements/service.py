"""Scope-checked statements. Rebuild under locks before committing any imported evidence."""

from hashlib import sha256
from sqlalchemy import select, func
from factoryflow.audit.service import record_audit
from factoryflow.domain.partner import Partner, PartnerOwner, PartnerRole
from factoryflow.domain.statements import (
    StatementRule as Rule,
    StatementReview as Review,
    StatementBatch as Batch,
)
from factoryflow.errors import ConflictError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services import duty
from factoryflow.services.locked_access import require_current
from factoryflow.services.locks import (
    acquire_admin_lock,
    acquire_scope_lock,
    acquire_config_lock,
)
from factoryflow.services.report_design import check, _encode, _capacity
from factoryflow.services.stock_history import instant
from factoryflow.services.statements import match, evidence

READ = "CAP-RPT-026"
WRITE = "CAP-RPT-027"
REVIEW = "CAP-RPT-028"
ACCESS = {"report.statement", "masterdata.read", "return.read", "stock.read"}
OPS = {
    READ: (
        "partners",
        "rules",
        "preview_rule",
        "preview",
        "batches",
        "detail",
        "export",
    ),
    WRITE: ("publish", "import"),
    REVIEW: ("review",),
}
MODES = {"customer": "outbound.read", "supplier": "inbound.read"}


def rights(action, side):
    required = ACCESS | {MODES[side]}
    if action in {"preview_rule", "publish"}:
        required.add("report.publish")
    if action == "review":
        required.add("report.verify")
    if action in {"preview", "import"}:
        required.add("report.import")
    return required


def partner_scope(p):
    return dict(**duty.bound(p), side=p["side"], partner_id=p["partner_id"])


def parties(p):
    return (
        select(Partner)
        .join(PartnerOwner, PartnerOwner.partner_id == Partner.id)
        .join(PartnerRole, PartnerRole.partner_id == Partner.id)
        .where(
            PartnerOwner.owner_id == p["owner_id"],
            PartnerOwner.active.is_(True),
            PartnerRole.role == p["side"].upper(),
            Partner.active.is_(True),
        )
    )


def authorize(db, ctx, p):
    if (ctx.delegation or ctx.principal.principal_type.value != "user") and p[
        "action"
    ] not in ("partners", "rules", "batches", "detail"):
        raise PermissionDenied("导入、复核和文件操作需本人办理。")
    required = rights(p["action"], p["side"])
    ctx.require_permissions(required)
    require_current(db, ctx, required, p["warehouse_id"], p["owner_id"])
    if p["action"] != "partners":
        if not db.scalar(parties(p).where(Partner.id == p["partner_id"])):
            raise ScopeViolation()
    return required


def recheck(db, record, ctx, payload):
    result = record.result
    if not isinstance(result, dict):
        raise PermissionDenied()
    basis = {
        k: result.get(k)
        for k in ("action", "warehouse_id", "owner_id", "side", "partner_id")
    }
    if (
        basis["action"] not in OPS[record.capability_id]
        or basis["side"] not in MODES
        or type(record.warehouse_id) is not int
        or type(record.owner_id) is not int
        or record.warehouse_id != basis["warehouse_id"]
        or record.owner_id != basis["owner_id"]
        or (basis["action"] != "partners" and type(basis["partner_id"]) is not int)
    ):
        raise PermissionDenied("对账回执依据缺失。")
    if payload is not None:
        if not all(payload.get(k) == v for k, v in basis.items()):
            raise PermissionDenied("对账请求与回执不一致。")
        record.receipt_basis = basis
    if record.receipt_basis != basis:
        raise PermissionDenied("无法核实原始对账范围。")
    required = authorize(db, ctx, basis)
    if basis["action"] == "partners":
        ids = {r["id"] for r in result["data"]["rows"]}
        if (
            ids
            and set(
                db.scalars(
                    parties(basis)
                    .with_only_columns(Partner.id)
                    .where(Partner.id.in_(ids))
                )
            )
            != ids
        ):
            raise PermissionDenied("伙伴范围已变化。")
    return required


def proof(db, action, row, **info):
    db.add(row)
    db.flush()
    record_audit(
        db,
        action="statement." + action,
        entity_type=row.__tablename__,
        entity_id=row.id,
        actor_id=row.actor,
        actor_type="user",
        metadata=info,
    )


def catalog(p):
    return select(Rule).filter_by(**partner_scope(p))


def brief(rule):
    return dict(
        rule_id=rule.id,
        title=rule.title,
        version=rule.version,
        policy=rule.policy,
        party=rule.party,
        actor=rule.actor,
        at=rule.at.isoformat(),
    )


def verify_digest(p, digest):
    if p["digest"] != digest:
        raise ConflictError("对账依据已变化，请重新预览。")


def configure(db, p, actor):
    party = db.scalar(parties(p).where(Partner.id == p["partner_id"]))
    title = p["title"].strip()
    check(title, "模板名称不能为空。")
    version = (
        db.scalar(
            catalog(p)
            .with_only_columns(func.max(Rule.version))
            .where(Rule.title == title)
        )
        or 0
    )
    if version != p["version"]:
        raise ConflictError("模板版本已变化，请载入最新版本。")
    policy = p["policy"]
    match.rules(policy)
    row = Rule(
        **partner_scope(p),
        title=title,
        actor=actor,
        version=version + 1,
        policy=policy,
        party=dict(code=party.code, name=party.name, version=party.version),
    )
    digest = duty.digest(
        dict(
            **partner_scope(p),
            actor=actor,
            title=title,
            version=row.version,
            policy=policy,
            party=row.party,
        )
    )
    if p["action"] == "preview_rule":
        return dict(
            title=title,
            version=row.version,
            digest=digest,
            party=row.party,
            columns=match.rules(policy),
        )
    verify_digest(p, digest)
    proof(db, "published", row, version=row.version, partner=party.code, digest=digest)
    return brief(row)


def inspect(db, p, actor):
    rule = db.scalar(catalog(p).where(Rule.id == p["rule_id"]))
    if not rule:
        raise ScopeViolation()
    if rule.version != db.scalar(
        catalog(p)
        .with_only_columns(func.max(Rule.version))
        .where(Rule.title == rule.title)
    ):
        raise ConflictError("请重新选择最新模板版本。")
    internal, external = instant(p["internal_until"]), instant(p["external_until"])
    check(
        max(internal, external) <= db.scalar(select(func.clock_timestamp())),
        "对账截止时间不能晚于当前时间。",
    )
    _capacity(db)
    raw = p["csv"]
    inside = evidence.facts(db, rule, internal)
    payload = match.compare(db, rule.policy, raw, inside, external)
    summary = dict(
        internal_until=internal.isoformat(),
        external_until=external.isoformat(),
        source_sha256=sha256(raw.encode("utf-8")).hexdigest(),
        counts=payload.pop("counts"),
        excluded=payload.pop("excluded"),
        source_rows=len(payload["normalized"]),
        internal_rows=len(inside),
        total=len(payload["rows"]),
    )
    digest = duty.digest(dict(rule_id=rule.id, summary=summary, payload=payload))
    approval = duty.digest(dict(actor=actor, snapshot=digest, filename=p["filename"]))
    if p["action"] == "preview":
        return dict(**summary, digest=approval, sample=payload["rows"][:10])
    verify_digest(p, approval)
    if db.scalar(select(Batch.id).filter_by(rule_id=rule.id, digest=digest)):
        raise ConflictError("该模板版本和双方事实已入账批次，请读取历史结果。")
    row = Batch(
        rule_id=rule.id,
        actor=actor,
        filename=p["filename"],
        original=raw,
        digest=digest,
        summary=summary,
        evidence=payload,
    )
    proof(db, "imported", row, rule_id=rule.id, digest=digest, **summary)
    return batch(row, rule, None)


def batch(row, rule, review):
    return dict(
        batch_id=row.id,
        title=rule.title,
        version=rule.version,
        rule_id=rule.id,
        filename=row.filename,
        digest=row.digest,
        actor=row.actor,
        at=row.at.isoformat(),
        **row.summary,
        review=dict(
            actor=review.actor,
            decision=review.decision,
            opinion=review.opinion,
            at=review.at.isoformat(),
        )
        if review
        else None,
    )


def audit(db, p, actor, row, rule, prior):
    verify_digest(p, row.digest)
    if actor == row.actor:
        raise PermissionDenied("导入人不得复核本人批次。")
    if prior:
        raise ConflictError("已有复核意见，请查看历史结果。")
    check(p["opinion"].strip(), "请记录核实依据。")
    if p["decision"] == "confirmed":
        check(
            set(row.summary["counts"]) == {"matched"},
            "存在未解决差异，只能登记异议并另行核实。",
        )
    decision = Review(
        batch_id=row.id,
        actor=actor,
        decision=p["decision"],
        opinion=p["opinion"].strip(),
    )
    proof(
        db,
        "reviewed",
        decision,
        batch_id=row.id,
        digest=row.digest,
        decision=decision.decision,
    )
    return batch(row, rule, decision)


def export(row, rule, review):
    labels = dict(
        doc="订单",
        line="行",
        sku="物料",
        uom="单位",
        status="结论",
        reason="说明",
        event_id="外部事件",
        source="文件",
        partner="伙伴",
        template="模板版本",
        internal_until="内部截止",
        external_until="外部截止",
        digest="批次摘要",
        review="复核",
        reviewer="复核人",
        opinion="意见",
    )
    groups = dict(internal="内部", external="外部", delta="差异（外减内）")
    labels.update(
        {
            k + "_" + field: prefix + title
            for k, prefix in groups.items()
            for field, title in match.TITLES.items()
        }
    )
    data = []
    for line in row.evidence["rows"]:
        fields = {k: line.get(k) for k in labels}
        fields.update(
            source=row.filename,
            partner=rule.party["code"],
            template=f"{rule.title} v{rule.version}",
            internal_until=row.summary["internal_until"],
            external_until=row.summary["external_until"],
            digest=row.digest,
            status=match.LABELS[line["status"]],
            review=("一致" if review.decision == "confirmed" else "有异议")
            if review
            else "待复核",
            reviewer=review.actor if review else None,
            opinion=review.opinion if review else None,
        )
        for k in groups:
            if line.get(k) and isinstance(line[k], dict):
                fields.update({k + "_" + f: v for f, v in line[k].items()})
        data.append(fields)
    return dict(file=_encode(labels, data, "csv"), total=len(data))


def run(db, p, actor):
    act = p["action"]
    if act == "partners":
        q = parties(p)
        if term := p.get("term"):
            q = q.where(
                Partner.name.icontains(term, autoescape=True)
                | Partner.code.icontains(term, autoescape=True)
            )
        return duty.page(
            db,
            q.order_by(Partner.code),
            p,
            lambda a: dict(id=a.id, name=a.name, code=a.code),
        )
    if act == "rules":
        return duty.page(db, catalog(p).order_by(Rule.id.desc()), p, brief)
    if act in ("preview_rule", "publish"):
        return configure(db, p, actor)
    if act in ("preview", "import"):
        return inspect(db, p, actor)
    q = (
        select(Batch, Rule, Review)
        .join(Rule, Rule.id == Batch.rule_id)
        .outerjoin(Review, Review.batch_id == Batch.id)
        .where(Rule.id.in_(catalog(p).with_only_columns(Rule.id)))
    )
    if act == "batches":
        result = db.execute(
            q.order_by(Batch.id.desc()).offset(p.get("offset", 0)).limit(31)
        ).all()
        return dict(rows=[batch(*r) for r in result[:30]], more=len(result) > 30)
    found = db.execute(q.where(Batch.id == p["batch_id"])).one_or_none()
    if not found:
        raise ScopeViolation()
    row, rule, review = found
    if act == "review":
        return audit(db, p, actor, row, rule, review)
    if act == "export":
        return export(row, rule, review)
    view = p["view"]
    # Source values are data, never reinterpreted as formulas or file paths.
    if view == "source":
        columns = match.rules(rule.policy)
        rows = [
            dict(number=r["number"], **{k: r[k] for k in columns})
            for r in row.evidence["normalized"]
        ]
    else:
        rows = row.evidence[view]
    if p.get("status"):
        check(view == "rows", "仅差异明细可筛选结论。")
        rows = [r for r in rows if r["status"] == p["status"]]
    off = p.get("offset", 0)
    return dict(
        batch=batch(*found),
        rows=rows[off : off + 30],
        total=len(rows),
        more=len(rows) > off + 30,
        view=view,
    )


def handle(db, ctx, p):
    authorize(db, ctx, p)
    actor = ctx.principal.principal_id
    if p["action"] in OPS[WRITE] + OPS[REVIEW]:
        acquire_admin_lock(db)
        acquire_config_lock(db)
        acquire_scope_lock(db, p["warehouse_id"])
        db.flush()
        db.expire_all()
        authorize(db, ctx, p)
    result = run(db, p, actor)
    authorize(db, ctx, p)
    return dict(
        **duty.bound(p),
        action=p["action"],
        side=p["side"],
        partner_id=p.get("partner_id"),
        data=result,
    )
