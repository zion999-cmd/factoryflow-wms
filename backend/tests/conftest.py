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

from factoryflow.testing import assert_safe_test_database, exclusive_test_database

TEST_DATABASE_URL = os.environ.get("FFWMS_TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise pytest.UsageError("请用 ./wms test，或在隔离 CI 显式指定 FFWMS_TEST_DATABASE_URL")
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


@pytest.fixture()
def temp_databases():
    """Use the same validated server as the suite, including its port and credentials."""
    from uuid import uuid4

    _test_database_name()
    base = make_url(TEST_DATABASE_URL)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    created: list[str] = []

    def make(prefix: str) -> tuple[str, str]:
        name = assert_safe_test_database(f"factoryflow_test_{prefix}_{uuid4().hex[:8]}")
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
        created.append(name)
        return name, base.set(database=name).render_as_string(hide_password=False)

    try:
        yield make
    finally:
        try:
            with admin.connect() as conn:
                for name in created:
                    # FORCE may signal unrelated maintenance processes. PostgreSQL can
                    # finish its own maintenance. A leaked client must fail teardown.
                    conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}"')
        finally:
            admin.dispose()


@pytest.fixture(scope="session")
def engine():
    _ensure_database()
    assert_safe_test_database(make_url(TEST_DATABASE_URL).database)
    from alembic import command
    from alembic.config import Config

    with exclusive_test_database(TEST_DATABASE_URL, reset=True):
        cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
        command.upgrade(cfg, "head")
        eng = create_engine(TEST_DATABASE_URL)
        try:
            yield eng
        finally:
            eng.dispose()


@pytest.fixture()
def db(engine):
    session = Session(engine)
    yield session
    session.rollback()
    session.close()


def _foundation(db, code_prefix: str, *, two_locations: bool = False):
    """Site → warehouse → zone → location(s) + owner + product, all committed."""
    from uuid import uuid4

    from factoryflow.domain.masterdata import Owner, Site, Zone
    from factoryflow.domain.models import Location, Product, Warehouse

    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Test Site")
    wh = Warehouse(code=f"WH-{u}", name="Test Warehouse", site_id=None)
    db.add_all([site, wh])
    db.flush()
    wh.site_id = site.id
    owner = Owner(code=f"OW-{u}", name="Test Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    loc_a = Location(
        warehouse_id=wh.id, code=f"A-{u}", name="Loc A", kind="bulk", zone_id=zone.id,
        pick_sequence=1,
    )
    loc_b = Location(
        warehouse_id=wh.id, code=f"B-{u}", name="Loc B", kind="bulk", zone_id=zone.id,
        pick_sequence=2,
    )
    db.add_all([loc_a, loc_b])
    db.flush()
    prod = Product(sku=f"SKU-{u}", name="Test Product", uom="EA", owner_id=owner.id)
    db.add(prod)
    db.commit()
    return SimpleNamespace(
        site=site, warehouse=wh, zone=zone, owner=owner,
        loc_a=loc_a, loc_b=loc_b, location=loc_a, product=prod,
    )


@pytest.fixture()
def structure(db):
    return _foundation(db, "s")


@pytest.fixture()
def two_locations(db):
    """Same foundation; kept for the earlier tests that expect loc_a/loc_b."""
    return _foundation(db, "t", two_locations=True)


@pytest.fixture()
def stage_foreign_pallet():
    """Use real stock so a split pallet or shortage cannot mask an owner refusal."""
    from uuid import uuid4

    from sqlalchemy import select

    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity, StockBalance
    from factoryflow.services import hu_service

    def stage(db, world, owner):
        warehouse = world["wh_a"]
        target = world["box"][warehouse.id]["stage"]
        hu = db.scalars(select(HandlingUnit).filter_by(
            owner_id=owner.id, warehouse_id=warehouse.id,
        )).one()
        identity = db.scalars(select(InventoryIdentity.id).filter_by(
            hu_id=hu.id, owner_id=owner.id, product_id=world["product"].id,
        )).one()
        moved = hu_service.move(db, hu=hu, to_location_id=target.id,
                                command_ref=f"stage-{uuid4().hex}")
        db.commit()
        assert moved == 30
        assert db.execute(select(StockBalance.location_id, StockBalance.on_hand).where(
            StockBalance.identity_id == identity, StockBalance.on_hand > 0,
        )).one() == (target.id, moved)
        return identity

    return stage
