"""Optional single-user Mac/Linux localhost pilot. Separate from the container deployment."""

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from threading import Event
from time import monotonic

HERE = Path(__file__).resolve()
REPO = HERE.parents[1]


def check_database(record, db_port):
    expected = [{"HostIp": "127.0.0.1", "HostPort": str(db_port)}]
    if record["NetworkSettings"]["Ports"].get("5432/tcp") != expected:
        raise SystemExit("数据库回环地址不符")


def state(root, port):
    p = root / "app.pid"
    if not p.exists():
        return "exited"
    pid = int(p.read_text())
    if pid <= 1:
        raise SystemExit("无效的站点进程标识")
    line = subprocess.run(
        ["ps", "-ww", "-p", str(pid), "-o", "command="],
        capture_output=True,
        text=True,
        env=dict(
            os.environ, LC_ALL="en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
        ),
    )
    if line.returncode == 1 and not line.stdout.strip():
        return "exited"
    line.check_returncode()
    if not line.stdout.rstrip().endswith(f" {HERE} {root} {port}"):
        raise SystemExit("进程身份不符，停止操作。请核查旧站 PID 与当前进程")
    return "running"


def stop(root, port):
    pid = int((root / "app.pid").read_text())
    if state(root, port) == "running":
        os.kill(pid, signal.SIGTERM)
        deadline = monotonic() + 40
        while state(root, port) == "running":
            if monotonic() > deadline:
                raise SystemExit("应用未结束，保留数据库运行")
            Event().wait(0.3)


def start(root, cfg, record):
    check_database(record, cfg["desktop_db_port"])
    port = cfg["port"]
    if state(root, port) == "running":
        return
    if (root / "installed").read_text().strip() != cfg["image"]:
        raise SystemExit("请先完成独立安装")
    python = REPO / "backend/.venv/bin/python"
    if (
        not (REPO / "web/dist/index.html").is_file()
        or not python.exists()
        or (root / ".env").exists()
    ):
        raise SystemExit("请核对独立应用包、虚拟环境及站点目录")
    with socket.socket() as sock, (root / "service.log").open("ab") as log:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen()
        proc = subprocess.Popen(
            [str(python), str(HERE), str(root), str(port)],
            cwd=root,
            env=dict(
                HOME=os.environ["HOME"],
                PATH=os.defpath,
                PYTHONDONTWRITEBYTECODE="1",
                PYTHONPATH=str(REPO / "backend/src")
                + os.pathsep
                + str(REPO / "cli/src"),
                PILOT_FD=str(sock.fileno()),
            ),
            pass_fds=(sock.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        (root / "app.pid").write_text(str(proc.pid))


def connection(root, cfg):
    from sqlalchemy.engine import make_url

    url = make_url((root / "database_url").read_text().strip())
    if (url.host, url.database, url.username, url.port, url.drivername) != (
        "db",
        "warehouse",
        "wms",
        5432,
        "postgresql+psycopg",
    ) or url.query:
        raise SystemExit("独立库标识不符")
    url = url.set(host="127.0.0.1", port=cfg["desktop_db_port"])
    return url


def run(root, cfg, record, operation, *args):
    from tempfile import TemporaryDirectory

    check_database(record, cfg["desktop_db_port"])
    with TemporaryDirectory(dir=root) as temp:
        path = Path(temp)
        source = (root / "database_url").read_text().strip()
        if not source.endswith("@db:5432/warehouse"):
            raise SystemExit("独立库标识不符")
        (path / "database_url").write_text(
            source.removesuffix("@db:5432/warehouse")
            + f"@127.0.0.1:{cfg['desktop_db_port']}/warehouse"
        )
        if operation == "accounts":
            for slot in ("admin", "approver", "reviewer"):
                (path / slot).write_bytes((root / slot).read_bytes())
        env = dict(
            PATH=os.defpath,
            HOME=os.environ["HOME"],
            FFWMS_SITE_DATABASE="warehouse",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONPATH=os.pathsep.join(
                str(p) for p in (REPO / "infra", REPO / "backend/src", REPO / "cli/src")
            ),
        )
        if (REPO / "backend/.env").exists():
            raise SystemExit("本机专包不应混入开发 .env")
        return subprocess.run(
            [
                str(REPO / "backend/.venv/bin/python"),
                "-c",
                "import sys, launch; from pathlib import Path; launch.main(Path(sys.argv.pop(1)))",
                temp,
                operation,
                *args,
            ],
            cwd=REPO / "backend",
            env=env,
            timeout=300,
        ).returncode


def serve():
    from sqlalchemy import create_engine, text
    from alembic.script import ScriptDirectory
    import uvicorn

    root = Path(sys.argv[1])
    cfg = json.loads((root / "station.json").read_text())
    sock = socket.socket(fileno=int(os.environ.pop("PILOT_FD")))
    if (
        sock.getsockname() != ("127.0.0.1", cfg["port"])
        or int(sys.argv[2]) != cfg["port"]
    ):
        raise SystemExit("站点监听地址不符")
    url = connection(root, cfg)
    engine = create_engine(url, connect_args={"connect_timeout": 8})
    head = ScriptDirectory(str(REPO / "backend/alembic")).get_current_head()
    with engine.connect() as c:
        if tuple(
            c.execute(
                text(
                    "select current_database(), current_user,current_schema(),version_num from public.alembic_version"
                )
            ).one()
        ) != ("warehouse", "wms", "public", head):
            raise SystemExit("应用包与数据库不匹配")
    engine.dispose()
    os.environ.update(
        FFWMS_ENVIRONMENT="production",
        FFWMS_AUTH="database",
        FFWMS_DATABASE_URL=url.render_as_string(hide_password=False),
        FFWMS_WEB_DIST=str(REPO / "web/dist"),
        FFWMS_AI_PROTOCOL="ollama",
        FFWMS_AI_ENDPOINT="http://127.0.0.1:11434/api/chat",
        FFWMS_AI_MODEL="qwen3.5:0.8b",
    )
    uvicorn.run(
        "factoryflow.main:app", fd=sock.fileno(), access_log=False, proxy_headers=False
    )


if __name__ == "__main__":
    serve()
