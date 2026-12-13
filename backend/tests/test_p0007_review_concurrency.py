"""P0007 foundation review §4 — administration concurrency against a real PostgreSQL.

The invariant under test: **there is always at least one usable platform administrator**, and two
administrators editing the same role cannot both win. These tests use independent database
sessions (not one session with threads), because the mechanism being tested is a transaction lock
plus a row lock; a single session would prove nothing.

Scenarios:

* A — two administrators revoke each other's `admin.identity` at the same time: exactly one wins
  and an active administrator remains.
* B — two administrators replace the same role from the same version: one succeeds, the other is
  refused with a version conflict.
* C — disabling a role races a permission replacement: the final state is consistent (a disabled
  role grants nothing, and the loser is refused rather than silently applied).
"""

from __future__ import annotations

import os
import threading
from decimal import Decimal
from typing import Callable

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.errors import AppError, ConflictError
from factoryflow.identity import (
    AppPrincipal,
    AppRole,
    AppRolePermission,
    create_principal,
    create_role,
    grant_role,
    principal_permissions,
    replace_role_permissions,
    set_role_active,
)
from factoryflow.services.locks import acquire_admin_lock


def _sessions(engine, count: int = 2) -> list[Session]:
    """Independent sessions: one connection each, like two administrators on two machines."""
    return [Session(engine) for _ in range(count)]


def _purge(session: Session, code_prefix: str) -> None:
    for role in session.scalars(
            select(AppRole).where(AppRole.code.like(f"{code_prefix}%"))).all():
        for row in session.scalars(select(AppRolePermission).where(
                AppRolePermission.role_id == role.id)).all():
            session.delete(row)
        session.flush()
        session.delete(role)
    session.commit()


def _role(session: Session, code: str) -> AppRole:
    return session.scalar(select(AppRole).where(AppRole.code == code))


