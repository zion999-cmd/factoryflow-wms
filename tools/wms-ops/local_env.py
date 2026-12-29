"""One persistent, machine-local DEV/TEST pair. Never adopt an existing cluster."""

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess as sp
import sys
import time

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[2]
BACK = ROOT / "backend"
STATE = Path.home() / ".local/share/factoryflow-wms"
CONFIG = STATE / "instance.json"
NAME = "factoryflow-local"
PORT = 55680
HOST = "127.0.0.1"
DEV = "factoryflow_dev"
TEST = "factoryflow_test"


def check(ok, reason):
    if not ok:
        raise SystemExit(reason)


def docker(*args):
    return sp.check_output(["docker", *args], text=True).strip()


def config(init):
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    check(
        STATE.stat().st_uid == os.getuid() and not STATE.stat().st_mode & 0o077,
        "本机配置目录须本人持有且仅本人可读写",
    )
    if not CONFIG.exists():
        check(init, "请先执行 ./wms init")
        check(
            not docker("ps", "-a", "-q", "--filter", f"name=^/{NAME}$")
            and NAME not in docker("volume", "ls", "-q").splitlines(),
            "发现未登记的同名容器或卷，须先核实归属",
        )
        data = {
            key: secrets.token_hex(20)
            for key in ("dev", "test", "admin", "approver", "reviewer", "instance")
        }
        with CONFIG.open("x") as f:
            json.dump(data, f)
    check(not CONFIG.stat().st_mode & 0o077, "实例配置文件权限应为 600")
    return json.loads(CONFIG.read_text())


def instance(cfg, init=False):
    instance_id = cfg["instance"]
    label = "factoryflow.instance"
    volume = docker("volume", "ls", "-q").splitlines()
    if NAME not in volume:
        check(init and not cfg.get("ready"), "原数据卷缺失，请检查 Docker 上下文和备份")
        docker("volume", "create", "--label", f"{label}={instance_id}", NAME)
    info = json.loads(docker("volume", "inspect", NAME))[0]
    check((info.get("Labels") or {}).get(label) == instance_id, "实例卷不匹配")
    if not docker("ps", "-aq", "--filter", f"name=^/{NAME}$"):
        check(init, "容器不存在，核对本机数据卷后执行 init")
        sp.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                NAME,
                "--label",
                f"{label}={instance_id}",
                "--shm-size=512m",
                "-p",
                f"{HOST}:{PORT}:5432",
                "-v",
                f"{NAME}:/var/lib/postgresql/data",
                "-e",
                "POSTGRES_PASSWORD",
                "postgres:16",
                "-c",
                f"cluster_name={instance_id}",
            ],
            env=dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(32)),
            check=True,
        )
    meta = json.loads(docker("inspect", NAME))[0]
    check(
        meta["Config"]["Labels"].get(label) == instance_id
        and any(
            m.get("Name") == NAME and m["Destination"] == "/var/lib/postgresql/data"
            for m in meta["Mounts"]
        ),
        "实例身份不匹配",
    )
    if not meta["State"]["Running"]:
        check(init, "实例未运行，请执行 ./wms init")
        docker("start", NAME)
    check(docker("port", NAME, "5432/tcp") == f"{HOST}:{PORT}", "实例端口不匹配")
    deadline = time.monotonic() + 45
    while sp.call(
        ["docker", "exec", NAME, "pg_isready", "-q", "-h", HOST, "-U", "postgres"]
    ):
        check(time.monotonic() < deadline, "PostgreSQL 尚未就绪，请检查容器日志")
        time.sleep(0.4)
    check(sql("show cluster_name") == instance_id, "实例未通过身份检查")


def sql(statement):
    return sp.check_output(
        [
            "docker",
            "exec",
            "-i",
            NAME,
            "psql",
            "-XAtq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            "postgres",
        ],
        input=statement,
        text=True,
    ).strip()


