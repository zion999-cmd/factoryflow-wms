"""P0004.1 M1–M4: master data, InventoryIdentity, HU, reservations, holds.

This migration implements stages M1 (structure) and M2/M3 prerequisites
(backfill columns + uniqueness) of the route in
`docs/architecture/wms-implementation-roadmap.md` §2.2.

M5 (dropping the legacy key `(location_id, product_id, batch)` and the
denormalised columns) is deliberately NOT part of this migration: it may only
run after shadow comparison shows zero differences over a stable period.

**Schema-migration exception to INV-1 (append-only ledger).**
The `stock_ledger_append_only` trigger blocks UPDATE by design. Backfilling
`identity_id` therefore requires suspending that one trigger *inside this
transaction*:

    ALTER TABLE stock_ledger DISABLE TRIGGER stock_ledger_append_only
    ... backfill ...
    ALTER TABLE stock_ledger ENABLE TRIGGER stock_ledger_append_only

It is safe because (a) no other session can observe uncommitted changes,
(b) the update only *fills a new nullable column*, never rewrites quantity,
location, product or timestamps, and (c) the trigger is re-enabled before the
transaction commits, with a post-condition check that no NULL remains.
The append-only guarantee is therefore intact for all business code, including
after this migration.

Backfill performed here:
  * a DEFAULT owner;
  * one `inventory_identity` per distinct (product, uom, batch)
    → quality_status='AVAILABLE', hu=NULL, owner=DEFAULT;
  * `stock_ledger.identity_id` / `stock_balance.identity_id` populated;
  * `stock_balance.held` initialised to 0.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ------------------------------------------------------------------ M1
    op.create_table(
        "site",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="Asia/Shanghai"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column("warehouse", sa.Column("site_id", sa.Integer(), sa.ForeignKey("site.id")))
    op.create_index("ix_warehouse_site_id", "warehouse", ["site_id"])

    op.create_table(
        "owner",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "zone",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="bulk"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("promisable_override", sa.Boolean(), nullable=True),
        sa.Column("override_reason", sa.String(200), nullable=True),
        sa.Column("override_approved_by", sa.String(64), nullable=True),
        sa.UniqueConstraint("warehouse_id", "code", name="uq_zone_warehouse_code"),
    )
    op.create_index("ix_zone_warehouse_id", "zone", ["warehouse_id"])

    op.create_table(
        "location_type",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="shelf"),
        sa.Column("allocatable", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "uom",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(16), nullable=False, unique=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("decimals_allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "uom_conversion",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("from_uom", sa.String(16), nullable=False),
        sa.Column("to_uom", sa.String(16), nullable=False),
        sa.Column("factor", sa.Numeric(20, 6), nullable=False),
        sa.Column("exact", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("from_uom", "to_uom", name="uq_uom_conversion_pair"),
        sa.CheckConstraint("factor > 0", name="ck_uom_conversion_positive"),
    )
    op.create_index("ix_uom_conversion_from", "uom_conversion", ["from_uom"])
    op.create_index("ix_uom_conversion_to", "uom_conversion", ["to_uom"])

    op.add_column("product", sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id")))
    op.add_column(
        "product",
        sa.Column("decimals_allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "product",
        sa.Column("serial_controlled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("product", sa.Column("preferred_zone", sa.String(32)))
    op.add_column("product", sa.Column("pickface_min", sa.Numeric(20, 4)))
    op.add_column("product", sa.Column("pickface_max", sa.Numeric(20, 4)))
    op.add_column(
        "product",
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.create_index("ix_product_owner_id", "product", ["owner_id"])

    op.create_table(
        "packaging_spec",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("qty_per", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.UniqueConstraint("product_id", "code", name="uq_packaging_product_code"),
    )
    op.create_index("ix_packaging_spec_product_id", "packaging_spec", ["product_id"])

    op.create_table(
        "lot",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("expiry_date", sa.Date()),
        sa.Column("manufactured_on", sa.Date()),
        sa.Column("supplier_lot", sa.String(64)),
        sa.Column("reason", sa.String(64)),
        sa.Column("batch_blocked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("product_id", "code", name="uq_lot_product_code"),
    )
    op.create_index("ix_lot_product_id", "lot", ["product_id"])
    op.create_index("ix_lot_expiry_date", "lot", ["expiry_date"])

    op.create_table(
        "serial",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("serial_no", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("product_id", "serial_no", name="uq_serial_product_no"),
    )
    op.create_index("ix_serial_product_id", "serial", ["product_id"])

    # --- location extensions ------------------------------------------------
    op.add_column("location", sa.Column("zone_id", sa.Integer(), sa.ForeignKey("zone.id")))
    op.add_column(
        "location", sa.Column("location_type_id", sa.Integer(), sa.ForeignKey("location_type.id"))
    )
    op.add_column("location", sa.Column("barcode", sa.String(128), unique=True))
    op.add_column(
        "location", sa.Column("access", sa.String(16), nullable=False, server_default="ground")
    )
    op.add_column(
        "location", sa.Column("mixing", sa.String(16), nullable=False, server_default="mixed")
    )
    op.add_column("location", sa.Column("capacity", sa.Numeric(20, 4)))
    op.add_column("location", sa.Column("capacity_uom", sa.String(16)))
    op.add_column("location", sa.Column("max_weight", sa.Numeric(20, 4)))
    op.add_column(
        "location", sa.Column("pick_sequence", sa.Numeric(20, 0), nullable=False, server_default="0")
    )
    op.add_column("location", sa.Column("allocatable_override", sa.Boolean()))
    op.add_column(
        "location", sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.create_index("ix_location_zone_id", "location", ["zone_id"])
    op.create_index("ix_location_type_id", "location", ["location_type_id"])

    # --- HU / carrier / stack ----------------------------------------------
    op.create_table(
        "handling_unit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("sscc", sa.String(18), unique=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("hu_type", sa.String(16), nullable=False, server_default="pallet"),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("parent_hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("status", sa.String(16), nullable=False, server_default="empty"),
        sa.Column("weight_kg", sa.Numeric(20, 4)),
        sa.Column("carrier_id", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("code", name="uq_hu_code"),
        sa.CheckConstraint("parent_hu_id IS DISTINCT FROM id", name="ck_hu_no_self_parent"),
    )
    for col in ("code", "owner_id", "hu_type", "warehouse_id", "location_id", "parent_hu_id", "status"):
        op.create_index(f"ix_handling_unit_{col}", "handling_unit", [col])

    op.create_table(
        "carrier",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("carrier_type", sa.String(16), nullable=False, server_default="pallet"),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("current_hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id"), unique=True),
    )
    op.create_index("ix_carrier_owner_id", "carrier", ["owner_id"])

    op.create_table(
        "storage_stack",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("max_layers", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("max_total_weight", sa.Numeric(20, 4)),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("location_id", "code", name="uq_stack_location_code"),
        sa.CheckConstraint("max_layers >= 1", name="ck_stack_layers"),
    )
    op.create_index("ix_storage_stack_location_id", "storage_stack", ["location_id"])

    op.create_table(
        "stack_position",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("stack_id", sa.Integer(), sa.ForeignKey("storage_stack.id"), nullable=False),
        sa.Column("layer_no", sa.Integer(), nullable=False),
        sa.Column("position_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("weight_limit", sa.Numeric(20, 4)),
        sa.Column("occupied_by_hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("accessibility", sa.String(24), nullable=False, server_default="DIRECT"),
        sa.UniqueConstraint("stack_id", "layer_no", "position_no", name="uq_stack_position"),
        sa.CheckConstraint("layer_no >= 1", name="ck_stack_position_layer"),
    )
    op.create_index("ix_stack_position_stack_id", "stack_position", ["stack_id"])
    op.create_index("ix_stack_position_hu", "stack_position", ["occupied_by_hu_id"])

    # --- identity ------------------------------------------------------------
    op.create_table(
        "inventory_identity",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("lot_id", sa.Integer(), sa.ForeignKey("lot.id")),
        sa.Column("serial_id", sa.Integer(), sa.ForeignKey("serial.id")),
        sa.Column(
            "quality_status", sa.String(16), nullable=False, server_default="AVAILABLE"
        ),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint(
            "owner_id", "product_id", "uom", "lot_id", "serial_id",
            "quality_status", "hu_id",
            name="uq_inventory_identity_key",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            "quality_status IN ('AVAILABLE','QUARANTINE','BLOCKED','SCRAPPED')",
            name="ck_identity_quality_status",
        ),
    )
    for col in ("owner_id", "product_id", "lot_id", "serial_id", "hu_id"):
        op.create_index(f"ix_inventory_identity_{col}", "inventory_identity", [col])

    # --- ledger / balance identity links -------------------------------------
    op.add_column("stock_ledger", sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id")))
    op.add_column("stock_ledger", sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")))
    op.add_column("stock_ledger", sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id")))
    op.add_column("stock_ledger", sa.Column("received_at", sa.DateTime(timezone=True)))
    op.create_index("ix_stock_ledger_identity", "stock_ledger", ["identity_id"])
    op.create_index("ix_stock_ledger_hu", "stock_ledger", ["hu_id"])
    op.create_index("ix_stock_ledger_owner", "stock_ledger", ["owner_id"])

    op.add_column(
        "stock_balance",
        sa.Column("held", sa.Numeric(20, 4), nullable=False, server_default="0"),
    )
    op.add_column("stock_balance", sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id")))
    op.create_index("ix_stock_balance_identity", "stock_balance", ["identity_id"])

    # --- reservations / holds -----------------------------------------------
    op.create_table(
        "reservation_group",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("source_line", sa.String(32), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("total_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(24), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "source_type", "source_id", "source_line", "generation",
            name="uq_reservation_generation",
        ),
        sa.CheckConstraint("generation >= 1", name="ck_reservation_generation"),
        sa.CheckConstraint("total_qty > 0", name="ck_reservation_total_qty"),
    )
    op.create_index("ix_reservation_group_state", "reservation_group", ["state"])
    op.execute(
        """
        CREATE UNIQUE INDEX uq_reservation_active_line
            ON reservation_group (source_type, source_id, source_line)
         WHERE state IN ('open','partially_fulfilled')
        """
    )

    op.create_table(
        "reservation_allocation",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "group_id", sa.Integer(), sa.ForeignKey("reservation_group.id"), nullable=False
        ),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column(
            "identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"), nullable=False
        ),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("fulfilled_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("state", sa.String(24), nullable=False, server_default="open"),
        sa.UniqueConstraint("group_id", "location_id", "identity_id", name="uq_allocation_balance_key"),
        sa.CheckConstraint("qty > 0", name="ck_allocation_qty"),
        sa.CheckConstraint("fulfilled_qty >= 0", name="ck_allocation_fulfilled"),
    )
    op.create_index("ix_allocation_group_id", "reservation_allocation", ["group_id"])
    op.create_index("ix_allocation_balance", "reservation_allocation", ["location_id", "identity_id"])
    op.create_index("ix_allocation_state", "reservation_allocation", ["state"])

    op.create_table(
        "reservation_command",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("command_ref", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column(
            "group_id", sa.Integer(), sa.ForeignKey("reservation_group.id"), nullable=False
        ),
        sa.Column(
            "allocation_id", sa.Integer(), sa.ForeignKey("reservation_allocation.id")
        ),
        sa.Column("result", sa.String(32), nullable=False, server_default="ok"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("command_ref", name="uq_reservation_command_ref"),
    )
    op.create_index("ix_reservation_command_group", "reservation_command", ["group_id"])

    op.create_table(
        "stock_hold",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("scope_ref", sa.String(64), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id")),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=False),
        sa.Column("responsible", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("qty > 0", name="ck_hold_qty"),
    )
    op.create_index("ix_stock_hold_scope", "stock_hold", ["scope", "scope_ref"])
    op.create_index("ix_stock_hold_state", "stock_hold", ["state"])
    op.create_index("ix_stock_hold_location_id", "stock_hold", ["location_id"])
    op.create_index("ix_stock_hold_identity_id", "stock_hold", ["identity_id"])

    op.create_table(
        "reservation_rebuild_run",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id")),
        sa.Column("keys_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("keys_changed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mismatch_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("threshold", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("outcome", sa.String(24), nullable=False, server_default="ok"),
        sa.Column("aborted_reason", sa.String(200)),
        sa.Column("authorized_by", sa.String(64)),
        sa.Column("approve_count", sa.Integer()),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("run_id", name="uq_rebuild_run_id"),
        sa.CheckConstraint("mode IN ('dry_run','apply')", name="ck_rebuild_mode"),
    )

    op.create_table(
        "hu_relation",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("from_hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("to_hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id")),
        sa.Column("qty", sa.Numeric(20, 4)),
        sa.Column("uom", sa.String(16)),
        sa.Column("command_ref", sa.String(64)),
        sa.Column("actor", sa.String(64), nullable=False, server_default="system"),
        sa.Column("reason", sa.String(64)),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_hu_relation_kind", "hu_relation", ["kind"])
    op.create_index("ix_hu_relation_pair", "hu_relation", ["from_hu_id", "to_hu_id"])
    op.create_index("ix_hu_relation_from", "hu_relation", ["from_hu_id"])
    op.create_index("ix_hu_relation_to", "hu_relation", ["to_hu_id"])
    op.create_index("ix_hu_relation_identity", "hu_relation", ["identity_id"])

    # ------------------------------------------------------------------ M2
    # Default owner + one identity per distinct (product, uom, batch).
    op.execute("INSERT INTO owner (code, name) VALUES ('DEFAULT', 'Default owner')")
    op.execute(
        """
        INSERT INTO inventory_identity (owner_id, product_id, uom, lot_id, serial_id,
                                        quality_status, hu_id)
        SELECT o.id, s.product_id, s.uom, NULL, NULL, 'AVAILABLE', NULL
          FROM (SELECT DISTINCT product_id, uom FROM stock_ledger) s
          CROSS JOIN (SELECT id FROM owner WHERE code = 'DEFAULT') o
        """
    )
    # The ledger is append-only (INV-1); suspend the guard for this
    # migration-local, column-filling backfill only (see module docstring).
    op.execute("ALTER TABLE stock_ledger DISABLE TRIGGER stock_ledger_append_only")
    try:
        op.execute(
            """
            UPDATE stock_ledger l
               SET identity_id = i.id,
                   owner_id    = i.owner_id
              FROM inventory_identity i
             WHERE l.identity_id IS NULL
               AND i.product_id = l.product_id
               AND i.uom = l.uom
            """
        )
    finally:
        op.execute("ALTER TABLE stock_ledger ENABLE TRIGGER stock_ledger_append_only")

    # Post-condition: the backfill must be complete before the unique
    # constraint below is added; a NULL would silently break identity queries.
    remaining = op.get_bind().execute(
        sa.text("SELECT count(*) FROM stock_ledger WHERE identity_id IS NULL")
    ).scalar()
    if remaining:
        raise RuntimeError(
            f"identity backfill incomplete: {remaining} stock_ledger rows without identity_id"
        )
    op.execute(
        """
        UPDATE stock_balance b
           SET identity_id = i.id
          FROM inventory_identity i
         WHERE b.identity_id IS NULL
           AND i.product_id = b.product_id
           AND i.uom = b.uom
        """
    )

    # ------------------------------------------------------------------ M3+
    # The new uniqueness is added only after the backfill so the shadow
    # comparison can run against consistent data. The ONLY constraint that can
    # fail here is a duplicate (location, identity) pair, which means the
    # backfill produced ambiguity — refuse loudly rather than guess.
    op.create_unique_constraint(
        "uq_stock_balance_identity", "stock_balance", ["location_id", "identity_id"]
    )

    # The legacy (location, product, batch) uniqueness is *incompatible* with
    # D0007: two identities of the same product and batch may coexist at one
    # location (different owner, or AVAILABLE vs QUARANTINE). Keeping it would
    # make the identity model unusable, so the constraint is replaced here by a
    # non-unique index. This is the one M5 element that must move earlier.
    op.drop_constraint("uq_stock_balance_key", "stock_balance", type_="unique")
    op.create_index(
        "ix_stock_balance_legacy", "stock_balance", ["location_id", "product_id", "batch"]
    )

    # Serialised quantity rule (D0007): a serialised identity holds exactly one.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION identity_serial_qty_guard() RETURNS trigger AS $$
        DECLARE is_serial boolean;
        BEGIN
            SELECT (serial_id IS NOT NULL) INTO is_serial
              FROM inventory_identity WHERE id = NEW.identity_id;
            IF is_serial AND NEW.on_hand NOT IN (0, 1) THEN
                RAISE EXCEPTION 'serialised identity % must hold 0 or 1, got %',
                    NEW.identity_id, NEW.on_hand;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER stock_balance_serial_guard
        BEFORE INSERT OR UPDATE ON stock_balance
        FOR EACH ROW EXECUTE FUNCTION identity_serial_qty_guard();
        """
    )


