"""P0004.2-D review fixes F01–F03.

**F02 — command-level idempotency (schema part).**
`outbound_allocation.command_ref` was unique, which made "one allocation command
covering two bins" impossible: the second row violated the constraint. The
command is the idempotent unit, not the row, so idempotency moves to
`outbound_allocation_command` and the column on the allocation merely records
which command produced it.

Historical rows (0013 and earlier) are migrated by grouping on `command_ref`:
one command row per distinct reference, keyed to the order, with a `legacy:<ref>`
payload marker. A replay of a legacy reference cannot be verified against a
payload, so the service refuses it with an idempotency conflict instead of
silently replaying — nothing historical is rewritten.

**F01 / F03** are service-side fixes; no schema change is needed for them.
"""

from __future__ import annotations

import hashlib

import sqlalchemy as sa

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "outbound_allocation_command",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("command_ref", sa.String(64), nullable=False),
        sa.Column(
            "outbound_order_id",
            sa.Integer(),
            sa.ForeignKey("outbound_order.id"),
            nullable=False,
        ),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("allocations", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("command_ref", name="uq_outbound_allocation_command"),
    )
    op.create_index(
        "ix_outbound_allocation_command_order",
        "outbound_allocation_command",
        ["outbound_order_id"],
    )

    # Backfill one command row per historical reference. The payload is not
    # recoverable, so it is marked `legacy:<ref>` — a replay of such a reference
    # is refused rather than guessed.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT a.command_ref,
                   MIN(l.order_id) AS order_id,
                   count(*) AS n
            FROM outbound_allocation a
            JOIN outbound_line l ON l.id = a.order_line_id
            GROUP BY a.command_ref
            """
        )
    ).all()
    for command_ref, order_id, count in rows:
        bind.execute(
            sa.text(
                """
                INSERT INTO outbound_allocation_command
                    (command_ref, outbound_order_id, payload_hash, allocations)
                VALUES (:ref, :order_id, :hash, :n)
                """
            ),
            {
                "ref": command_ref,
                "order_id": order_id,
                "hash": "legacy:" + hashlib.sha256(str(command_ref).encode()).hexdigest()[:56],
                "n": count,
            },
        )

    op.drop_constraint(
        "uq_outbound_allocation_cmd", "outbound_allocation", type_="unique"
    )
    op.create_index(
        "ix_outbound_allocation_cmd", "outbound_allocation", ["command_ref"]
    )


def downgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.execute(
        sa.text(
            """
            SELECT count(*) FROM (
                SELECT command_ref FROM outbound_allocation
                GROUP BY command_ref HAVING count(*) > 1
            ) AS g
            """
        )
    ).scalar_one()
    if duplicates:
        raise RuntimeError(
            "downgrade blocked: multi-row allocation commands exist; the old "
            "unique constraint cannot represent them"
        )
    op.drop_index("ix_outbound_allocation_cmd", table_name="outbound_allocation")
    op.create_unique_constraint(
        "uq_outbound_allocation_cmd", "outbound_allocation", ["command_ref"]
    )
    op.drop_index(
        "ix_outbound_allocation_command_order", table_name="outbound_allocation_command"
    )
    op.drop_table("outbound_allocation_command")
