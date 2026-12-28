"""Optional pytest instrumentation. Enable with -p p0008_effect_probe --effects=PATH.

Observe the existing calls. Never emit arguments, SQL, credentials or business records.
Counts describe handler returns, not commits or end-to-end acceptance.
"""
import csv
from contextvars import ContextVar
from functools import wraps
from threading import Lock
import re

from sqlalchemy import event
from sqlalchemy.engine import Engine

active = ContextVar("invocation", default=None)
seen = {}
lock = Lock()
statement = re.compile(
    r'^\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE(?:\s+TABLE)?)'
    r'\s+(?:\w+\.)?"?(\w+)', re.I
)


def pytest_addoption(parser):
    parser.addoption("--effects")


def observe(conn, cursor, sql, parameters, context, executemany):
    targets = active.get()
    if targets is not None and (match := statement.match(sql)):
        targets.add(match[1])


def pytest_configure(config):
    if not config.getoption("--effects"):
        return
    from factoryflow.capabilities.client import CapabilityClient
    original = CapabilityClient.invoke

    @wraps(original)
    def invoke(self, capability_id, payload, **kwargs):
        targets = set()
        token = active.set(targets)
        try:
            result = original(self, capability_id, payload, **kwargs)
            key = (capability_id, payload.get("action", "-"), "verified" if self.context else "internal")
            with lock:
                record = seen.setdefault(key, [0, set()])
                record[0] += 1
                record[1].update(targets)
            return result
        finally:
            active.reset(token)

    CapabilityClient.invoke = invoke
    event.listen(Engine, "after_cursor_execute", observe)

    def cleanup():
        event.remove(Engine, "after_cursor_execute", observe)
        CapabilityClient.invoke = original

    config.add_cleanup(cleanup)


def pytest_sessionfinish(session):
    if path := session.config.getoption("--effects"):
        with open(path, "x", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["capability", "action", "identity", "returns", "tables"])
            for key, (count, tables) in sorted(seen.items()):
                writer.writerow([*key, count, " ".join(sorted(tables))])