def _run_pair(engine, first: Callable[[Session], object],
              second: Callable[[Session], object]) -> list[object]:
    """Run two functions on two sessions, connected to the same database, at the same time."""
    sessions = _sessions(engine)
    results: list[object] = [None, None]
    ready = threading.Barrier(2)

    def runner(index: int, action: Callable[[Session], object]) -> None:
        session = sessions[index]
        try:
            ready.wait(timeout=10)
            results[index] = action(session)
        except Exception as error:  # noqa: BLE001 - the test inspects the refusal type
            results[index] = error
        finally:
            try:
                session.rollback()
            finally:
                session.close()

    threads = [threading.Thread(target=runner, args=(index, action))
               for index, action in enumerate((first, second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return results


def _park_other_admin_roles(session: Session, *, keep: list[str]) -> list[tuple[int, str]]:
    """Temporarily remove admin.identity from every other role; returns what to restore."""
    parked: list[tuple[int, str]] = []
    for role in session.scalars(select(AppRole).where(AppRole.code.notin_(keep))).all():
        for row in session.scalars(select(AppRolePermission).where(
                AppRolePermission.role_id == role.id,
                AppRolePermission.permission == "admin.identity")).all():
            parked.append((role.id, row.permission))
            session.delete(row)
    session.commit()
    return parked


def _restore_parked_roles(session: Session, parked: list[tuple[int, str]]) -> None:
    for role_id, permission in parked:
        session.add(AppRolePermission(role_id=role_id, permission=permission))
    session.commit()


def _usable_admin_count(session: Session, role_codes: list[str]) -> int:
    """Active principals holding an active role that carries admin.identity."""
    total = 0
    for code in role_codes:
        role = _role(session, code)
        if role is None or not role.active:
            continue
        permissions = {row.permission for row in session.scalars(
            select(AppRolePermission).where(AppRolePermission.role_id == role.id)).all()}
        if "admin.identity" not in permissions:
            continue
        from factoryflow.identity import AppPrincipalRole

        holders = session.scalars(
            select(AppPrincipal.code)
            .join(AppPrincipalRole, AppPrincipalRole.principal_id == AppPrincipal.id)
            .where(AppPrincipalRole.role_id == role.id)).all()
        total += sum(1 for principal_code in holders
                     if session.scalar(select(AppPrincipal.status).where(
                         AppPrincipal.code == principal_code)) == "active")
    return total


def test_a_concurrent_admin_revocation_keeps_one_usable_administrator(engine, db):
    """A: both administrators try to strip the other; the lock makes it a sequence."""
    prefix = f"reviewA-{os.getpid()}"
    _purge(db, prefix)
    role_a = create_role(db, code=f"{prefix}-a", name="admin a",
                         permissions={"admin.identity", "*.global", "masterdata.read"})
    role_b = create_role(db, code=f"{prefix}-b", name="admin b",
                         permissions={"admin.identity", "*.global", "masterdata.read"})
    principal_a = create_principal(db, code=f"{prefix}-pa", kind="user",
                                   password="password-12345")
    principal_b = create_principal(db, code=f"{prefix}-pb", kind="user",
                                   password="password-12345")
    grant_role(db, code=principal_a.code, role_code=role_a.code, actor="test")
    grant_role(db, code=principal_b.code, role_code=role_b.code, actor="test")
    db.commit()

    # Isolate the invariant: park every *other* role that carries admin.identity, so the answer
    # depends only on the two administrators this test creates (otherwise another test's admin
    # legitimately keeps the platform alive and both revocations would pass).
    parked = _park_other_admin_roles(db, keep=[role_a.code, role_b.code])
    try:
        assert _usable_admin_count(db, [role_a.code, role_b.code]) == 2

        def revoke(target_role: str, remaining: set[str]):
            def action(session: Session) -> str:
                from factoryflow.api.capability_api import _guard_last_admin

                acquire_admin_lock(session)
                role = session.scalar(select(AppRole).where(AppRole.code == target_role)
                                      .with_for_update())
                _guard_last_admin(session, code=target_role, requested=remaining)
                replace_role_permissions(session, code=target_role, permissions=remaining,
                                         expected_version=role.version, actor="test")
                session.commit()
                return "committed"

            return action

        results = _run_pair(engine,
                            revoke(role_a.code, {"*.global", "masterdata.read"}),
                            revoke(role_b.code, {"*.global", "masterdata.read"}))

        committed = [item for item in results if item == "committed"]
        refused = [item for item in results if isinstance(item, AppError)]
        # Both committed would be a failure of the invariant; both refused would lock the
        # platform out of its own management.
        assert len(committed) == 1, results
        assert len(refused) == 1 and "administrator" in str(refused[0]), results
        db.expire_all()
        assert _usable_admin_count(db, [role_a.code, role_b.code]) >= 1
        assert db.scalar(select(AppPrincipal.status).where(
            AppPrincipal.code == principal_a.code)) == "active"
    finally:
        _restore_parked_roles(db, parked)


def test_b_same_version_role_edits_admit_exactly_one(engine, db):
    """B: two editors replace the same role from the same version."""
    prefix = f"reviewB-{os.getpid()}"
    _purge(db, prefix)
    role = create_role(db, code=f"{prefix}-role", name="editable",
                       permissions={"masterdata.read"})
    db.commit()
    version = role.version

    def replace(permissions: set[str]):
        def action(session: Session) -> str:
            acquire_admin_lock(session)
            replace_role_permissions(session, code=f"{prefix}-role",
                                     permissions=permissions, expected_version=version,
                                     actor="test")
            session.commit()
            return "committed"

        return action

    results = _run_pair(engine, replace({"masterdata.read", "inbound.read"}),
                        replace({"masterdata.read", "outbound.read"}))
    committed = [item for item in results if item == "committed"]
    conflicts = [item for item in results if isinstance(item, ConflictError)]
    assert len(committed) == 1, results
    assert len(conflicts) == 1, results
    db.expire_all()
    role = _role(db, f"{prefix}-role")
    # One edit won outright; the version moved exactly once and the permissions are that winner's.
    assert role.version >= version + 1
    permissions = {row.permission for row in db.scalars(
        select(AppRolePermission).where(AppRolePermission.role_id == role.id)).all()}
    assert permissions in ({"masterdata.read", "inbound.read"},
                           {"masterdata.read", "outbound.read"})


def test_c_disable_racing_a_permission_replacement_ends_consistent(engine, db):
    """C: disabling a role while another administrator replaces its permissions."""
    prefix = f"reviewC-{os.getpid()}"
    _purge(db, prefix)
    role = create_role(db, code=f"{prefix}-role", name="racy",
                       permissions={"masterdata.read", "stock.read"})
    principal = create_principal(db, code=f"{prefix}-p", kind="user",
                                 password="password-12345")
    grant_role(db, code=principal.code, role_code=role.code, actor="test")
    db.commit()
    version = role.version

    def disable(session: Session) -> str:
        acquire_admin_lock(session)
        set_role_active(session, code=f"{prefix}-role", active=False,
                        expected_version=version, actor="test")
        session.commit()
        return "disabled"

    def replace(session: Session) -> str:
        acquire_admin_lock(session)
        replace_role_permissions(session, code=f"{prefix}-role",
                                 permissions={"masterdata.read"}, expected_version=version,
                                 actor="test")
        session.commit()
        return "replaced"

    results = _run_pair(engine, disable, replace)
    committed = [item for item in results if item in ("disabled", "replaced")]
    conflicts = [item for item in results if isinstance(item, ConflictError)]
    # Exactly one side wins the same version; the other is refused, never silently applied.
    assert len(committed) == 1, results
    assert len(conflicts) == 1, results

    db.expire_all()
    role = _role(db, f"{prefix}-role")
    permissions = {row.permission for row in db.scalars(
        select(AppRolePermission).where(AppRolePermission.role_id == role.id)).all()}
    # Whatever the order, the effective permissions of a disabled role are none: the resolver
    # filters disabled roles, so a stale permission row can never grant anything.
    effective = principal_permissions(db, db.scalar(
        select(AppPrincipal).where(AppPrincipal.code == principal.code)))
    if not role.active:
        assert effective == frozenset(), (permissions, effective)
    else:
        assert effective == permissions, (permissions, effective)


# --------------------------------------------------------------------------- §2 identity closure

def _make_admin(session: Session, prefix: str, suffix: str) -> tuple[str, str]:
    role = create_role(session, code=f"{prefix}-role-{suffix}", name=f"admin {suffix}",
                       permissions={"admin.identity", "*.global", "masterdata.read"})
    code = f"{prefix}-p-{suffix}"
    principal = create_principal(session, code=code, kind="user", password="password-12345")
    grant_role(session, code=principal.code, role_code=role.code, actor="test")
    session.commit()
    return role.code, principal.code


def test_d_principal_disable_and_role_revoke_race_keeps_one_administrator(engine, db):
    """Two different management entrances, at the same time: neither may empty the platform."""
    prefix = f"reviewD-{os.getpid()}"
    _purge(db, prefix)
    for code in list(db.scalars(select(AppRole).where(
            AppRole.code.like(f"{prefix}%"))).all()):
        db.delete(code)
    db.commit()
    role_a, principal_a = _make_admin(db, prefix, "a")
    role_b, principal_b = _make_admin(db, prefix, "b")
    parked = _park_other_admin_roles(db, keep=[role_a, role_b])
    try:
        assert _usable_admin_count(db, [role_a, role_b]) == 2

        def disable_principal(session: Session) -> str:
            from factoryflow.api.capability_api import _guard_last_admin_principal

            acquire_admin_lock(session)
            _guard_last_admin_principal(session, code=principal_a, disabling=True)
            from factoryflow.identity import set_status

            set_status(session, code=principal_a, status="disabled", actor="test")
            session.commit()
            return "disabled"

        def revoke_role(session: Session) -> str:
            from factoryflow.api.capability_api import _guard_last_admin_principal

            acquire_admin_lock(session)
            _guard_last_admin_principal(session, code=principal_b, revoking_role=role_b)
            from factoryflow.identity import revoke_role as _revoke

            _revoke(session, code=principal_b, role_code=role_b, actor="test")
            session.commit()
            return "revoked"

        results = _run_pair(engine, disable_principal, revoke_role)
        committed = [item for item in results if item in ("disabled", "revoked")]
        refused = [item for item in results if isinstance(item, AppError)]
        assert len(committed) == 1, results
        assert len(refused) == 1 and "administrator" in str(refused[0]), results
        db.expire_all()
        assert _usable_admin_count(db, [role_a, role_b]) >= 1
    finally:
        _restore_parked_roles(db, parked)


def test_e_disabling_the_last_administrator_is_refused(db):
    prefix = f"reviewE-{os.getpid()}"
    _purge(db, prefix)
    role, principal = _make_admin(db, prefix, "only")
    parked = _park_other_admin_roles(db, keep=[role])
    try:
        from factoryflow.api.capability_api import _guard_last_admin_principal
        from factoryflow.identity import set_status

        with pytest.raises(ConflictError):
            _guard_last_admin_principal(db, code=principal, disabling=True)
        with pytest.raises(ConflictError):
            _guard_last_admin_principal(db, code=principal, revoking_role=role)
        # Nothing was changed by the refused checks.
        status = db.scalar(select(AppPrincipal.status).where(
            AppPrincipal.code == principal))
        assert status == "active"
    finally:
        _restore_parked_roles(db, parked)


# --------------------------------------------------------------------------- deterministic interleavings

def _location_fixture(db, code: str, *, stock: str | None = "10"):
    from decimal import Decimal as D

    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, \
        Warehouse

    warehouse = Warehouse(code=f"WH-{code}", name=code)
    db.add(warehouse)
    db.flush()
    owner = Owner(code=f"OW-{code}", name=code)
    db.add(owner)
    db.flush()
    location = Location(warehouse_id=warehouse.id, code=f"L-{code}", name=code, kind="shelf",
                        max_weight=D("800"))
    db.add(location)
    db.flush()
    product = Product(sku=f"SKU-{code}", name=code, uom="EA", owner_id=owner.id,
                      unit_net_weight_kg=D("10"))
    db.add(product)
    db.flush()
    identity = InventoryIdentity(owner_id=owner.id, product_id=product.id, uom="EA",
                                quality_status="AVAILABLE")
    db.add(identity)
    db.flush()
    if stock is not None:
        db.add(StockBalance(warehouse_id=warehouse.id, location_id=location.id,
                            product_id=product.id, uom="EA", identity_id=identity.id,
                            on_hand=D(stock)))
    db.commit()
    return warehouse, owner, location, product, identity


def test_f_preview_then_stock_change_is_refused(db):
    """A preview authorises a change against *those* facts; more stock invalidates it."""
    from decimal import Decimal as D

    from factoryflow.domain.models import InventoryIdentity, StockBalance
    from factoryflow.errors import ConflictError
    from factoryflow.services import config_guard

    warehouse, owner, location, _product, _identity = _location_fixture(db, "F")
    scope = _scope_global(warehouse.id, owner.id)
    preview = config_guard.preview(db, scope=scope, entity="location",
                                   entity_id=location.id, changes={"max_weight": "500"})
    assert preview["allowed"] is True   # 10 units x 10 kg = 100 kg

    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == _product.id))
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id))
    balance.on_hand = D("80")          # 800 kg now stands there
    db.commit()

    with pytest.raises(ConflictError):
        config_guard.apply_change(db, scope=scope, entity="location", entity_id=location.id,
                                  changes={"max_weight": "500"},
                                  expected_digest=preview["digest"], actor="test")


