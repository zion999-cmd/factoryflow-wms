"""Exercise a committed WMS version on a disposable database of the local instance."""

from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import subprocess as sp
import sys
import tempfile

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from local_env import ROOT, check, config, instance, run, target


@contextmanager
def scratch(cfg):
    base = make_url(target(cfg, True))
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    name = "factoryflow_test_v1_plantvolume" + secrets.token_hex(8)
    print("临时验证库", name, flush=True)
    with admin.connect() as c:
        c.exec_driver_sql(f'CREATE DATABASE "{name}"')
        oid = c.scalar(
            text("select oid from pg_database where datname=:db"), {"db": name}
        )
        try:
            yield base.set(database=name).render_as_string(hide_password=False)
        finally:
            check(
                c.scalar(
                    text("select oid from pg_database where datname=:db"), {"db": name}
                )
                == oid,
                "临时数据库身份发生变化",
            )
            c.exec_driver_sql(f'DROP DATABASE "{name}"')
            check(
                not c.scalar(
                    text("""select exists(select from pg_database where oid=:id)
                or exists(select from pg_stat_activity where datid=:id)
                or exists(select from pg_locks where database=:id)"""),
                    {"id": oid},
                ),
                "请检查临时验证库残留",
            )
            print("已核实临时库、连接和锁均已回收", flush=True)
    admin.dispose()


def profile(revision):
    os.umask(0o077)
    cfg = config(False)
    instance(cfg)
    sha = sp.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"],
        cwd=ROOT,
        text=True,
    ).strip()
    print("性能对照", sha, flush=True)
    with tempfile.TemporaryDirectory(prefix="ff-profile-") as name, scratch(cfg) as url:
        folder = Path(name)
        with tempfile.TemporaryFile() as f:
            sp.run(
                ["git", "archive", sha, "backend", "cli", "docs", "tools"],
                stdout=f,
                cwd=ROOT,
                check=True,
            )
            f.seek(0)
            sp.run(["tar", "-xf", "-"], cwd=folder, stdin=f, check=True)
        backend = folder / "backend"
        env = {
            k: v for k, v in os.environ.items() if not k.startswith(("PG", "FFWMS_"))
        }
        env.update(
            FFWMS_DATABASE_URL=url,
            FFWMS_TEST_DATABASE_URL=url,
            FFWMS_LOCAL_INSTANCE=cfg["instance"],
            FFWMS_SAMPLE=name,
            FFWMS_REHEARSAL=name,
            PYTHONPATH=os.pathsep.join(
                str(folder / d) for d in ("backend/src", "backend/tests", "cli/src")
            ),
        )
        for step in (
            ["-m", "pytest", "-vv", "--tb=short", "tests/p0008_volume.py"],
            ["tests/p0008_volume.py"],
            ["tests/p0008_pressure.py"],
        ):
            run([sys.executable, *step], env, backend)
        if (backend / "tests/p0009_volume.py").exists():
            run([sys.executable, "tests/p0009_volume.py"], env, backend)


if __name__ == "__main__":
    profile(sys.argv[1])
