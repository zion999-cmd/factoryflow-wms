"""Test database setup.

The test database URL comes from FFWMS_TEST_DATABASE_URL (credentials are never
committed). Destructive operations (DROP SCHEMA) only run against a validated
test database name. The database is created if missing, then migrated with
Alembic so the append-only trigger is exercised for real.
"""

import os
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from factoryflow.testing import assert_safe_test_database

TEST_DATABASE_URL = os.environ.get(
    "FFWMS_TEST_DATABASE_URL",
    "postgresql+psycopg://localhost:5433/factoryflow_test",
)
# Route the application engine at the test database before factoryflow imports.
os.environ["FFWMS_DATABASE_URL"] = TEST_DATABASE_URL


def _test_database_name() -> str:
    return assert_safe_test_database(make_url(TEST_DATABASE_URL).database)


def _ensure_database() -> None:
    name = _test_database_name()
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    eng = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
        ).scalar()
        if not exists:
            # name is already validated as a safe identifier.
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    eng.dispose()


@pytest.fixture(scope="session")
def engine():
    _ensure_database()
    assert_safe_test_database(make_url(TEST_DATABASE_URL).database)
    eng = create_engine(TEST_DATABASE_URL)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))

    from alembic import command
    from alembic.config import Config

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(cfg, "head")

    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    session = Session(engine)
    yield session
    session.rollback()
    session.close()


@pytest.fixture()
def structure(db):
    from uuid import uuid4

    from factoryflow.domain.models import Location, Product, Warehouse

    u = uuid4().hex[:8]
    wh = Warehouse(code=f"WH-{u}", name="Test Warehouse")
    loc = Location(warehouse=wh, code=f"L-{u}", name="Test Location", kind="bulk")
    prod = Product(sku=f"SKU-{u}", name="Test Product", uom="EA")
    db.add_all([wh, loc, prod])
    db.commit()
    return SimpleNamespace(warehouse=wh, location=loc, product=prod)


@pytest.fixture()
def two_locations(db):
    """One warehouse with two locations in it, plus a product."""
    from uuid import uuid4

    from factoryflow.domain.models import Location, Product, Warehouse

    u = uuid4().hex[:8]
    wh = Warehouse(code=f"WH-{u}", name="Test Warehouse")
    loc_a = Location(warehouse=wh, code=f"A-{u}", name="Bulk A", kind="bulk")
    loc_b = Location(warehouse=wh, code=f"B-{u}", name="Bulk B", kind="bulk")
    prod = Product(sku=f"SKU-{u}", name="Test Product", uom="EA")
    db.add_all([wh, loc_a, loc_b, prod])
    db.commit()
    return SimpleNamespace(
        warehouse=wh, loc_a=loc_a, loc_b=loc_b, product=prod
    )
