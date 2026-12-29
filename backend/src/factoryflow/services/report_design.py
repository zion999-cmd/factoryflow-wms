"""Typed projections only. The client never supplies SQL or expressions."""

import csv
from decimal import Decimal
from datetime import timedelta
import base64
import hashlib
import io
import json
import re

from sqlalchemy import case, cast, func, select, String, true
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.services import metric_report, stock_history
from factoryflow.services.locked_access import require_current
from factoryflow.services.report_sources import SOURCES, source

MAX_FACTS = 100000
MAX_FILE = 10000
MAX_DAYS = 3660
NAME = {"type": "string", "minLength": 1, "maxLength": 42}
COLS = {"type": "array", "items": NAME, "maxItems": 28, "uniqueItems": True}
FILTER = {
    "type": "object",
    "additionalProperties": False,
    "required": ["field", "op", "value"],
    "properties": {
        "field": NAME,
        "op": {"enum": ["is", "contains", "gte", "lte", "empty"]},
        "value": {"type": "string", "maxLength": 160},
    },
}
DESIGN = {
    "type": "object",
    "additionalProperties": False,
    "required": ["topic", "columns", "view"],
    "properties": {
        "topic": {"enum": list(SOURCES)},
        "columns": {**COLS, "minItems": 1},
        "view": {"enum": ["detail", "summary", "pivot", "bar", "line"]},
        "groups": {**COLS, "maxItems": 3},
        "sort": NAME,
        "descending": {"type": "boolean"},
        "aliases": {
            "type": "object",
            "maxProperties": 28,
            "additionalProperties": NAME,
        },
        "filters": {"type": "array", "maxItems": 10, "items": FILTER},
    },
}


def check(ok, msg):
    if not ok:
        raise ValidationError(msg)


def validate(spec):
    info = SOURCES[spec["topic"]]
    dims = info["dimensions"]
    measures = info["measures"]
    cols = spec["columns"]
    groups = spec.get("groups", [])
    detail = spec["view"] == "detail"
    check(
        len(set(groups)) == len(groups) and set(groups) <= set(dims),
        "分组字段重复或不可用。",
    )
    check(len(set(cols)) == len(cols), "请选择不同的列。")
    if detail:
        check(
            not groups and set(cols) <= set(info["labels"]) - {"records"},
            "明细只可选择原始字段。",
        )
    else:
        check(set(cols) <= set(measures), "汇总需选择指标。")
        if spec["view"] == "pivot":
            check(
                len(groups) == 2 and len(cols) == 1, "交叉表请选择两个维度和一个指标。"
            )
        if spec["view"] in ("line", "bar"):
            check(len(groups) == 1 and len(cols) == 1, "图表请选择一个维度和一个指标。")
    keys = list(dict.fromkeys([*groups, *cols, "unit"]))
    aliases = spec.get("aliases", {})
    check(
        set(aliases) <= set(keys) and spec.get("sort", keys[0]) in keys,
        "排序和列名仅适用于显示列。",
    )
    fields = {k: aliases.get(k, info["labels"][k]).strip() for k in keys}
    check(
        len(set(fields.values())) == len(fields)
        and all(
            v and not re.search(r"[\x00-\x1f]|^[=+@-]", v) for v in fields.values()
        ),
        "列名不能为空、重复或包含控制符和公式。",
    )
    for f in spec.get("filters", []):
        k = f["field"]
        check(k in info["labels"] and k != "records", "筛选字段不可用。")
        if f["op"] in ("gte", "lte"):
            check(
                (k in measures or k in ("remaining", "turns", "attempts", "deliveries"))
                and re.fullmatch(r"-?\d{1,24}(?:\.\d{1,12})?", f["value"]),
                "范围筛选需要数字指标及有效数值。",
            )
        elif f["op"] != "empty":
            check(
                bool(f["value"].strip()) and "\x00" not in f["value"], "请填写筛选值。"
            )
    return fields


