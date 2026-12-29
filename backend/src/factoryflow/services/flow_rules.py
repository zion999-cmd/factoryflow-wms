"""企业审批配置读写。已发布图保留，新申请才读取当前规则。"""

from sqlalchemy import func, select
from factoryflow.approvals import digest_scope
from factoryflow.audit.security import audit_business
from factoryflow.domain.definitions import DefinitionItem
from factoryflow.domain.flows import FlowRevision, FlowRun
from factoryflow.domain.masterdata import Owner, Uom
from factoryflow.domain.models import Warehouse
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import (
    AppRole,
    AppPrincipal,
    AppPrincipalRole,
    AppRolePermission,
)
from factoryflow.security import PermissionDenied
from factoryflow.services import flow_graph as graph
from factoryflow.services.locked_access import require_grants
from factoryflow.services.locks import acquire_admin_lock, acquire_config_lock

SOURCES = {
    "owner": Owner,
    "warehouse": Warehouse,
    "category": DefinitionItem,
    "unit": Uom,
}
RIGHTS = {"access": "admin.authorize", "receipt": "inbound.read"}
GLOBAL = {"config.manage", "*.global"}


def latest(db, topic, *, published=False):
    q = select(FlowRevision).where(FlowRevision.topic == topic)
    if published:
        q = q.where(FlowRevision.state != "draft")
    row = db.scalar(q.order_by(FlowRevision.version.desc()).limit(1))
    if published and row and row.state == "retired":
        return None
    return row


def _info(row, *, detail=False):
    data = dict(
        version=row.version,
        state=row.state,
        at=row.created_at.isoformat(),
        reason=row.reason,
        actor=row.actor,
        digest=row.digest,
    )
    if detail:
        data.update(graph=row.graph, labels=row.basis.get("labels", {}))
    return data


def eligible_roles(topic):
    right = RIGHTS.get(topic, "approval.decide")
    needed = {right} if topic in RIGHTS else {right, "approval.read"}
    if topic == "receipt":
        needed.add("approval.decide")
    roles = (
        select(AppRolePermission.role_id)
        .where(AppRolePermission.permission.in_(needed))
        .group_by(AppRolePermission.role_id)
        .having(func.count(func.distinct(AppRolePermission.permission)) == len(needed))
    )
    return select(AppRole).where(AppRole.active.is_(True), AppRole.id.in_(roles))


def people(topic, role_id):
    chosen = (
        eligible_roles(topic).where(AppRole.id == role_id).with_only_columns(AppRole.id)
    )
    stmt = (
        select(AppPrincipal)
        .join(AppPrincipalRole, AppPrincipalRole.principal_id == AppPrincipal.id)
        .where(
            AppPrincipalRole.role_id.in_(chosen),
            AppPrincipal.kind == "user",
            AppPrincipal.status == "active",
        )
    )
    if topic == "access":
        mixed = (
            select(AppPrincipalRole.principal_id)
            .join(AppRole, AppPrincipalRole.role_id == AppRole.id)
            .join(AppRolePermission, AppRolePermission.role_id == AppRole.id)
            .where(
                AppRole.active.is_(True),
                AppRolePermission.permission != "admin.authorize",
            )
        )
        stmt = stmt.where(AppPrincipal.id.not_in(mixed))
    return stmt


def _source(kind):
    model = SOURCES[kind]
    q = select(model).where(model.active.is_(True))
    if model == DefinitionItem:
        q = q.where(model.group_code == "product.category")
    return q


def _choices(db, topic, data):
    kind = data["source"]
    if kind == "role":
        model, stmt, label = AppRole, eligible_roles(topic), AppRole.name
    elif kind == "person":
        if not data.get("role_id"):
            raise ValidationError("请先选择岗位。")
        model, stmt, label = (
            AppPrincipal,
            people(topic, data["role_id"]),
            AppPrincipal.display_name,
        )
    else:
        model = SOURCES[kind]
        stmt, label = _source(kind), model.name
    if data.get("search"):
        stmt = stmt.where(
            label.icontains(data["search"], autoescape=True)
            | model.code.icontains(data["search"], autoescape=True)
        )
    if "selected_id" in data:
        stmt = stmt.where(model.id == data["selected_id"])
    limit = data.get("limit", 25)
    rows = db.execute(
        stmt.with_only_columns(model.id, model.code, label)
        .order_by(model.code)
        .offset(data.get("offset", 0))
        .limit(limit + 1)
    ).all()
    return dict(
        rows=[
            dict(id=i, code=code, name=name or code) for i, code, name in rows[:limit]
        ],
        more=len(rows) > limit,
    )


