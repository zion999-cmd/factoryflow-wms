"""Warehouse-scoped advisory locks shared by every stock-occupancy path.

P0004.1.1-R01.1 §1: reservation writers (create/release/fulfil), HU relocation
and `rebuild_reserved` must all use the **same** lock key so that a rebuild is
mutually exclusive with business writes. Keeping the helpers here avoids a
service-import cycle between `hu_service` and `reservation_service`.

Protocol:
    writers  -> pg_advisory_xact_lock_shared(namespace, warehouse_id)
    rebuild  -> pg_advisory_xact_lock(namespace, warehouse_id)   (exclusive)
Both are transaction-scoped, so they are released on commit/rollback.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

#: Stable constant; never change without a data-level migration of in-flight work.
RESERVATION_LOCK_NS = 0x5253  # 'RS'


def acquire_write_lock(session: Session, warehouse_id: int) -> None:
    """Shared mode: many writers may proceed concurrently."""
    session.execute(
        text("SELECT pg_advisory_xact_lock_shared(:ns, :wh)"),
        {"ns": RESERVATION_LOCK_NS, "wh": warehouse_id},
    )


def acquire_rebuild_lock(session: Session, warehouse_id: int) -> None:
    """Exclusive mode: blocks writers and other rebuilds."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :wh)"),
        {"ns": RESERVATION_LOCK_NS, "wh": warehouse_id},
    )


def assert_lock_held_for_warehouse(warehouse_id: int | None) -> int:
    """Every occupancy change must name its warehouse; None is a bug."""
    if warehouse_id is None:
        raise ValueError("warehouse_id is required for stock-occupancy locking")
    return warehouse_id
