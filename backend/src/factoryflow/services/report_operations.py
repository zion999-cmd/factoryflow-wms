"""Operational reports: separate execution stages, net postings and work quantities."""

from sqlalchemy import case, func, literal, select, or_
from factoryflow.domain.models import StockLedger, Product, InventoryIdentity, Location
from factoryflow.domain.task import WarehouseTask, TaskLine
from factoryflow.domain.outbound import OutboundOrder, OutboundLine, OutboundAllocation
from factoryflow.domain.inbound import Receipt, PutawayDemand
from factoryflow.domain.production import (
    ProductionOrder,
    ProductionLine,
    ProductionEvent,
)
from factoryflow.domain.counting import CountItem, CountPlan, CountAdjustment
from factoryflow.domain.hu import HandlingUnit
from factoryflow.security.authorization import DataScope


def register(dataset):
    def add(key, title, fields, sums, origin, date, note, rights, path):
        dataset(
            key,
            title,
            dict(at=date, **fields),
            sums,
            origin,
            date,
            note,
            rights,
            path,
            detail=("at",),
        )

    add(
        "by_customer",
        "客户订单履约",
        dict(
            customer="客户编码",
            customer_name="原单客户名称",
            reference="订单",
            sku="物料",
            state="订单状态",
        ),
        dict(ordered="订货", shipped="实发"),
        "出库需求行、原单伙伴快照及累计发运",
        "订单创建",
        "除草稿和取消。按创建时间选单，实发为当前累计，不代表对方实收。未关联客户时不推定归属。",
        ("outbound.read", "masterdata.read"),
        "/outbound",
    )
    for key, title, note in [
        (
            "task_lines",
            "搬运、上架与补货行",
            "每个任务行分别统计。调拨跨仓请按各端查库存过账，不能由任务状态推断在途量。",
        ),
        (
            "vas",
            "增值作业实绩",
            "仅增值任务。处理量表示核实作业量，换装与库存增减请回查过账。",
        ),
    ]:
        add(
            key,
            title,
            dict(
                reference="任务号",
                kind="作业",
                state="任务状态",
                person="当前分派人",
                sku="物料",
                line_state="行状态",
            ),
            dict(
                planned_qty="计划作业量",
                confirmed_qty="已确认量",
                posted_qty="已过账作业量",
            ),
            "可见的完整任务和任务行",
            "任务创建",
            note,
            ("task.read",),
            "/tasks",
        )
    add(
        "dock",
        "越库分流与发运",
        dict(reference="出库单", arrival="收货单", sku="物料", state="分配状态"),
        dict(routed="原分配量", picked="已拣量", shipped="实发量"),
        "分配行、实收份额和出库需求",
        "分配创建",
        "仅保留可证实的越库关联。原分配含已解除行，不代表当前预占。",
        ("outbound.read", "inbound.read"),
        "/outbound",
    )
    add(
        "materials",
        "生产备料与领退实绩",
        dict(
            reference="工单",
            sku="物料",
            step="环节",
            person="操作人",
            custody="责任模式",
            event="业务凭据",
        ),
        dict(
            prepared="备料",
            delivered="送达",
            handed="交接",
            consumed="实际消耗",
            returned="仓管退料",
            withdrawn="撤回备料",
            issued="仓储出账",
        ),
        "生产物流事件、工单行",
        "事件时间",
        "各环节不可累加。仓储出账仅取已记录的实际出账，制造接管后的退回按制造退料与完工核对。",
        ("production.read",),
        "/production",
    )
    add(
        "containers",
        "容器状态分布",
        dict(hu="容器", kind="容器类型", state="当前状态", location="当前库位"),
        dict(amount="容器个数"),
        "当前在仓容器",
        "容器建立",
        "按建立时间选定容器后看现状。嵌套各层分列，不折算为库存。",
        (),
        "/inventory",
    )
    add(
        "count_progress",
        "盘点进度",
        dict(
            reference="盘点单",
            person="当前分派人",
            state="计划状态",
            item_state="项目状态",
        ),
        dict(expected="应盘项", complete="实盘项"),
        "整单有权且可接续的盘点项目",
        "计划建立",
        "含可核实空库位项目，按项目计一次。排除取消或遗留待核实计划。",
        ("count.read",),
        "/counting",
    )
    add(
        "adjustments",
        "盘点调整实绩",
        dict(reference="盘点单", sku="物料", person="批准人", posting="过账凭据"),
        dict(delta="调整净额", gain="盘盈", loss="盘亏"),
        "已过账盘点调整",
        "调整过账",
        "盘亏以正数列示。后续冲销另查库存流水。",
        ("count.read",),
        "/counting",
    )
    for key, title in (("kits", "组套与拆套过账"), ("transfers", "调拨与损失过账")):
        add(
            key,
            title,
            dict(
                task_ref="任务",
                movement_type="过账类型",
                location="库位",
                sku="物料",
                batch="批次",
            ),
            dict(increase="正向过账", decrease="负向过账", qty="净变动"),
            "本仓已授权明细流水",
            "过账时间",
            "按本仓流水方向分别统计，包含内部位置变化。仅反映单边过账，跨仓在途余量需核对调拨原单。",
            (),
            "/inventory",
        )


