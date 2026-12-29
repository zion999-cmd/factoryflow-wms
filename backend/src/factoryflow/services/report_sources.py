"""Controlled fields shared by discovery, design, execution and file rendering."""

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, select, text
from factoryflow.services import (
    metric_report,
    stock_health,
    stock_history,
    report_operations,
)
from factoryflow.services.metric_facts import BOOKS
from factoryflow.security.authorization import DataScope

MATERIAL = dict(sku="物料", name="名称", category="分类")
POSITION = dict(location="库位", lot="批次", serial="序列号", hu="容器")
CHANGES = dict(
    opening="期初", initial="期初导入", incoming="入", outgoing="出", closing="期末"
)
LEDGER = "库存流水及余额逐身份核实。起点早于或等于期初导入时，期初未知。无法对账的时点量留空。"
SOURCES = {}


def dataset(
    key,
    title,
    fields,
    sums,
    source,
    date,
    note,
    rights=(),
    path="/inventory",
    *,
    detail=(),
):
    SOURCES[key] = dict(
        topic=key,
        title=title,
        labels={**fields, **sums, "unit": "单位", "records": "记录数"},
        dimensions=[k for k in fields if k not in detail],
        measures=[*sums, "records"],
        source=source,
        date=date,
        formula=note,
        permissions=sorted({"stock.read", *rights}),
        path=path,
        version=1,
        detail_only=list(detail),
    )


dataset(
    "balance",
    "实时库存结构",
    {
        **MATERIAL,
        **POSITION,
        "zone": "库区",
        "quality": "质量",
        "expires": "到期日",
        "parent_hu": "上层容器",
        "carrier": "载具",
        "carrier_status": "载具状态",
        "transit": "在途",
        "lot_blocked": "批次禁用",
        "remaining": "剩余天数",
    },
    dict(on_hand="在手", held="冻结", reserved="预占"),
    "正余额、库存身份及装载绑定",
    "查询时点，效期按仓库业务日",
    "冻结与预占可能交叉。可分配量请查库存余额。空容器不计入库存。",
    detail=("remaining",),
)
dataset(
    "sku",
    "物料收发存与模拟库龄",
    {**MATERIAL, "known": "已核实", "activity_class": "动销等级", "turns": "周转次数"},
    {
        **CHANGES,
        "age_new": "不足30天",
        "age_middle": "30至不足90天",
        "age_old": "90天及以上",
    },
    "按物料与命令净额",
    "库存过账",
    LEDGER + " 库龄使用先进先出模拟。周转按净出库除期初期末均值，仅明细。",
    detail=("turns",),
)
dataset(
    "position",
    "库位与身份收发存",
    {**MATERIAL, **POSITION, "known": "已核实"},
    CHANGES,
    "按库存身份、库位及单位",
    "库存过账",
    LEDGER + " 库内移动按两端分别计入收发。",
)
dataset(
    "flow",
    "实际库存流水",
    {
        **MATERIAL,
        **POSITION,
        "at": "过账时间",
        "movement_type": "变动类型",
        "task_ref": "任务",
        "command_ref": "过账依据",
    },
    dict(qty="净变动"),
    "库存过账与任务",
    "库存过账",
    "逐笔正负相加，库内转移两端合计为零。",
    detail=("at",),
)
dataset(
    "consume",
    "实际消耗趋势",
    {**MATERIAL, "period": "消耗日"},
    dict(consumed="实际消耗", wms="仓管线边", mes="制造接管", events="消耗笔数"),
    "生产消耗事件",
    "实际消耗日",
    "仅真实消耗。领用、交接和退料不重复扣减。记录数为物料日数。",
    ("production.read",),
    "/production",
)
for name, book in BOOKS.items():
    fields, measures = metric_report.columns(name)
    measures.pop("unit")
    dataset(
        name,
        book.label,
        fields,
        {**measures, "hours": "耗时（小时，汇总取平均）"},
        book.source,
        book.date,
        f"{book.actual}合计 ÷ {book.base}合计 × 100%。平均耗时仅含有时长的样本。{book.note}",
        book.permissions,
        book.path,
        detail=tuple(
            k for k in ("at", "deliveries", "attempts", "revision") if k in fields
        ),
    )

report_operations.register(dataset)

KEYS = {
    "balance": ["id"],
    "sku": ["product_id", "uom"],
    "position": ["product_id", "uom", "location_id", "identity_id"],
    "flow": ["id"],
    "consume": ["product_id", "uom", "period"],
}
TYPES = {
    "known": Boolean,
    "transit": Boolean,
    "lot_blocked": Boolean,
    "expires": Date,
    "period": DateTime,
    "at": DateTime(timezone=True),
    "remaining": Integer,
    "turns": Numeric,
    "id": Integer,
    "product_id": Integer,
    "location_id": Integer,
    "identity_id": Integer,
}


def source(db, actor, spec, wh, owner, start, stop):
    name = spec["topic"]
    info = SOURCES[name]
    if name in report_operations.KEYS:
        return (
            report_operations.build(name, wh, owner, start, stop),
            ["at", "key"],
            None,
        )
    if name in BOOKS:
        scope = DataScope(frozenset({wh}), frozenset({owner}))
        table = metric_report._table(
            db,
            scope,
            actor,
            dict(warehouse_id=wh, owner_id=owner, topic=name),
            start,
            stop,
        )
        stmt, _, keys = metric_report._rows(table, dict(topic=name, group="detail"))
        return stmt, keys, None
    params = dict(warehouse_id=wh, owner_id=owner)
    day = None
    if name == "balance":
        day = stock_health.business_day(db, wh)
        sql = stock_health.CURRENT
        params["today"] = day
    else:
        sql, _ = stock_history.authorized_source(name)
        params.update(since=start, until=stop, product_id=None)
        if name == "consume":
            params["interval"] = "day"
    cols = {
        k: (Numeric if k in info["measures"] else TYPES.get(k, String))
        for k in [*info["labels"], *KEYS[name]]
        if k not in ("unit", "records", "uom")
    }
    raw = text(sql).bindparams(**params).columns(**cols, uom=String).subquery()
    return select(raw, raw.c.uom.label("unit")), KEYS[name], day
