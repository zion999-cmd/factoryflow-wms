"""反馈行与请求行一一关联。键入错误不能降级为无类型的结果。"""
from decimal import Decimal

from .schema import CODE, ENVELOPE, LINE, QTY, REV, TIME, array, obj, timestamp, validate
from factoryflow.errors import ValidationError

TEXT_OR_NULL = {"oneOf": [CODE, {"type": "null"}]}
DOCUMENT = {"number": CODE, "business_version": REV}
FEEDBACK = {
    "production": obj({**DOCUMENT, "state": {"enum": ["draft", "released", "cancelled", "closed"]},
        "custody": {"enum": ["wms", "mes"]}, "lines": array(obj({**LINE, "required_qty": QTY,
            "issued_qty": QTY, "consumed_qty": QTY, "returned_qty": QTY}))}),
    "supply": obj({**DOCUMENT, "state": {"enum": ["expected", "scheduled", "arrived", "cancelled"]},
        "receipt": TEXT_OR_NULL, "receipt_state": TEXT_OR_NULL, "expected_at": TIME,
        "lines": array(obj({**LINE, "expected_qty": QTY, "arrived_qty": QTY, "accepted_qty": QTY}))}),
    "device": obj({"number": CODE, "state": {"const": "observed"},
                   "observation": {"enum": ["accepted", "arrived", "fault"]}}),
    "snapshot": obj({"as_of": TIME, "state": {"enum": ["disputed", "matched"]},
        "lines": array(obj({"line_ref": CODE, "unit": CODE, "declared_qty": QTY,
            "actual_qty": {"oneOf": [QTY, {"type": "null"}]},
            "state": {"enum": ["matched", "difference", "unknown"]}}))}, correction=CODE),
}


def schema(kind):
    return obj({**ENVELOPE["properties"], "source": {"const": "FactoryFlow"}, "type": {"const": kind},
        "target": CODE, "action": {"const": "result"}, "data": obj({"sequence": REV,
            "state": {"enum": ["waiting", "failed", "executed", "rejected", "disputed", "resolved"]},
            "reason": TEXT_OR_NULL, "feedback": {"oneOf": [FEEDBACK[kind], {"type": "null"}]}})})


def differences(kind, expected, actual):
    validate(FEEDBACK[kind], actual, "回执")
    def flatten(data):
        facts = {k: v for k, v in data.items() if k != "lines"}
        if "expected_at" in facts:
            facts["expected_at"] = timestamp(facts["expected_at"])
        refs = set()
        for line in data["lines"]:
            ref = line["line_ref"]
            if ref in refs:
                raise ValidationError("重复的对账行。")
            refs.add(ref)
            for k, v in line.items():
                facts[(ref, k)] = Decimal(v) if k.endswith("_qty") else v
        return facts
    left, right = flatten(expected), flatten(actual)
    return [dict(line_ref=k[0] if isinstance(k, tuple) else None,
                 field=k[1] if isinstance(k, tuple) else k)
            for k in sorted(left.keys() | right.keys(), key=str)
            if k not in left or k not in right or left[k] != right[k]]