KEYS = {
    "by_customer",
    "task_lines",
    "vas",
    "dock",
    "materials",
    "containers",
    "count_progress",
    "adjustments",
    "kits",
    "transfers",
}


def build(name, wh, owner, start, stop):
    scope = DataScope(frozenset({wh}), frozenset({owner}))

    def rows(stmt, at, id, unit):
        return stmt.add_columns(
            id.label("key"), at.label("at"), unit.label("unit")
        ).where(at >= start, at < stop)

    def sku(stmt, product_id):
        return (
            stmt.add_columns(Product.sku)
            .join(Product, Product.id == product_id)
            .where(or_(Product.owner_id == owner, Product.owner_id.is_(None)))
        )

    if name == "by_customer":
        o, l = OutboundOrder, OutboundLine
        stmt = (
            select(
                o.partner_snapshot["code"].as_string().label("customer"),
                o.partner_snapshot["name"].as_string().label("customer_name"),
                o.order_no.label("reference"),
                o.state,
                l.qty.label("ordered"),
                l.shipped_qty.label("shipped"),
            )
            .select_from(o)
            .join(l, l.order_id == o.id)
            .where(
                o.warehouse_id == wh,
                o.owner_id == owner,
                o.state.not_in(("draft", "cancelled")),
                l.state != "cancelled",
            )
        )
        return rows(sku(stmt, l.product_id), o.created_at, l.id, l.uom)
    if name in ("kits", "transfers"):
        l = StockLedger
        codes = (
            ("kit_assemble", "kit_disassemble", "kit_reverse")
            if name == "kits"
            else (
                "transfer",
                "transfer_out",
                "transfer_in",
                "transfer_compensate",
                "loss_write_off",
                "loss_recovery",
            )
        )
        q = (
            select(
                l.task_ref,
                l.movement_type,
                Location.code.label("location"),
                l.batch,
                l.qty_change.label("qty"),
                func.greatest(l.qty_change, 0).label("increase"),
                func.greatest(-l.qty_change, 0).label("decrease"),
            )
            .select_from(l)
            .join(Location, Location.id == l.location_id)
            .where(
                l.warehouse_id == wh,
                l.owner_id == owner,
                Location.warehouse_id == wh,
                l.movement_type.in_(codes),
            )
        )
        return rows(sku(q, l.product_id), l.at, l.id, l.uom)
    if name in ("task_lines", "vas"):
        t, l = WarehouseTask, TaskLine
        ids = select(t.id).where(t.warehouse_id == wh, *scope.predicates(t))
        kind = t.kind
        if name == "vas":
            ids = ids.where(t.kind == "vas", t.params["owner_id"].as_integer() == owner)
            kind = t.params["operation"].as_string()
        stmt = (
            select(
                t.task_no.label("reference"),
                kind.label("kind"),
                t.state,
                t.assigned_to.label("person"),
                l.state.label("line_state"),
                l.qty.label("planned_qty"),
                l.confirmed_qty,
                l.posted_qty,
            )
            .select_from(t)
            .join(l, l.task_id == t.id)
            .where(t.id.in_(ids))
        )
        return rows(sku(stmt, l.product_id), t.created_at, l.id, l.uom)
    if name == "dock":
        order, line, a, d, r = (
            OutboundOrder,
            OutboundLine,
            OutboundAllocation,
            PutawayDemand,
            Receipt,
        )
        q = (
            select(
                order.order_no.label("reference"),
                r.receipt_no.label("arrival"),
                a.state,
                a.qty.label("routed"),
                a.picked_qty.label("picked"),
                a.shipped_qty.label("shipped"),
            )
            .select_from(order)
            .join(line, line.order_id == order.id)
            .join(a, a.order_line_id == line.id)
            .join(d, d.id == a.dock_demand_id)
            .join(r, r.id == d.receipt_id)
            .where(
                order.owner_id == owner,
                order.warehouse_id == wh,
                d.warehouse_id == wh,
                r.warehouse_id == wh,
                r.owner_id == owner,
            )
        )
        return rows(sku(q, line.product_id), a.created_at, a.id, a.uom)
    if name == "materials":
        o, l, e = ProductionOrder, ProductionLine, ProductionEvent
        measures = {
            "prepare": "prepared",
            "deliver": "delivered",
            "handover": "handed",
            "consume": "consumed",
            "return": "returned",
            "withdraw": "withdrawn",
        }
        stmt = (
            select(
                o.order_no.label("reference"),
                o.custody,
                e.action.label("step"),
                e.actor.label("person"),
                e.event_no.label("event"),
                e.issued_qty.label("issued"),
                *(
                    case((e.action == k, e.qty), else_=0).label(v)
                    for k, v in measures.items()
                ),
            )
            .select_from(o)
            .join(l, l.order_id == o.id)
            .join(e, e.line_id == l.id)
            .where(
                o.owner_id == owner,
                o.warehouse_id == wh,
                e.owner_id == owner,
                e.warehouse_id == wh,
            )
        )
        return rows(sku(stmt, l.product_id), e.at, e.id, l.uom)
    if name == "containers":
        h = HandlingUnit
        q = (
            select(
                h.code.label("hu"),
                func.coalesce(h.hu_type_code, h.hu_type).label("kind"),
                h.status.label("state"),
                Location.code.label("location"),
                literal(1).label("amount"),
            )
            .select_from(h)
            .outerjoin(
                Location, (Location.id == h.location_id) & (Location.warehouse_id == wh)
            )
            .where(h.owner_id == owner, h.warehouse_id == wh)
        )
        return rows(q, h.created_at, h.id, literal("个"))
    p, c, a, i = CountPlan, CountItem, CountAdjustment, InventoryIdentity
    plans = select(p.id).where(p.warehouse_id == wh, *scope.predicates(p))
    if name == "count_progress":
        stmt = (
            select(
                p.plan_no.label("reference"),
                p.assigned_to.label("person"),
                p.state,
                c.state.label("item_state"),
                literal(1).label("expected"),
                case((c.state == "counted", 1), else_=0).label("complete"),
            )
            .select_from(p)
            .join(c, c.plan_id == p.id)
            .where(p.id.in_(plans), p.state != "cancelled", p.recovery_issue.is_(None))
        )
        return rows(stmt, p.created_at, c.id, literal("项"))
    stmt = (
        select(
            p.plan_no.label("reference"),
            a.approved_by.label("person"),
            a.command_ref.label("posting"),
            a.qty_delta.label("delta"),
            func.greatest(a.qty_delta, 0).label("gain"),
            func.greatest(-a.qty_delta, 0).label("loss"),
        )
        .select_from(p)
        .join(a, a.plan_id == p.id)
        .join(i, i.id == a.identity_id)
        .where(p.id.in_(plans), i.owner_id == owner, a.posted_at.is_not(None))
    )
    return rows(sku(stmt, i.product_id), a.posted_at, a.id, a.uom)
