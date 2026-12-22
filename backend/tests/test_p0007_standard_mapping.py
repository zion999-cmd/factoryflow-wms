"""同义双格式、独立对象和异常边界。"""
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from factoryflow.adapters.standard.mapping import CONFIG, TEMPLATES, normalize, validate_mapping
from factoryflow.adapters.standard.schema import ENVELOPE, SCHEMAS
from factoryflow.errors import ValidationError


def document(kind="production", **overrides):
    row = dict(line_ref="0001", material="099", unit="KG")
    when = "2026-12-20T03:00:00+00:00"
    data = {
        "production": dict(required_at=when, destination="A", custody="wms", priority="normal",
                           lines=[dict(row, required_qty="0.0020")]),
        "supply": dict(expected_at=when, inbound_ref="010", lines=[
            dict(row, expected_qty="1", inbound_line="001")]),
        "device": dict(task_ref="TK9", unit_ref="U9", position="A", observation="arrived"),
        "snapshot": dict(as_of=when, lines=[dict(row, lot=None, bucket="warehouse",
                                                quality="AVAILABLE", on_hand="0")]),
    }
    return dict(schema_version="1.0", source="X", target="FactoryFlow", warehouse="01", owner="001",
                message_id="0001", idempotency_key="01", occurred_at=when, correlation_id="corr",
                type=kind, action={"snapshot": "compare", "device": "observe"}.get(kind, "create"),
                external_ref="008", revision=1, data=data[kind]) | overrides


def partner():
    raw = document()
    raw.update(category="order", reference=raw.pop("external_ref"),
               event=dict(id=raw.pop("message_id"), time="20261220030000"))
    for key in ("type", "occurred_at", "data"):
        raw.pop(key)
    raw["document"] = dict(station="A", custody="wms", need_by="20261220030000",
                           items=[dict(sequence="0001", article="甲", measure="公斤", demand="0.0020")])
    spec = deepcopy(TEMPLATES["partner"])
    spec.update(time_format="compact_utc")
    spec["codes"].update(material={"甲": "099"}, unit={"公斤": "KG"})
    return spec, raw


def test_canonical_and_partner():
    for schema in [CONFIG, ENVELOPE, *[s for actions in SCHEMAS.values() for s in actions.values()]]:
        Draft202012Validator.check_schema(schema)
    for kind in SCHEMAS:
        assert normalize({}, document(kind)) == document(kind)
    spec, raw = partner()
    assert normalize(spec, raw) == document()
    assert (spec, raw) == partner()
    raw["document"]["items"][0]["article"] = "099"
    with pytest.raises(ValidationError, match="编码"):
        normalize(spec, raw)


@pytest.mark.parametrize("patch", [dict(revision=True), dict(revision=1.0), dict(revision=2),
    dict(action="cancel"), dict(source="A\n"), dict(extra=3), dict(target="other"),
    dict(schema_version="1.1"), dict(occurred_at="2026-12-21T00:00:00"), dict(source="a"*262144)])
def test_invalid_envelope(patch):
    with pytest.raises(ValidationError):
        normalize({}, document(**patch))


@pytest.mark.parametrize("value", ["1e5", "1\n", 2, 0.1, "-1", "0", "0.00001", "NaN", "1"*17])
def test_invalid_quantity(value):
    raw = document()
    raw["data"]["lines"][0]["required_qty"] = value
    with pytest.raises(ValidationError):
        normalize({}, raw)


def test_reject_duplicates_unknown_keys_and_path_collisions():
    raw = document()
    raw["data"]["lines"] *= 2
    with pytest.raises(ValidationError, match="重复"):
        normalize({}, raw)
    for spec in [{"items": {"material": "unit"}}, {"header": {"type": "data.sub"}},
                 {"fields": {"required_at": "eval()"}}, {"script": "x"}, {"header": {"target_id": "x"}}]:
        with pytest.raises(ValidationError):
            validate_mapping(spec)

def test_published_contracts_are_current():
    import json
    from pathlib import Path
    from factoryflow.adapters.standard.catalog import catalog
    from factoryflow.adapters.standard.schema import VERSION

    folder = Path(__file__).resolve().parents[2]/"docs/contracts/integration"/VERSION
    assert {p.name: json.loads(p.read_text()) for p in folder.glob("*.json")} == catalog()