def provision(cfg):
    for role, db in (("dev", DEV), ("test", TEST)):
        user = "ff_" + role
        if not sql(f"SELECT 1 FROM pg_roles WHERE rolname='{user}'"):
            sql(
                f"CREATE ROLE {user} LOGIN {'CREATEDB' if role == 'test' else ''} "
                f"PASSWORD '{cfg[role]}'"
            )
        if not sql(f"SELECT 1 FROM pg_database WHERE datname='{db}'"):
            sql(f"CREATE DATABASE {db} OWNER {user}")
        check(
            sql(f"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname='{db}'")
            == user,
            "数据库属主不符",
        )
        sql(f"REVOKE CONNECT ON DATABASE {db} FROM PUBLIC")
    cfg["ready"] = True
    tmp = STATE / "installed.tmp"
    tmp.write_text(json.dumps(cfg))
    tmp.replace(CONFIG)


def target(cfg, test):
    key, db = ("test", TEST) if test else ("dev", DEV)
    url = f"postgresql+psycopg://ff_{key}:{cfg[key]}@{HOST}:{PORT}/{db}"
    engine = create_engine(url)
    try:
        with engine.connect() as c:
            real = c.execute(
                text("""SELECT current_setting('cluster_name'), current_database(),
              current_user, pg_get_userbyid(datdba), has_database_privilege(current_user,:other,'CONNECT')
              FROM pg_database WHERE datname=current_database()"""),
                {"other": DEV if test else TEST},
            ).one()
            check(
                tuple(real) == (cfg["instance"], db, "ff_" + key, "ff_" + key, False),
                "身份或跨库权限检查失败",
            )
    finally:
        engine.dispose()
    return url


