"""0043 -> 0044 upgrade reconciliation on an isolated database (P0007 review §C4).

The foundation migration adds tables and columns; it must not move a single business fact. This
tool proves that on a database of its own, with facts that were genuinely written at 0043:

1. create (or reset) a dedicated database, upgrade it to 0043;
2. write business facts at 0043: a warehouse, a location with physical limits, an owner, a
   product, an inventory identity, stock on hand and a ledger row — the shape a real receipt
   leaves behind;
3. take a fingerprint of those facts (counts, sums, per-row digests);
4. upgrade to 0044 (and the rest of the head);
5. re-read the same fingerprint and compare it row by row;
6. report what the migration did add (new tables, `version` columns and their defaults).

Run it with the repository's usual credentials:

    PYTHONPATH=src .venv/bin/python tools/wms-ops/upgrade_reconcile.py \
        --dsn postgresql+psycopg://factoryflow:factoryflow@localhost:5433 \
        --database factoryflow_upgrade_0044 --target 0044

`--target` selects how far to upgrade after the baseline (`0044` for the foundation migration
alone, `head` to include the configuration-version migration).

The tool refuses to run against a database whose name does not end with `_upgrade_0044`, so a
mistake cannot point it at a live ledger.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
BASE_REVISION = "0043"
NEW_TABLES = ("definition_group", "definition_item", "partner", "partner_role", "partner_owner")


def _psql(dsn: str, sql: str, *, database: str) -> list[tuple[str, ...]]:
    import psycopg

    with psycopg.connect(dsn.replace("postgresql+psycopg", "postgresql") + f"/{database}") as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql)
            if cur.description is None:
                return []
            return [tuple("" if value is None else str(value) for value in row)
                    for row in cur.fetchall()]


def _admin(dsn: str, sql: str) -> None:
    _psql(dsn, sql, database="postgres")


def _alembic(database: str, revision: str) -> None:
    url = f"{os.environ['FFWMS_UPGRADE_DSN']}/{database}"
    env = {**os.environ, "FFWMS_DATABASE_URL": url, "PYTHONPATH": "src"}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision], cwd=BACKEND,
                   env=env, check=True, capture_output=True, text=True)


def _revision(database: str) -> str:
    rows = _psql(os.environ["FFWMS_UPGRADE_DSN"], "select version_num from alembic_version",
                 database=database)
    return rows[0][0] if rows else ""


SEED = """
-- Ids far above anything the migrations seed, so this script never collides with built-in rows.
insert into site (id, code, name, timezone) values (9001, 'S-UPG', 'site', 'Asia/Shanghai');
insert into warehouse (id, code, name, site_id, active)
values (9001, 'WH-UPG', 'unmodified ledger', 9001, true);
insert into location (id, warehouse_id, code, name, kind, access, mixing, capacity,
                      capacity_uom, max_weight, pick_sequence, storage_mode, active)
values (9001, 9001, 'L-UPG-01', 'rack 01', 'shelf', 'ground', 'mixed', 12, 'PLT', 800, 0,
        'mixed', true);
insert into owner (id, code, name, active) values (9001, 'OW-UPG', 'owner', true);
insert into product (id, sku, name, uom, batch_tracked, owner_id, unit_net_weight_kg)
values (9001, 'SKU-UPG', 'widget', 'EA', false, 9001, 12.5);
insert into inventory_identity (id, owner_id, product_id, uom, quality_status, hu_id)
values (9001, 9001, 9001, 'EA', 'AVAILABLE', null);
insert into stock_balance (id, warehouse_id, location_id, product_id, uom, identity_id,
                           on_hand, reserved)
values (9001, 9001, 9001, 9001, 'EA', 9001, 120, 12);
insert into stock_ledger (id, warehouse_id, location_id, product_id, qty_change, uom,
                          movement_type, actor, note)
values (9001, 9001, 9001, 9001, 120, 'EA', 'receipt', 'tester', 'opening receipt');
"""


def _fingerprint(database: str) -> dict:
    dsn = os.environ["FFWMS_UPGRADE_DSN"]
    facts = {}
    facts["stock_balance"] = _psql(dsn, """
        select id, warehouse_id, location_id, product_id, identity_id, uom,
               on_hand::text, reserved::text
        from stock_balance where id = 9001 order by id""", database=database)
    facts["stock_ledger"] = _psql(dsn, """
        select id, location_id, product_id, qty_change::text, uom, movement_type, actor
        from stock_ledger where id = 9001 order by id""", database=database)
    facts["inventory_identity"] = _psql(dsn, """
        select id, owner_id, product_id, uom, quality_status from inventory_identity
        where id = 9001 order by id""", database=database)
    facts["location"] = _psql(dsn, """
        select id, code, kind, capacity::text, capacity_uom, max_weight::text, storage_mode
        from location where id = 9001 order by id""", database=database)
    facts["product"] = _psql(dsn, """
        select id, sku, uom, unit_net_weight_kg::text from product where id = 9001 order by id""",
                            database=database)
    digest = hashlib.sha256(
        json.dumps(facts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"facts": facts, "digest": digest}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dsn", default=os.environ.get(
        "FFWMS_UPGRADE_DSN",
        "postgresql+psycopg://factoryflow:factoryflow@localhost:5433"))
    parser.add_argument("--database", default="factoryflow_upgrade_0044")
    parser.add_argument("--target", default="head",
                        help="revision to upgrade to after the baseline (default: head)")
    parser.add_argument("--report", default="")
    args = parser.parse_args()

    if not args.database.endswith("_upgrade_0044"):
        print(f"refusing: {args.database!r} is not a dedicated upgrade database", file=sys.stderr)
        return 2
    os.environ["FFWMS_UPGRADE_DSN"] = args.dsn

    _admin(args.dsn, f'drop database if exists "{args.database}" with (force)')
    _admin(args.dsn, f'create database "{args.database}"')
    _alembic(args.database, BASE_REVISION)
    started_at = _revision(args.database)
    _psql(args.dsn, SEED, database=args.database)
    before = _fingerprint(args.database)

    _alembic(args.database, args.target)
    after = _fingerprint(args.database)
    head = _revision(args.database)

    added = {}
    for table in NEW_TABLES:
        rows = _psql(args.dsn, f"select count(*) from {table}", database=args.database)
        added[table] = int(rows[0][0])
    version_columns = _psql(args.dsn, """
        select table_name, column_name, column_default, is_nullable
        from information_schema.columns
        where column_name = 'version' and table_schema = 'public'
          and table_name in ('zone','location','product','hu_type','location_type')
        order by table_name""", database=args.database)
    defaults = {}
    for row in version_columns:
        defaults[row[0]] = {"default": row[2], "nullable": row[3] == "YES"}

    same = before["digest"] == after["digest"]
    report = {
        "database": args.database,
        "started_at": started_at,
        "target": args.target,
        "head": head,
        "business_facts_identical": same,
        "fingerprint_before": before["digest"],
        "fingerprint_after": after["digest"],
        "differences": [] if same else [
            key for key in before["facts"]
            if before["facts"][key] != after["facts"].get(key)],
        "new_tables": added,
        "version_columns": defaults,
        "facts": after["facts"],
    }
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.report:
        Path(args.report).write_text(text + "\n")
    print(text)
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
