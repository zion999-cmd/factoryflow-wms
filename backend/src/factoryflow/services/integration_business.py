"""首批业务适配。只在网关上下文中调用原能力。外部修订不得覆盖现场的变更。"""
import json
from decimal import Decimal, DecimalException, Inexact, localcontext

from sqlalchemy import select

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import ArrivalNotice, ArrivalPlanLine, InboundOrder, Receipt, ReceiptLine
from factoryflow.domain.models import Location, Product
from factoryflow.domain.production import ProductionOrder, ProductionEvent
from factoryflow.domain.task import WarehouseTask
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security.authorization import DataScope, authorize_task
from factoryflow.services.masterdata_service import convert_qty


def product_qty(db, route, row, field):
    product = db.scalar(select(Product).where(Product.sku == row["material"],
        (Product.owner_id == route.owner_id) | Product.owner_id.is_(None)))
    if not product:
        raise ValidationError("请核实本货主物料及编码映射。")
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.traps[Inexact] = True
            qty = convert_qty(db, qty=Decimal(row[field]), from_uom=row["unit"], to_uom=product.uom)
            qty = qty.quantize(Decimal("0.0001"))
            if qty >= 10**16 or ((product.serial_controlled or not product.decimals_allowed) and qty % 1):
                raise ValidationError("换算数量与物料精度不符。")
    except DecimalException as exc:
        raise ValidationError("换算结果无法精确表达。") from exc
    return product, qty


def _number(item):
    return f"INT-{item.route_id}-{item.id}"


def _lookup(db, model, route, **filters):
    obj = db.scalar(select(model).filter_by(warehouse_id=route.warehouse_id, owner_id=route.owner_id, **filters))
    if not obj:
        raise ConflictError("请核实来源单据、版本及生效状态。")
    return obj


def production(db, client, route, item, old):
    action, data = item.envelope["action"], item.envelope["data"]
    if old:
        order = _lookup(db, ProductionOrder, route, id=old["internal"], order_no=old["number"])
        args = dict(order_id=order.id, version=old["business_version"])
    else:
        args = dict(warehouse_id=route.warehouse_id, owner_id=route.owner_id, order_no=_number(item))
    if action in ("create", "revise"):
        location = db.scalar(select(Location.id).where(Location.warehouse_id == route.warehouse_id,
                                                       Location.code == data["destination"]))
        if not location:
            raise ValidationError("请核对供料点。")
        lines = []
        for row in data["lines"]:
            product, qty = product_qty(db, route, row, "required_qty")
            lines.append(dict(product_id=product.id, uom=product.uom, qty=str(qty)))
        args.update(location_id=location, lines=lines, required_at=data["required_at"],
                    priority=data["priority"], custody=data["custody"])
    if "reason" in data:
        args["reason"] = data["reason"]
    result = client.invoke("CAP-PROD-002", dict(args, action=action))
    refs = ([dict(line_ref=src["line_ref"], line_no=dest["line_no"], internal=dest["id"])
             for src, dest in zip(data["lines"], result["lines"], strict=True)]
            if "lines" in data else old["lines"])
    return dict(internal=result["id"], number=result["order_no"], business_version=result["version"], lines=refs)


def supply(db, client, route, item, old):
    action, data = item.envelope["action"], item.envelope["data"]
    if old:
        order = _lookup(db, InboundOrder, route, id=old["inbound_id"], order_no=old["inbound_ref"])
        if data.get("inbound_ref", order.order_no) != order.order_no:
            raise ConflictError("不得改绑供应来源。")
        args = dict(notice_id=old["internal"], version=old["business_version"])
    else:
        order = _lookup(db, InboundOrder, route, order_no=data["inbound_ref"])
        args = dict(notice_no=_number(item))
    if "lines" in data:
        by_no = {line.line_no: line for line in order.lines}
        lines, refs = [], []
        for row in data["lines"]:
            product, qty = product_qty(db, route, row, "expected_qty")
            line = by_no.get(int(row["inbound_line"]))
            if not line or not product.active or line.product_id != product.id or line.uom != product.uom:
                raise ValidationError("请核对原入库行、物料及基本单位。")
            lines.append(dict(line_no=line.line_no, qty=str(qty)))
            refs.append(dict(line_ref=row["line_ref"], line_no=line.line_no, internal=line.id,
                             expected_qty=str(qty)))
        args.update(lines=lines, expected_at=data["expected_at"])
    else:
        refs = old["lines"]
    if "reason" in data:
        args["reason"] = data["reason"]
    result = client.invoke("CAP-IN-014", dict(args, action=action, inbound_order_id=order.id))
    return dict(internal=result["notice_id"], number=result["notice_no"], business_version=result["version"],
                lines=refs, inbound_id=order.id, inbound_ref=order.order_no)


