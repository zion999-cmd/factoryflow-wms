"""P0005.2 rework: a task carries its plan as structured data, not as a note.

Repack tasks need a target container code, a HU type and an optional packaging spec. Parsing
those back out of a free-text note is not a contract - the note is for humans. `params` is
the task's structured instruction (JSON), so execution reads what was booked and can refuse
when reality no longer matches.

Additive and reversible.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("warehouse_task", sa.Column("params", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("warehouse_task", "params")