def test_g_import_preview_then_target_change_is_refused(db):
    """The batch digest binds the target rows and their versions, not just the file."""
    from factoryflow.errors import ConflictError
    from factoryflow.services import onboarding_service

    warehouse, owner, location, product, _identity = _location_fixture(db, "G")
    scope = _scope_global(warehouse.id, owner.id)
    rows = [{"code": product.sku, "update": True, "unit_net_weight_kg": "11"}]
    preview = onboarding_service.preview_import(
        db, scope=scope, dataset="product", rows=rows, actor="test")
    assert preview["summary"]["update"] == 1

    # Someone edits the same product between preview and apply.
    product.unit_net_weight_kg = product.unit_net_weight_kg + 1
    product.version = (product.version or 1) + 1
    db.commit()

    with pytest.raises(ConflictError):
        onboarding_service.apply_import(db, scope=scope, dataset="product", rows=rows,
                                        expected_digest=preview["digest"], actor="test")


def test_h_warehouse_creation_waits_for_the_configuration_lock(engine, db):
    """Warehouse creation and a shared change serialise on the same management lock."""
    import threading
    import time

    from factoryflow.domain.models import Warehouse
    from factoryflow.services import masterdata_service
    from factoryflow.services.locks import acquire_config_lock

    holder = Session(engine)
    try:
        acquire_config_lock(holder)          # transaction lock, held until commit
        started = threading.Event()
        finished = threading.Event()

        def create() -> None:
            worker = Session(engine)
            try:
                acquire_config_lock(worker)   # must wait for the holder
                masterdata_service.create_warehouse(worker, code="WH-LOCKED", name="locked")
                worker.commit()
                finished.set()
            finally:
                worker.close()

        thread = threading.Thread(target=create)
        thread.start()
        started.wait(0.5)
        time.sleep(0.5)
        assert not finished.is_set(), "warehouse creation did not wait for the config lock"
        holder.commit()                      # release
        finished.wait(10)
        thread.join(10)
        assert finished.is_set()
        assert db.scalar(select(Warehouse).where(Warehouse.code == "WH-LOCKED")) is not None
    finally:
        holder.close()


