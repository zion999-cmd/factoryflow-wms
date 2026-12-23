"""按已认证主体及业务范围隔离路由，不接受报文自报身份授权。"""
from sqlalchemy import func, select

from factoryflow.adapters.standard.mapping import guard_size, normalize
from factoryflow.approvals import digest_scope
from factoryflow.audit import record_audit
from factoryflow.domain.integration import Check, Inbox, Outbox, Release, Route
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Warehouse
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import (AppPrincipal as Person, AppOwnerScope, AppWarehouseScope,
    AppPrincipalRole, AppRole, AppRolePermission, principal_permissions)
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import DataScope
from factoryflow.services import integration_demand, task_roster
from factoryflow.services.document_review_service import _lock

EXCHANGE = ("integration.exchange",)
READ = ("integration.read",)
MANAGE = (*READ, "integration.configure")
OPERATE = (*READ, "integration.process")
SOURCE = {"production": "production.read", "supply": "inbound.read",
          "snapshot": "stock.read", "device": "task.read"}
WRITE = {"production": "production.write", "supply": "inbound.receive"}
SERVICE = {"accept", "poll", "ack", "compare"}
CONFIG = {"preview", "publish", "releases", "services", "templates"}
RUN = {"process", "reject", "refresh", "resolve", "verify"}
AUDIT = "integration.event"


def required(data):
    action, kind = data["action"], data["kind"]
    if action in SERVICE:
        return set(EXCHANGE)
    permissions = set(MANAGE if action in CONFIG else OPERATE if action in RUN else READ)
    permissions.add(SOURCE[kind])
    if action in RUN and kind in WRITE:
        permissions.add(WRITE[kind])
    return permissions


def peers(wh, owner):
    grants = (select(AppPrincipalRole.principal_id)
              .join(AppRole, AppRole.id == AppPrincipalRole.role_id)
              .join(AppRolePermission, AppRolePermission.role_id == AppRole.id)
              .where(AppRole.active.is_(True)))
    return select(Person).where(Person.kind == "service", Person.status == "active",
        Person.locked_until.is_(None) | (Person.locked_until <= func.now()),
        Person.id.in_(grants.where(AppRolePermission.permission == EXCHANGE[0])),
        ~Person.id.in_(grants.where(AppRolePermission.permission == "*.global")), Person.id.in_(select(AppWarehouseScope.principal_id)
            .where(AppWarehouseScope.warehouse_id == wh)),
        Person.id.in_(select(AppOwnerScope.principal_id).where(AppOwnerScope.owner_id == owner)))


def authorize_replay(db, ctx, record):
    kind = (record.result or {}).get("kind")
    wh, owner = record.warehouse_id, record.owner_id
    if kind not in SOURCE or not wh or not owner:
        raise PermissionDenied("交换记录缺少可验证范围。")
    actor, _, _ = _access(db, ctx, dict(warehouse_id=wh, owner_id=owner, kind=kind, action="poll"))
    peer = db.scalar(peers(wh, owner).where(Person.code == actor))
    if not peer or "*.global" in principal_permissions(db, peer) or not db.scalar(
        select(Route.id).filter_by(warehouse_id=wh, owner_id=owner, peer_id=peer.id, kind=kind, enabled=True)
    ):
        raise PermissionDenied("服务主体或路由已停用。")


def _access(db, ctx, data):
    service = data["action"] in SERVICE
    if not ctx or ctx.delegation or ctx.principal.principal_type.value != ("service" if service else "user"):
        raise PermissionDenied("请使用指定服务身份或岗位本人操作。")
    wh, owner = data["warehouse_id"], data["owner_id"]
    scope = DataScope.from_context(ctx)
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    permissions = required(data)
    actor = ctx.principal.principal_id
    if not permissions <= set(ctx.permissions):
        raise PermissionDenied("请核对集成和原业务授权。")
    if not service and not db.scalar(task_roster._allowed({wh}, {owner}, permissions).where(Person.code == actor)):
        raise PermissionDenied("当前人员或业务授权已变化。")
    warehouse, party = db.get(Warehouse, wh), db.get(Owner, owner)
    if not warehouse or not party:
        raise ScopeViolation("请核对仓库或货主。")
    if (service or data["action"] in RUN) and not (warehouse.active and party.active):
        raise ConflictError("仓库或货主已停用。")
    return actor, warehouse, party


