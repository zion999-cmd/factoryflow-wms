"""固定指标目录与逐笔事实。范围必须在事实层确定，先授权后汇总。"""
from dataclasses import dataclass

from sqlalchemy import Integer, Numeric, String, and_, case, cast, func, literal, select

from factoryflow.domain.counting import CountPlan, CountResult, CountVariance
from factoryflow.domain.document_review import DocumentReview, ReviewAction
from factoryflow.domain.inbound import InboundLine, InboundOrder, Receipt, ReceiptLine
from factoryflow.domain.incident import IncidentAction, StockIncident
from factoryflow.domain.masterdata import QualityTransition
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.outbound import OutboundLine, OutboundOrder
from factoryflow.domain.production import ProductionEvent, ProductionLine, ProductionNotice, ProductionOrder
from factoryflow.domain.returns import ReturnLine, ReturnOrder, ReverseDocument, ReverseLine, ReverseStep
from factoryflow.domain.task import WarehouseTask
from factoryflow.security.authorization import DataScope
from factoryflow.services import document_review_service


@dataclass(frozen=True)
class Book:
    code: str
    label: str
    permissions: tuple[str, ...]
    path: str
    source: str
    date: str
    base: str
    actual: str
    note: str
    materials: bool = True


EXCHANGES = {
    "exchange_production": ("016", "生产交换", "production.read"),
    "exchange_supply": ("017", "供应交换", "inbound.read"),
    "exchange_snapshot": ("018", "库存对账", "stock.read"),
    "exchange_device": ("019", "设备反馈", "task.read"),
}

CARRIERS = {"carrier", "carrier_pool"}

BOOKS = {
    "carrier": Book("020", "载具流转", ("stock.read",), "/inventory", "仓内载具观测", "关系或位置变化",
                    "观测次数", "位置变化次数", "含升级时点的仓内绑定快照。仅计可见两端，按到达仓统计。"
                    "比例不是时间利用率，升级前历史未知。", False),
    "carrier_pool": Book("021", "货主空载具记录", ("carrier.write",), "/masterdata", "无仓库的载具观测",
                         "状态变化", "观测次数", "离仓后回收次数", "所选货主全部无仓记录，与所选仓库无关。"
                         "含升级快照，不含公共载具及仓内解绑。升级前历史未知。", False),
    **{name: Book(code, title, ("integration.read", permission), "/integration?kind="+name[9:],
           "路由及持久消息、反馈和对账", "入站接收", "入站消息", "已执行且全部签收无待核差异",
           "计至最后一次签收。未对账与已比对一致分列，签收不代表实物相符。", False)
       for name, (code, title, permission) in EXCHANGES.items()},
    "inbound": Book("005", "入库达成", ("inbound.read",), "/inbound", "入库需求行", "需求创建",
                    "应收", "已收", "含未结单，不含草稿和已取消单。超收按实绩，关闭耗时按行。"),
    "receipt": Book("005", "收货实绩", ("inbound.read",), "/inbound", "收货单行", "登记到达",
                    "实到", "接收", "接收比例按实到量计算，未接收部分可能仍在处理中，耗时至实收完成。"),
    "outbound": Book("006", "出库履约", ("outbound.read",), "/outbound", "出库需求行", "需求创建",
                     "原需求", "已发运", "原始需求含豁免量，不含草稿和已取消单。只计实际发运，关闭耗时按行。"),
    "tasks": Book("007", "任务与人员效率", ("task.read",), "/tasks", "仓储任务", "任务创建",
                  "任务数", "已过账或关闭", "按当前分派人统计，非工时。含取消与放弃，耗时至过账或关闭。", False),
    "accuracy": Book("008", "盘点准确率", ("count.read",), "/counting", "有效实盘与差异", "最终轮实盘",
                     "有账面比较项", "无差异项", "仅含有身份的有效轮次，按单位分组。排除已取消计划、空位核实和被替代轮次。"),
    "loss": Book("009", "异常与损耗", ("incident.read", "stock.read"), "/incidents", "异常登记与核销单", "异常登记",
                 "登记量", "过账报废量", "按环节或类别核查。核销不等于现场处置完成，耗时至结案。"),
    "quality": Book("010", "质量转换", ("stock.read",), "/inbound/inspection", "质量转换记录", "质量转换",
                    "转换量", "转为可用", "同一实物多次转换分别计入，不代表首次检验合格率。"),
    "customer": Book("011", "客户退回", ("return.read",), "/reverse", "客户退货行", "申请创建",
                     "申请量", "退回实收", "含取消单，保留已收实绩。收货不等于放行。"),
    "supplier": Book("011", "供应商退回", ("return.read",), "/reverse", "退供单行与发运记录", "申请创建",
                     "申请量", "退供实发", "分批按发运实绩，原整单执行仅按已过账统计。含取消。"),
    "production": Book("012", "工单供料", ("production.read",), "/production", "工单行与原始供料实绩", "工单创建",
                       "工单用量", "仓储出账", "仅已下达与已结工单。制造接管按交接出账，仓管线边按消耗。不是实耗趋势。"),
    "returns": Book("013", "制造退料与完工", ("production.read", "inbound.read"), "/production",
                    "制造通知和关联入库行", "通知登记", "通知量", "实际接收", "仅统计完工和制造接管后的退料。仓管线边余料不重复入库。"),
    "review": Book("014", "单据审批时效", ("approval.read",), "/approvals", "本人申请、待办及已处理审批版本",
                   "送审", "版本数", "批准或执行", "含撤回、驳回和失效版本。耗时至最终批准或驳回。", False),
}


