"""0064 存量脱托暂存绑定的证明回填（0062 → 0063 兼容性）。

0063 起，暂存绑定与分配身份不同的脱托暂存行必须由“产生它的拣货过账命令”证明
（`staging_binding.pick_command_id`）。0062 时代写入的存量脱托绑定没有这一列值，升级后
会被业务规则拒绝（暂存授权、装箱、发运、退拣、取消都无法进行）。

本迁移不修改任何库存、预占、任务或流水事实，只用 0062 时代已经存在的三类事实重新建立
可证明的历史关联：原拣货任务行、分配、过账命令。判定与运行期证明（`_split_proven`）
逐条相同，不放宽也不猜测：

* 该命令恰好两行守恒 `pick` 流水：从分配身份/容器/库位减，到绑定身份/暂存位（无容器）加；
* 两行货主、批次、单位与身份货物属性一致，入量不小于绑定数量；
* 出库行的 `task_ref` 指向真实 `pick` 任务，该任务中属于本分配的任务行为 `posted`，
  起始身份/容器/库位、到达暂存位与 `posted_qty` 全部匹配。

只有**唯一**命令满足全部条件时才回填；零个候选（无法证明）或多个候选（证明不唯一）
一律保持为空并在升级输出中逐条明确报告，由业务继续拒绝，等待人工核实处理。
降级不回滚该数据（回填只是补上既有事实的唯一证明，0063 仍需它）。
"""
from decimal import Decimal

from alembic import op
import sqlalchemy as sa

revision = "0064"
down_revision = "0063"
branch_labels = depends_on = None


def _identity(bind, identity_id: int):
    return bind.execute(sa.text(
        "select id, owner_id, product_id, uom, lot_id, serial_id, quality_status, hu_id "
        "from inventory_identity where id = :i"), {"i": identity_id}).first()


def proving_commands(bind, b):
    """Return (command_ids, reason_if_disqualified) for one historical depalletised binding."""
    alloc_identity = _identity(bind, b["alloc_identity"])
    staged = _identity(bind, b["identity_id"])
    if alloc_identity is None or staged is None:
        return [], "identity_missing"
    if b["alloc_hu"] is None or alloc_identity.hu_id != b["alloc_hu"]:
        return [], "allocation_container_disagrees"
    if staged.hu_id is not None:
        return [], "staged_identity_in_container"
    if (alloc_identity.owner_id, alloc_identity.product_id, alloc_identity.uom,
            alloc_identity.lot_id, alloc_identity.serial_id, alloc_identity.quality_status) != (
            staged.owner_id, staged.product_id, staged.uom, staged.lot_id,
            staged.serial_id, staged.quality_status):
        return [], "goods_disagree"
    if (alloc_identity.uom != b["alloc_uom"] or staged.uom != b["binding_uom"]):
        return [], "uom_disagrees"
    incoming = bind.execute(sa.text(
        "select distinct command_id from stock_ledger "
        "where identity_id = :staged and location_id = :stage and hu_id is null "
        "and movement_type = 'pick' and qty_change > 0 and command_id is not null"), {
        "staged": b["identity_id"], "stage": b["staging_location_id"]}).scalars().all()
    proved = []
    for cid in incoming:
        rows = bind.execute(sa.text(
            "select identity_id, location_id, hu_id, qty_change, movement_type, task_ref, "
            "owner_id, batch, uom from stock_ledger where command_id = :c order by id"),
            {"c": cid}).all()
        if len(rows) != 2 or any(r.movement_type != "pick" for r in rows):
            continue
        outs = [r for r in rows if r.qty_change < 0]
        ins = [r for r in rows if r.qty_change > 0]
        if len(outs) != 1 or len(ins) != 1:
            continue
        out, into = outs[0], ins[0]
        if out.qty_change != -into.qty_change:
            continue
        if (out.identity_id, out.hu_id, out.location_id) != (
                b["alloc_identity"], b["alloc_hu"], b["alloc_location"]):
            continue
        if (into.identity_id, into.location_id) != (
                b["identity_id"], b["staging_location_id"]) or into.hu_id is not None:
            continue
        if out.owner_id != into.owner_id or out.batch != into.batch:
            continue
        if into.qty_change < Decimal(b["qty"]):
            continue
        line = bind.execute(sa.text(
            "select l.identity_id, l.hu_id, l.from_location_id, l.actual_to_location_id, "
            "l.state, l.posted_qty from warehouse_task t "
            "join task_line l on l.task_id = t.id "
            "where t.task_no = :task_no and t.kind = 'pick' "
            "and l.outbound_allocation_id = :alloc order by l.line_no limit 1"), {
            "task_no": out.task_ref, "alloc": b["allocation_id"]}).first()
        if line is None:
            continue
        if (line.identity_id, line.hu_id, line.from_location_id,
                line.actual_to_location_id) != (
                b["alloc_identity"], b["alloc_hu"], b["alloc_location"],
                b["staging_location_id"]):
            continue
        if line.state != "posted" or line.posted_qty != into.qty_change:
            continue
        proved.append(cid)
    return proved, None


def backfill(bind) -> dict:
    """Fill `pick_command_id` where exactly one historical pick command proves the binding."""
    report = {"proven": [], "unproven": [], "ambiguous": []}
    rows = bind.execute(sa.text(
        "select b.id, b.allocation_id, b.identity_id, b.staging_location_id, b.qty, "
        "b.uom as binding_uom, b.state, b.packing_unit_id, "
        "a.identity_id as alloc_identity, a.hu_id as alloc_hu, "
        "a.location_id as alloc_location, a.uom as alloc_uom "
        "from staging_binding b join outbound_allocation a on a.id = b.allocation_id "
        "where b.identity_id <> a.identity_id and b.pick_command_id is null "
        "order by b.id")).mappings().all()
    for b in rows:
        if b["packing_unit_id"] is not None:
            report["unproven"].append((b["id"], "packed_from_container_unexpected"))
            continue
        proved, reason = proving_commands(bind, b)
        if reason is not None:
            report["unproven"].append((b["id"], reason))
        elif len(proved) == 1:
            bind.execute(sa.text(
                "update staging_binding set pick_command_id = :c "
                "where id = :id and pick_command_id is null"),
                {"c": proved[0], "id": b["id"]})
            report["proven"].append((b["id"], proved[0]))
        elif not proved:
            report["unproven"].append((b["id"], "no_proving_pick_command"))
        else:
            report["ambiguous"].append((b["id"], list(proved)))
    return report


def upgrade():
    bind = op.get_bind()
    report = backfill(bind)
    for binding_id, command_id in report["proven"]:
        print(f"[0064] 回填脱托证明: staging_binding {binding_id} <- pick_command {command_id}")
    for binding_id, reason in report["unproven"]:
        print(f"[0064] 无法证明脱托暂存（保持为空，业务继续拒绝，需人工核实）: "
              f"staging_binding {binding_id}: {reason}")
    for binding_id, candidates in report["ambiguous"]:
        print(f"[0064] 脱托证明不唯一（保持为空，业务继续拒绝，需人工核实）: "
              f"staging_binding {binding_id}: candidates={candidates}")
    print(f"[0064] 汇总: proven={len(report['proven'])} "
          f"unproven={len(report['unproven'])} ambiguous={len(report['ambiguous'])}")


def downgrade():
    # The backfilled command is the only proof of these historical bindings; dropping the
    # values would make the same data unprovable again. 0063 already depends on the column,
    # so a downgrade keeps the backfilled proofs as they are.
    pass