def _scope_global(warehouse_id: int, owner_id: int):
    from test_p0007_foundation import _scope

    return _scope({"masterdata.write"}, warehouses={warehouse_id}, owners={owner_id},
                  global_scope=True)


def _first_inbound(engine, warehouse_id: int, location_id: int, product_id: int,
                   identity_id: int, qty) -> None:
    """The stock write a receipt confirmation performs, under the lock it takes.

    `inbound_service.confirm_receipt_line` holds `acquire_write_lock` (shared) for the warehouse
    while it writes the balance; this helper holds the same lock so the interleaving is the real
    one, not a simulation with a different protocol.
    """
    from datetime import datetime, timezone

    from factoryflow.domain.models import StockBalance, StockLedger
    from factoryflow.services.locks import acquire_write_lock

    session = Session(engine)
    try:
        acquire_write_lock(session, warehouse_id)
        balance = session.scalar(select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id))
        if balance is None:
            session.add(StockBalance(warehouse_id=warehouse_id, location_id=location_id,
                                     product_id=product_id, uom="EA", identity_id=identity_id,
                                     on_hand=qty))
        else:
            balance.on_hand = balance.on_hand + qty
        session.add(StockLedger(warehouse_id=warehouse_id, location_id=location_id,
                                product_id=product_id, qty_change=qty, uom="EA",
                                movement_type="receipt", actor="tester",
                                at=datetime.now(timezone.utc)))
        session.commit()
    finally:
        session.close()


