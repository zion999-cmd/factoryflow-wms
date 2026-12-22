"""离线协议校验，无连接、令牌或库存操作。"""
import json
import sys
from copy import deepcopy
from datetime import date
from decimal import Decimal

from factoryflow.errors import ValidationError
from .mapping import _map, guard_size, normalize, validate_mapping
from .profiles import PROFILES, envelope
from .results import schema as result_schema
from .schema import SCHEMAS, timestamp, validate


def _line_check(kind, row):
    values = {k: Decimal(v) for k, v in row.items() if k.endswith("_qty") and v is not None}
    if kind == "receipt":
        if not values["arrived_qty"] or values["accepted_qty"] + values["rejected_qty"] > values["arrived_qty"]:
            raise ValidationError("接收加拒收不得超出本次实到。")
    elif kind == "task":
        if not values["planned_qty"] or values["confirmed_qty"] > values["planned_qty"]:
            raise ValidationError("任务计划须为正，实际确认不能超过计划。")
    elif kind != "allocation" and any(qty <= 0 for qty in values.values()):
        raise ValidationError("实绩及需求行数量必须为正。")
    if row.get("serial") is not None and any(q not in (0, 1) for q in values.values()):
        raise ValidationError("单序列数量只能是零或一。")
    if kind == "quality" and row["prior_quality"] == row["quality"]:
        raise ValidationError("质量转换必须有状态变化。")


def _verify(kind, message):
    data = message["data"]
    if type(message["revision"]) is not int:
        raise ValidationError("修订必须是整数。")
    timestamp(message["occurred_at"])
    for field in ("required_at", "expected_at", "as_of"):
        if field in data:
            timestamp(data[field])
    if kind == "warehouse" and message["warehouse"] != message["external_ref"]:
        raise ValidationError("仓库引用应与信封一致。")
    if kind == "lot":
        try:
            dates = [date.fromisoformat(data[k]) for k in ("manufactured", "expires") if data[k]]
        except ValueError as exc:
            raise ValidationError("批次日期无效。") from exc
        if dates != sorted(dates):
            raise ValidationError("失效日期早于生产日期。")
    if kind == "hu" and data["parent"] == message["external_ref"]:
        raise ValidationError("容器不能嵌套自身。")
    if kind == "return" and data["source_type"] != {
            "customer": "shipment", "supplier": "receipt", "production": "production"}[data["direction"]]:
        raise ValidationError("退回方向与来源类型不符。")
    if data.get("reverses") == message["external_ref"]:
        raise ValidationError("冲销必须引用另一份实绩。")
    seen, serials = set(), set()
    for row in data.get("lines", []):
        if row["line_ref"] in seen:
            raise ValidationError("行号重复。")
        seen.add(row["line_ref"])
        if row.get("serial") is not None:
            key = row["material"], row["serial"]
            if key in serials:
                raise ValidationError("同一物料序列不得重复。")
            serials.add(key)
        _line_check(kind, row)
    return message


def preflight(kind, sample, mapping=None):
    """调用方明确选择协议，不能通过报文内容切换网关准入。"""
    spec = {} if mapping is None else mapping
    guard_size(sample)
    if kind in SCHEMAS:
        result = normalize(spec, sample)
        if result["type"] != kind:
            raise ValidationError("映射结果与所选协议不符。")
        return result
    if kind.endswith(".result") and kind[:-7] in SCHEMAS:
        if spec != {}:
            raise ValidationError("反馈须使用已发布的标准格式。")
        validate(result_schema(kind[:-7]), sample, "反馈")
        timestamp(sample["occurred_at"])
        data = sample["data"]
        if type(sample["revision"]) is not int or type(data["sequence"]) is not int:
            raise ValidationError("修订与处理版本必须为整数。")
        feedback = data["feedback"] or {}
        for key in ("expected_at", "as_of"):
            if key in feedback:
                timestamp(feedback[key])
        refs = [row["line_ref"] for row in feedback.get("lines", [])]
        if len(refs) != len(set(refs)):
            raise ValidationError("反馈行重复。")
        return sample
    if kind not in PROFILES:
        raise ValidationError("未知业务协议。")
    schema = envelope(kind)
    props = PROFILES[kind].body["properties"]
    items = props["lines"]["items"]["properties"] if "lines" in props else {}
    validate_mapping(spec, vocabulary={"header": set(schema["properties"]), "fields": set(props),
                                       "items": set(items)})
    msg = _map(spec, deepcopy(sample), "header", schema["properties"])
    data = _map(spec, msg.get("data"), "fields", props)
    if "lines" in data:
        if not isinstance(data["lines"], list) or len(data["lines"]) > 100:
            raise ValidationError("明细必须是至多一百行的数组。")
        data["lines"] = [_map(spec, deepcopy(line), "items", items) for line in data["lines"]]
    msg["data"] = data
    validate(schema, msg, "业务对象")
    return _verify(kind, msg)


def _strict(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("重复键")
    return result


def main():
    try:
        if len(sys.argv) != 2:
            raise ValidationError("请指定业务类型，从标准输入读取样本。")
        raw = sys.stdin.buffer.read(524289)
        if len(raw) > 524288:
            raise ValidationError("输入过大。")
        request = json.loads(raw, object_pairs_hook=_strict)
        if not isinstance(request, dict) or "sample" not in request or set(request)-{"sample", "mapping"}:
            raise ValidationError("需要 sample 与可选的 mapping。")
        if request.get("mapping", {}) is None:
            raise ValidationError("映射必须是对象。")
        result = preflight(sys.argv[1], request["sample"], request.get("mapping"))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except ValidationError as error:
        print(error.internal_message, file=sys.stderr)
        return 2
    except (ValueError, RecursionError, OverflowError):
        print("输入不是有效的无重复键 JSON。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