def _facts(key, ref, at, category, state, uom, planned, actual, *, person=None, end=None,
           product=None, stage=None):
    duration = (case((end >= at, func.extract("epoch", end - at))) if end is not None else literal(None))
    return select(key.label("key"), ref.label("reference"), at.label("at"),
                  category.label("category"), state.label("state"), uom.label("unit"),
                  planned.label("planned"), actual.label("actual"),
                  cast(duration, Numeric).label("seconds"), cast(person, String).label("person"),
                  cast(stage, String).label("stage"), cast(product, Integer).label("product_id"))


def _order(wh, owner, name):
    order, line = {
        "inbound": (InboundOrder, InboundLine), "outbound": (OutboundOrder, OutboundLine),
        "customer": (ReturnOrder, ReturnLine), "production": (ProductionOrder, ProductionLine)
    }[name]
    if name == "production":
        e = ProductionEvent
        issued = select(func.sum(e.issued_qty)).where(e.line_id == line.id, e.owner_id == owner,
                                                       e.warehouse_id == wh).scalar_subquery()
        kind, expected, qty = order.custody, line.qty, func.coalesce(issued, 0)
    elif name == "outbound":
        kind, expected, qty = order.priority, line.qty, line.shipped_qty
    else:
        kind = order.kind if name == "inbound" else literal("customer_return")
        expected, qty = line.expected_qty, line.received_qty
    stmt = (_facts(line.id, order.order_no, order.created_at, kind, order.state, line.uom,
                   expected, qty, product=line.product_id, person=getattr(order, "responsible", None),
                   end=getattr(order, "closed_at", None))
            .select_from(order).join(line, line.order_id == order.id)
            .where(order.warehouse_id == wh, order.owner_id == owner))
    if name == "production":
        return stmt.where(order.state.in_(("released", "closed")))
    if name == "customer":
        return stmt
    return stmt.where(order.state.not_in(("draft", "cancelled")), line.state != "cancelled")


def _task(wh, scope):
    t = WarehouseTask
    return (_facts(t.id, t.task_no, t.created_at, t.kind, t.state, literal("项"), literal(1),
                   case((t.state.in_(("posted", "closed")), 1), else_=0), person=t.assigned_to,
                   end=func.coalesce(t.posted_at, t.closed_at))
            .where(t.warehouse_id == wh, *scope.predicates(t)))


def _count(wh, scope):
    p, r, v, i = CountPlan, CountResult, CountVariance, InventoryIdentity
    plans = select(p.id).where(p.warehouse_id == wh, p.state != "cancelled", *scope.predicates(p))
    return (_facts(r.id, p.plan_no, r.created_at, p.method, v.state, v.uom, literal(1),
                   case((v.delta == 0, 1), else_=0), person=r.counted_by, product=i.product_id,
                   stage=case((v.delta > 0, "gain"), (v.delta < 0, "loss"), else_="equal"))
            .select_from(p).join(r, r.plan_id == p.id).join(i, i.id == r.identity_id)
            .join(v, and_(v.count_result_id == r.id, v.plan_id == p.id, v.identity_id == r.identity_id))
            .where(p.id.in_(plans), r.state == "counted", i.owner_id.in_(scope.owner_ids)))