#: The two advisory namespaces under test, mirrored from `services/locks.py` for the evidence
#: query. They are read-only constants here; the protocol itself is not duplicated.
RESERVATION_NS = 0x5253
CONFIG_NS = 0x4346


def _lock_state(observer: Session, *, namespace: int, key: int) -> dict:
    """PostgreSQL's own view of one advisory lock: who holds it, who is queued behind it."""
    rows = observer.execute(text(
        "select pid, granted from pg_locks where locktype = 'advisory' "
        "and classid::bigint = :ns and objid::bigint = :key order by pid"),
        {"ns": namespace, "key": key}).all()
    return {"holders": [int(pid) for pid, granted in rows if granted],
            "waiting": [int(pid) for pid, granted in rows if not granted]}


def _wait_for_lock_wait(engine, *, namespace: int, key: int, holder_pid: int,
                        timeout: float = 15.0) -> dict:
    """Poll `pg_locks` until somebody is queued behind the lock `holder_pid` owns.

    The timeout is a hang guard, never the evidence: success requires a *not granted* row in
    PostgreSQL for the same key, with the holder named next to it.
    """
    import time

    observer = Session(engine)
    try:
        observer.execute(text("set transaction isolation level read committed"))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            observer.rollback()          # fresh snapshot for every look
            state = _lock_state(observer, namespace=namespace, key=key)
            if holder_pid in state["holders"] and state["waiting"]:
                return state
            time.sleep(0.05)
        raise AssertionError(
            f"nobody waited for advisory lock ({namespace:#x}, {key}) held by pid {holder_pid}")
    finally:
        observer.close()


def _pid_of(session: Session) -> int:
    return int(session.execute(text("select pg_backend_pid()")).scalar_one())


def _start(action) -> tuple[threading.Thread, dict]:
    """Start a worker and hand back a handle that reports *why* it stopped.

    The worker announces "I am running" through a barrier-free event, and its outcome (including
    the exception type) is captured so the test can assert on the refusal instead of on a timeout.
    """
    outcome: dict = {"started": threading.Event()}

    def runner() -> None:
        outcome["started"].set()
        try:
            outcome["value"] = action()
            outcome["result"] = "ok"
        except Exception as error:            # noqa: BLE001 - the assertion inspects the type
            outcome["result"] = type(error).__name__
            outcome["detail"] = str(error)

    thread = threading.Thread(target=runner)
    thread.start()
    assert outcome["started"].wait(timeout=10), "the worker thread never started"
    return thread, outcome


