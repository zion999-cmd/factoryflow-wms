"""Opt-in compatibility test using the last 0077 version of the binary from this Git history."""
import os
import subprocess
import sys
import tarfile

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from factoryflow.services import definition_service as definitions
from test_p00051_migration_upgrade import BACKEND, _migrate, _snapshot


REV = "e88f2a0812a24a4e31815f49dfbcbe29de4744d9"


def test_0077_definitions_resume(temp_databases, tmp_path):
    _, url = temp_databases("defs")
    _migrate(url, "0077")
    archive = tmp_path / "old.tar"
    subprocess.run(["git", "archive", "-o", str(archive), REV, "backend/src"],
                   cwd=BACKEND.parent, check=True)
    with tarfile.open(archive) as source:
        source.extractall(tmp_path, filter="data")

    old = tmp_path / "backend/src"
    subprocess.run([sys.executable, "-c", """
import os
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from factoryflow.services import definition_service as d
assert Path(d.__file__).is_relative_to(Path(os.environ["PYTHONPATH"]))
engine = create_engine(os.environ["FFWMS_DATABASE_URL"])
with Session(engine) as db, db.begin():
    assert db.scalar(text("select version_num from alembic_version")) == "0077"
    k = dict(group="reason", code="REWORK", actor="legacy")
    d.create_item(db, **k, name="待复核")
    d.update_item(db, **k, expected_version=1, name="需返工", description="实检" * 170)
    d.create_item(db, group="product.category", code="LEGACY", name="旧分类", actor="legacy")
    d.set_active(db, group="product.category", code="LEGACY", active=False,
                 expected_version=1, actor="legacy")
engine.dispose()
"""], cwd=tmp_path, env=dict(os.environ, PYTHONPATH=str(old), FFWMS_DATABASE_URL=url),
                   check=True, timeout=45)
    engine = create_engine(url)
    try:
        def facts():
            with engine.connect() as conn:
                return [conn.execute(text("select * from " + table + " order by id")).all()
                        for table in ("definition_item", "audit_event")]

        before = facts()
        stock = _snapshot(url)
        assert len(before[0]) == 2 and len(before[1]) == 4
        _migrate(url, "0078")
        assert before == facts() and stock == _snapshot(url)
        with Session(engine) as db, db.begin():
            assert db.scalar(text("select version_num from alembic_version")) == "0078"
            assert db.execute(text("""
                select code, version, operation, active, actor from definition_revision order by code
            """)).all() == [("LEGACY", 2, "baseline", False, None), ("REWORK", 2, "baseline", True, None)]
            assert db.scalar(text("select description from definition_revision where code='REWORK'")) == "实检"*170
            current = definitions.update_item(db, group="reason", code="REWORK", name="返工核清",
                                              expected_version=2, actor="successor")
            assert current["version"] == 3
        with engine.connect() as conn:
            assert conn.execute(text("""
                select version, name from definition_revision where code='REWORK' order by version
            """)).all() == [(2,"需返工"),(3,"返工核清")]
    finally:
        engine.dispose()
