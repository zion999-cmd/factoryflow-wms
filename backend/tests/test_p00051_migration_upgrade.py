"""P0005.1 — the identity/approval migration must not disturb existing stock facts.

Two install paths are proven against a real PostgreSQL server:

1. a database created empty and migrated to head;
2. a database at `0017` holding real business rows, then upgraded to head.

The second is the important one: the before/after snapshots of the stock tables must be
identical, because authorization and approvals are new facts *beside* the ledger.
"""

from __future__ import annotations

import os
import subprocess
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text

BACKEND = Path(__file__).resolve().parents[1]
ALEMBIC = str(BACKEND / ".venv" / "bin" / "alembic")

STOCK_TABLES = (
    "stock_ledger",
    "stock_balance",
    "inventory_identity",
    "handling_unit",
    "reservation_group",
    "reservation_allocation",
    "stock_hold",
    "task_transit",
    "warehouse_task",
    "reverse_document",
)


def _migrate(url: str, revision: str) -> None:
    env = {**os.environ, "FFWMS_DATABASE_URL": url}
    result = subprocess.run(
        [ALEMBIC, "upgrade", revision], cwd=BACKEND, env=env,
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr[-2000:]


def _snapshot(url: str) -> dict[str, list[tuple]]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            out = {}
            for table in STOCK_TABLES:
                rows = conn.execute(text(f"SELECT * FROM {table}")).fetchall()
                out[table] = sorted(tuple(str(value) for value in row) for row in rows)
            return out
    finally:
        engine.dispose()


def test_empty_database_migrates_to_head(temp_databases):
    _name, url = temp_databases("empty")
    _migrate(url, "head")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            # 0046 增加装箱证据，0047 增加业务审批，0048 增加履约跟进，0049 登记余量处置，0050 增加短拣原因，0051 增加复核装卸记录，0052 允许退拣，0053 分车预约，0054 明细最短效期，0055 抽检，0056 生产需求，0057 生产交接事件，0058 生产入库通知，0059 工单结单，0060 库存异常，0061 异常换装，0062 容器关系原因长度，0063 暂存绑定的拣货过账命令。
            assert version == "0083"
            assert conn.scalar(text(
                "SELECT is_nullable FROM information_schema.columns WHERE table_schema='public' "
                "AND table_name='quality_transition' AND column_name='inspection'")) == "YES"
            assert set(conn.scalars(text(
                "SELECT table_name FROM information_schema.columns WHERE table_schema='public' "
                "AND column_name='min_remaining_days' AND is_nullable='NO'"))) == {"inbound_line", "outbound_line"}
            tables = {row[0] for row in conn.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public'"))}
        assert {"flow_revision", "flow_run", "flow_event", "business_origin", "report_revision", "report_run", "statement_rule", "statement_batch", "statement_review"} <= tables
        assert {"app_principal", "user_session", "approval_request",
                "api_command", "app_delegation"} <= tables
        assert {"stock_ledger", "stock_balance", "staging_pack_event",
                "review_rule", "document_review", "review_action", "fulfilment_note", "outbound_disposition",
                "arrival_notice", "arrival_plan_line", "production_order", "production_line",
                "alert_rule", "business_alert", "alert_event",
                "integration_route", "integration_release", "integration_inbox", "integration_outbox",
                "integration_check", "carrier_observation", "assistant_run", "assistant_thread",
                "duty_schedule", "duty_record", "definition_revision"} <= tables
    finally:
        engine.dispose()


def test_upgrade_from_0017_preserves_every_stock_fact(temp_databases):
    _name, url = temp_databases("upgrade")
    _migrate(url, "0017")

    # Real business rows, written the way the running system would have them.
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO warehouse (code, name, created_at) "
                "VALUES ('WH-MIG', 'Migration WH', now())"))
            warehouse_id = conn.execute(text(
                "SELECT id FROM warehouse WHERE code='WH-MIG'")).scalar()
            conn.execute(text(
                "INSERT INTO owner (code, name) VALUES ('OW-MIG', 'Migration Owner')"))
            owner_id = conn.execute(text(
                "SELECT id FROM owner WHERE code='OW-MIG'")).scalar()
            conn.execute(text(
                "INSERT INTO product (sku, name, uom, owner_id) "
                "VALUES ('SKU-MIG', 'Widget', 'EA', :o)"), {"o": owner_id})
            product_id = conn.execute(text(
                "SELECT id FROM product WHERE sku='SKU-MIG'")).scalar()
            conn.execute(text(
                "INSERT INTO location (warehouse_id, code, name, kind, pick_sequence) "
                "VALUES (:w, 'BIN-MIG', 'Bin', 'bulk', 1)"), {"w": warehouse_id})
            location_id = conn.execute(text(
                "SELECT id FROM location WHERE code='BIN-MIG'")).scalar()
            conn.execute(text(
                "INSERT INTO inventory_identity (owner_id, product_id, uom, quality_status) "
                "VALUES (:o, :p, 'EA', 'AVAILABLE')"), {"o": owner_id, "p": product_id})
            identity_id = conn.execute(text(
                "SELECT id FROM inventory_identity WHERE owner_id=:o"),
                {"o": owner_id}).scalar()
            conn.execute(text(
                "INSERT INTO posting_command (command_ref, payload_hash, created_at) "
                "VALUES ('cmd-mig', :h, now())"),
                {"h": "0" * 64})
            command_id = conn.execute(text(
                "SELECT id FROM posting_command WHERE command_ref='cmd-mig'")).scalar()
            conn.execute(text(
                "INSERT INTO stock_ledger (identity_id, location_id, warehouse_id, "
                "product_id, uom, qty_change, movement_type, command_id) VALUES "
                "(:i, :l, :w, :p, 'EA', 12, 'receipt', :c)"),
                {"i": identity_id, "l": location_id, "w": warehouse_id,
                 "p": product_id, "c": command_id})
            conn.execute(text(
                "INSERT INTO stock_balance (warehouse_id, location_id, identity_id, "
                "product_id, uom, on_hand, reserved, held) VALUES "
                "(:w, :l, :i, :p, 'EA', 12, 2, 1)"),
                {"w": warehouse_id, "l": location_id, "i": identity_id, "p": product_id})
    finally:
        engine.dispose()

    before = _snapshot(url)
    assert before["stock_ledger"] and before["stock_balance"], "the fixture really has stock"

    _migrate(url, "0045")
    assert _snapshot(url) == before
    _migrate(url, "0046")
    assert _snapshot(url) == before
    _migrate(url, "0047")
    assert _snapshot(url) == before
    _migrate(url, "0048")
    assert _snapshot(url) == before
    _migrate(url, "0049")
    assert _snapshot(url) == before
    _migrate(url, "0050")
    assert _snapshot(url) == before
    _migrate(url, "0051")
    assert _snapshot(url) == before
    _migrate(url, "head")
    after = _snapshot(url)
    for table in STOCK_TABLES:
        assert after[table] == before[table], f"{table} changed during the identity migration"

    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            assert conn.execute(text(
                "SELECT version_num FROM alembic_version")).scalar() == "0083"
            # The new tables exist and are empty: identity facts are not back-filled
            # with guesses.
            for table in ("app_principal", "approval_request", "app_delegation", "staging_pack_event",
                          "review_rule", "document_review", "review_action", "shipment_check",
                          "alert_rule", "business_alert", "alert_event",
                "integration_route", "integration_release", "integration_inbox", "integration_outbox",
                "integration_check", "carrier_observation", "assistant_run", "assistant_thread"):
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
    finally:
        engine.dispose()
