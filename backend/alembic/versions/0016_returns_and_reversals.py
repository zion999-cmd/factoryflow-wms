"""P0004.2-F: reverse logistics (customer returns, supplier returns, scrap).

Reversal is a *new document*, never an edit. A return references the shipment it
came from; a supplier return references the receipt; a scrap references an
approval. Every one of them produces new ledger rows through `post()`.

Also carries the E-package fix: `stock_hold.count_scope_id` so a count plan can
release only the freezes it opened.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

RETURN_STATES = ("draft", "open", "receiving", "received", "closed", "cancelled")
RETURN_LINE_STATES = ("open", "partially_received", "received", "closed", "cancelled")
VARIANCE_KINDS = ("over_return", "damaged", "wrong_item")
REVERSE_KINDS = ("supplier_return", "scrap", "compensation")
REVERSE_STATES = ("draft", "approved", "posted", "rejected", "cancelled")


def _in(v):
    return "','".join(v)


def upgrade() -> None:
    # E-2: a count freeze belongs to the scope that created it.
    op.add_column("stock_hold", sa.Column("count_scope_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_stock_hold_count_scope", "stock_hold", "count_scope", ["count_scope_id"], ["id"]
    )
    op.create_index("ix_stock_hold_count_scope", "stock_hold", ["count_scope_id"])

    op.create_table(
        "return_order",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_no", sa.String(64), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipment.id")),
        sa.Column("customer_ref", sa.String(120), nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("order_no", name="uq_return_order_no"),
        sa.CheckConstraint(f"state IN ('{_in(RETURN_STATES)}')", name="ck_return_order_state"),
    )
    op.create_index("ix_return_order_no", "return_order", ["order_no"])
    op.create_index("ix_return_order_shipment", "return_order", ["shipment_id"])

    op.create_table(
        "return_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("return_order.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("shipment_line_id", sa.Integer(), sa.ForeignKey("shipment_line.id")),
        sa.Column("expected_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("received_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(24), nullable=False, server_default="open"),
        sa.UniqueConstraint("order_id", "line_no", name="uq_return_line_no"),
        sa.CheckConstraint("expected_qty > 0", name="ck_return_line_qty"),
        sa.CheckConstraint("received_qty >= 0", name="ck_return_line_received"),
        sa.CheckConstraint(f"state IN ('{_in(RETURN_LINE_STATES)}')", name="ck_return_line_state"),
    )
    op.create_index("ix_return_line_order", "return_line", ["order_id"])

    op.create_table(
        "return_receipt",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("receipt_no", sa.String(64), nullable=False),
        sa.Column("return_order_id", sa.Integer(), sa.ForeignKey("return_order.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="received"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("receipt_no", name="uq_return_receipt_no"),
    )
    op.create_index("ix_return_receipt_order", "return_receipt", ["return_order_id"])

    op.create_table(
        "return_variance",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("return_receipt_id", sa.Integer(), sa.ForeignKey("return_receipt.id"), nullable=False),
        sa.Column("return_line_id", sa.Integer(), sa.ForeignKey("return_line.id"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("evidence_ref", sa.String(200), nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("qty > 0", name="ck_return_variance_qty"),
        sa.CheckConstraint(f"kind IN ('{_in(VARIANCE_KINDS)}')", name="ck_return_variance_kind"),
    )
    op.create_index("ix_return_variance_receipt", "return_variance", ["return_receipt_id"])

    op.create_table(
        "reverse_document",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("doc_no", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("receipt_id", sa.Integer(), sa.ForeignKey("receipt.id")),
        sa.Column("source_ref", sa.String(64), nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("reason", sa.String(200), nullable=True),
        sa.Column("approval_grant_id", sa.String(64), nullable=True),
        sa.Column("approved_by", sa.String(64), nullable=True),
        sa.Column("command_ref", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("doc_no", name="uq_reverse_document_no"),
        sa.UniqueConstraint("command_ref", name="uq_reverse_document_cmd"),
        sa.CheckConstraint(f"kind IN ('{_in(REVERSE_KINDS)}')", name="ck_reverse_document_kind"),
        sa.CheckConstraint(f"state IN ('{_in(REVERSE_STATES)}')", name="ck_reverse_document_state"),
        # Scrap requires authority; the constraint keeps the invariant in the data.
        # Approval is a separate step from creation, so only approved/posted
        # scrap must carry a grant.
        sa.CheckConstraint(
            "kind <> 'scrap' OR state IN ('draft','rejected','cancelled') "
            "OR approval_grant_id IS NOT NULL",
            name="ck_reverse_scrap_needs_grant",
        ),
    )
    op.create_index("ix_reverse_document_no", "reverse_document", ["doc_no"])
    op.create_index("ix_reverse_document_state", "reverse_document", ["state"])

    op.create_table(
        "reverse_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("reverse_document.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.UniqueConstraint("document_id", "line_no", name="uq_reverse_line_no"),
        sa.CheckConstraint("qty > 0", name="ck_reverse_line_qty"),
    )
    op.create_index("ix_reverse_line_document", "reverse_line", ["document_id"])


def downgrade() -> None:
    bind = op.get_bind()
    posted = bind.execute(
        sa.text("SELECT count(*) FROM reverse_document WHERE state = 'posted'")
    ).scalar_one()
    if posted:
        raise RuntimeError("downgrade blocked: posted reverse documents exist")
    for table in ("reverse_line", "reverse_document", "return_variance",
                  "return_receipt", "return_line", "return_order"):
        op.drop_table(table)
    op.drop_index("ix_stock_hold_count_scope", table_name="stock_hold")
    op.drop_constraint("fk_stock_hold_count_scope", "stock_hold", type_="foreignkey")
    op.drop_column("stock_hold", "count_scope_id")
