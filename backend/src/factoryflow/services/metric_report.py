"""标准报表。可选维度和排序均为固定列，未授权的业务主题没有事实入口。"""
import base64
from datetime import datetime
from decimal import Decimal
from io import BytesIO

from sqlalchemy import Numeric, String, cast, func, or_, select, true

from factoryflow.domain.models import Product
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.services.metric_facts import BOOKS, CARRIERS, EXCHANGES, facts
from factoryflow.services.stock_history import instant

DIMENSIONS = {"state": "状态", "person": "人员", "category": "类别", "sku": "物料", "stage": "发生环节或差异"}
DETAIL = {"reference": "业务凭据", "at": "记录时间", **DIMENSIONS}
INTERVALS = ("day", "week", "month", "quarter", "year", "range")


def _table(db, scope, actor, data, start, stop):
    wh, owner, topic = data["warehouse_id"], data["owner_id"], data["topic"]
    raw = facts(db, scope, actor, topic, wh, owner).subquery()
    cols = raw.c
    query = (select(raw, Product.sku)
             .outerjoin(Product, Product.id == cols.product_id)
             .where(cols.at >= start, cols.at < stop, or_(cols.product_id.is_(None),
                    (Product.id.is_not(None) & or_(Product.owner_id == owner, Product.owner_id.is_(None))))))
    if data.get("product_id"):
        if not BOOKS[topic].materials:
            raise ValidationError("此主题按整单统计，不能限定单项物料。")
        query = query.where(cols.product_id == data["product_id"])
    if search := data.get("search", "").strip():
        searchable = [cols.reference, cols.person, Product.sku]
        if topic == "carrier":
            searchable.extend([cols.stage, cols.location_code, cols.previous_location])
        if topic in EXCHANGES:
            searchable.extend([cols.category, cols.external_ref, cols.business_number])
        query = query.where(or_(*(f.icontains(search, autoescape=True) for f in searchable)))
    return query.cte("filtered")


def columns(topic, group="detail"):
    book = BOOKS[topic]
    exchange = topic in EXCHANGES
    detail = dict(DETAIL)
    if exchange:
        if group == "person":
            raise ValidationError("消息按来源统计，无人员分组。")
        detail.pop("person")
        detail.update(reference="消息号", category="来源", stage="反馈进度", external_ref="外部单号",
                      revision="外部版本", business_number="业务单号", deliveries="反馈条数", attempts="投递次数")
    if topic in CARRIERS:
        if group == "person":
            raise ValidationError("载具观测不按操作员分组。")
        detail.pop("person")
        detail.update(reference="载具", category="动作")
        if topic == "carrier":
            detail.update(stage="关联容器", origin="原仓库", previous_location="原库位", location_code="观测库位")
    if not exchange and topic not in ("loss", "accuracy", "carrier"):
        detail.pop("stage")
    if not book.materials:
        detail.pop("sku")
    if topic in ("customer", "supplier", "receipt", "production"):
        detail.pop("person")
    measure = {"unit": "分组单位", "planned": book.base, "actual": book.actual, "percent": "比例（%）"}
    return detail, measure


def _rows(facts, data):
    f = facts.c
    group = data["group"]
    book = BOOKS[data["topic"]]
    if group == "sku" and not book.materials:
        raise ValidationError("此主题按整单统计，不能按物料分组。")
    exchange = data["topic"] in EXCHANGES
    if group == "stage" and not exchange and data["topic"] not in ("accuracy", "loss", "carrier"):
        raise ValidationError("该主题没有环节或差异维度。")
    detail, measure = columns(data["topic"], group)
    elapsed = func.round(cast(f.seconds / 3600, Numeric), 2)
    if group == "detail":
        if data.get("drill"):
            raise ValidationError("请从汇总分组打开明细。")
        fields = {**detail, **measure, "hours": "耗时（小时）"}
        return (select(facts, _percent(f.actual, f.planned), elapsed.label("hours")),
                fields, ["at", "key"])
    period = data["interval"]
    dimensions = [f.unit]
    names = {}
    if period != "range":
        names["period"] = "期间起日（UTC）"
        dimensions.append(func.date_trunc(period, func.timezone("UTC", f.at)).label("period"))
    if group != "all":
        names[group] = detail.get(group, DIMENSIONS[group])
        dimensions.append(f[group])
    if drill := data.get("drill"):
        if set(drill) != {column.key for column in dimensions} or not data.get("snapshot"):
            raise ValidationError("分组与汇总不符，请返回重查。")
        stmt = select(facts, _percent(f.actual, f.planned), elapsed.label("hours"))
        for col in dimensions:
            value = drill[col.key]
            if col.key == "period":
                try:
                    value = datetime.fromisoformat(value)
                except (TypeError, ValueError) as exc:
                    raise ValidationError("期间无效。") from exc
            stmt = stmt.where(col.is_not_distinct_from(value))
        return stmt, {**detail, **measure, "hours": "耗时（小时）"}, ["at", "key"]
    fields = {**names, **measure, "records": "记录数", "samples": "耗时样本", "hours": "平均耗时（小时）"}
    planned, actual = func.sum(f.planned), func.sum(f.actual)
    query = select(*dimensions, planned.label("planned"), actual.label("actual"), _percent(actual, planned),
                   func.count().label("records"), func.count(f.seconds).label("samples"),
                   func.round(func.avg(f.seconds) / 3600, 2).label("hours")).group_by(*dimensions)
    return query, fields, [*names, "unit"]