def _loss(wh, owner):
    c, a, d, i = StockIncident, IncidentAction, ReverseDocument, InventoryIdentity
    closed = select(func.max(a.at)).where(a.incident_id == c.id, a.action == "close").scalar_subquery()
    return (_facts(c.id, c.reference, c.created_at, c.category, c.state, c.uom, c.qty,
                   case((d.state == "posted", c.qty), else_=0), product=i.product_id, stage=c.stage,
                   person=c.responsible, end=closed)
            .select_from(c).join(i, i.id == c.identity_id).outerjoin(d, and_(d.id == c.document_id,
                 d.kind == "scrap", d.warehouse_id == wh)).where(c.warehouse_id == wh,
                 c.owner_id == owner, i.owner_id == owner))


def _supplier(wh, scope):
    d, l, s, i = ReverseDocument, ReverseLine, ReverseStep, InventoryIdentity
    shipped = (select(func.sum(s.qty)).where(s.document_id == d.id, s.line_no == l.line_no,
               s.action == "ship").scalar_subquery())
    visible = select(d.id).where(d.kind == "supplier_return", d.warehouse_id == wh, *scope.predicates(d))
    return (_facts(l.id, d.doc_no, d.created_at, d.kind, d.state, l.uom, l.qty,
                   func.coalesce(shipped, case((d.state == "posted", l.qty), else_=0)),
                   product=i.product_id, end=d.posted_at)
            .select_from(d).join(l, l.document_id == d.id).join(i, i.id == l.identity_id)
            .where(d.id.in_(visible), i.owner_id.in_(scope.owner_ids)))


def _review(db, scope, actor, wh, owner):
    r, a = DocumentReview, ReviewAction
    ids = [document_review_service._inbox(db, scope, actor, view).with_only_columns(r.id)
           for view in ("mine", "processed", "pending")]
    decision = (select(func.max(a.created_at)).where(a.review_id == r.id, a.action.in_(("approve", "reject")))
                .scalar_subquery())
    return (_facts(r.id, r.document_no, r.created_at, r.kind, r.state, literal("版"), literal(1),
                   case((r.state.in_(("approved", "executed")), 1), else_=0), person=r.applicant,
                   end=case((r.state.in_(("approved", "executed", "rejected")), decision)))
            .where(r.warehouse_id == wh, r.owner_id == owner, r.id.in_(ids[0].union_all(*ids[1:]))))


def _exchange(wh, owner, channel):
    from factoryflow.domain.integration import Inbox, Outbox, Route
    from factoryflow.identity import AppPrincipal

    # 先限制路由再聚合事件。一份意图回传多次实绩也只有一条消息。
    scoped = select(Inbox.id).join(Route, Route.id == Inbox.route_id).where(
        Route.warehouse_id == wh, Route.owner_id == owner, Route.kind == channel)
    events = (select(Outbox.request_id.label("request"), func.max(Outbox.confirmed_at).label("last"),
        func.bool_and(Outbox.confirmed_at.is_not(None)).label("acked"),
        func.bool_or(Outbox.comparison.in_(("different", "review"))).label("dispute"),
        func.bool_and(Outbox.comparison.is_not(None)).filter(
            Outbox.payload["data"]["state"].astext == "executed").label("compared"),
        func.count().label("deliveries"), func.sum(Outbox.attempts).label("attempts"),
        func.max(Outbox.id).label("latest"))
        .where(Outbox.request_id.in_(scoped)).group_by(Outbox.request_id).subquery())
    x = events.c
    dispute = (Inbox.state == "disputed") | func.coalesce(x.dispute, False)
    finished = Inbox.state.in_(("executed", "resolved")) & x.acked & ~dispute
    phase = case((dispute, "有差异或待复查"), (x.request.is_(None), "暂无反馈"),
        (~x.acked, "待签收"), (Inbox.state == "resolved", "更正核清"),
        (Inbox.state != "executed", "仅签收处理状态"),
        (channel == "snapshot", "快照相符"), (channel == "device", "已签收观察"),
        (x.compared, "比对一致"), else_="已签收未比对")
    return (_facts(Inbox.id, Inbox.message_id, Inbox.received_at, AppPrincipal.code, Inbox.state,
        literal("条"), literal(1), case((finished, 1), else_=0), stage=phase,
        end=case((x.acked, x.last))).add_columns(Inbox.external_ref, Inbox.revision,
            Inbox.result["feedback"]["number"].astext.label("business_number"),
            func.coalesce(x.deliveries, 0).label("deliveries"), func.coalesce(x.attempts, 0).label("attempts"),
            Inbox.version.label("message_version"), x.latest)
        .select_from(Inbox).join(Route, Route.id == Inbox.route_id)
        .join(AppPrincipal, AppPrincipal.id == Route.peer_id).outerjoin(events, x.request == Inbox.id)
        .where(Inbox.id.in_(scoped)))


