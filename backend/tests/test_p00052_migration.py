"""P0005.2 — the HU-type migration maps every legacy value explicitly and changes no stock."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import connect
from sqlalchemy import create_engine, text

BACKEND = Path(__file__).resolve().parents[1]
ALEMBIC = str(BACKEND / ".venv" / "bin" / "alembic")
#: Business facts that must not change. `handling_unit` gains the new mapping column, so it
#: is compared on its pre-existing columns only (asserted separately below).
STOCK_TABLES = ("stock_ledger", "stock_balance", "inventory_identity")
LEGACY_HU_COLUMNS = ("id", "code", "sscc", "owner_id", "hu_type", "warehouse_id",
                     "location_id", "parent_hu_id", "status", "weight_kg", "carrier_id",
                     "created_at")


def _admin(sql: str) -> None:
    with connect("host=localhost port=5433 dbname=postgres user=factoryflow "
                 "password=factoryflow") as conn:  # noqa: S106 - local test server
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql)


def _migrate(url: str, revision: str) -> None:
    result = subprocess.run([ALEMBIC, "upgrade", revision], cwd=BACKEND,
                            env={**os.environ, "FFWMS_DATABASE_URL": url},
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-1500:]


@pytest.fixture()
def fresh_db():
    name = f"factoryflow_test_hu_{uuid4().hex[:8]}"
    _admin(f'CREATE DATABASE "{name}" OWNER factoryflow')
    url = f"postgresql+psycopg://factoryflow:factoryflow@localhost:5433/{name}"
    try:
        yield url
    finally:
        _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_legacy_hu_types_are_mapped_and_stock_is_untouched(fresh_db):
    _migrate(fresh_db, "0022")
    engine = create_engine(fresh_db)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO warehouse (code, name, created_at) "
                "VALUES ('WH-HU', 'HU WH', now())"))
            wh = conn.execute(text("SELECT id FROM warehouse WHERE code='WH-HU'")).scalar()
            conn.execute(text("INSERT INTO owner (code, name) VALUES ('OW-HU', 'O')"))
            owner = conn.execute(text("SELECT id FROM owner WHERE code='OW-HU'")).scalar()
            conn.execute(text(
                "INSERT INTO product (sku, name, uom, owner_id) "
                "VALUES ('SKU-HU', 'P', 'EA', :o)"), {"o": owner})
            product = conn.execute(text(
                "SELECT id FROM product WHERE sku='SKU-HU'")).scalar()
            conn.execute(text(
                "INSERT INTO location (warehouse_id, code, name, kind, pick_sequence) "
                "VALUES (:w, 'BIN-HU', 'B', 'bulk', 1)"), {"w": wh})
            loc = conn.execute(text("SELECT id FROM location WHERE code='BIN-HU'")).scalar()
            for code, hu_type in (("HU-KNOWN", "pallet"), ("HU-WEIRD", "custom-old")):
                conn.execute(text(
                    "INSERT INTO handling_unit (code, owner_id, hu_type, warehouse_id, "
                    "location_id, status) VALUES (:c, :o, :t, :w, :l, 'active')"),
                    {"c": code, "o": owner, "t": hu_type, "w": wh, "l": loc})
            conn.execute(text(
                "INSERT INTO inventory_identity (owner_id, product_id, uom, quality_status) "
                "VALUES (:o, :p, 'EA', 'AVAILABLE')"), {"o": owner, "p": product})
            identity = conn.execute(text(
                "SELECT id FROM inventory_identity WHERE owner_id=:o"), {"o": owner}).scalar()
            conn.execute(text(
                "INSERT INTO stock_balance (warehouse_id, location_id, identity_id, "
                "product_id, uom, on_hand, reserved, held) VALUES "
                "(:w, :l, :i, :p, 'EA', 5, 0, 0)"),
                {"w": wh, "l": loc, "i": identity, "p": product})
    finally:
        engine.dispose()

    before = _snapshot(fresh_db)
    hu_before = _hu_snapshot(fresh_db)
    _migrate(fresh_db, "head")
    after = _snapshot(fresh_db)
    hu_after = _hu_snapshot(fresh_db)
    for table in STOCK_TABLES:
        assert after[table] == before[table], f"{table} changed"
    # The HU rows keep every column they had before the migration.
    assert hu_after == hu_before, "existing HU business columns changed"

    engine = create_engine(fresh_db)
    try:
        with engine.connect() as conn:
            known, unknown = conn.execute(text(
                "SELECT code, hu_type, hu_type_code FROM handling_unit ORDER BY code"
            )).all()
            assert known == ("HU-KNOWN", "pallet", "pallet")
            # The unknown legacy value is preserved *and* mapped to the strict type.
            assert unknown == ("HU-WEIRD", "custom-old", "UNVERIFIED")
            policies = dict(conn.execute(text(
                "SELECT code, mixing_policy FROM hu_type")).all())
            assert policies["drum"] == "SINGLE_IDENTITY"
            assert policies["carton"] == "SINGLE_PRODUCT"
            assert policies["pallet"] == "MIXED_PRODUCT"
            assert policies["UNVERIFIED"] == "SINGLE_IDENTITY"
            assert conn.execute(text(
                "SELECT status FROM hu_type WHERE code='UNVERIFIED'")).scalar() == "unverified"
    finally:
        engine.dispose()


def _hu_snapshot(url: str) -> list[tuple]:
    columns = ", ".join(LEGACY_HU_COLUMNS)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return sorted(tuple(str(v) for v in row)
                          for row in conn.execute(
                              text(f"SELECT {columns} FROM handling_unit")).fetchall())
    finally:
        engine.dispose()


def _snapshot(url: str) -> dict[str, list[tuple]]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return {
                table: sorted(tuple(str(v) for v in row) for row in conn.execute(
                    text(f"SELECT * FROM {table}")).fetchall())
                for table in STOCK_TABLES
            }
    finally:
        engine.dispose()