def _percent(actual, planned):
    return func.round(cast(actual, Numeric) * 100 / func.nullif(planned, 0), 2).label("percent")


def _value(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _excel(columns, rows, name):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(name)
    sheet.append(list(columns.values()))
    for row in rows:
        cells = []
        for field in columns:
            val = row[field]
            if isinstance(val, Decimal) and len(val.as_tuple().digits) > 15:
                val = str(val)
            if isinstance(val, datetime):
                val = val.isoformat()
            cell = WriteOnlyCell(sheet, value=val)
            if isinstance(val, str):
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
    output = BytesIO()
    workbook.save(output)
    return base64.b64encode(output.getvalue()).decode("ascii")


def report(db, scope, actor, data):
    book = BOOKS[data["topic"]]
    now = db.scalar(select(func.clock_timestamp()))
    start, stop = instant(data["since"]), instant(data["until"]) if data.get("until") else now
    if not start < stop <= now:
        raise ValidationError("统计时间范围无效，截止不得晚于当前时间。")
    source = _table(db, scope, actor, data, start, stop)
    query, fields, keys = _rows(source, data)
    rows = query.cte("result")
    digest = func.sum(func.hashtextextended(cast(func.to_jsonb(source.table_valued()), String), 0))
    stats = select(func.coalesce(digest, 0).label("signature"),
                   select(func.count()).select_from(rows).scalar_subquery().label("total")).select_from(source).cte()
    excel = data.get("xlsx", False)
    if excel and not data.get("snapshot"):
        raise ValidationError("请先查询后导出工作簿。")
    order = list(dict.fromkeys([data["sort"], *keys])) if data.get("sort") else keys

    def ordering(table):
        return [(table.c[key].asc() if data.get("ascending") else table.c[key].desc()).nulls_last()
                for key in order]

    page = select(rows).order_by(*ordering(rows)).offset(0 if excel else data.get("offset", 0)).limit(
        10001 if excel else data.get("limit", 50)).cte("page")
    stmt = select(stats, page).select_from(stats.outerjoin(page, true())).order_by(*ordering(page))
    records = db.execute(stmt).mappings().all()
    total = records[0]["total"]
    signature = str(records[0]["signature"])
    if data.get("snapshot", signature) != signature:
        raise ConflictError("范围内业务事实已变化，请重新查询。")
    if excel and total > 10000:
        raise ValidationError("工作簿超过一万行，请使用完整 CSV 或缩小筛选范围。")
    data_rows = [record for record in records if record["unit"] is not None]
    details = "reference" in fields
    info = dict(title=book.label, source=book.source, date=book.date, permissions=list(book.permissions),
                formula=f"{book.actual}合计 ÷ {book.base}合计 × 100%，无分母或无耗时证据留空。{book.note}",
                path=book.path, version=1)
    return dict(info=info, columns=fields, dimensions=[] if details else keys,
                rows=[] if excel else [{k: _value(row[k]) for k in fields} for row in data_rows],
                workbook=_excel(fields, data_rows, book.label) if excel else None, total=total,
                snapshot=signature, since=start.isoformat(), until=stop.isoformat(), view=data["topic"])