def _carrier(wh, owner, warehouses, pool):
    from sqlalchemy import DateTime, column, table

    events = table("carrier_observation", column("id", Integer), column("at", DateTime(timezone=True)),
                   column("warehouse_id", Integer), column("previous_warehouse_id", Integer),
                   column("owner_id", Integer), *(column(k, String) for k in (
                       "carrier_code", "action", "state", "hu_code", "location_code", "previous_location")))
    e = events.c
    target = "recover" if pool else "move"
    stmt = _facts(e.id, e.carrier_code, e.at, e.action, e.state, literal("次"), literal(1),
                  case((e.action == target, 1), else_=0), stage=e.hu_code).where(e.owner_id == owner)
    if pool:
        return stmt.where(e.warehouse_id.is_(None), e.previous_warehouse_id.is_(None), e.hu_code.is_(None))
    from factoryflow.domain.models import Warehouse
    origin = select(Warehouse.code).where(Warehouse.id == e.previous_warehouse_id).scalar_subquery()
    return stmt.add_columns(origin.label("origin"), e.previous_location, e.location_code).where(
        e.warehouse_id == wh, e.previous_warehouse_id.is_(None) | e.previous_warehouse_id.in_(warehouses))


def facts(db, scope, actor, name, wh, owner):
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    # 单货主筛选也按整单判定。跨仓任务保留调用人实际有权的两端。
    warehouses = scope.warehouse_ids
    if scope.is_global:
        from factoryflow.domain.models import Warehouse
        warehouses = frozenset(db.scalars(select(Warehouse.id)))
    selected = DataScope(warehouses, frozenset({owner}))
    if name in CARRIERS:
        return _carrier(wh, owner, warehouses, name == "carrier_pool")
    if name in EXCHANGES:
        return _exchange(wh, owner, name[9:])
    if name in ("inbound", "outbound", "customer", "production"):
        return _order(wh, owner, name)
    if name == "receipt":
        r, l = Receipt, ReceiptLine
        return (_facts(l.id, r.receipt_no, r.arrived_at, r.kind, r.state, l.uom, l.arrived_qty, l.accepted_qty,
                       product=l.product_id, end=r.received_at)
                .select_from(r).join(l, l.receipt_id == r.id).where(r.warehouse_id == wh, r.owner_id == owner))
    if name == "tasks":
        return _task(wh, selected)
    if name == "accuracy":
        return _count(wh, selected)
    if name == "loss":
        return _loss(wh, owner)
    if name == "quality":
        q = QualityTransition
        return (_facts(q.id, q.source_type, q.created_at, q.from_status, q.to_status, q.uom,
                       q.qty, case((q.to_status == "AVAILABLE", q.qty), else_=0),
                       person=q.actor, product=q.product_id).where(q.warehouse_id == wh, q.owner_id == owner))
    if name == "supplier":
        return _supplier(wh, selected)
    if name == "returns":
        n, order, line = ProductionNotice, InboundOrder, InboundLine
        return (_facts(line.id, n.reference, n.at, n.kind, order.state, line.uom, line.expected_qty,
                       line.received_qty, person=n.actor, product=line.product_id, end=order.closed_at)
                .select_from(n).join(order, order.id == n.inbound_id).join(line, line.order_id == order.id)
                .where(n.warehouse_id == wh, n.owner_id == owner, order.warehouse_id == wh, order.owner_id == owner))
    if name == "review":
        return _review(db, scope, actor, wh, owner)
    raise ValueError(name)
