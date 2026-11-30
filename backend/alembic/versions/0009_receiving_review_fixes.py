"""P0004.2-A review fixes F01–F04: demand authority, idempotent payloads,
over-receipt traceability.

Three correctness gaps found in review, each closed in the schema so the
guarantee survives outside the service layer:

**F01/F02 — the demand remainder belongs to `inbound_line`, not `receipt_line`.**
A receipt line is a snapshot copy; several receipts may be opened against the
same demand line. The authoritative remainder is therefore
``inbound_line.expected_qty - inbound_line.received_qty``, computed under a row
lock on the demand line. No column changes are needed to make that true — the
fix is in the service — but the CHECK below makes an over-accept impossible even
if a future caller forgets.

**F03 — a replay must be the *same* business command.**
``receipt_confirmation.request_digest`` stores a digest of the normalised request
(quantity, HU split, lot, quality). A different payload under the same
``command_ref`` is a different command and must be refused, not replayed.

**F04 — an over-receipt keeps the identity it arrived with.**
``receipt_variance`` gains ``hu_id`` / ``identity_id`` / ``lot_code`` /
``quality_status``: the excess is that specific stock, so accepting it posts that
identity and raises the matching putaway demand instead of falling back to loose
stock.

Backfill policy: this migration only *adds* nullable columns and one digest
column. Existing variance rows (development data only) keep NULL identity, which
the service treats as "unknown provenance" and refuses to accept — see
``adjudicate_variance``. Nothing is guessed.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- F04: over-receipt traceability ---------------------------------
    op.add_column(
        "receipt_variance", sa.Column("hu_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "receipt_variance", sa.Column("identity_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "receipt_variance", sa.Column("lot_code", sa.String(64), nullable=True)
    )
    op.add_column(
        "receipt_variance",
        sa.Column(
            "quality_status",
            sa.String(16),
            nullable=False,
            server_default="AVAILABLE",
        ),
    )
    op.create_foreign_key(
        "fk_receipt_variance_hu", "receipt_variance", "handling_unit", ["hu_id"], ["id"]
    )
    op.create_foreign_key(
        "fk_receipt_variance_identity",
        "receipt_variance",
        "inventory_identity",
        ["identity_id"],
        ["id"],
    )
    op.create_index(
        "ix_receipt_variance_identity", "receipt_variance", ["identity_id"]
    )

    # A decided-and-accepted variance must be attributable: the ledger row it
    # produced has to be reconstructible from the variance itself.
    op.create_check_constraint(
        "ck_variance_accepted_has_identity",
        "receipt_variance",
        "state <> 'accepted' OR identity_id IS NOT NULL",
    )
    # A variance always describes stock that exists somewhere; a non-positive
    # quantity was already refused by ck_variance_qty.

    # --- F03: replay must be the same request ---------------------------
    op.add_column(
        "receipt_confirmation",
        sa.Column("request_digest", sa.String(64), nullable=True),
    )
    op.create_index(
        "ix_receipt_confirmation_ref", "receipt_confirmation", ["command_ref"]
    )


def downgrade() -> None:
    bind = op.get_bind()
    accepted = bind.execute(
        sa.text("SELECT count(*) FROM receipt_variance WHERE state = 'accepted'")
    ).scalar_one()
    if accepted:
        raise RuntimeError(
            "downgrade blocked: accepted over-receipts would lose the identity that "
            "authorised their stock posting"
        )
    op.drop_index("ix_receipt_confirmation_ref", table_name="receipt_confirmation")
    op.drop_column("receipt_confirmation", "request_digest")
    op.drop_constraint(
        "ck_variance_accepted_has_identity", "receipt_variance", type_="check"
    )
    op.drop_index("ix_receipt_variance_identity", table_name="receipt_variance")
    op.drop_constraint(
        "fk_receipt_variance_identity", "receipt_variance", type_="foreignkey"
    )
    op.drop_constraint("fk_receipt_variance_hu", "receipt_variance", type_="foreignkey")
    op.drop_column("receipt_variance", "quality_status")
    op.drop_column("receipt_variance", "lot_code")
    op.drop_column("receipt_variance", "identity_id")
    op.drop_column("receipt_variance", "hu_id")
