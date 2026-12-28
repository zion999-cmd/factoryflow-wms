"""Single-host isolated acceptance station. No implicit deletion, upgrade or role reset."""

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
from time import monotonic
from threading import Event
from urllib.request import build_opener, ProxyHandler, Request
from http.client import HTTPException

PG = "postgres@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
DB = "warehouse"
LABEL = "factoryflow.station"
accounts = ("admin", "reviewer", "approver")


def docker(*args, data=None):
    return subprocess.run(
        ["docker", *args],
        input=data,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        timeout=150,
    ).stdout.strip()


def wait_for(probe, seconds=100):
    deadline = monotonic() + seconds
    while not probe():
        if monotonic() > deadline:
            raise SystemExit("服务未就绪。请核对容器状态和诊断日志。")
        Event().wait(1)


def write(path, data):
    with path.open("x") as stream:
        stream.write(data + "\n")


def create(folder, image, port, desktop_db_port):
    if not image or not 1024 <= port <= 65535:
        raise SystemExit("指定已构建的 --image 和非特权 --port")
    from socket import socket

    with socket() as sock:
        sock.bind(("127.0.0.1", port))
    if desktop_db_port is not None:
        if not 1024 <= desktop_db_port <= 65535 or desktop_db_port == port:
            raise SystemExit("需另选桌面体验数据库回环端口")
        with socket() as sock:
            sock.bind(("127.0.0.1", desktop_db_port))
    iid = docker("image", "inspect", "--format", "{{.Id}}", image)
    docker("image", "inspect", PG, "--format", "{{.Id}}")
    folder.mkdir(mode=0o700)
    prefix = "ffwms-" + secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    write(folder / "pg", secrets.token_urlsafe(32))
    write(folder / "database_url", f"postgresql+psycopg://wms:{secret}@db:5432/{DB}")
    for key in accounts:
        write(folder / key, secrets.token_urlsafe(20))
    config = {"prefix": prefix, "image": iid, "port": port}
    if desktop_db_port:
        config["desktop_db_port"] = desktop_db_port
    write(folder / "station.json", json.dumps(config))
    return config


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation",
        choices=(
            "init",
            "start",
            "status",
            "stop",
            "backup",
            "verify",
            "resume",
            "monitor",
        ),
    )
    parser.add_argument("folder", type=Path)
    parser.add_argument("--port", type=int, default=18761)
    parser.add_argument("--image")
    parser.add_argument(
        "--desktop-db-port", type=int, help="只用于本机体验，应用进程使用本机 Ollama"
    )
    args = parser.parse_args()
    root = args.folder.resolve()
    if os.getuid() == 0 or "," in str(root) or ":" in str(root):
        parser.error("请使用普通用户及无逗号和冒号的私有路径")
    op = args.operation
    if op == "init":
        cfg = create(root, args.image, args.port, args.desktop_db_port)
    else:
        if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
            parser.error("站点文件夹应由当前用户持有，权限 0700")
        cfg = json.loads((root / "station.json").read_text())
    desktop = cfg.get("desktop_db_port")
    if desktop:
        import desktop_runtime as local
    prefix, port, image = cfg["prefix"], cfg["port"], cfg["image"]
    db, app, net, volume = [
        prefix + "-" + k for k in ("postgres", "web", "network", "data")
    ]
    label = ["--label", LABEL + "=" + prefix]
    base = f"http://127.0.0.1:{port}"

    connection_volume = prefix + "-connection"

    def prepare_connection():
        # A Docker-managed volume works without granting Desktop access to the
        # user's home. The application uid owns the mount point in the image.
        if not docker(
            "volume",
            "ls",
            "--filter",
            "name=^" + connection_volume + "$",
            "--format",
            "{{.Name}}",
        ):
            docker("volume", "create", *label, connection_volume)
        own(connection_volume, "volume")
        docker(
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "-v",
            connection_volume + ":/run/secrets",
            "--entrypoint",
            "python",
            image,
            "-c",
            """import sys, os
from pathlib import Path
os.umask(0o077)
p=Path('/run/secrets/database_url')
data=sys.stdin.read()
if not data.strip(): raise SystemExit('missing database connection')
if p.exists():
    if p.read_text()!=data or p.stat().st_mode & 0o077:
        raise SystemExit('connection volume mismatch')
else:
    with p.open('x') as out: out.write(data)
""",
            data=(root / "database_url").read_text(),
        )

    def own(name, kind="container"):
        record = json.loads(docker(kind, "inspect", name))[0]
        labels = record["Config"]["Labels"] if kind == "container" else record["Labels"]
        if (labels or {}).get(LABEL) != prefix:
            raise SystemExit("资源标识不符")
        return record

    def state(name):
        if desktop and name == app:
            return local.state(root, port)
        return own(name)["State"]["Status"]

    def ensure(name):
        if state(name) == "exited":
            docker("start", name)
        if state(name) != "running":
            raise SystemExit("服务未启动 " + name)

    def pg():
        return (
            docker(
                "exec",
                db,
                "psql",
                "-XAt",
                "-U",
                "postgres",
                "-d",
                "postgres",
                "-c",
                "select 1",
            )
            == "1"
        )

    def dbready():
        ensure(db)
        wait_for(lambda: own(db)["State"]["Health"]["Status"] == "healthy")
        if not pg():
            raise SystemExit("数据库检查失败")

    def psql(sql):
        return docker(
            "exec",
            "-i",
            db,
            "psql",
            "-XAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            "postgres",
            data=sql,
        )

    def endpoint(path, body=None, token=None):
        req = Request(
            base + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"},
        )
        if token:
            req.add_header("Authorization", "Bearer " + token)
        with build_opener(ProxyHandler({})).open(req, timeout=8) as res:
            if res.geturl() != base + path:
                raise SystemExit("地址不符")
            return json.load(res) if res.status != 204 else None

    def ready():
        try:
            return endpoint("/health/ready").get("checks", {}).get("database") == "ok"
        except (OSError, HTTPException):
            return False

    def report():
        if desktop:
            local.check_database(own(db), desktop)
            if state(app) != "running":
                raise SystemExit("本机站未运行")
            wait_for(ready)
            print(base + "/app", "本机独立站就绪")
            return
        if state(app) != "running":
            raise SystemExit("请先启动站点")
        meta = own(app)
        expected = [{"HostIp": "127.0.0.1", "HostPort": str(port)}]
        if (
            meta["Image"] != image
            or meta["NetworkSettings"]["Ports"].get("8000/tcp") != expected
        ):
            raise SystemExit("运行镜像或端口绑定不符")
        wait_for(ready)
        print(base + "/app", app, db, "就绪")

    if op in {"init", "resume"}:
        if (root / "installed").exists():
            raise SystemExit("已经安装，请使用 start")
        if op == "init":
            docker("network", "create", *label, net)
            docker("volume", "create", *label, volume)
        own(net, "network")
        own(volume, "volume")
        missing = not docker(
            "container",
            "ls",
            "-a",
            "--filter",
            "name=^/" + db + "$",
            "--format",
            "{{.ID}}",
        )
        if missing:
            if op == "resume":
                if (root / "migrated").exists() or docker(
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "--read-only",
                    "-v",
                    volume + ":/probe:ro",
                    "--entrypoint",
                    "ls",
                    PG,
                    "-A",
                    "/probe",
                ):
                    raise SystemExit("卷已有数据，禁止重新初始化")
            docker(
                "create",
                "--name",
                db,
                *label,
                "--network",
                net,
                *(["-p", f"127.0.0.1:{desktop}:5432"] if desktop else []),
                "--network-alias",
                "db",
                "-v",
                volume + ":/var/lib/postgresql/data",
                "-e",
                "POSTGRES_PASSWORD_FILE=/ff_pg",
                "--health-cmd",
                "pg_isready -h 127.0.0.1 -U postgres",
                "--health-interval",
                "3s",
                "--health-timeout",
                "3s",
                "--health-retries",
                "12",
                PG,
            )
        if state(db) == "created" and own(db)["Image"] == docker(
            "image", "inspect", PG, "--format", "{{.Id}}"
        ):
            docker("cp", str(root / "pg"), db + ":/ff_pg")
            docker("start", db)
        dbready()
        if not psql("SELECT 1 FROM pg_roles WHERE rolname='wms';"):
            password = (
                (root / "database_url").read_text().split("wms:", 1)[1].split("@")[0]
            )
            import re

            if not re.fullmatch("[a-zA-Z0-9_-]{40,50}", password):
                raise SystemExit("凭证不符")
            psql(
                f"CREATE ROLE wms LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '{password}';"
            )
        if not psql("SELECT 1 FROM pg_database WHERE datname='warehouse';"):
            psql("CREATE DATABASE warehouse OWNER wms;")
        if not desktop:
            prepare_connection()
        runtime = [
            *label,
            "--network",
            net,
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=128m",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "-e",
            "FFWMS_SITE_DATABASE=" + DB,
            "-v",
            connection_volume + ":/run/secrets:ro",
        ]

        def setup(operation, *args):
            if desktop:
                check = local.run(root, cfg, own(db), operation, *args)
                if check:
                    raise SystemExit(check)
            else:
                payload = None
                if operation == "accounts":
                    payload = json.dumps(
                        {slot: (root / slot).read_text().strip() for slot in accounts}
                    )
                docker(
                    "run",
                    "--rm",
                    *runtime,
                    *(["-i"] if payload else []),
                    "-e",
                    "LOGNAME=site-install",
                    image,
                    operation,
                    *(["--private-stdin"] if payload else []),
                    *args,
                    data=payload,
                )

        if not (root / "migrated").exists():
            setup("install")
            write(root / "migrated", image)
        setup("accounts", "--operator", "site-install")
        if not desktop:
            docker(
                "run",
                "-d",
                *runtime,
                "--name",
                app,
                "-p",
                f"127.0.0.1:{port}:8000",
                image,
            )
        write(root / "installed", image)
        if desktop:
            local.start(root, cfg, own(db))
        report()
    elif op == "monitor":
        if state(db) != "running" or state(app) != "running":
            raise SystemExit("服务或数据库未运行，请先核实停机原因")
        report()
        if desktop:
            raise SystemExit(local.run(root, cfg, own(db), "monitor"))
        cmd = ["docker", "exec", app, "python", "/srv/launch.py", "monitor"]
        result = subprocess.run(cmd, timeout=180)
        raise SystemExit(result.returncode)
    elif op == "start":
        dbready()
        if desktop:
            local.start(root, cfg, own(db))
        else:
            ensure(app)
        report()
    elif op == "stop":
        for name in (app, db):
            if state(name) == "running":
                if desktop and name == app:
                    local.stop(root, port)
                else:
                    docker("stop", "-t", "30", name)
        print("已停止，保留数据与容器")
    elif op == "backup":
        if state(app) != "exited":
            raise SystemExit("请先停站并核对无其他写入")
        dbready()
        path = root / ("warehouse-" + secrets.token_hex(6) + ".dump")
        with path.open("xb") as f:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    db,
                    "pg_dump",
                    "-U",
                    "postgres",
                    "-Fc",
                    "--no-owner",
                    "--no-acl",
                    DB,
                ],
                stdout=f,
                check=True,
                timeout=900,
            )
        print(path)
    else:
        print(db, state(db), app, state(app))
        report()
        if op == "verify":
            for code, permission in zip(
                accounts, ("admin.identity", "admin.authorize", "approval.decide")
            ):
                token = endpoint(
                    "/v1/auth/login",
                    {"code": code, "password": (root / code).read_text().strip()},
                )["access_token"]
                try:
                    me = endpoint("/v1/auth/me", token=token)
                    if (
                        me["principal_id"] != code
                        or permission not in me["permissions"]
                        or "outbound.ship" in me["permissions"]
                    ):
                        raise SystemExit("岗位核对失败")
                    print(code, permission, "通过")
                finally:
                    endpoint("/v1/auth/logout", {}, token)


if __name__ == "__main__":
    main()