def _page(db, q, data, render):
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    rows = db.scalars(q.limit(data.get("limit", 20)).offset(data.get("offset", 0)))
    return dict(rows=[render(x) for x in rows], total=total)


def _release(db, route, version=None):
    return db.scalar(select(Release).where(Release.route_id == route.id,
        Release.version == (version or route.version)))


def _verify(envelope, peer, wh, owner, kind):
    if any(envelope[k] != v for k, v in dict(source=peer.code, warehouse=wh.code,
                                             owner=owner.code, type=kind).items()):
        raise ScopeViolation("报文与认证来源、仓库、货主或路由不一致。")
    return envelope


def _publish(db, data, actor, wh, owner, peer, route):
    if data["version"] != (route.version if route else 0):
        raise ConflictError("当前路由已变更，请刷新配置。")
    if data.get("restore"):
        previous = _release(db, route, data["restore"]) if route else None
        if not previous:
            raise ConflictError("请选择本路由的历史版本。")
        mapping = previous.mapping
    else:
        mapping = data["mapping"]
    sample = _verify(normalize(mapping, data["sample"]), peer, wh, owner, data["kind"])
    try:
        normalize(mapping, data["negative"])
    except ValidationError:
        pass
    else:
        raise ValidationError("反例也能通过映射，请核实拒绝规则。")
    pending = [] if not route else db.execute(select(Inbox.state, func.count(), func.max(Inbox.id))
        .where(Inbox.route_id == route.id).group_by(Inbox.state).order_by(Inbox.state)).all()
    impact = {state: [count, latest] for state, count, latest in pending}
    # 入站可能保持 executed，签收、实绩更新与对账仍会改变停用影响。
    if route:
        for label, predicate in (
            ("unconfirmed", Outbox.confirmed_at.is_(None)),
            ("unresolved", Outbox.comparison.in_(("different", "review"))),
        ):
            n, latest = db.execute(select(func.count(), func.max(Outbox.id)).join(
                Inbox, Inbox.id == Outbox.request_id).where(Inbox.route_id == route.id, predicate)).one()
            if n:
                impact[label] = [n, latest]
    revision_total = db.scalar(select(func.sum(Inbox.version)).where(Inbox.route_id == route.id)) if route else 0
    proposal = dict(revision_total=int(revision_total or 0), actor=actor, peer=peer.id, warehouse=wh.id, owner=owner.id, version=data["version"],
                    kind=data["kind"], enabled=data["enabled"], mapping=mapping, impact=impact,
                    positive=digest_scope(data["sample"]), negative=digest_scope(data["negative"]),
                    normalized=digest_scope(sample), restore=data.get("restore"))
    additions = []
    if data["kind"] == "production":
        additions, scope = integration_demand.prepare(db, wh.id, owner.id, route, mapping, data["enabled"])
        proposal["demand_scope"] = scope
        impact["new_links"] = [len(additions), 0]
        impact["unidentified"] = scope["unconfirmed"]
        impact["production_routes"] = [len(scope["routes"]) + int(not route), 0]
    digest = digest_scope(proposal)
    if data["action"] == "preview":
        return dict(digest=digest, sample=sample, impact=impact, version=data["version"])
    if digest != data["digest"]:
        raise ConflictError("配置或消息影响已变化，请重新预览。")
    if not route:
        route = Route(warehouse_id=wh.id, owner_id=owner.id, kind=data["kind"], peer_id=peer.id, version=0)
        db.add(route)
    route.version += 1
    route.enabled = data["enabled"]
    db.flush()
    db.add(Release(route_id=route.id, version=route.version, enabled=route.enabled, mapping=mapping,
                   note=data["note"].strip(), digest=digest, actor=actor))
    if additions:
        from factoryflow.domain.integration import DemandLink

        db.flush()
        db.add_all(DemandLink(route_id=route.id, mapping_version=route.version,
                              warehouse_id=wh.id, owner_id=owner.id, **row) for row in additions)
    return dict(version=route.version, enabled=route.enabled)