def _references(db, topic, drawing):
    labels = {}
    role_ids = set()
    for n in drawing["nodes"]:
        if n["kind"] == "decision":
            condition = n["condition"]
            field = condition["field"]
            if field in SOURCES or field == "qty":
                kind, value = (
                    ("unit", condition["unit"])
                    if field == "qty"
                    else (field, condition["value"])
                )
                model = SOURCES[kind]
                row = db.scalar(_source(kind).where(model.code == value))
                if not row:
                    raise ConflictError("条件引用的对象已停用或不存在。")
                labels[kind + ":" + value] = dict(
                    id=row.id, name=row.name, version=getattr(row, "version", None)
                )
        for seat in n.get("seats", []):
            role_ids.add(seat["role_id"])
    if not role_ids:
        return labels
    roles = {
        r.id: r
        for r in db.scalars(eligible_roles(topic).where(AppRole.id.in_(role_ids)))
    }
    if set(roles) != role_ids:
        raise ConflictError("请核实岗位是否有效且具有本主题所需权限。")
    for rid, r in roles.items():
        labels["role:" + str(rid)] = dict(
            code=r.code, name=r.name or r.code, version=r.version
        )
    # Bind eligible role membership as well as displayed names. A disconnected
    # role or an impossible parallel vote is refused before publication.
    pool = {}
    for rid in roles:
        rows = db.execute(
            people(topic, rid)
            .with_only_columns(
                AppPrincipal.id, AppPrincipal.code, AppPrincipal.display_name
            )
            .order_by(AppPrincipal.id)
        ).all()
        pool[rid] = {row.id: row for row in rows}
        labels["role:" + str(rid)]["members"] = digest_scope([row.id for row in rows])
    for node in drawing["nodes"]:
        if not node.get("seats"):
            continue
        choices = []
        for seat in node["seats"]:
            members = pool[seat["role_id"]]
            if "person_id" in seat:
                person = members.get(seat["person_id"])
                if not person:
                    raise ConflictError("指定人员不再属于当前岗位。")
                labels["person:" + str(person.id)] = dict(
                    code=person.code, name=person.display_name or person.code
                )
                if "backup_id" in seat:
                    from factoryflow.approvals import DEFAULT_TTL

                    if (
                        topic != "receipt"
                        and node["minutes"] * 60 >= DEFAULT_TTL.total_seconds()
                    ):
                        raise ConflictError(
                            "接管提醒须早于原申请有效期，请缩短提醒时间。"
                        )
                    backup = members.get(seat["backup_id"])
                    if not backup:
                        raise ConflictError("接管人员不再属于指定岗位。")
                    labels["person:" + str(backup.id)] = dict(
                        code=backup.code, name=backup.display_name or backup.code
                    )
                choices.append({person.id})
            else:
                choices.append(set(members))
            if not choices[-1]:
                raise ConflictError("所选岗位还没有合格的处理人员。")
        if node["join"] == "all":
            from factoryflow.services.document_review_service import ensure_distinct

            ensure_distinct(choices)
    return labels


def _compare(before, after):
    left = {n["id"]: n for n in (before or {}).get("nodes", [])}
    right = {n["id"]: n for n in after["nodes"]}
    return dict(
        added=[n["title"] for k, n in right.items() if k not in left],
        removed=[n["title"] for k, n in left.items() if k not in right],
        changed=[n["title"] for k, n in right.items() if k in left and n != left[k]],
        rewired=after["edges"] != (before or {}).get("edges", []),
    )


