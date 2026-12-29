"""范围固定的值守进程。以实际到期票据为准，进程不保存排程副本。"""

import argparse
import json
import os
from pathlib import Path
import signal
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "cli" / "src"))
from ffwms.client import Client, Failure


def run_one(client, scope):
    ticket = client.invoke("CAP-SCH-003", scope)["result"]["data"]
    if not ticket:
        return "idle"
    ref = f"duty-{ticket['schedule_id']}-{ticket['version']}"
    try:
        receipt = client.invoke("CAP-SCH-004", dict(**scope, **ticket), ref=ref)
    except Failure as exc:
        if exc.data["status"] != "unknown":
            raise
        receipt = client.status(ref)
        if (
            receipt["capability_id"] != "CAP-SCH-004"
            or receipt["status"] != "succeeded"
        ):
            raise
    row = receipt["result"]["data"]
    if (
        row["schedule_id"] != ticket["schedule_id"]
        or row["version"] != ticket["version"] + 1
    ):
        raise Failure("MISMATCH", "回执不符", "unknown")
    outcome = row["outcome"]
    print(json.dumps(dict(command=ref, outcome=outcome, due=row["due"])), flush=True)
    return outcome


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--warehouse", type=int, required=True)
    p.add_argument("--owner", type=int, required=True)
    p.add_argument("--kind", help="replenish、cycle、risk.预警主题 或 r.报表数据集", required=True)
    p.add_argument("--once", action="store_true")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--idle", type=int, default=15)
    ns = p.parse_args()
    if not (
        0 < ns.limit <= 500 and 0 < ns.idle <= 3600 and min(ns.owner, ns.warehouse) > 0
    ):
        p.error("范围、每轮票数或轮询间隔不合法。")
    scope = dict(warehouse_id=ns.warehouse, owner_id=ns.owner, kind=ns.kind)
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    if not all(
        os.getenv(k)
        for k in (
            "FFWMS_HOME",
            "FFWMS_URL",
            "FFWMS_DUTY_USER",
            "FFWMS_DUTY_SECRET_FILE",
        )
    ):
        p.error("请配置独立连接目录、服务地址、服务账号与密钥文件。")
    file = Path(os.environ["FFWMS_DUTY_SECRET_FILE"])
    os.environ.pop("FFWMS_TOKEN", None)
    client = Client()
    client.token = None
    try:
        while not stop.is_set():
            status = 0
            try:
                if not client.token:
                    if (
                        file.is_symlink()
                        or not file.is_file()
                        or file.stat().st_uid != os.getuid()
                        or file.stat().st_mode & 0o077
                    ):
                        p.error("密钥文件须由当前账号独占。")
                    client.token = client.call(
                        "/auth/login",
                        dict(
                            code=os.environ["FFWMS_DUTY_USER"],
                            password=file.read_text().strip(),
                        ),
                    )["access_token"]
                for _ in range(ns.limit):
                    if stop.is_set():
                        break
                    result = run_one(client, scope)
                    if result == "idle":
                        break
                    if result in {"retry", "attention"}:
                        status = 9
            except Failure as exc:
                if exc.data.get("http") == 401:
                    client.token = None
                print(
                    json.dumps(
                        {
                            "error": exc.data["error"]["code"],
                            "status": exc.data["status"],
                        }
                    ),
                    file=sys.stderr,
                    flush=True,
                )
                status = 6 if exc.data["status"] == "unknown" else 7
            if ns.once:
                return status
            stop.wait(ns.idle)
    finally:
        if client.token:
            try:
                client.call("/auth/logout", {})
            except Failure:
                print("无法确认退出，请核查服务会话。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