def authorize(db, ctx, topic, wh, owner):
    rights = set(SOURCES[topic]["permissions"]) if topic else {"stock.read"}
    ctx.require_permissions(rights)
    require_current(db, ctx, rights, wh, owner)
    return rights


def _text_value(key, value):
    if key in {"known", "transit", "lot_blocked"} and value is not None:
        return value.lower()
    return value


def _filter(row, f):
    col = row[f["field"]]
    val = _text_value(f["field"], f["value"])
    op = f["op"]
    if op == "empty":
        return col.is_(None)
    if op == "gte":
        return col >= Decimal(val)
    if op == "lte":
        return col <= Decimal(val)
    if op == "contains":
        return cast(col, String).icontains(val, autoescape=True)
    return cast(col, String) == val


def _sum(col):
    # Unknown opening/closing/age must not disappear from a subtotal.
    return case((func.count(col) == func.count(), func.sum(col)))


def _metric(row, k):
    if k == "records":
        return func.count()
    if k == "percent":
        return metric_report._percent(_sum(row.actual), _sum(row.planned))
    if k == "hours":
        return func.round(func.avg(row.seconds) / 3600, 2)
    return _sum(row[k])


def _projection(facts, keys, spec, drill, fields):
    row = facts.c
    groups = [*spec.get("groups", []), "unit"]
    if drill is not None:
        check(
            spec["view"] != "detail" and set(groups) == set(drill),
            "请从有效的汇总行下钻。",
        )
        info = SOURCES[spec["topic"]]
        fields = {k: v for k, v in info["labels"].items() if k != "records"}
        # Use the same DB text representations as the returned grouping keys.
        match = [
            cast(row[k], String).is_not_distinct_from(_text_value(k, drill[k]))
            for k in groups
        ]
        return select(facts).where(*match), keys, fields
    if spec["view"] == "detail":
        return select(facts), keys, fields
    dims = [row[k] for k in groups]
    stmt = select(*dims, *(_metric(row, k).label(k) for k in spec["columns"])).group_by(
        *dims
    )
    return stmt, groups, fields


def _encode(fields, rows, fmt):
    if fmt == "csv":
        buf = io.StringIO(newline="")
        writer = csv.writer(buf)
        writer.writerow(fields.values())
        for row in rows:
            writer.writerow(
                [
                    "'" + v
                    if isinstance(v, str)
                    and v.lstrip().startswith(("=", "+", "-", "@"))
                    else metric_report._value(v)
                    for v in (row[k] for k in fields)
                ]
            )
        data = base64.b64encode(buf.getvalue().encode("utf-8-sig")).decode("ascii")
    else:
        data = metric_report._excel(fields, rows, "报表")
    check(len(data) <= 8 * 1024 * 1024, "导出超过 6 MiB，请缩小范围。")
    return data


def _capacity(db):
    if not any(
        db.scalar(select(func.pg_try_advisory_xact_lock(90023, i))) for i in range(4)
    ):
        raise ConflictError("报表并发已满，请稍后重试。")


def window(db, wh, now, period):
    from datetime import timezone
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    from factoryflow.domain.models import Warehouse
    from factoryflow.domain.masterdata import Site

    if period == "rolling30":
        return now - timedelta(days=30)
    name = db.scalar(
        select(Site.timezone)
        .select_from(Warehouse)
        .outerjoin(Site, Site.id == Warehouse.site_id)
        .where(Warehouse.id == wh)
    )
    try:
        t = now.astimezone(ZoneInfo(name or "Asia/Shanghai"))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationError("请检查本仓业务时区。") from exc
    return t.replace(
        day=1 if period == "month" else t.day,
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
        fold=0,
    ).astimezone(timezone.utc)


