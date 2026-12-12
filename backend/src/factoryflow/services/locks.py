"""Warehouse-scoped advisory locks shared by every stock-occupancy path.

P0004.1.1-R01.1 §1: reservation writers (create/release/fulfil), HU relocation
and `rebuild_reserved` must all use the **same** lock key so that a rebuild is
mutually exclusive with business writes. Keeping the helpers here avoids a
service-import cycle between `hu_service` and `reservation_service`.

Two levels, both transaction-scoped:

  * ``acquire_write_lock``  — SHARED. Row-level mutations that re-validate what
    they touch under a row lock: reservation create/release/fulfil.
  * ``acquire_scope_lock``  — EXCLUSIVE. Operations whose effect spans many
    balance rows and therefore cannot be made safe by per-row validation alone:
    hold create/release, HU family moves and `rebuild_reserved`.

Sharing one key namespace keeps the two levels mutually exclusive: an exclusive
scope lock waits for all shared writers, and no shared writer starts meanwhile.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

#: Stable constant; never change without a data-level migration of in-flight work.
RESERVATION_LOCK_NS = 0x5253  # 'RS'
#: A second, independent namespace for per-command serialisation (P0004.2-A F03).
COMMAND_LOCK_NS = 0x434D  # 'CM'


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


#: Scope-level mutations use the same key, so they exclude both writers and each
#: other. A named alias keeps the call sites self-documenting.
acquire_scope_lock = acquire_rebuild_lock


def assert_lock_held_for_warehouse(warehouse_id: int | None) -> int:
    """Every occupancy change must name its warehouse; None is a bug."""
    if warehouse_id is None:
        raise ValueError("warehouse_id is required for stock-occupancy locking")
    return warehouse_id


#: Namespace for platform administration state (roles, last administrator). A single fixed key:
#: administrative changes are rare and must be serialised with each other, not per object.
ADMIN_LOCK_NS = 0x4144  # 'AD'


def acquire_admin_lock(session: Session) -> None:
    """Serialise changes to platform administration state (P0007 review §4).

    Role permission replacement, role disabling and the "last administrator" check are three
    views of one invariant. Two administrators revoking each other's `admin.identity` at the same
    time must not both succeed, so they take this lock before reading the roles they are about to
    change. It is a *transaction* lock: released on commit or rollback, and it never mixes with the
    warehouse protocol (business writers do not take it and are not blocked by it).
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(:ns, 0)"), {"ns": ADMIN_LOCK_NS}
    )


#: Namespace for *configuration management*: shared behaviour changes and warehouse creation.
CONFIG_LOCK_NS = 0x4346  # 'CF'


def acquire_config_lock(session: Session) -> None:
    """Serialise shared-configuration changes with warehouse creation (P0007 §3.4).

    A shared fact (product weight, HU type nesting, location-type kind) applies to warehouses
    that do not exist yet, so the locked set cannot be "the warehouses that hold stock today":
    a warehouse created between the check and the write would escape the protection. Both the
    shared change and `create_warehouse` take this transaction lock first, then the per-warehouse
    locks in id order - one protocol, no second lock family.
    """
    session.execute(text("SELECT pg_advisory_xact_lock(:ns, 0)"), {"ns": CONFIG_LOCK_NS})


def acquire_command_lock(session: Session, command_ref: str) -> None:
    """Serialise replays of one idempotent command (F03).

    Two terminals retrying the same ``command_ref`` at the same time would both
    observe "no previous confirmation" and both try to post. Serialising on the
    command itself means the second one waits, then sees the first one's row and
    either replays it (identical payload) or reports a conflict (different
    payload). Deliberately a *different* namespace from the warehouse lock: it
    must not interfere with the stock-occupancy protocol.
    """
    if not command_ref:
        raise ValueError("command_ref is required for command locking")
    session.execute(
        text("SELECT pg_advisory_xact_lock(:ns, hashtext(:ref))"),
        {"ns": COMMAND_LOCK_NS, "ref": command_ref},
    )