def _accept(db, data, route, peer, wh, owner):
    raw = data["message"]
    guard_size(raw)
    digest = digest_scope(raw)
    q = select(Inbox).where(Inbox.route_id == route.id)
    old = db.scalar(q.where(Inbox.digest == digest))
    if old:
        return dict(message_id=old.message_id, state=old.state, duplicate=True)
    env = _verify(normalize(_release(db, route).mapping, raw), peer, wh, owner, route.kind)
    if db.scalar(q.where((Inbox.message_id == env["message_id"]) | (Inbox.idem == env["idempotency_key"]) |
            ((Inbox.external_ref == env["external_ref"]) & (Inbox.revision == env["revision"]) &
             (Inbox.state != "rejected")))):
        raise ConflictError("消息号、幂等键或业务版本已使用，请查询原消息。")
    row = Inbox(route_id=route.id, mapping_version=route.version, message_id=env["message_id"],
        idem=env["idempotency_key"], digest=digest, external_ref=env["external_ref"],
        revision=env["revision"], envelope=env, state="received")
    db.add(row)
    db.flush()
    return dict(message_id=row.message_id, state=row.state, duplicate=False)


def _compare(db, data, event, route):
    from factoryflow.adapters.standard.results import differences
    expected = event.payload["data"]["feedback"]
    if route.kind not in ("production", "supply") or not expected:
        raise ValidationError("请选择已生成业务反馈的生产或供应事件。")
    observed = data["observed"]
    guard_size(observed)
    version = data["check_version"]
    latest = db.scalar(select(Check).where(Check.event_id == event.id, Check.state != "verified")
                       .order_by(Check.id.desc()))
    previous = latest.evidence["version"] if latest else 0
    if version == previous and latest and latest.evidence["observed"] == observed:
        return dict(comparison=latest.state, event=data["event"])
    if version != previous + 1:
        raise ConflictError("对账版本缺失或已使用。")
    changes = differences(route.kind, expected, observed)
    event.comparison = "different" if changes else (
        "review" if event.comparison in ("different", "review") else "matched")
    db.add(Check(event_id=event.id, state=event.comparison, actor=event.payload["target"],
        evidence=dict(version=version, observed=observed, changes=changes)))
    item = db.get(Inbox, event.request_id)
    item.version += 1
    return dict(comparison=event.comparison, event=data["event"])


def _send(db, data, route):
    q = select(Outbox).join(Inbox).where(Inbox.route_id == route.id)
    now = db.scalar(select(func.clock_timestamp()))
    if data["action"] in ("ack", "compare"):
        event = db.scalar(q.where(Outbox.payload["message_id"].astext == data["event"]))
        if not event or not event.delivered_at:
            raise ConflictError("请核对已投递的本路由事件号。")
        if data["action"] == "compare":
            return _compare(db, data, event, route)
        if not event.confirmed_at:
            event.confirmed_at = now
        return dict(confirmed=True, event=data["event"])
    rows = list(db.scalars(q.where(Outbox.confirmed_at.is_(None)).order_by(Outbox.id).limit(20)))
    for event in rows:
        event.attempts += 1
        event.delivered_at = now
    return dict(events=[x.payload for x in rows])


def _message(db, item, detail=False):
    events = list(db.scalars(select(Outbox).where(Outbox.request_id == item.id).order_by(Outbox.id.desc())))
    result = dict(message_id=item.message_id, external_ref=item.external_ref, revision=item.revision,
        action=item.envelope["action"], version=item.version, state=item.state, mapping_version=item.mapping_version,
        attempts=item.attempts, received_at=item.received_at.isoformat(), reason=item.reason,
        outstanding=sum(x.confirmed_at is None for x in events))
    if detail:
        if item.envelope["type"] == "production":
            link = integration_demand.link_for(db, item)
            if link:
                result["authority"] = integration_demand.authority_for(db, link)
                result["demand"] = dict(demand_id=link.demand_id, role=link.role,
                                        mapping_version=link.mapping_version)
        result.update(envelope=item.envelope, result=item.result,
            events=[dict(payload=x.payload, attempts=x.attempts, comparison=x.comparison,
                checks=[dict(actor=k.actor, at=k.checked_at.isoformat(), state=k.state, **k.evidence)
                        for k in db.scalars(select(Check).where(Check.event_id == x.id).order_by(Check.id.desc()))],
                delivered=x.delivered_at.isoformat() if x.delivered_at else None,
                confirmed=x.confirmed_at.isoformat() if x.confirmed_at else None) for x in events])
    return result


