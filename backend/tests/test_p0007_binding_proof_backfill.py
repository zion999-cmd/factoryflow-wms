"""0064 存量脱托暂存绑定的历史证明回填（0062 → 0063 兼容性）。

0062 时代写下的脱托暂存绑定没有 `pick_command_id`，0063 的证明规则会拒绝它们。迁移 0064
只依据 0062 已有的三类事实（原拣货任务行、分配、过账命令）重新建立唯一可证明的关联：
不放宽证明、不猜测、不改库存事实；无法证明或不唯一的记录保持为空并明确报告。
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
from decimal import Decimal as D
from pathlib import Path

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.domain.outbound import (
    OutboundAllocation, OutboundLine, OutboundOrder, StagingBinding,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.services import (
    hu_service, outbound_service, staging_pack_service, task_service,
)
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage
from test_p00052_container_flows import _stock_in
from test_p0007_packing import ok, pick

BACKEND = Path(__file__).resolve().parents[1]
MIGRATION = BACKEND / "alembic" / "versions" / "0064_backfill_binding_pick_command.py"
ALEMBIC = str(BACKEND / ".venv" / "bin" / "alembic")


def _migration():
    spec = importlib.util.spec_from_file_location("m0064", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _forget_proof(db, *binding_ids: int) -> None:
    """Make the named rows look like 0062 wrote them: no recorded pick command."""
    db.execute(text("UPDATE staging_binding SET pick_command_id = NULL "
                    "WHERE id = ANY(:ids)"), {"ids": list(binding_ids)})
    db.commit()
    db.expire_all()


def fact_digest(db) -> tuple:
    """Digest of the stock facts a backfill must never touch."""
    rows = db.execute(text(
        "SELECT id, identity_id, location_id, hu_id, qty_change, movement_type, command_id, task_ref "
        "FROM stock_ledger ORDER BY id")).all()
    balances = db.execute(text(
        "SELECT location_id, identity_id, on_hand, reserved, held FROM stock_balance "
        "ORDER BY location_id, identity_id")).all()
    tasks = db.execute(text(
        "SELECT id, task_no, state FROM warehouse_task ORDER BY id")).all()
    return (hashlib.sha256(repr(rows).encode()).hexdigest(),
            hashlib.sha256(repr(balances).encode()).hexdigest(),
            hashlib.sha256(repr(tasks).encode()).hexdigest(), len(rows))


def test_backfill_restores_the_unique_pick_proof_of_a_depalletised_binding(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stock_in(db, scene, hu_type="pallet", qty=100)
    _order_id, binding = pick(db, scene, client, auth, stage, 40)
    command_id = db.get(StagingBinding, binding.id).pick_command_id
    assert command_id is not None

    _forget_proof(db, binding.id)
    forgotten = db.get(StagingBinding, binding.id)
    allocation = db.get(OutboundAllocation, binding.allocation_id)
    assert forgotten.pick_command_id is None
    assert not staging_pack_service.valid_binding(db, allocation, forgotten)
    before = fact_digest(db)

    report = _migration().backfill(db.connection())
    db.commit()
    db.expire_all()

    assert report == {"proven": [(binding.id, command_id)], "unproven": [], "ambiguous": []}
    filled = db.get(StagingBinding, binding.id)
    assert filled.pick_command_id == command_id
    assert staging_pack_service.valid_binding(
        db, db.get(OutboundAllocation, binding.allocation_id), filled)
    assert fact_digest(db) == before, "the backfill changed no stock, balance or task fact"


def test_backfill_gives_each_order_on_one_pallet_its_own_pick_command(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stock_in(db, scene, hu_type="pallet", qty=100)
    _order_a, first = pick(db, scene, client, auth, stage, 40)
    _order_b, second = pick(db, scene, client, auth, stage, 30)
    command_a = db.get(StagingBinding, first.id).pick_command_id
    command_b = db.get(StagingBinding, second.id).pick_command_id
    assert first.identity_id == second.identity_id, "both stage onto the same loose identity"
    assert command_a is not None and command_b is not None and command_a != command_b

    _forget_proof(db, first.id, second.id)
    before = fact_digest(db)
    report = _migration().backfill(db.connection())
    db.commit()
    db.expire_all()

    assert sorted(report["proven"]) == sorted([(first.id, command_a), (second.id, command_b)])
    assert report["unproven"] == [] and report["ambiguous"] == []
    assert db.get(StagingBinding, first.id).pick_command_id == command_a
    assert db.get(StagingBinding, second.id).pick_command_id == command_b
    for binding_id in (first.id, second.id):
        binding = db.get(StagingBinding, binding_id)
        allocation = db.get(OutboundAllocation, binding.allocation_id)
        assert staging_pack_service.valid_binding(db, allocation, binding)
    assert fact_digest(db) == before


def test_backfill_leaves_and_reports_a_binding_without_a_posted_task_line(temp_databases):
    # A legacy anomaly (edited task line) lives in its own database: it must never be
    # written into the shared suite databases as if it were a real business fact.
    _name, url = temp_databases("bindingunproven")
    _migrate(url, "head")
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            binding_id, _cmd, allocation_id, _task = _historical_scene(session, "UNP")
            session.execute(text(
                "UPDATE task_line SET state = 'cancelled' WHERE outbound_allocation_id = :a"),
                {"a": allocation_id})
            session.execute(text("UPDATE staging_binding SET pick_command_id = NULL"))
            session.commit()
            before = fact_digest(session)

            report = _migration().backfill(session.connection())
            session.commit()
            session.expire_all()

            assert report["proven"] == []
            assert report["ambiguous"] == []
            assert report["unproven"] == [(binding_id, "no_proving_pick_command")]
            unfilled = session.get(StagingBinding, binding_id)
            assert unfilled.pick_command_id is None
            assert not staging_pack_service.valid_binding(
                session, session.get(OutboundAllocation, unfilled.allocation_id), unfilled)
            assert fact_digest(session) == before
    finally:
        engine.dispose()


def test_backfill_reports_an_ambiguous_proof_and_changes_nothing(temp_databases):
    _name, url = temp_databases("bindingambiguous")
    _migrate(url, "head")
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            binding_id, original, _alloc, _task = _historical_scene(session, "AMB")
            # a second posting claims the same movement with a different command id
            duplicate = session.execute(text(
                "INSERT INTO posting_command (command_ref, payload_hash) "
                "VALUES ('dup-AMB', repeat('0', 64)) RETURNING id")).scalar()
            session.execute(text(
                "INSERT INTO stock_ledger (command_id, warehouse_id, location_id, product_id, "
                "batch, qty_change, uom, movement_type, task_ref, actor, note, identity_id, "
                "hu_id, owner_id) "
                "SELECT :new, warehouse_id, location_id, product_id, batch, qty_change, uom, "
                "movement_type, task_ref, actor, note, identity_id, hu_id, owner_id "
                "FROM stock_ledger WHERE command_id = :old"), {"new": duplicate, "old": original})
            session.execute(text("UPDATE staging_binding SET pick_command_id = NULL"))
            session.commit()
            before = fact_digest(session)

            report = _migration().backfill(session.connection())
            session.commit()
            session.expire_all()

            assert report["proven"] == []
            assert report["unproven"] == []
            assert len(report["ambiguous"]) == 1
            reported_id, candidates = report["ambiguous"][0]
            assert reported_id == binding_id
            assert sorted(candidates) == sorted([original, duplicate])
            assert session.get(StagingBinding, binding_id).pick_command_id is None
            assert fact_digest(session) == before
    finally:
        engine.dispose()


def test_backfill_also_proves_a_released_depalletised_binding(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stock_in(db, scene, hu_type="pallet", qty=100)
    order_id, binding = pick(db, scene, client, auth, stage, 40)
    command_id = db.get(StagingBinding, binding.id).pick_command_id
    ok(client, auth, "CAP-OUT-008", {"order_id": order_id, "reason": "取消原脱托暂存单"})
    db.expire_all()
    released = db.get(StagingBinding, binding.id)
    assert released.state == "released" and released.pick_command_id == command_id

    _forget_proof(db, binding.id)
    report = _migration().backfill(db.connection())
    db.commit()
    db.expire_all()
    assert report["proven"] == [(binding.id, command_id)]
    filled = db.get(StagingBinding, binding.id)
    assert filled.state == "released" and filled.pick_command_id == command_id
    assert staging_pack_service.valid_binding(
        db, db.get(OutboundAllocation, filled.allocation_id), filled)


# ---------------------------------------------------------- the migration itself, on a real upgrade

def _migrate(url: str, revision: str, *, direction="upgrade") -> subprocess.CompletedProcess:
    env = {**os.environ, "FFWMS_DATABASE_URL": url}
    result = subprocess.run([ALEMBIC, direction, revision], cwd=BACKEND, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    return result


def _historical_scene(session: Session, suffix: str) -> tuple[int, int, int, int]:
    """A 0062-style depalletised order created with the current services, then made historical."""
    site = Site(code=f"S{suffix}", name="Site")
    wh = Warehouse(code=f"WH{suffix}", name="Warehouse")
    session.add_all([site, wh])
    session.flush()
    wh.site_id = site.id
    owner = Owner(code=f"OW{suffix}", name="Owner")
    session.add(owner)
    session.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{suffix}", name="Bulk", kind="bulk")
    session.add(zone)
    session.flush()
    bin_ = Location(warehouse_id=wh.id, code=f"BIN{suffix}", name="Bin", kind="bulk",
                    zone_id=zone.id, pick_sequence=1)
    stage_zone = Zone(warehouse_id=wh.id, code=f"ZS{suffix}", name="Stage", kind="staging")
    session.add(stage_zone)
    session.flush()
    stage = Location(warehouse_id=wh.id, code=f"STG{suffix}", name="Stage", kind="staging",
                     zone_id=stage_zone.id)
    session.add_all([bin_, stage])
    session.flush()
    product = Product(sku=f"SKU{suffix}", name="Widget", uom="EA", owner_id=owner.id)
    session.add(product)
    session.commit()
    pallet = hu_service.create_hu(session, code=f"HU{suffix}", owner_id=owner.id,
                                  hu_type="pallet", warehouse_id=wh.id)
    session.commit()
    line = PostingLine(location_id=bin_.id, product_id=product.id, qty_change=D(100),
                       uom="EA", movement_type="receipt", owner_id=owner.id, hu_id=pallet.id)
    post(session, command_ref=f"rcv-{suffix}", payload_hash=compute_payload_hash([line]),
         lines=[line])
    pallet.location_id = bin_.id
    session.commit()
    order = outbound_service.create_outbound_order(
        session, order_no=f"OUT{suffix}", warehouse_id=wh.id, owner_id=owner.id,
        staging_location_id=stage.id, lines=[{"product_id": product.id, "qty": "40"}])
    session.commit()
    outbound_service.allocate_order(session, order_id=order.id, command_ref=f"alloc-{suffix}")
    session.commit()
    outbound_service.reserve_order(session, order_id=order.id, command_ref=f"res-{suffix}")
    session.commit()
    task = outbound_service.create_pick_task(
        session, order_id=order.id, staging_location_id=stage.id, task_no=f"PICK{suffix}")
    session.commit()
    task_service.assign_task(session, task.id, assignee="picker")
    session.commit()
    outbound_service.confirm_pick_line(session, task_id=task.id,
                                       line_no=task.lines[0].line_no, qty=40)
    session.commit()
    outbound_service.post_pick_task(session, task.id)
    session.commit()
    binding = session.scalars(select(StagingBinding).join(
        OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id).where(
        OutboundLine.order_id == order.id)).one()
    return binding.id, binding.pick_command_id, binding.allocation_id, task.id


def test_migration_0064_backfills_what_it_can_and_reports_the_rest(temp_databases):
    _name, url = temp_databases("bindbackfill")
    # 现行 ORM 自 0073 起包含越库列，不能直接对 0063 库写入。
    # 只在本测试专用库用当前模型建立普通拣货，再经正式迁移还原旧结构。
    _migrate(url, "head")
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            proven_id, proven_cmd, _alloc, _task = _historical_scene(session, "PRV")
            unproven_id, _cmd, alloc_u, _task_u = _historical_scene(session, "UNP")
            ambiguous_id, cmd_m, _alloc_m, _task_m = _historical_scene(session, "AMB")

            # 0062 rows had no recorded proof; the unprovable one lost its posted task line
            session.execute(text("UPDATE staging_binding SET pick_command_id = NULL"))
            session.execute(text(
                "UPDATE task_line SET state = 'cancelled' "
                "WHERE outbound_allocation_id = :a"), {"a": alloc_u})
            # and a second posting claims the ambiguous binding's movement
            duplicate = session.execute(text(
                "INSERT INTO posting_command (command_ref, payload_hash) "
                "VALUES ('dup-AMB', repeat('0', 64)) RETURNING id")).scalar()
            session.execute(text(
                "INSERT INTO stock_ledger (command_id, warehouse_id, location_id, product_id, "
                "batch, qty_change, uom, movement_type, task_ref, actor, note, identity_id, "
                "hu_id, owner_id) "
                "SELECT :new, warehouse_id, location_id, product_id, batch, qty_change, uom, "
                "movement_type, task_ref, actor, note, identity_id, hu_id, owner_id "
                "FROM stock_ledger WHERE command_id = :old"), {"new": duplicate, "old": cmd_m})
            session.commit()

        _migrate(url, "0063", direction="downgrade")
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0063"
            assert not conn.scalar(text("""SELECT EXISTS(SELECT FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='outbound_allocation'
                AND column_name='dock_demand_id')"""))
            assert conn.scalar(text("SELECT count(*) FROM staging_binding WHERE pick_command_id IS NULL")) == 3
        result = _migrate(url, "0064")
        output = result.stdout + result.stderr
        assert f"[0064] 回填脱托证明: staging_binding {proven_id} <- pick_command {proven_cmd}" \
            in output
        assert f"[0064] 无法证明脱托暂存（保持为空，业务继续拒绝，需人工核实）: " \
               f"staging_binding {unproven_id}: no_proving_pick_command" in output
        assert f"[0064] 脱托证明不唯一（保持为空，业务继续拒绝，需人工核实）: " \
               f"staging_binding {ambiguous_id}: candidates=" in output
        assert f"staging_binding {ambiguous_id}: candidates=[{cmd_m}, {duplicate}]" in output
        assert "汇总: proven=1 unproven=1 ambiguous=1" in output

        with engine.connect() as conn:
            assert conn.execute(text(
                "SELECT version_num FROM alembic_version")).scalar() == "0064"
            rows = dict(conn.execute(text(
                "SELECT id, pick_command_id FROM staging_binding")).all())
            assert rows[proven_id] == proven_cmd
            assert rows[unproven_id] is None
            assert rows[ambiguous_id] is None
    finally:
        engine.dispose()
