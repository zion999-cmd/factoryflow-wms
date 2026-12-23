"""声明式路径与编码转换，不加载脚本、远端 schema 或动态表达式。"""
import json
from copy import deepcopy
from datetime import datetime, timezone

from factoryflow.adapters.standard.schema import CODE, ENVELOPE, SCHEMAS, check, obj, validate
from factoryflow.errors import ValidationError

PATH = {"type": "string", "maxLength": 96, "pattern": r"^[a-zA-Z_][a-zA-Z0-9_-]*(?:\.[a-zA-Z_][a-zA-Z0-9_-]*){0,3}(?![\s\S])"}
PATHS = {"type": "object", "additionalProperties": PATH, "maxProperties": 40}
CODES = {"type": "object", "maxProperties": 500, "propertyNames": CODE, "additionalProperties": CODE}
TRANSLATABLE = ("type", "action", "warehouse", "owner", "material", "unit", "destination", "priority",
                "custody", "observation", "quality", "bucket", "position")
DEMAND_LINKS = {"type": "array", "minItems": 1, "maxItems": 500,
                "items": obj({"external_ref": CODE, "demand_id": CODE,
                              "role": {"enum": ["authority", "reference"]}})}
CONFIG = obj({}, demand_links=DEMAND_LINKS, header=PATHS, fields=PATHS, items=PATHS,
             defaults=obj({}, priority={"enum": ["urgent", "normal"]}),
             codes=obj({}, **{key: CODES for key in TRANSLATABLE}),
             time_format={"enum": ["iso", "compact_utc"]})
TIMES = {"occurred_at", "expected_at", "required_at", "as_of"}
OBJECTS = [s["properties"] for actions in SCHEMAS.values() for s in actions.values()]
KEYS = {"header": set(ENVELOPE["properties"]), "fields": set().union(*OBJECTS),
        "items": set().union(*(p["lines"]["items"]["properties"] for p in OBJECTS if "lines" in p))}

TEMPLATES = {
    "canonical": {},
    "partner": {
        "header": {"data": "document", "type": "category", "external_ref": "reference",
                   "message_id": "event.id", "occurred_at": "event.time"},
        "fields": {"lines": "items", "required_at": "need_by", "expected_at": "due",
                   "inbound_ref": "purchase", "destination": "station"},
        "items": {"material": "article", "line_ref": "sequence", "unit": "measure",
                  "required_qty": "demand", "expected_qty": "planned"},
        "defaults": {"priority": "normal"},
        "codes": {"type": {"order": "production", "delivery": "supply",
                           "status": "device", "stock": "snapshot"}},
    },
}


def validate_mapping(spec, *, vocabulary=None):
    guard_size(spec)
    validate(CONFIG, spec, "映射")
    links = spec.get("demand_links", [])
    if links and (vocabulary is not None or len({r["external_ref"] for r in links}) != len(links)):
        raise ValidationError("仅生产路由可登记需求，且同批外部单号不得重复。")
    for part, allowed in (vocabulary or KEYS).items():
        mapping = spec.get(part, {})
        if set(mapping) - allowed:
            raise ValidationError("映射中存在不支持的目标字段。")
        paths = [mapping.get(name, name) for name in allowed]
        if len(set(paths)) != len(paths) or any(b.startswith(a + ".") for a in paths for b in paths):
            raise ValidationError("来源路径重复或互相覆盖。")


def _take(data, path):
    parts = path.split(".")
    parents = []
    for part in parts[:-1]:
        if part not in data:
            return False, None
        parents.append((data, part))
        data = data[part]
        if not isinstance(data, dict):
            raise ValidationError("字段路径中间节点必须是对象。")
    if parts[-1] not in data:
        return False, None
    result = data.pop(parts[-1])
    for parent, part in reversed(parents):
        if not parent[part]:
            del parent[part]
    return True, result


def _map(spec, raw, part, keys):
    if not isinstance(raw, dict):
        raise ValidationError("信封、业务内容和每个明细必须是对象。")
    result = {}
    for key in keys:
        path = spec.get(part, {}).get(key, key)
        found, value = _take(raw, path)
        if not found:
            if key in spec.get("defaults", {}):
                result[key] = spec["defaults"][key]
            continue
        table = spec.get("codes", {}).get(key)
        if table is not None:
            if not isinstance(value, str) or value not in table:
                raise ValidationError(f"未维护 {key} 对应的编码。")
            value = table[value]
        if key in TIMES and spec.get("time_format") == "compact_utc":
            try:
                if not isinstance(value, str) or len(value) != 14 or not value.isascii() or not value.isdigit():
                    raise ValueError
                value = datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).isoformat()
            except ValueError as exc:
                raise ValidationError("请按配置提供十四位 UTC 时间。") from exc
        result[key] = value
    if raw:
        raise ValidationError("存在未映射字段，请核实来源协议。")
    return result


def guard_size(raw):
    try:
        if len(json.dumps(raw, ensure_ascii=False, allow_nan=False).encode()) > 262144:
            raise ValidationError("单条报文或映射超过 256 KiB。")
        stack = [(raw, 0)]
        while stack:
            item, depth = stack.pop()
            if depth > 16:
                raise ValidationError("报文嵌套过深。")
            if isinstance(item, (dict, list)):
                stack.extend((v, depth+1) for v in (item.values() if isinstance(item, dict) else item))
            elif isinstance(item, str) and "\x00" in item:
                raise ValidationError("不支持空字符。")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValidationError("报文不能转换为标准 JSON。") from exc


def normalize(spec, raw):
    guard_size(raw)
    validate_mapping(spec)
    env = _map(spec, deepcopy(raw), "header", ENVELOPE["properties"])
    validate(ENVELOPE, env, "信封")
    if "demand_links" in spec and env["type"] != "production":
        raise ValidationError("需求归属仅用于生产路由。")
    schema = SCHEMAS[env["type"]].get(env["action"])
    if not schema:
        raise ValidationError("该业务不接受此动作。")
    props = schema["properties"]
    data = _map(spec, env["data"], "fields", props)
    if "lines" in data:
        if not isinstance(data["lines"], list) or len(data["lines"]) > 100:
            raise ValidationError("行明细须为数组且不超过一百行。")
        keys = props["lines"]["items"]["properties"]
        data["lines"] = [_map(spec, deepcopy(row), "items", keys) for row in data["lines"]]
    env["data"] = data
    return check(env)