def observe(db, route, data):
    task = db.scalar(select(WarehouseTask).where(WarehouseTask.task_no == data["task_ref"],
                                                 WarehouseTask.warehouse_id == route.warehouse_id))
    hu = _lookup(db, HandlingUnit, route, code=data["unit_ref"])
    position = db.scalar(select(Location.id).where(Location.warehouse_id == route.warehouse_id,
                                                   Location.code == data["position"]))
    if not task or not position:
        raise ConflictError("请核对反馈的任务及位置。")
    authorize_task(db, DataScope(frozenset({route.warehouse_id}), frozenset({route.owner_id})), task)
    if not any(line.hu_id == hu.id and position in (
            line.from_location_id, line.suggested_location_id, line.actual_to_location_id) for line in task.lines):
        raise ConflictError("反馈与任务实物或位置不一致。")
    return dict(number=task.task_no, state="observed", observation=data["observation"])


def progress(db, route, binding):
    rows = []
    if route.kind == "production":
        order = _lookup(db, ProductionOrder, route, id=binding["internal"], order_no=binding["number"])
        lines = {line.id: line for line in order.lines}
        if set(lines) != {r["internal"] for r in binding["lines"]}:
            raise ConflictError("原需求行已变化，请先核对单据修订。")
        for ref in binding["lines"]:
            line = lines[ref["internal"]]
            events = list(db.scalars(select(ProductionEvent).where(ProductionEvent.line_id == line.id,
                ProductionEvent.warehouse_id == route.warehouse_id, ProductionEvent.owner_id == route.owner_id)))
            rows.append(dict(line_ref=ref["line_ref"], material=db.get(Product, line.product_id).sku,
                unit=line.uom, required_qty=str(line.qty), issued_qty=str(sum(e.issued_qty for e in events)),
                consumed_qty=str(sum(e.qty for e in events if e.action == "consume")),
                returned_qty=str(sum(e.qty for e in events if e.action == "return"))))
        return dict(number=order.order_no, state=order.state, business_version=order.version,
                    custody=order.custody, lines=rows)
    order = _lookup(db, InboundOrder, route, id=binding["inbound_id"], order_no=binding["inbound_ref"])
    notice = db.get(ArrivalNotice, binding["internal"])
    if not notice or notice.order_id != order.id or notice.notice_no != binding["number"]:
        raise ConflictError("通知与原始入库单不匹配。")
    plan = dict(db.execute(select(ArrivalPlanLine.inbound_line_id, ArrivalPlanLine.qty)
                           .where(ArrivalPlanLine.notice_id == notice.id)).all())
    if plan != {r["internal"]: Decimal(r["expected_qty"]) for r in binding["lines"]}:
        raise ConflictError("到货版本发生变化。")
    lines = {line.id: line for line in order.lines}
    receipt = (_lookup(db, Receipt, route, id=notice.receipt_id, inbound_order_id=order.id)
               if notice.receipt_id else None)
    for ref in binding["lines"]:
        line = lines.get(ref["internal"])
        if not line:
            raise ConflictError("原入库行已变化。")
        actual = list(db.scalars(select(ReceiptLine).where(ReceiptLine.receipt_id == receipt.id,
            ReceiptLine.inbound_line_id == line.id))) if receipt else []
        rows.append(dict(line_ref=ref["line_ref"], material=db.get(Product, line.product_id).sku,
            unit=line.uom, expected_qty=ref["expected_qty"],
            arrived_qty=str(sum(r.arrived_qty for r in actual)),
            accepted_qty=str(sum(r.accepted_qty for r in actual))))
    return dict(number=notice.notice_no, state=notice.state, business_version=notice.version,
                expected_at=notice.expected_at.isoformat(),
                receipt=receipt.receipt_no if receipt else None, receipt_state=receipt.state if receipt else None,
                lines=rows)


