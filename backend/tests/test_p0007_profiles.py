"""独立实施包与四类在线协议之间的边界。"""
import json
import subprocess
import sys
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from factoryflow.adapters.standard.catalog import catalog, dictionary
from factoryflow.adapters.standard.mapping import normalize
from factoryflow.adapters.standard.profiles import PROFILES
from factoryflow.adapters.standard.schema import SCHEMAS
from factoryflow.adapters.standard.validation import preflight
from factoryflow.errors import ValidationError
from test_p0007_standard_mapping import document


AT = "2026-12-22T23:25:41+08:00"
ROW = dict(line_ref="01", material="009", unit="EA")
ORIGIN = dict(source_ref="001", source_system="plant", source_type="purchase")
POSITION = dict(lot="007", hu="U1", serial="S1", quality="AVAILABLE", position="D-1")
FACT = dict(ROW, **POSITION, source_line="0001")
ACTIVE = dict(name="基础资料", active=True)
DATA = {
    "organization": dict(ACTIVE, role="plant"),
    "unit": dict(ACTIVE, dimension="mass"),
    "material": dict(ACTIVE, unit="KG", lot_controlled=True, serial_controlled=False),
    "partner": dict(ACTIVE, role="supplier"),
    "warehouse": dict(ACTIVE, plant="厂一"),
    "zone": dict(ACTIVE, kind="bulk"),
    "location": dict(ACTIVE, zone="Z1", kind="bulk"),
    "lot": dict(material="009", manufactured="2025-12-12", expires="2027-12-12", blocked=False),
    "serial": dict(material="009", lot="007", present=True),
    "hu": dict(kind="carton", parent=None, carrier=None, position="D-1"),
    "purchase": dict(state="draft", expected_at=AT, supplier="P", lines=[dict(ROW, planned_qty="10")]),
    "sale": dict(state="released", required_at=AT, customer="C", lines=[dict(ROW, required_qty="1")]),
    "transfer": dict(state="closed", destination_warehouse="W2", lines=[
        dict(ROW, planned_qty="2", from_position="X", to_position="Y")]),
    "return": dict(ORIGIN, state="released", source_type="shipment", direction="customer",
                   lines=[dict(ROW, source_line="0001", requested_qty="1")]),
    "allocation": dict(ORIGIN, source_type="sale", as_of=AT, lines=[dict(FACT, reserved_qty="0")]),
    "receipt": dict(ORIGIN, lines=[dict(FACT, arrived_qty="1", accepted_qty="1.00", rejected_qty="0")]),
    "shipment": dict(ORIGIN, source_type="sale", lines=[dict(FACT, shipped_qty="1")]),
    "consumption": dict(ORIGIN, source_type="production", custody="mes", lines=[dict(FACT, consumed_qty="1")]),
    "quality": dict(ORIGIN, source_type="receipt", decision_ref="QD", lines=[
        dict(FACT, prior_quality="QUARANTINE", converted_qty="1")]),
    "adjustment": dict(ORIGIN, source_type="count", decision_ref="A1", reason="复盘", lines=[
        dict(FACT, direction="loss", adjusted_qty="1")]),
    "task": dict(ORIGIN, kind="putaway", state="in_progress", lines=[
        dict(ROW, source_line="01", hu="U1", planned_qty="1", confirmed_qty="0")]),
    "incident": dict(category="damage", state="open", lines=[dict(ROW, **POSITION, affected_qty="1")]),
}


def sample(key):
    return document(type=key, external_ref="01", action=PROFILES[key].action, data=deepcopy(DATA[key]))


def test_implementation_dictionary():
    assert set(DATA) == set(PROFILES)
    entries = dictionary()["contracts"]
    assert {k for k, v in entries.items() if v["admission"] == "gateway"} == set(SCHEMAS)
    assert set(PROFILES).isdisjoint(SCHEMAS)
    for name, schema in catalog().items():
        if name.endswith(".schema.json"):
            Draft202012Validator.check_schema(schema)
    for kind in SCHEMAS:
        assert preflight(kind, document(kind)) == document(kind)


