"""Three P0009 handovers using scoped, disposable PostgreSQL restore exercises."""

import os
import subprocess as sp
import sys
import tempfile
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from local_env import ROOT, NAME, check, config, instance, run
from local_profile import scratch

BACK = ROOT / "backend"


def fingerprint(url):
    """Compare public-table contents independent of physical row ordering."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            check(
                conn.scalar(text("select version_num from alembic_version")) == "0083",
                "迁移版本不符",
            )
            tables = conn.scalars(
                text(
                    "select tablename from pg_tables where schemaname='public' order by tablename"
                )
            ).all()

            def rows(name):
                quoted = conn.dialect.identifier_preparer.quote(name)
                return conn.execute(
                    text(f"""select count(*),md5(string_agg(body,',' order by body))
                     from (select to_jsonb(t)::text as body from public.{quoted} t) q""")
                ).one()

            return {name: rows(name) for name in tables}
    finally:
        engine.dispose()


def pg(url, op, stream, restore=False):
    target = make_url(url)
    check(
        target.username == "ff_test"
        and target.database.startswith("factoryflow_test_v1_plant"),
        "仅可针对专用演练库",
    )
    args = [
        "docker",
        "exec",
        "-i",
        NAME,
        op,
        "-U",
        target.username,
        "-d",
        target.database,
        "--no-owner",
        "--no-privileges",
    ]
    if restore:
        sp.run(
            [*args, "--single-transaction", "--exit-on-error"], stdin=stream, check=True
        )
    else:
        sp.run([*args, "-Fc"], stdout=stream, check=True)


def drill(cfg, plant):
    check(plant in ("process", "discrete", "distribution"), "未知工厂")
    with (
        tempfile.TemporaryDirectory(prefix="factoryflow-shift-") as folder,
        scratch(cfg) as source,
    ):
        print("工厂", plant, flush=True)
        env = {
            k: v for k, v in os.environ.items() if not k.startswith(("PG", "FFWMS_"))
        }
        env.update(
            FFWMS_LOCAL_INSTANCE=cfg["instance"],
            FFWMS_DATABASE_URL=source,
            FFWMS_TEST_DATABASE_URL=source,
            FFWMS_AUTH="database",
            FFWMS_TEST_PLANT=plant,
            FFWMS_HANDOVER=str(Path(folder) / "handover.json"),
            FFWMS_AI_ENDPOINT="http://127.0.0.1:11434/api/chat",
            FFWMS_AI_PROTOCOL="ollama",
            FFWMS_AI_MODEL="qwen3.5:0.8b",
            PYTHONPATH=os.pathsep.join(
                str(ROOT / d) for d in ("backend/src", "backend/tests", "cli/src")
            ),
        )
        run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-vs",
                "--tb=short",
                "tests/p0009_plant.py",
            ],
            env,
            BACK,
        )
        old = fingerprint(source)
        with tempfile.TemporaryFile() as archive, scratch(cfg) as target:
            pg(source, "pg_dump", archive)
            archive.seek(0)
            pg(target, "pg_restore", archive, True)
            new = fingerprint(target)
            diff = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
            check(not diff, "备份前后差异表 " + str(sorted(diff)))
            print(
                "恢复一致",
                len(old),
                "表",
                sum(n for n, d in old.values()),
                "行",
                flush=True,
            )
            env.update(FFWMS_DATABASE_URL=target, FFWMS_TEST_DATABASE_URL=target)
            run([sys.executable, "tests/p0009_plant.py"], env, BACK)


if __name__ == "__main__":
    os.umask(0o077)
    cfg = config(False)
    instance(cfg)
    for plant in sys.argv[1:] or ["process", "discrete", "distribution"]:
        drill(cfg, plant)