def invoke(db, ctx, route, item, old):
    if route.kind == "device":
        return {"feedback": observe(db, route, item.envelope["data"])}
    if route.kind == "snapshot":
        return {"feedback": compare(db, route, item.envelope["data"])}
    func = {"production": production, "supply": supply}[route.kind]
    bound = func(db, CapabilityClient(db, context=ctx), route, item, old)
    return {**bound, "feedback": progress(db, route, bound)}


def compare(db, route, data):
    """以库存历史使用的相同证明计算各申报维度。不可由当前余额倒推缺失历史。"""
    from sqlalchemy import func, text
    from factoryflow.adapters.standard.schema import timestamp
    from factoryflow.services.stock_health import TRANSIT
    from factoryflow.services.stock_history import REQUESTED_FACTS

    as_of = timestamp(data["as_of"])
    if as_of > db.scalar(select(func.clock_timestamp())):
        raise ValidationError("不能对账未来快照。")

    dims, requested, result = set(), [], []
    for line in data["lines"]:
        product, claimed = product_qty(db, route, line, "on_hand")
        dim = (product.id, line["lot"], line["quality"], line["bucket"])
        if dim in dims:
            raise ValidationError("同一个快照维度不能重复申报。")
        dims.add(dim)
        requested.append(dict(product=product.id, unit=product.uom, lot=line["lot"], quality=line["quality"],
                              transit=line["bucket"] == "transit", ref=line["line_ref"], claimed=str(claimed)))

    # 同一 SQL 快照验证全部申报行。保留收发存的逐身份校验，未申报物料不参与计算。
    sql = text("""
        WITH requested AS (
            SELECT * FROM jsonb_to_recordset(CAST(:claims AS jsonb)) AS req(
                product integer, unit text, lot text, quality text, transit boolean, ref text)
        ),
    """ + REQUESTED_FACTS + f"""
        , proven AS (SELECT product_id, bool_and(known) AS known FROM verified GROUP BY product_id),
        position AS (
            SELECT e.product_id, i.uom, i.quality_status, b.code AS lot, {TRANSIT} AS transit, sum(e.qty) AS qty
            FROM entries e JOIN inventory_identity i ON i.id=e.identity_id AND i.owner_id=:owner_id
            JOIN location l ON l.id=e.location_id AND l.warehouse_id=:warehouse_id
            LEFT JOIN zone z ON z.id=l.zone_id AND z.warehouse_id=:warehouse_id
            LEFT JOIN lot b ON i.lot_id=b.id AND b.product_id=i.product_id
            WHERE e.at<=:as_of GROUP BY 1,2,3,4,5
        )
        SELECT r.ref, p.known AND (opened_at IS NULL OR :as_of>=opened_at) AS known,
               coalesce(a.qty,0) AS actual FROM requested r CROSS JOIN cutover
        LEFT JOIN proven p ON p.product_id=r.product
        LEFT JOIN position a ON a.product_id=r.product AND a.uom=r.unit AND a.quality_status=r.quality
             AND a.lot IS NOT DISTINCT FROM r.lot AND a.transit=r.transit
    """)
    rows = db.execute(sql, dict(warehouse_id=route.warehouse_id, owner_id=route.owner_id,
                                claims=json.dumps(requested), as_of=as_of))
    by_ref = {r.ref: r for r in rows}
    for line in requested:
        row = by_ref[line["ref"]]
        state = "matched" if row.actual == Decimal(line["claimed"]) else "difference"
        result.append(dict(line_ref=row.ref, unit=line["unit"], declared_qty=line["claimed"],
                           actual_qty=str(row.actual) if row.known else None, state=state if row.known else "unknown"))
    return dict(state="matched" if all(r["state"] == "matched" for r in result) else "disputed",
                as_of=data["as_of"], lines=result)
