"""Single-purpose entrypoint for the release image. No implicit schema or account updates."""

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.request import build_opener, ProxyHandler


def main(secrets_dir=Path("/run/secrets")):
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "operation",
        choices=(
            "serve",
            "check",
            "install",
            "upgrade",
            "preview",
            "accounts",
            "duty",
            "monitor",
        ),
    )
    args, rest = parser.parse_known_args()
    op = args.operation
    if op == "check":
        with build_opener(ProxyHandler({})).open(
            "http://127.0.0.1:8000/health/ready", timeout=3
        ) as res:
            if json.load(res)["checks"]["database"] != "ok":
                raise SystemExit("数据库未就绪")
        return
    os.environ.update(FFWMS_AUTH="database", FFWMS_ENVIRONMENT="production")
    if op == "duty":
        os.execv(
            sys.executable, [sys.executable, "../tools/wms-ops/duty_worker.py", *rest]
        )
    from sqlalchemy import create_engine, text, inspect
    from sqlalchemy.engine import make_url
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    file = secrets_dir / "database_url"
    url = file.read_text().strip()
    target = make_url(url)
    name = os.environ.get("FFWMS_SITE_DATABASE", "")
    if (
        not name
        or name in {"factoryflow_trial", "postgres", "template0", "template1"}
        or name != target.database
        or not target.host
        or target.query.get("dbname")
        or target.drivername != "postgresql+psycopg"
    ):
        parser.error("请核对目标实例及独立站点库名")
    os.environ["FFWMS_DATABASE_URL"] = url
    head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    engine = create_engine(url, connect_args={"connect_timeout": 8})
    with engine.connect() as con:
        actual = con.scalar(text("select current_database()"))
        tables = set(inspect(con).get_table_names(schema="public"))
        version = (
            con.execute(
                text("select version_num from public.alembic_version")
            ).scalar_one()
            if "alembic_version" in tables
            else None
        )
        if actual != name or con.scalar(text("select current_schema()")) != "public":
            parser.error("数据库或默认模式不匹配")
    engine.dispose()
    if op in ("install", "upgrade"):
        if op == "install" and (tables or rest):
            parser.error("安装仅限空库")
        if op == "upgrade" and (not version or rest != [version] or version == head):
            parser.error("升级需提供当前单一迁移号且存在待升级版本")
        os.execv(sys.executable, [sys.executable, "-m", "alembic", "upgrade", head])
    if version != head:
        parser.error("迁移版本不符，请先备份并单独安装或升级")
    if op in ("preview", "accounts"):
        if op == "accounts":
            slots = ("admin", "reviewer", "approver")
            incoming = {}
            if rest[:1] == ["--private-stdin"]:
                rest = rest[1:]
                incoming = json.load(sys.stdin)
                if (
                    not isinstance(incoming, dict)
                    or set(incoming) != set(slots)
                    or not all(
                        isinstance(value, str) and value.strip()
                        for value in incoming.values()
                    )
                ):
                    parser.error("独立岗位凭据不完整")
            for slot in slots:
                secret = secrets_dir / slot
                if incoming or secret.is_file():
                    key = (
                        "FFWMS_BOOTSTRAP_"
                        + ("" if slot == "admin" else slot.upper() + "_")
                        + "PASSWORD"
                    )
                    os.environ[key] = (
                        incoming[slot]
                        if incoming
                        else secret.read_text().rstrip("\r\n")
                    )
        os.execv(
            sys.executable,
            [
                sys.executable,
                "../tools/wms-ops/system_init.py",
                *(["--preview"] if op == "preview" else []),
                *rest,
            ],
        )
    if rest:
        parser.error("未知启动选项")
    if op == "monitor":
        from factoryflow.services.inventory_service import invariant_violations
        from sqlalchemy.orm import Session

        with Session(engine) as db:
            db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            db.execute(text("SET LOCAL statement_timeout='90s'"))
            metrics = dict(
                db.execute(
                    text("""
                SELECT
                (SELECT count(*) FROM duty_schedule WHERE state='attention') AS handover,
                (SELECT count(*) FROM duty_schedule WHERE state IN ('active','retry')
                 AND due_at < now()-interval '5 minutes') AS overdue,
                (SELECT count(*) FROM integration_inbox WHERE state IN ('failed','disputed')) AS exceptions,
                (SELECT count(*) FROM integration_inbox WHERE state IN ('waiting','received')
                 AND received_at < now()-interval '15 minutes') AS pending,
                (SELECT count(*) FROM integration_outbox WHERE delivered_at IS NULL
                 AND created_at < now()-interval '15 minutes') AS unconfirmed
                """)
                )
                .mappings()
                .one()
            )
            metrics["violations"] = len(invariant_violations(db))
            print(json.dumps({"schema": version, "metrics": metrics}, sort_keys=True))
            if any(metrics.values()):
                raise SystemExit(2)
        return
    os.execv(
        sys.executable,
        [
            sys.executable,
            "-m",
            "uvicorn",
            "factoryflow.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--no-access-log",
            "--no-proxy-headers",
        ],
    )


if __name__ == "__main__":
    main()