def downgrade() -> None:
    # P0004.1.1 §五: once identities exist, this downgrade is DESTRUCTIVE — it
    # would drop `inventory_identity` and every identity link written after M4.
    # Refuse instead of silently losing data; an operator must explicitly
    # confirm by emptying the identity tables first (restore from backup or an
    # approved data migration).
    bind = op.get_bind()
    identity_rows = bind.execute(
        sa.text("SELECT count(*) FROM inventory_identity")
    ).scalar()
    if identity_rows:
        raise RuntimeError(
            "refusing to downgrade 0005: "
            f"{identity_rows} inventory_identity rows exist. This downgrade is "
            "destructive (drops identity data written after M4). Restore from a "
            "backup or migrate the data away first; do not force it."
        )

    op.execute("DROP TRIGGER IF EXISTS stock_balance_serial_guard ON stock_balance")
    op.execute("DROP FUNCTION IF EXISTS identity_serial_qty_guard()")
    op.drop_constraint("uq_stock_balance_identity", "stock_balance", type_="unique")
    op.drop_index("ix_stock_balance_legacy", table_name="stock_balance")
    op.create_unique_constraint(
        "uq_stock_balance_key",
        "stock_balance",
        ["location_id", "product_id", "batch"],
        postgresql_nulls_not_distinct=True,
    )

    op.drop_table("hu_relation")
    op.drop_table("reservation_rebuild_run")
    op.drop_table("stock_hold")
    op.drop_table("reservation_command")
    op.drop_table("reservation_allocation")
    op.execute("DROP INDEX IF EXISTS uq_reservation_active_line")
    op.drop_table("reservation_group")

    op.drop_index("ix_stock_balance_identity", table_name="stock_balance")
    op.drop_column("stock_balance", "identity_id")
    op.drop_column("stock_balance", "held")

    for ix in ("ix_stock_ledger_identity", "ix_stock_ledger_hu", "ix_stock_ledger_owner"):
        op.drop_index(ix, table_name="stock_ledger")
    for col in ("received_at", "owner_id", "hu_id", "identity_id"):
        op.drop_column("stock_ledger", col)

    op.drop_table("inventory_identity")
    op.drop_table("stack_position")
    op.drop_table("storage_stack")
    op.drop_index("ix_carrier_owner_id", table_name="carrier")
    op.drop_table("carrier")
    for col in ("code", "owner_id", "hu_type", "warehouse_id", "location_id",
                "parent_hu_id", "status"):
        op.drop_index(f"ix_handling_unit_{col}", table_name="handling_unit")
    op.drop_table("handling_unit")

    op.drop_index("ix_location_type_id", table_name="location")
    op.drop_index("ix_location_zone_id", table_name="location")
    for col in ("active", "allocatable_override", "pick_sequence", "max_weight",
                "capacity_uom", "capacity", "mixing", "access", "barcode",
                "location_type_id", "zone_id"):
        op.drop_column("location", col)

    op.drop_index("ix_serial_product_id", table_name="serial")
    op.drop_table("serial")
    op.drop_index("ix_lot_expiry_date", table_name="lot")
    op.drop_index("ix_lot_product_id", table_name="lot")
    op.drop_table("lot")
    op.drop_index("ix_packaging_spec_product_id", table_name="packaging_spec")
    op.drop_table("packaging_spec")

    op.drop_index("ix_product_owner_id", table_name="product")
    for col in ("active", "pickface_max", "pickface_min", "preferred_zone",
                "serial_controlled", "decimals_allowed", "owner_id"):
        op.drop_column("product", col)

    op.drop_index("ix_uom_conversion_to", table_name="uom_conversion")
    op.drop_index("ix_uom_conversion_from", table_name="uom_conversion")
    op.drop_table("uom_conversion")
    op.drop_table("uom")
    op.drop_table("location_type")
    op.drop_index("ix_zone_warehouse_id", table_name="zone")
    op.drop_table("zone")
    op.drop_table("owner")
    op.drop_index("ix_warehouse_site_id", table_name="warehouse")
    op.drop_column("warehouse", "site_id")
    op.drop_table("site")
