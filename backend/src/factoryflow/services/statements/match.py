"""Normalize before comparing order-line totals. Never allocate an ambiguous source."""

import csv
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction
from io import StringIO
import re

from sqlalchemy import select
from factoryflow.domain.masterdata import UomConversion
from factoryflow.errors import ValidationError
from factoryflow.services import masterdata_service
from factoryflow.services.report_design import check
from factoryflow.services.stock_history import instant

HEADERS = dict(
    event_id="唯一事件号",
    at="业务时间",
    event="业务类型",
    doc="订单号",
    line="行号",
    sku="物料",
    uom="单位",
    qty="数量",
)
EVENTS = dict(
    order="原始订单",
    delivery="收发实绩",
    **{"return": "退货"},
    reverse_delivery="收发冲销",
    reverse_return="退货冲销",
)
TOTALS = [*EVENTS, "net", "open"]
LABELS = dict(
    matched="相符",
    different="数量差异",
    internal_only="缺少外部记录",
    external_only="未匹配原单行",
    duplicate="重复事件号",
    uncertain="待人工核实",
    excluded="晚于截止",
)
TITLES = dict(**EVENTS, net="履行净额（含退货）", open="原要求减已履行")
F = D("0.0001")


def rules(policy):
    names = {**HEADERS, **policy["columns"]}
    check(
        len(set(names.values())) == len(names)
        and all(s.strip() == s and s for s in names.values()),
        "映射列名必须唯一且非空。",
    )
    for key, fields in (("items", ["external"]), ("lines", ["external", "position"])):
        values = [tuple(r[k] for k in fields) for r in policy[key]]
        check(len(set(values)) == len(values), "同一外部键不得配置多个目标。")
        check(
            all(
                all(v.strip() and v == v.strip() for v in r.values())
                for r in policy[key]
            ),
            "映射不得留空或带首尾空格。",
        )
    events = policy.get("events", {})
    check(
        len(set(events.values())) == len(events)
        and all(
            v not in {*EVENTS, *EVENTS.values()} or v in (k, EVENTS[k])
            for k, v in events.items()
        ),
        "外部业务类型不能重复或覆盖其他标准类型。",
    )
    return names


def parse(policy, raw):
    names = rules(policy)
    check(
        len(raw.encode("utf-8")) <= 512000
        and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", raw),
        "文件需为不含控制符、最大 500 KiB 的 UTF-8 CSV。",
    )
    try:
        it = csv.reader(StringIO(raw.removeprefix("\ufeff"), newline=""), strict=True)
        headers = next(it, [])
        check(
            len(headers) <= 32
            and len(set(headers)) == len(headers)
            and set(names.values()) <= set(headers),
            "表头缺少映射列、存在同名列或超出 32 列。",
        )
        rows = []
        for r in it:
            check(
                len(r) == len(headers) and max(map(len, r)) <= 180,
                "外部数据列数不一致或有超过 180 字符的单元格。",
            )
            values = dict(zip(headers, r))
            rows.append({k: values[v] for k, v in names.items()})
            check(len(rows) <= 2000, "一次最多核对 2000 条外部记录。")
        check(rows, "文件没有数据行。")
        return rows
    except csv.Error as exc:
        raise ValidationError("CSV 引号或行结构无效。") from exc


def convert(db, qty, src, dst, cache):
    if src == dst:
        return qty
    if (src, dst) not in cache:
        pairs = list(
            db.scalars(
                select(UomConversion).where(
                    ((UomConversion.from_uom == src) & (UomConversion.to_uom == dst))
                    | ((UomConversion.from_uom == dst) & (UomConversion.to_uom == src))
                )
            )
        )
        ratios = {
            Fraction(r.factor) if r.from_uom == src else 1 / Fraction(r.factor)
            for r in pairs
            if r.active and r.exact
        }
        cache[src, dst] = (
            next(iter(ratios))
            if len(ratios) == 1 and all(r.active and r.exact for r in pairs)
            else None
        )
    ratio = cache[src, dst]
    check(ratio is not None, "单位关系不明确或停用")
    exact = Fraction(qty) * ratio
    check((exact * 10000).denominator == 1 and exact < 10**16, "无法按库存精度精确换算")
    amount = masterdata_service.convert_qty(db, qty=qty, from_uom=src, to_uom=dst)
    check(Fraction(amount) == exact, "换算不一致")
    return amount.quantize(F)


def blank():
    return {k: D(0) for k in EVENTS}


