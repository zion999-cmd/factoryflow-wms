"""P0005.1 — a real uvicorn process, killed and restarted, keeps its facts.

The client never receives the response of a committed call (the fault is injected after
the commit), then the process is stopped and started again. Everything must be
recoverable from the database: session, command record and business fact.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from factoryflow.config import settings
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    Warehouse,
)
from factoryflow.identity import (
    create_principal,
    create_role,
    grant_role,
    login,
    set_scopes,
)

D = Decimal
PASSWORD = "correct horse battery staple"
BACKEND = Path(__file__).resolve().parents[1]


def _opener():
    """Direct connection: a local test server must never go through an env proxy."""
    import urllib.request

    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(url: str, *, headers: dict | None = None, timeout: float = 10):
    import urllib.request

    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    with _opener().open(request, timeout=timeout) as response:
        import json

        return response.status, json.loads(response.read() or b"{}")


def _post(url: str, *, json_body: dict, headers: dict, timeout: float = 10):
    import json as _json
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        url, data=_json.dumps(json_body).encode(),
        headers={**headers, "Content-Type": "application/json"}, method="POST")
    try:
        with _opener().open(request, timeout=timeout) as response:
            return response.status, _json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, _json.loads(exc.read() or b"{}")


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture()
def server():
    port = _free_port()
    database_url = settings.database_url
    env = {
        **os.environ,
        "FFWMS_DATABASE_URL": database_url,
        "FFWMS_AUTH": "database",
        "FFWMS_ENVIRONMENT": "development",
        "FFWMS_MAX_BODY_BYTES": "1048576",
        # Deterministic fault: the server commits, then stalls before answering.
        "FFWMS_FAULT_AFTER_COMMIT": "sleep:3",
    }
    process = subprocess.Popen(
        [str(BACKEND / ".venv" / "bin" / "uvicorn"), "factoryflow.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=BACKEND, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )

    base = f"http://127.0.0.1:{port}"
    _wait_ready(base)
    yield {"base": base, "process": process, "port": port, "env": env}

    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            process.kill()


def _wait_ready(base: str, timeout: float = 60.0) -> None:
    """Poll /health until the real server answers (or fail with the last reason)."""
    deadline = time.time() + timeout
    last_error = "no attempt"
    while time.time() < deadline:
        try:
            status, _body = _get(f"{base}/health", timeout=1.0)
            if status == 200:
                return
            last_error = f"status {status}"
        except Exception as exc:  # noqa: BLE001 - reported below
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.2)
    raise RuntimeError(f"server did not become ready: {last_error}")


def _restart(server) -> None:
    process = server["process"]
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover
        process.kill()
    port = server["port"]
    server["process"] = subprocess.Popen(
        [str(BACKEND / ".venv" / "bin" / "uvicorn"), "factoryflow.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=BACKEND, env=server["env"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    _wait_ready(server["base"])


def test_committed_command_survives_a_real_restart(db, server):
    # Identity and stock prepared through the services; the *call* is real HTTP.
    u = uuid4().hex[:6]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([site, wh])
    db.flush()
    owner = Owner(code=f"O{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    db.add(bin_a)
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.flush()
    db.execute(text(
        "INSERT INTO inventory_identity (owner_id, product_id, uom, quality_status) "
        "VALUES (:o, :p, 'EA', 'AVAILABLE')"), {"o": owner.id, "p": product.id})
    identity_id = db.scalar(select(InventoryIdentity.id).where(
        InventoryIdentity.owner_id == owner.id))
    db.execute(text(
        "INSERT INTO stock_balance (warehouse_id, location_id, identity_id, product_id, "
        "uom, on_hand, reserved, held) VALUES (:w, :l, :i, :p, 'EA', 7, 0, 0)"),
        {"w": wh.id, "l": bin_a.id, "i": identity_id, "p": product.id})
    code = uniq("ops")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("r")
    create_role(db, code=role, permissions={"stock.read"})
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code, warehouse_ids={wh.id}, owner_ids={owner.id})
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    headers = {"Authorization": f"Bearer {token}"}

    command_ref = uniq("cmd")
    body = {"payload": {"location_id": bin_a.id, "identity_id": identity_id},
            "command_ref": command_ref}

    # Fault injection: the commit happens, then the server stalls before answering
    # (FFWMS_FAULT_AFTER_COMMIT=sleep:3). The client gives up first, so the response is
    # lost deterministically rather than by racing a short timeout.
    with pytest.raises(Exception):
        _post(f"{server['base']}/v1/capabilities/CAP-INV-014",
              json_body=body, headers=headers, timeout=1.0)
    _restart(server)

    # After the restart: the session still authenticates, and the committed command is
    # recoverable by its own reference without re-executing anything.
    status, payload = _get(f"{server['base']}/v1/commands/{command_ref}",
                           headers=headers, timeout=10)
    assert status == 200, payload
    assert payload["command_ref"] == command_ref
    assert payload["status"] == "succeeded"

    # Re-submitting the same command replays instead of executing again.
    status, replay = _post(f"{server['base']}/v1/capabilities/CAP-INV-014",
                           json_body=body, headers=headers, timeout=10)
    assert status == 200, replay
    assert replay["replayed"] is True

    # A different payload under the same reference is a conflict, before and after restart.
    status, _ = _post(
        f"{server['base']}/v1/capabilities/CAP-INV-014", headers=headers,
        json_body={"payload": {"location_id": bin_a.id, "identity_id": identity_id,
                               "extra": 1}, "command_ref": command_ref}, timeout=10)
    assert status == 409

    # The business fact is unchanged: one balance row, on_hand still 7.
    session = sessionmaker(bind=create_engine(settings.database_url))()
    try:
        on_hand = session.scalar(select(StockBalance.on_hand).where(
            StockBalance.location_id == bin_a.id,
            StockBalance.identity_id == identity_id))
        assert D(on_hand) == D(7)
    finally:
        session.close()
