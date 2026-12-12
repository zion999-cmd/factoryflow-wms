"""P0007 review closure: real configuration versions.

The review found the guard reporting `expected_version = 1` for objects that have no version
column, which is not version control at all. Four tables that carry behaviour or physical facts
get an explicit version, bumped by the guarded write path:

* `zone`           - kind/mixing decide whether stock may be promised;
* `location`       - capacity, weight, volume, mixing, access, storage mode;
* `product`        - unit weight/volume and category take part in storage limits;
* `hu_type`        - mixing policy, nesting and physical limits;
* `location_type`  - its kind and allocatability drive placement.

Existing rows start at 1: every configuration as it stands is "version 1" of itself. Nothing is
rewritten, no business fact is touched.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

_TABLES = ("zone", "location", "product", "hu_type", "location_type")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("version", sa.Integer, nullable=False,
                                       server_default="1"))


def downgrade() -> None:
    for table in _TABLES:
        op.drop_column(table, "version")
