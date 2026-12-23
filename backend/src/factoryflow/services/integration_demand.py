"""生产需求归属。所有判定沿用集成网关的管理锁和仓库锁。"""
from sqlalchemy import and_, func, select

from factoryflow.domain.integration import DemandLink, Inbox, Route
from factoryflow.domain.production import ProductionOrder
from factoryflow.errors import ConflictError


def _routes(warehouse, owner):
    return select(Route.id).filter_by(warehouse_id=warehouse, owner_id=owner, kind="production")


def _unconfirmed(warehouse, owner):
    # 0070 的工单号与首条生效消息一一对应。无法回读原单时同样不能证明已结清。
    return (select(Inbox.id)
            .outerjoin(DemandLink, and_(DemandLink.route_id == Inbox.route_id,
                                       DemandLink.external_ref == Inbox.external_ref))
            .outerjoin(ProductionOrder, and_(ProductionOrder.warehouse_id == warehouse,
                       ProductionOrder.owner_id == owner,
                       ProductionOrder.order_no == Inbox.result["number"].astext))
            .where(Inbox.route_id.in_(_routes(warehouse, owner)), Inbox.revision == 1,
                   Inbox.state == "executed", DemandLink.id.is_(None),
                   ProductionOrder.id.is_(None) | ProductionOrder.state.not_in(("closed", "cancelled"))))


def link_for(db, item):
    return db.scalar(select(DemandLink).filter_by(route_id=item.route_id, external_ref=item.external_ref))


def prepare(db, warehouse, owner, route, mapping, enabled):
    """发布前后同一校验。历史权威不随停用或恢复映射而转移。"""
    incoming = mapping.get("demand_links", [])
    key = dict(warehouse_id=warehouse, owner_id=owner)
    masters = set(db.scalars(select(DemandLink.demand_id).filter_by(**key, role="authority")
                             .where(DemandLink.demand_id.in_([r["demand_id"] for r in incoming]))))
    claimed = set()
    refs = [r["external_ref"] for r in incoming]
    previous, effective = {}, set()
    if route and refs:
        previous = {x.external_ref: x for x in db.scalars(select(DemandLink).where(
            DemandLink.route_id == route.id, DemandLink.external_ref.in_(refs)))}
        effective = set(db.scalars(select(Inbox.external_ref).where(
            Inbox.route_id == route.id, Inbox.external_ref.in_(refs),
            Inbox.state == "executed", Inbox.revision == 1)))
    additions = []
    for row in incoming:
        ref, demand, role = row["external_ref"], row["demand_id"], row["role"]
        old = previous.get(ref)
        if old:
            if (old.demand_id, old.role) != (demand, role):
                raise ConflictError("来源单据已确认归属，不得变更需求号或主报职责。")
            continue
        if not enabled:
            raise ConflictError("停用时不能登记新的需求归属。")
        if role == "authority":
            if demand in masters or demand in claimed:
                raise ConflictError("统一需求已有主报单据，请核实来源。")
            claimed.add(demand)
        elif demand not in masters or ref in effective:
            raise ConflictError("请先登记主报，已有生效工单不可改为参照。")
        additions.append(row)
    routes = _routes(warehouse, owner)
    pending = _unconfirmed(warehouse, owner).subquery()
    scope = dict(routes=db.execute(select(Route.id, Route.version).where(Route.id.in_(routes))
                 .order_by(Route.id)).all(),
                 links=db.scalar(select(func.count()).select_from(DemandLink).filter_by(**key)),
                 unconfirmed=db.execute(select(func.count(), func.max(pending.c.id))).one())
    return additions, dict(routes=[list(r) for r in scope["routes"]], links=scope["links"],
                           unconfirmed=list(scope["unconfirmed"]))


def refusal(db, route, item):
    link = link_for(db, item)
    if link and link.role == "reference":
        return "DEMAND_REFERENCE"
    wh, owner = route.warehouse_id, route.owner_id
    if not link:
        multi = db.scalar(_routes(wh, owner).where(Route.id != route.id).limit(1))
        registered = db.scalar(select(DemandLink.id).filter_by(route_id=route.id).limit(1))
        if multi or (registered and item.revision == 1):
            return "DEMAND_UNVERIFIED"
    elif item.revision == 1 and db.scalar(_unconfirmed(wh, owner).limit(1)):
        return "DEMAND_LEGACY"
    return None


def authority_for(db, link):
    """仅供已授权的岗位详情。绝不将另一来源的消息或工单发送给外部服务。"""
    from factoryflow.identity import AppPrincipal

    source, primary = db.execute(
        select(AppPrincipal.code, DemandLink)
        .join(Route, Route.id == DemandLink.route_id)
        .join(AppPrincipal, AppPrincipal.id == Route.peer_id)
        .where(Route.kind == "production", Route.warehouse_id == link.warehouse_id,
               Route.owner_id == link.owner_id, DemandLink.warehouse_id == link.warehouse_id,
               DemandLink.owner_id == link.owner_id, DemandLink.demand_id == link.demand_id,
               DemandLink.role == "authority")
    ).one()
    last = db.scalar(select(Inbox).filter_by(route_id=primary.route_id, external_ref=primary.external_ref,
                                             state="executed").order_by(Inbox.revision.desc()).limit(1))
    return dict(source=source, external_ref=primary.external_ref,
                revision=last.revision if last else None, number=last.result["number"] if last else None)