def execute(db, actor, body, *, generate=False):
    wh, owner = body["warehouse_id"], body["owner_id"]
    spec = body["design"]
    fields = validate(spec)
    name = spec["topic"]
    drill = body.get("drill")
    fmt = body.get("format")
    frozen = body.get("snapshot")
    now = db.scalar(select(func.clock_timestamp()))
    start = stop = None
    if "period" in body:
        check(
            name != "balance"
            and not {
                "since",
                "until",
                "snapshot",
                "offset",
                "format",
                "drill",
            }.intersection(body),
            "动态期间仅供首次查询，后续请沿用回执中的实际时点与快照。",
        )
        body = dict(
            body,
            since=window(db, wh, now, body["period"]).isoformat(),
            until=now.isoformat(),
        )
    if name != "balance":
        check("since" in body and "until" in body, "请提供起止时点及其时区。")
        start, stop = (stock_history.instant(body[k]) for k in ("since", "until"))
        check(
            start < stop <= now and stop - start <= timedelta(days=MAX_DAYS),
            "截止不得晚于当前，期间最长 3660 天。",
        )
    else:
        check(not ({"since", "until"} & body.keys()), "实时库存不接受历史区间。")
    check(
        generate or frozen or not (fmt or drill is not None or body.get("offset")),
        "请先查询，再翻页、下钻或导出。",
    )
    _capacity(db)
    stmt, keys, day = source(db, actor, spec, wh, owner, start, stop)
    raw = stmt.subquery()
    selection = select(raw)
    for f in spec.get("filters", []):
        selection = selection.where(_filter(raw.c, f))
    facts = selection.limit(MAX_FACTS + 1).cte("matches")
    query, sort, fields = _projection(facts, keys, spec, drill, fields)
    if drill is None and "sort" in spec:
        sort = list(dict.fromkeys([spec["sort"], *sort]))
    table = query.cte("result")

    def ordering(t):
        return [
            (t.c[k].desc() if spec.get("descending") else t.c[k].asc()).nulls_last()
            for k in sort
        ]

    digest = func.sum(
        func.hashtextextended(cast(func.to_jsonb(facts.table_valued()), String), 0)
    )
    stats = (
        select(
            func.count().label("matched"),
            digest.label("digest"),
            select(func.count()).select_from(table).scalar_subquery().label("total"),
        )
        .select_from(facts)
        .cte()
    )
    page = (
        select(table, true().label("present"))
        .order_by(*ordering(table))
        .limit(MAX_FILE + 1 if fmt else body.get("limit", 50))
        .offset(0 if fmt else body.get("offset", 0))
        .cte()
    )
    records = (
        db.execute(
            select(stats, page)
            .select_from(stats.outerjoin(page, true()))
            .order_by(*ordering(page))
        )
        .mappings()
        .all()
    )
    n, total = records[0]["matched"], records[0]["total"]
    check(n <= MAX_FACTS, "超过十万条源记录，请缩小范围。")
    signature = hashlib.sha256(
        json.dumps(
            [wh, owner, spec, start, stop, day, n, records[0]["digest"]],
            default=str,
            sort_keys=True,
        ).encode()
    ).hexdigest()
    if frozen is not None and frozen != signature:
        raise ConflictError("设计或数据已变化，请重新查询。")
    check(not fmt or total <= MAX_FILE, "超过一万行，请缩小范围。")
    rows = [r for r in records if r["present"]]
    return dict(
        topic=name,
        info=SOURCES[name],
        columns=fields,
        order=list(fields),
        total=total,
        matched=n,
        snapshot=signature,
        as_of=now.isoformat(),
        business_day=day.isoformat() if day else None,
        since=start.isoformat() if start else None,
        until=stop.isoformat() if stop else None,
        rows=[]
        if fmt
        else [
            {k: str(r[k]) if r[k] is not None else None for k in fields} for r in rows
        ],
        file=_encode(fields, rows, fmt) if fmt else None,
    )


def read(db, ctx, body):
    wh, owner = body["warehouse_id"], body["owner_id"]
    topic = body.get("design", {}).get("topic")
    authorize(db, ctx, topic, wh, owner)
    result = (
        execute(db, ctx.principal.principal_id, body)
        if topic
        else {"topic": None, "datasets": list(SOURCES.values())}
    )
    authorize(db, ctx, topic, wh, owner)
    return dict(warehouse_id=wh, owner_id=owner, **result)