def finish(v):
    shipped = v["delivery"] - v["reverse_delivery"]
    returned = v["return"] - v["reverse_return"]
    return {
        k: str(n)
        for k, n in dict(**v, net=shipped - returned, open=v["order"] - shipped).items()
    }


def compare(db, policy, raw, inside, cutoff):
    with localcontext() as ctx:
        ctx.prec = 48
        return _compare(db, policy, raw, inside, cutoff)


def _compare(db, policy, raw, inside, cutoff):
    rows = parse(policy, raw)
    duplicates = Counter(r["event_id"] for r in rows)
    internal, external = defaultdict(blank), defaultdict(blank)
    catalog = {}
    problems = set()
    pending = []
    for i, r in enumerate(inside):
        key = (r["doc"], str(r["line"]))
        if r["event"] == "unproven" or r["qty"] is None or D(r["qty"]) < 0:
            pending.append(
                dict(
                    status="uncertain",
                    doc=r["doc"],
                    line=r["line"],
                    reason="内部来源或冲销无法唯一证明",
                    ref=r["ref"],
                )
            )
            problems.add(r["doc"])
            continue
        if r["event"] == "order":
            catalog[key] = r
        internal[key][r["event"]] += D(r["qty"])
    items = {r["external"]: r["sku"] for r in policy["items"]}
    refs = {
        (r["external"], r["position"]): (r["doc"], r["line"]) for r in policy["lines"]
    }
    channels = {
        **{k: k for k in EVENTS},
        **{v: k for k, v in EVENTS.items()},
        **{v: k for k, v in policy.get("events", {}).items()},
    }
    normalized = []
    cache = {}
    for number, r in enumerate(rows, 1):
        source = (r["doc"], r["line"])
        key = refs.get(source, source if policy["same_lines"] else None)
        event_id = r["event_id"]
        record = dict(number=number, **r)
        normalized.append(record)
        if key:
            record.update(target=key[0], position=key[1])
        try:
            check(
                event_id and all(v.strip() == v for v in r.values()),
                "空事件号或未规范化空格",
            )
            if duplicates[event_id] > 1:
                record.update(status="duplicate", reason="重复事件不参与累计")
            elif instant(r["at"]) >= cutoff:
                record.update(status="excluded", reason="晚于或等于外部截止")
                continue
            elif key not in catalog:
                record.update(status="external_only", reason="未找到本伙伴唯一原单行")
            else:
                original = catalog[key]
                sku = items.get(r["sku"], r["sku"] if policy["same_items"] else None)
                check(sku == original["sku"], "物料或映射与原单不符")
                check(r["event"] in channels, "未识别业务类型")
                check(
                    re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,4})?", r["qty"])
                    and D(r["qty"]) > 0,
                    "数量须为基本精度正数，冲销按类型区分",
                )
                event = channels[r["event"]]
                qty = convert(db, D(r["qty"]), r["uom"], original["uom"], cache)
                external[key][event] += qty
                record.update(
                    status="included",
                    type=event,
                    material=sku,
                    unit=original["uom"],
                    converted=str(qty),
                )
                continue
        except ValidationError as exc:
            record.update(status="uncertain", reason=str(exc))
        if key in catalog:
            problems.add(key)
        pending.append(record)
    matched = []
    for key, r in catalog.items():
        a = finish(internal[key])
        b = finish(external[key]) if key in external else None
        status = (
            "internal_only"
            if b is None
            else "matched"
            if all(D(a[k]) == D(b[k]) for k in TOTALS)
            else "different"
        )
        reason = None
        if (
            r["doc"] in problems
            or key in problems
            or r["state"] in ("cancelled", "draft")
        ):
            status, reason = "uncertain", "存在未核实凭据或当前订单已取消"
        elif b and (
            D(b["reverse_delivery"]) > D(b["delivery"])
            or D(b["reverse_return"]) > D(b["return"])
        ):
            status, reason = "uncertain", "外部冲销超过对应实绩"
        matched.append(
            dict(
                doc=key[0],
                line=key[1],
                sku=r["sku"],
                uom=r["uom"],
                state=r["state"],
                status=status,
                reason=reason,
                internal=a,
                external=b,
                delta={k: str(D(b[k]) - D(a[k])) for k in TOTALS} if b else None,
            )
        )
    result = matched + pending
    check(result, "双方截止前无可用记录。")
    return dict(
        normalized=normalized,
        internal=inside,
        rows=result,
        counts=dict(Counter(r["status"] for r in result)),
        excluded=sum(r["status"] == "excluded" for r in normalized),
    )
