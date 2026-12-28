"""Opt-in observations of same-action oneOf cases. No payload logging."""

import csv
from functools import wraps
from pathlib import Path
from threading import Lock

from jsonschema import Draft202012Validator
from sqlalchemy import event
from sqlalchemy.engine import Engine

from p0008_effect_probe import active, observe


def pytest_addoption(parser):
    parser.addoption("--shapes")


def pytest_configure(config):
    output = config.getoption("--shapes")
    if not output:
        return
    from factoryflow.capabilities.client import CapabilityClient
    from factoryflow.capabilities.contracts import build_registry

    shapes = {}
    rows = {}
    lock = Lock()
    for contract in build_registry().all():
        schema = contract.input_schema
        alternatives = schema.get("oneOf", [])
        if len(alternatives) < 2 or any(
            "action" in part.get("properties", {}) for part in alternatives
        ):
            continue
        key = contract.capability_id
        shapes[key] = [Draft202012Validator(part) for part in alternatives]
        for index, part in enumerate(alternatives, 1):
            rows[key, index] = [
                contract.side_effect_level.value,
                " ".join(part.get("required", [])),
                0,
                set(),
            ]
    original = CapabilityClient.invoke

    @wraps(original)
    def invoke(self, capability_id, payload, **kwargs):
        if capability_id not in shapes or not self.context:
            return original(self, capability_id, payload, **kwargs)
        matches = [
            i for i, v in enumerate(shapes[capability_id], 1) if v.is_valid(payload)
        ]
        targets = set()
        token = active.set(targets)
        try:
            result = original(self, capability_id, payload, **kwargs)
        finally:
            active.reset(token)
        (index,) = matches
        with lock:
            row = rows[capability_id, index]
            row[2] += 1
            row[3].update(targets)
        return result

    CapabilityClient.invoke = invoke
    event.listen(Engine, "after_cursor_execute", observe)

    def finish():
        CapabilityClient.invoke = original
        event.remove(Engine, "after_cursor_execute", observe)
        with Path(output).open("x", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(
                [
                    "能力",
                    "oneOf序号",
                    "声明",
                    "必填字段",
                    "有身份的成功返回次数",
                    "观察写表",
                ]
            )
            for key, (level, fields, count, tables) in sorted(rows.items()):
                writer.writerow([*key, level, fields, count, " ".join(sorted(tables))])
                if level == "read" and tables - {"audit_event"}:
                    raise AssertionError(key)

    config.add_cleanup(finish)