def _receipt_worker(engine, *, warehouse_id: int, location_id: int, product_id: int,
                    identity_id: int, qty, outcome: dict) -> None:
    """A first receipt: shared warehouse lock, then the stock row the confirmation writes."""
    from datetime import datetime, timezone

    from factoryflow.services.locks import acquire_write_lock

    session = Session(engine)
    try:
        acquire_write_lock(session, warehouse_id)
        # The lock is held from here until commit, exactly as `confirm_receipt_line` holds it.
        outcome["pid"] = _pid_of(session)
        balance = session.scalar(select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id))
        if balance is None:
            session.add(StockBalance(warehouse_id=warehouse_id, location_id=location_id,
                                     product_id=product_id, uom="EA", identity_id=identity_id,
                                     on_hand=qty))
        else:
            balance.on_hand = balance.on_hand + qty
        session.add(StockLedger(warehouse_id=warehouse_id, location_id=location_id,
                                product_id=product_id, qty_change=qty, uom="EA",
                                movement_type="receipt", actor="tester",
                                at=datetime.now(timezone.utc)))
        session.commit()
    finally:
        session.close()


def test_i_configuration_change_commits_first(engine, db):
    """Order 1: the configuration change holds the locks, the first receipt waits for it.

    The wait is proven from PostgreSQL's lock state, not from a sleep: the receipt's backend is
    seen blocked on the reservation namespace while the change owns it. After the change commits
    the receipt proceeds and sees the new configuration.
    """
    from factoryflow.domain.models import Location
    from factoryflow.services import config_guard
    from factoryflow.services.locks import acquire_config_lock

    warehouse, owner, location, product, identity = _location_fixture(db, "I", stock=None)
    scope = _scope_global(warehouse.id, owner.id)
    preview = config_guard.preview(db, scope=scope, entity="location",
                                   entity_id=location.id,
                                   changes={"capacity": "40", "capacity_uom": "PLT"})
    assert preview["allowed"] is True

    acquire_config_lock(db)
    config_guard.apply_change(db, scope=scope, entity="location", entity_id=location.id,
                              changes={"capacity": "40", "capacity_uom": "PLT"},
                              expected_digest=preview["digest"], actor="tester")
    change_pid = _pid_of(db)

    holder: dict = {}

    def receipt() -> None:
        _receipt_worker(engine, warehouse_id=warehouse.id, location_id=location.id,
                        product_id=product.id, identity_id=identity.id,
                        qty=Decimal("5"), outcome=holder)

    thread, recorded = _start(receipt)
    try:
        # Wait until the receipt's backend is blocked on the warehouse advisory lock that the
        # configuration transaction holds, and prove it is *this* transaction holding it.
        state = _wait_for_lock_wait(engine, namespace=RESERVATION_NS, key=warehouse.id,
                                    holder_pid=change_pid)
        assert state["waiting"], "the receipt did not block on the warehouse lock"
        assert thread.is_alive()
    finally:
        db.commit()                        # release: the change lands
    thread.join(20)
    assert not thread.is_alive()
    assert recorded.get("result") == "ok", recorded

    db.expire_all()
    assert db.get(Location, location.id).capacity == Decimal("40.0000")
    assert db.scalar(select(func.sum(StockBalance.on_hand)).where(
        StockBalance.location_id == location.id)) == Decimal("5")

    # And the receipt invalidates a preview that was taken before it.
    stale = config_guard.preview(db, scope=scope, entity="location", entity_id=location.id,
                                 changes={"max_weight": "400"})
    _first_inbound(engine, warehouse.id, location.id, product.id, identity.id, Decimal("1"))
    with pytest.raises(ConflictError):
        config_guard.apply_change(db, scope=scope, entity="location", entity_id=location.id,
                                  changes={"max_weight": "400"},
                                  expected_digest=stale["digest"], actor="tester")


