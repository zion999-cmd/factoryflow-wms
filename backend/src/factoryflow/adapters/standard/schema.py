"""FactoryFlow 1.0 独立语义契约。无需厂商字段或数据库键。"""
import re
from datetime import datetime, timezone
from decimal import Decimal

from jsonschema import Draft202012Validator

from factoryflow.errors import ValidationError

VERSION = "1.0"


def obj(required, **optional):
    return {"type": "object", "properties": {**required, **optional},
            "required": list(required), "additionalProperties": False}


def array(item, limit=100):
    return {"type": "array", "minItems": 1, "maxItems": limit, "items": item}


CODE = {"type": "string", "minLength": 1, "maxLength": 64, "pattern": r"^\S(?:[^\x00-\x1f]*\S)?(?![\s\S])"}
NOTE = {"type": "string", "minLength": 1, "maxLength": 160, "pattern": r"\S"}
QTY = {"type": "string", "pattern": r"^[0-9]{1,16}(?:\.[0-9]{1,4})?(?![\s\S])"}
TIME = {"type": "string", "format": "date-time", "maxLength": 40}
REV = {"type": "integer", "minimum": 1, "maximum": 2147483647}
LINE = {"line_ref": CODE, "material": CODE, "unit": CODE}
PRODUCTION = {"required_at": TIME, "destination": CODE, "priority": {"enum": ["normal", "urgent"]},
              "custody": {"enum": ["wms", "mes"]}, "lines": array(obj({**LINE, "required_qty": QTY}))}
SUPPLY = {"expected_at": TIME, "inbound_ref": CODE,
          "lines": array(obj({**LINE, "inbound_line": CODE, "expected_qty": QTY}))}
CANCEL = obj({"reason": NOTE})
SCHEMAS = {
    "production": {"create": obj(PRODUCTION), "revise": obj({**PRODUCTION, "reason": NOTE}),
                   "cancel": CANCEL, "release": obj({})},
    "supply": {"create": obj(SUPPLY), "revise": obj({**SUPPLY, "reason": NOTE}), "cancel": CANCEL},
    "device": {"observe": obj({"task_ref": CODE, "unit_ref": CODE, "position": CODE,
                                "observation": {"enum": ["accepted", "arrived", "fault"]}})},
    "snapshot": {"compare": obj({"as_of": TIME, "lines": array(obj({
        **LINE, "lot": {"type": ["string", "null"], "minLength": 1, "maxLength": 64},
        "quality": {"enum": ["AVAILABLE", "QUARANTINE", "BLOCKED", "SCRAPPED"]},
        "bucket": {"enum": ["warehouse", "transit"]}, "on_hand": QTY}))})},
}
ENVELOPE = obj({
    "schema_version": {"const": VERSION}, "source": CODE, "target": {"const": "FactoryFlow"},
    "warehouse": CODE, "owner": CODE, "message_id": CODE, "idempotency_key": CODE,
    "occurred_at": TIME, "correlation_id": CODE, "type": {"enum": list(SCHEMAS)},
    "action": CODE, "external_ref": CODE, "revision": REV, "data": {"type": "object"},
}, causation_id=CODE)


def timestamp(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])", value):
            raise ValueError
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise ValidationError("时间须含日期、时分秒及明确时区。") from exc


def validate(schema, data, name):
    error = next(Draft202012Validator(schema).iter_errors(data), None)
    if error:
        # Only schema-defined property names, never a value or the untrusted document.
        path = ".".join(map(str, error.absolute_path))
        raise ValidationError(f"{name}字段或类型不符合要求，请核对 {path or '必填项及未知字段'}。")


def check(envelope):
    validate(ENVELOPE, envelope, "信封")
    if type(envelope["revision"]) is not int:
        raise ValidationError("外部版本必须是整数。")
    timestamp(envelope["occurred_at"])
    kind, action, data = envelope["type"], envelope["action"], envelope["data"]
    if action not in SCHEMAS[kind]:
        raise ValidationError("消息类型与业务动作不匹配。")
    validate(SCHEMAS[kind][action], data, "业务")
    if (action == "create" and envelope["revision"] != 1) or (
            action in ("revise", "cancel", "release") and envelope["revision"] == 1):
        raise ValidationError("新单须从第一版开始，变更须引用后续版本。")
    for key in ("required_at", "expected_at", "as_of"):
        if key in data:
            timestamp(data[key])
    seen = set()
    for line in data.get("lines", []):
        if line["line_ref"] in seen:
            raise ValidationError("外部行号重复。")
        seen.add(line["line_ref"])
        if "inbound_line" in line and not re.fullmatch(r"[0-9]{1,9}", line["inbound_line"]):
            raise ValidationError("来源入库行号应为数字文本。")
        for key in ("required_qty", "expected_qty"):
            if key in line and not Decimal(line[key]) > 0:
                raise ValidationError("业务需求数量必须为正。")
    return envelope
