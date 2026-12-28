"""Fault rehearsal only for an isolated disposable p0008_install_flow Docker station."""

import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from decimal import Decimal
from time import monotonic
from threading import Event
import httpx2 as httpx


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=60).strip()


def check_site(root, prefix):
    assert re.fullmatch("ffwms-[0-9a-f]{12}", prefix)
    assert root.stat().st_mode & 0o077 == 0
    config = json.loads((root / "station.json").read_text())
    assert config["prefix"] == prefix and "desktop_db_port" not in config
    assert (root / "installed").read_text().strip() == config["image"]
    assert all((root / slot).is_file() for slot in ("installer", "reports", "opening"))
    db, web = json.loads(docker("inspect", prefix + "-postgres", prefix + "-web"))
    for item in (db, web):
        assert (
            item["Config"]["Labels"]["factoryflow.station"] == prefix
            and item["State"]["Running"]
        )
        assert list(item["NetworkSettings"]["Networks"]) == [prefix + "-network"]
    assert not db["NetworkSettings"]["Ports"].get("5432/tcp")
    assert any(
        m.get("Name") == prefix + "-data"
        and m["Destination"] == "/var/lib/postgresql/data"
        for m in db["Mounts"]
    )
    assert web["Image"] == config["image"]
    assert web["NetworkSettings"]["Ports"]["8000/tcp"] == [
        {"HostIp": "127.0.0.1", "HostPort": str(config["port"])}
    ]
    return db["Id"], web["Id"], config["port"]


def run(root, prefix):
    db, app, port = check_site(root, prefix)
    url = "http://127.0.0.1:" + str(port)
    monitor = [
        sys.executable,
        str(Path(__file__).resolve().parents[2] / "infra/site.py"),
        "monitor",
        str(root),
    ]
    with httpx.Client(base_url=url, trust_env=False, timeout=15) as client:

        def login(secret):
            res = client.post(
                "/v1/auth/login", json={"code": "reports", "password": secret}
            )
            res.raise_for_status()
            return {"Authorization": "Bearer " + res.json()["access_token"]}

        def balance(auth):
            me = client.get("/v1/auth/me", headers=auth).raise_for_status().json()
            (wh,) = me["warehouse_ids"]
            (owner,) = me["owner_ids"]
            res = client.post(
                "/v1/capabilities/CAP-WEB-003",
                headers=auth,
                json={"payload": {"warehouse_id": wh, "owner_id": owner, "limit": 20}},
            )
            result = res.raise_for_status().json()["result"]
            (row,) = result["rows"]
            assert (
                result["total"] == 1
                and Decimal(row["on_hand"]) == Decimal(row["allocatable"]) == 80
            )
            return result

        pwd = root / "reports"
        current = pwd.read_text().strip()
        first, second = login(current), login(current)
        before = balance(first)
        subprocess.run(monitor, check=True, timeout=210)
        stamp = docker("inspect", "-f", "{{.State.StartedAt}}", app)
        try:
            docker("stop", "-t", "25", db)
            assert docker("inspect", "-f", "{{.State.Status}}", db) == "exited"
            health = client.get("/health/ready")
            assert (
                health.status_code == 503 and health.json()["taskOutcome"] == "unknown"
            )
            assert health.json()["checks"]["database"] == "unavailable"
            assert subprocess.run(monitor, timeout=60).returncode == 1
            print("DB down: 503, task outcome unknown, monitor 1", flush=True)
        finally:
            docker("start", db)
        deadline = monotonic() + 90
        while True:
            res = client.get("/health/ready")
            if res.status_code == 200 and res.json()["checks"]["database"] == "ok":
                break
            assert res.status_code == 503 and monotonic() < deadline
            Event().wait(0.5)
        assert docker("inspect", "-f", "{{.State.StartedAt}}", app) == stamp
        assert balance(first) == before
        next_pwd = secrets.token_urlsafe(32)
        pending = root / "reports.pending"
        with pending.open("x") as stream:
            print(next_pwd, file=stream)
        client.post(
            "/v1/auth/password",
            headers=first,
            json={"current_password": current, "new_password": next_pwd},
        ).raise_for_status()
        pending.replace(pwd)
        for old in (first, second):
            assert client.get("/v1/auth/me", headers=old).status_code == 401
        final = login(next_pwd)
        assert balance(final) == before
        client.post("/v1/auth/logout", headers=final, json={}).raise_for_status()
        subprocess.run(monitor, check=True, timeout=210)
        print("same worker, both sessions revoked, 80 available, unchanged, monitor 0")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4 or sys.argv[3] != "--stop-disposable-db":
        raise SystemExit("仅限一次性站，检查目录、站号、停库演练许可")
    os.umask(0o077)
    run(Path(sys.argv[1]).resolve(), sys.argv[2])