@pytest.mark.parametrize("key", DATA)
def test_profiles_are_distinct_and_do_not_imply_gateway_access(key):
    raw = sample(key)
    assert preflight(key, raw) == raw
    with pytest.raises(ValidationError):
        normalize({}, raw)
    with pytest.raises(ValidationError):
        preflight(key, dict(raw, data=dict(raw["data"], unknown=0)))
    with pytest.raises(ValidationError):
        preflight(key, dict(raw, occurred_at="2026-01-01T00:00:00"))


@pytest.mark.parametrize(("key", "change"), [
    ("receipt", {"rejected_qty": "1"}), ("task", {"confirmed_qty": "2"}),
    ("consumption", {"consumed_qty": "2"}), ("adjustment", {"adjusted_qty": "-1"}),
    ("quality", {"prior_quality": "AVAILABLE"}), ("purchase", {"planned_qty": "0"}),
    ("sale", {"required_qty": "0.00001"}), ("shipment", {"shipped_qty": 1}),
])
def test_quantity_boundaries(key, change):
    raw = sample(key)
    raw["data"]["lines"][0].update(change)
    with pytest.raises(ValidationError):
        preflight(key, raw)


@pytest.mark.parametrize(("key", "change"), [
    ("lot", {"expires": "2026-02-29"}), ("lot", {"expires": "2020-01-01"}),
    ("return", {"source_type": "receipt"}), ("hu", {"parent": "01"}),
    ("shipment", {"reverses": "01"}),
])
def test_invalid_associations(key, change):
    raw = sample(key)
    raw["data"].update(change)
    with pytest.raises(ValidationError):
        preflight(key, raw)


def test_real_cli_maps_purchase_without_losing_zeros():
    raw = sample("purchase")
    data = raw["data"]
    row = data["lines"][0]
    row["amount"] = row.pop("planned_qty")
    row["sequence"] = row.pop("line_ref")
    mapping = dict(items=dict(planned_qty="amount", line_ref="sequence"))
    def invoke(payload):
        return subprocess.run([sys.executable, "-m", "factoryflow.adapters.standard.validation", "purchase"],
            input=payload, text=True, capture_output=True, timeout=20)
    result = invoke(json.dumps(dict(sample=raw, mapping=mapping)))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == sample("purchase")
    bad = invoke('{"sample":{},"sample":{"name":"confidential"}}')
    assert bad.returncode == 2 and not bad.stdout and "confidential" not in bad.stderr


def test_result_validation_keeps_the_request_line_identity():
    line = dict(ROW, expected_qty="4", arrived_qty="4", accepted_qty="3")
    feedback = dict(number="N", state="arrived", business_version=3, receipt="R", receipt_state="receiving",
                    expected_at=AT, lines=[line])
    raw = document("supply", action="result", source="FactoryFlow", target="Plant", causation_id="req1",
                   data=dict(sequence=2, state="executed", reason=None, feedback=feedback))
    assert preflight("supply.result", raw) == raw
    feedback["lines"].append(line)
    with pytest.raises(ValidationError, match="重复"):
        preflight("supply.result", raw)
    feedback["lines"].pop()
    feedback["expected_at"] = "2026-02-29T00:00:00Z"
    with pytest.raises(ValidationError):
        preflight("supply.result", raw)


def test_profile_rejects_reused_serial_and_unknown_mapping():
    raw = sample("receipt")
    with pytest.raises(ValidationError):
        preflight("receipt", raw, {"items": {"expected_qty": "qty"}})
    lines = raw["data"]["lines"]
    lines.append(dict(lines[0], line_ref="02"))
    with pytest.raises(ValidationError, match="序列"):
        preflight("receipt", raw)