def execute(db, ctx, data):
    wh, owner, action = data["warehouse_id"], data["owner_id"], data["action"]
    if action in SERVICE | RUN | {"publish", "preview"}:
        _lock(db, wh)
    actor, warehouse, party = _access(db, ctx, data)
    kind = data["kind"]
    if "note" in data and not data["note"].strip():
        raise ValidationError("请填写处置依据。")
    term = data.get("search", "").strip()
    if action == "services":
        q = peers(wh, owner).where(Person.code.icontains(term, autoescape=True)).order_by(Person.code)
        return _page(db, q, data, lambda p: dict(peer=p.code, name=p.display_name))
    routes = select(Route).where(Route.warehouse_id == wh, Route.owner_id == owner, Route.kind == kind)
    if action == "routes":
        q = routes.join(Person, Person.id == Route.peer_id).where(
            Person.code.icontains(term, autoescape=True)).order_by(Person.code)
        return _page(db, q, data, lambda r: dict(peer=db.get(Person, r.peer_id).code, version=r.version,
            enabled=r.enabled, available=bool(db.scalar(peers(wh, owner).where(Person.id == r.peer_id)))))
    code = actor if action in SERVICE else data["peer"]
    peer = db.scalar(select(Person).where(Person.kind == "service", Person.code == code))
    route = db.scalar(routes.where(Route.peer_id == peer.id)) if peer else None
    if action in SERVICE | {"preview", "publish", "process", "refresh"} and not (
            action in ("publish", "preview") and route and not data["enabled"]):
        if not peer or not db.scalar(peers(wh, owner).where(Person.id == peer.id)) or (
                "*.global" in principal_permissions(db, peer)):
            raise PermissionDenied("需要具有明确仓库、货主范围和交换权限的有效服务账号。")
    if action == "templates":
        from factoryflow.adapters.standard.mapping import TEMPLATES
        if not peer or not db.scalar(peers(wh, owner).where(Person.id == peer.id)):
            raise ScopeViolation("请确认交换账号。")
        return dict(rows=[dict(template=k, mapping=v, warehouse=warehouse.code, owner=party.code,
                               version=route.version if route else 0)
                          for k, v in TEMPLATES.items()], total=len(TEMPLATES))
    if action in ("publish", "preview"):
        result = _publish(db, data, actor, warehouse, party, peer, route)
        if action == "preview":
            return result
        route = db.scalar(routes.where(Route.peer_id == peer.id))
    elif not route:
        raise ScopeViolation("请核对授权范围及来源。")
    elif action == "releases":
        return _page(db, select(Release).where(Release.route_id == route.id).order_by(Release.version.desc()),
            data, lambda r: dict(version=r.version, enabled=r.enabled, actor=r.actor, note=r.note,
                                 published_at=r.published_at.isoformat(), mapping=r.mapping))
    elif action == "messages":
        q = select(Inbox).where(Inbox.route_id == route.id)
        if term:
            q = q.where(Inbox.external_ref.icontains(term, autoescape=True) | Inbox.message_id.icontains(term, autoescape=True))
        if data.get("state"):
            q = q.where(Inbox.state == data["state"])
        return _page(db, q.order_by(Inbox.id.desc()), data, lambda item: _message(db, item))
    else:
        if (action in SERVICE | {"process", "refresh"}) and not route.enabled:
            raise ConflictError("路由已停用。")
        if action == "accept":
            result = _accept(db, data, route, peer, warehouse, party)
        elif action in SERVICE:
            result = _send(db, data, route)
        else:
            item = db.scalar(select(Inbox).where(Inbox.route_id == route.id,
                                                 Inbox.message_id == data["message_id"]))
            if not item:
                raise ScopeViolation("请选择本路由消息。")
            if action == "detail":
                return _message(db, item, True)
            from factoryflow.services.integration_execution import apply
            result = apply(db, ctx, data, route, item)
    if action in SERVICE:
        result = dict(result, kind=kind)
    db.flush()
    record_audit(db, action=AUDIT, entity_type="integration_route", entity_id=route.id,
        actor_id=actor, actor_type="service" if action in SERVICE else "user",
        metadata=dict(action=action, kind=kind, version=route.version, note=data.get("note"),
            message=result.get("message_id") or data.get("message_id"), state=result.get("state"),
            events=[v["message_id"] for v in result.get("events", [])], event=result.get("event")))
    return result