def run(args, env, cwd=ROOT):
    rc = sp.call(args, cwd=cwd, env=env)
    if rc:
        raise SystemExit(rc if rc > 0 else 128 - rc)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "init",
            "status",
            "migrate",
            "dev",
            "vite",
            "test",
            "ci",
            "browser",
            "clients",
            "web-check",
            "build",
            "credentials",
            "showcase",
            "stop",
            "backup",
        ),
    )
    parser.add_argument("args", nargs=argparse.REMAINDER)
    p = parser.parse_args()
    act = p.action
    use_local_model=act in ("dev","browser") and p.args[:1]==["--local-model"]
    if use_local_model:
        p.args.pop(0)
    check(not p.args or act in ("test", "browser"), "不支持额外参数")
    cfg = config(act == "init")
    if act == "credentials":
        check((STATE / "accounts-installed").exists(), "请先 ./wms init")
        check(sys.stdout.isatty(), "仅允许本人在交互终端查看初始口令")
        for key in ("admin", "approver", "reviewer"):
            print(key, cfg[key])
        from local_showcase import show
        show()
        return
    if act == "stop":
        import signal
        marker = STATE / "dev.pid"
        check(marker.is_file(), "本机没有登记的 DEV 进程")
        pid = int(marker.read_text())
        check(pid > 1, "DEV 进程登记无效")
        def owns_listener():
            found = sp.run(["lsof", "-a", "-nP", "-p", str(pid), "-iTCP@127.0.0.1:18800", "-sTCP:LISTEN", "-t"],
                           capture_output=True, text=True)
            return found.returncode == 0 and found.stdout.strip() == str(pid)
        check(owns_listener(), "登记进程未监听 DEV 端口，未发送信号")
        # Match the directory itself. lsof -Fn can escape non-ASCII path bytes.
        cwd = sp.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-t", "--", str(BACK.resolve())],
                     capture_output=True, text=True)
        command = sp.check_output(["ps", "-p", str(pid), "-o", "command="], text=True)
        check(cwd.returncode == 0 and cwd.stdout.strip() == str(pid) and command.strip().endswith(
            "-m uvicorn factoryflow.main:create_app --factory --host 127.0.0.1 --port 18800"
        ), "进程不属于当前工作树的 DEV")
        os.kill(pid, signal.SIGTERM)
        print("已请求本工作树 DEV 正常退出，不停止数据库。请用 ./wms status 确认。")
        return
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FFWMS_", "PG"))}
    if use_local_model:
        # Only this workstation's explicitly selected offline model. Never inherit cloud credentials.
        env.update(FFWMS_AI_PROTOCOL="ollama",FFWMS_AI_ENDPOINT="http://127.0.0.1:11434/api/chat",
                   FFWMS_AI_MODEL="qwen3.5:0.8b")
    env["PYTHONPATH"] = os.pathsep.join(
        str(ROOT / d) for d in ("backend/src", "backend/tests", "cli/src")
    )
    if act in ("web-check", "build"):
        return run(["make", "web-check" if act == "web-check" else "web-build"], env)
    if act == "vite":
        env["FFWMS_API"] = "http://127.0.0.1:18800"
        return run(
            [
                "npm",
                "run",
                "dev",
                "--",
                "--host",
                HOST,
                "--port",
                "15173",
                "--strictPort",
            ],
            env,
            ROOT / "web",
        )
    instance(cfg, act == "init")
    first = not cfg.get("ready")
    if first:
        check(act == "init", "尚未安装")
        provision(cfg)
    test = act in ("test", "browser", "clients", "ci")
    url = target(cfg, test)
    env.update(
        FFWMS_DATABASE_URL=url,
        FFWMS_AUTH="database",
        FFWMS_LOCAL_INSTANCE=cfg["instance"],
    )
    if test:
        env["FFWMS_TEST_DATABASE_URL"] = url
        if act == "ci":
            return run(["make", "ci"], env)
        if act == "test":
            return run([sys.executable, "-m", "pytest", *p.args], env, BACK)

        env.update(
            FFWMS_E2E_DB=TEST,
            FFWMS_E2E_CONTAINER=NAME,
            FFWMS_PGUSER="ff_test",
            FFWMS_E2E_DATABASE_URL=url,
            FFWMS_E2E_PORT="18801",
            FFWMS_BOOTSTRAP_PASSWORD=secrets.token_hex(16),
            FFWMS_EVIDENCE="p0009/run",
        )
        env["FFWMS_E2E_PASSWORD"] = env["FFWMS_BOOTSTRAP_PASSWORD"]
        if act == "clients":
            python = ROOT / "cli/.venv/bin/python"
            check(python.exists(), "请先安装 cli/.venv 和 cli[mcp]")
            env.update(FFWMS_PLANT_PYTHON=str(python),
                       FFWMS_CLI_TEST_URL="http://127.0.0.1:18605",
                       FFWMS_CLI_TEST_PASSWORD=env["FFWMS_BOOTSTRAP_PASSWORD"])
            return run_suite(env, cfg, url, [sys.executable, "backend/tests/p0008_client.py"])
        if p.args[:1] == ["--build"]:
            # Never overwrite assets served to an already running DEV session.
            from tempfile import TemporaryDirectory

            with TemporaryDirectory(prefix="ffwms-web-") as dist:
                run(["npm", "run", "build", "--", "--outDir", dist], env, ROOT / "web")
                env.update(FFWMS_E2E_ISOLATED="1", FFWMS_WEB_DIST=dist)
                run_suite(env, cfg, url, ["npm", "run", "e2e", "--", *p.args[1:]], ROOT / "web")
            return
        run_suite(env, cfg, url, ["npm", "run", "e2e", "--", *p.args], ROOT / "web")
        return
    if act == "status":
        import urllib.request
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                "http://127.0.0.1:18800/health/ready", timeout=3
            ) as page:
                print("本机 18800 就绪检查", page.status)
        except OSError:
            print("本机 18800 暂未就绪")
    if act in ("init", "status", "migrate"):
        target(cfg, True)
        if act in ("init", "migrate"):
            if act == "init" and not first and (STATE / "accounts-installed").exists():
                print("已安装，保留原数据库。升级请停服后执行 ./wms migrate")
            elif not first and sql(
                "SELECT 1 FROM pg_stat_activity WHERE datname='factoryflow_dev'"
            ):
                raise SystemExit("升级前请停止 DEV 服务")
            else:
                if not first:
                    backup()
                run(["make", "migrate"], env)
                if not (STATE / "accounts-installed").exists():
                    setup = dict(
                        env,
                        FFWMS_BOOTSTRAP_PASSWORD=cfg["admin"],
                        FFWMS_BOOTSTRAP_APPROVER_PASSWORD=cfg["approver"],
                        FFWMS_BOOTSTRAP_REVIEWER_PASSWORD=cfg["reviewer"],
                    )
                    run(
                        [
                            sys.executable,
                            "tools/wms-ops/system_init.py",
                            "--operator",
                            "local-install",
                        ],
                        setup,
                    )
                    (STATE / "accounts-installed").touch()
        print(f"{NAME} {HOST}:{PORT} 数据库 | 属主 | 连接 | 等待锁")
        print(
            sql("""SELECT d.datname,pg_get_userbyid(datdba),numbackends,
              (SELECT count(*) FROM pg_stat_activity a WHERE a.datid=d.datid AND wait_event_type='Lock')
              FROM pg_stat_database d JOIN pg_database b ON b.oid=d.datid
              WHERE d.datname LIKE 'factoryflow_%' ORDER BY 1""")
        )
        return
    if act == "backup":
        return backup()
    if act == "showcase":
        from local_showcase import start
        check(not sql("SELECT 1 FROM pg_stat_activity WHERE datname='factoryflow_dev'"),"请先停止 DEV")
        return start(cfg, False)
    if act == "dev":
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from alembic.runtime.migration import MigrationContext

        config_file = Config(str(BACK / "alembic.ini"))
        config_file.set_main_option("script_location", str(BACK / "alembic"))
        head = ScriptDirectory.from_config(config_file).get_current_head()
        with create_engine(url).connect() as conn:
            check(
                head
                and MigrationContext.configure(conn).get_current_revision() == head,
                "程序与 DEV 迁移不一致，请核对版本后按运维说明升级",
            )

        check((ROOT / "web/dist/index.html").exists(), "请先 ./wms build")
        env["FFWMS_WEB_DIST"] = str(ROOT / "web/dist")
        import socket
        with socket.socket() as sock:
            sock.bind((HOST, 18800))
        (STATE / "dev.pid").write_text(str(os.getpid()))
        os.chdir(BACK)
        os.execve(
            sys.executable,
            [
                sys.executable,
                "-m",
                "uvicorn",
                "factoryflow.main:create_app",
                "--factory",
                "--host",
                HOST,
                "--port",
                "18800",
            ],
            env,
        )


def run_suite(env, cfg, url, command, cwd=ROOT):
    from factoryflow.testing import exclusive_test_database

    os.environ["FFWMS_LOCAL_INSTANCE"] = cfg["instance"]
    with exclusive_test_database(url, reset=True):
        run(["make", "migrate"], env)
        run([sys.executable, "web/e2e/accounts.py"], env)
        run(command, env, cwd)


def backup():
    path = STATE / (DEV + "-" + time.strftime("%Y%m%d-%H%M%S") + ".dump")
    partial = path.with_suffix(".partial")
    with partial.open("xb") as f:
        sp.run(
            ["docker", "exec", NAME, "pg_dump", "-U", "ff_dev", "-Fc", DEV],
            stdout=f,
            check=True,
        )
    with partial.open("rb") as f:
        sp.run(
            ["docker", "exec", "-i", NAME, "pg_restore", "-l"],
            stdin=f,
            stdout=sp.DEVNULL,
            check=True,
        )
    partial.rename(path)
    print("DEV 备份目录可读", path)


if __name__ == "__main__":
    main()