def configure(db, ctx, data):
    action, topic = data["action"], data["topic"]
    write = action in {"flow_save", "flow_publish", "flow_retire"}
    if not (ctx.global_scope and GLOBAL <= set(ctx.permissions)):
        raise PermissionDenied("企业流程定义需要全局配置权限。")
    if write:
        acquire_admin_lock(db)
        acquire_config_lock(db)
        db.flush()
        db.expire_all()
    require_grants(db, ctx, GLOBAL, set(), set())
    current = latest(db, topic)
    active = latest(db, topic, published=True)
    version = current.version if current else 0
    base = dict(action=action, version=version, topic=topic)
    if action == "flow_choices":
        return dict(base, **_choices(db, topic, data))
    if action == "flow_read":
        stmt = select(FlowRevision).where(FlowRevision.topic == topic)
        chosen = current
        if data.get("revision"):
            chosen = db.scalar(stmt.where(FlowRevision.version == data["revision"]))
            if not chosen:
                raise ValidationError("请重新选择流程版本。")
        limit = data.get("limit", 10)
        rows = db.scalars(
            stmt.order_by(FlowRevision.version.desc())
            .offset(data.get("offset", 0))
            .limit(limit + 1)
        ).all()
        return dict(
            base,
            current=_info(chosen, detail=True) if chosen else None,
            active=_info(active, detail=True) if active else None,
            template=graph.template(topic),
            fields=sorted(graph.FIELDS[topic]),
            enums={
                k: vals for k, vals in graph.ENUMS.items() if k in graph.FIELDS[topic]
            },
            rows=[_info(row) for row in rows[:limit]],
            more=len(rows) > limit,
        )
    if data["version"] != version:
        raise ConflictError("草稿或生效版本已变化，请刷新后重新核实。")
    reason = (data.get("reason") or "").strip()
    if action == "flow_simulate":
        path = graph.route(topic, data["graph"], data["facts"])
        return dict(base, path=path)
    if not reason:
        raise ValidationError("请填写配置原因。")
    if action == "flow_save":
        drawing = data["graph"]
        graph.validate(topic, drawing, draft=True)
        state = "draft"
        basis = dict(previous=version, reason=reason)
        digest = digest_scope(dict(topic=topic, basis=basis, graph=drawing))
    else:
        retire = action == "flow_retire" or data.get("retire") is True
        target = active if retire else current
        if not target or (not retire and target.state != "draft"):
            raise ConflictError("请先保存草稿，或核实当前发布版本。")
        drawing = target.graph
        state = "retired" if retire else "published"
        labels = {}
        if not retire:
            graph.validate(topic, drawing)
            labels = _references(db, topic, drawing)
        from factoryflow.approvals import ApprovalRequest

        affected = db.scalar(
            select(func.count())
            .select_from(FlowRun)
            .join(FlowRevision)
            .outerjoin(ApprovalRequest, ApprovalRequest.id == FlowRun.approval_id)
            .where(
                (FlowRun.approval_id.is_(None))
                | (ApprovalRequest.expires_at.is_(None))
                | (ApprovalRequest.expires_at > func.clock_timestamp())
            )
            .where(
                FlowRevision.topic == topic,
                FlowRun.state.not_in(
                    ("done", "rejected", "revoked", "returned", "expired")
                ),
            )
        )
        basis = dict(
            previous=version,
            active=active.version if active else 0,
            labels=labels,
            reason=reason,
            original=target.digest,
            in_flight=affected,
        )
        digest = digest_scope(
            dict(topic=topic, basis=basis, graph=drawing, state=state)
        )
        if action == "flow_preview":
            return dict(
                base,
                digest=digest,
                active=basis["active"],
                in_flight=affected,
                labels=labels,
                changes=_compare(
                    active.graph if active else None,
                    dict(nodes=[], edges=[]) if retire else drawing,
                ),
            )
        if data["digest"] != digest:
            raise ConflictError("预览依据已变化，请核对岗位、版本和在办流程。")
    actor = ctx.principal.principal_id
    record = FlowRevision(
        topic=topic,
        version=version + 1,
        graph=drawing,
        state=state,
        digest=digest,
        basis=basis,
        reason=reason,
        actor=actor,
    )
    db.add(record)
    db.flush()
    audit_business(
        db,
        action="flow." + state,
        entity="flow_revision",
        entity_id=str(record.id),
        actor=actor,
        metadata=dict(
            topic=topic, version=record.version, digest=digest, reason=reason
        ),
    )
    return dict(base, version=record.version, state=state, digest=digest)