def test_j_first_inbound_commits_first_and_the_change_revalidates(engine, db):
    """Order 2: the receipt commits first; the change waits, then refuses on the new facts.

    The change's backend is seen blocked on the same warehouse lock the receipt holds, and once
    released it re-evaluates against the stock that arrived — 50 kg does not fit under 40 kg.
    """
    from datetime import datetime, timezone

    from factoryflow.domain.models import Location
    from factoryflow.services import config_guard
    from factoryflow.services.locks import acquire_write_lock

    warehouse, owner, location, product, identity = _location_fixture(db, "J", stock=None)
    scope = _scope_global(warehouse.id, owner.id)
    preview = config_guard.preview(db, scope=scope, entity="location",
                                   entity_id=location.id, changes={"max_weight": "40"})
    assert preview["allowed"] is True

    holder = Session(engine)
    try:
        acquire_write_lock(holder, warehouse.id)          # the receipt, in flight
        holder.add(StockBalance(warehouse_id=warehouse.id, location_id=location.id,
                                product_id=product.id, uom="EA", identity_id=identity.id,
                                on_hand=Decimal("5")))
        holder.add(StockLedger(warehouse_id=warehouse.id, location_id=location.id,
                               product_id=product.id, qty_change=Decimal("5"), uom="EA",
                               movement_type="receipt", actor="tester",
                               at=datetime.now(timezone.utc)))
        holder.flush()
        receipt_pid = _pid_of(holder)

        def change() -> None:
            session = Session(engine)
            try:
                config_guard.apply_change(session, scope=scope, entity="location",
                                          entity_id=location.id, changes={"max_weight": "40"},
                                          expected_digest=preview["digest"], actor="tester")
                session.commit()
            finally:
                session.close()

        thread, recorded = _start(change)
        try:
            # The configuration change waits on the warehouse lock held by the receipt.
            state = _wait_for_lock_wait(engine, namespace=RESERVATION_NS, key=warehouse.id,
                                        holder_pid=receipt_pid)
            assert state["waiting"], "the configuration change did not block on the warehouse lock"
            assert thread.is_alive()
        finally:
            holder.commit()                                # the receipt lands
        thread.join(20)
        assert not thread.is_alive()
    finally:
        holder.close()

    # It waited, then judged the new facts.
    assert recorded.get("result") in ("ValidationError", "ConflictError"), recorded
    db.expire_all()
    fresh = db.get(Location, location.id)
    assert fresh.max_weight == Decimal("800.0000"), "the refused change must not have landed"
    assert fresh.version == 1
    assert db.scalar(select(func.sum(StockBalance.on_hand)).where(
        StockBalance.location_id == location.id)) == Decimal("5")


def test_j2_a_shared_configuration_change_waits_on_the_configuration_lock(engine, db):
    """A second order for the other lock: warehouse creation and a shared change serialise."""
    import time

    from factoryflow.domain.models import Warehouse
    from factoryflow.services.locks import acquire_config_lock

    holder = Session(engine)
    finished: dict = {}
    try:
        acquire_config_lock(holder)
        holder_pid = _pid_of(holder)

        def create() -> None:
            from factoryflow.services import masterdata_service

            session = Session(engine)
            try:
                masterdata_service.create_warehouse(session, code="WH-LOCK-WAIT",
                                                    name="waits for the lock")
                session.commit()
            finally:
                session.close()

        thread, recorded = _start(create)
        try:
            state = _wait_for_lock_wait(engine, namespace=CONFIG_NS, key=0,
                                        holder_pid=holder_pid)
            assert state["waiting"], "warehouse creation did not block on the configuration lock"
            assert thread.is_alive()
        finally:
            holder.commit()
        thread.join(20)
        assert not thread.is_alive()
    finally:
        holder.close()

    assert recorded.get("result") == "ok", recorded
    assert db.scalar(select(Warehouse).where(Warehouse.code == "WH-LOCK-WAIT")) is not None
    time.sleep(0)      # no timing based assertion: the flow above is proven by pg_locks


def test_k_an_empty_warehouse_still_takes_the_same_lock_order(db):
    """No stock is not a shortcut: the guard takes the management lock, then the warehouse."""
    from factoryflow.domain.models import Location
    from factoryflow.services import config_guard
    from factoryflow.services.locks import acquire_config_lock

    warehouse, owner, location, _product, _identity = _location_fixture(db, "K", stock=None)
    scope = _scope_global(warehouse.id, owner.id)
    acquire_config_lock(db)          # held by the test: the write must not deadlock on it
    preview = config_guard.apply_change(
        db, scope=scope, entity="location", entity_id=location.id,
        changes={"capacity": "40", "capacity_uom": "PLT"},
        expected_digest=config_guard.preview(
            db, scope=scope, entity="location", entity_id=location.id,
            changes={"capacity": "40", "capacity_uom": "PLT"})["digest"],
        actor="tester")
    db.commit()
    fresh = db.get(Location, location.id)
    assert fresh.capacity == Decimal("40.0000")
    assert fresh.version == 2
    assert preview["applied"] == ["capacity", "capacity_uom"]
