"""0066 依据旧范围的原始事实恢复应盘清单，不修改账本、冻结或审批。"""
from alembic import op
import sqlalchemy as sa

revision = "0066"
down_revision = "0065"
branch_labels = depends_on = None


def _recover(conn, plan):
    """All or nothing per plan. No inference of a count from a balance or a hold."""
    def rows(sql, **kw):
        return conn.execute(sa.text(sql), {"p": plan.id, **kw}).all()

    scopes = rows("""select s.*, l.warehouse_id from count_scope s
                     join location l on l.id=s.location_id where s.plan_id=:p""")
    if not scopes or len({s.location_id for s in scopes}) != len(scopes):
        return "原范围缺失或库位重复"
    if plan.scope_kind != "locations" or plan.product_id is not None:
        return "缺失原专项范围快照"
    terminal = plan.state in ("closed", "cancelled")
    expected = {}
    observations = set()
    for s in scopes:
        if (s.warehouse_id != plan.warehouse_id or s.identity_id is not None
                or (s.state == "released") != terminal):
            return "库位、仓库或范围状态不一致"
        # Transaction time alone cannot disambiguate a movement at the snapshot.
        # A positive opening balance must also have independent scope evidence.
        book = rows("""
            select b.identity_id, i.product_id, i.uom, sum(b.qty_change) qty,
                   bool_or(b.at=:cut or b.uom<>i.uom or b.product_id<>i.product_id
                           or b.warehouse_id<>:wh or b.owner_id is distinct from i.owner_id) bad
            from stock_ledger b left join inventory_identity i on i.id=b.identity_id
            where b.location_id=:loc and b.at <= :cut
            group by b.identity_id, i.product_id, i.uom""",
            loc=s.location_id, cut=s.created_at, wh=plan.warehouse_id)
        if any(b.bad or b.identity_id is None or b.qty < 0 for b in book):
            return "开盘时序或流水身份无法证明"
        opening = {b.identity_id: b for b in book if b.qty}
        holds = rows("select * from stock_hold where count_scope_id=:sid", sid=s.id)
        if (holds and s.hold_id not in {h.id for h in holds}) or (not holds and s.hold_id):
            return "原冻结引用缺失"
        for h in holds:
            if (h.identity_id not in opening or h.location_id != s.location_id
                    or h.reason_code != "count_freeze" or h.uom != opening[h.identity_id].uom
                    or h.qty > opening[h.identity_id].qty):
                return "盘点冻结与开盘流水不符"
        facts = rows("""
            select r.*, v.id vid, v.delta, v.state vs, a.id aid, a.state adj,
                   a.qty_delta, a.command_ref ref,
                   (v.plan_id=r.plan_id and v.identity_id=r.identity_id
                    and v.location_id=r.location_id and v.uom=r.uom
                    and v.book_qty=r.book_qty and v.counted_qty=r.counted_qty
                    and v.delta=r.counted_qty-r.book_qty) consistent,
                   (a.plan_id=r.plan_id and a.location_id=r.location_id
                    and a.identity_id=r.identity_id and a.uom=r.uom) matched
            from count_result r left join count_variance v on v.count_result_id=r.id
            left join count_adjustment a on a.variance_id=v.id
            where r.scope_id=:sid""", sid=s.id)
        seen = set()
        for r in facts:
            orig = opening.get(r.identity_id)
            if (r.plan_id != plan.id or r.location_id != s.location_id or not r.consistent
                    or r.book_qty != (orig.qty if orig else 0) or (orig and r.uom != orig.uom)
                    or r.id in observations):
                return "实盘、原账面或差异链不一致"
            observations.add(r.id)
            if r.state != "counted":
                if r.vs != "superseded" or r.adj in ("posted", "approved"):
                    return "旧复盘残留差异或调整，需人工核实"
                continue
            if r.identity_id in seen:
                return "同项目存在多条有效实盘"
            seen.add(r.identity_id)
            if (r.vs == "superseded" or (r.aid and (not r.matched or r.qty_delta != r.delta))
                    or (r.vs == "approved") != (r.adj == "approved")
                    or (r.vs == "closed" and r.delta != 0) != (r.adj == "posted")):
                return "差异与审批、过账状态不一致"
            if r.adj == "posted":
                proof = rows("""select l.* from stock_ledger l join posting_command c
                    on l.command_id=c.id where c.command_ref=:ref""", ref="count-adjust:" + r.ref)
                if (len(proof) != 1 or proof[0].movement_type != "count_adjustment"
                        or proof[0].location_id != s.location_id or proof[0].identity_id != r.identity_id
                        or proof[0].qty_change != r.delta or proof[0].uom != r.uom):
                    return "已过账调整缺少唯一对应流水"
        if set(opening) - seen - {h.identity_id for h in holds}:
            return "开盘流水缺少本范围冻结或实盘佐证"
        if not terminal:
            balances = rows("""select identity_id,on_hand from stock_balance
                              where location_id=:loc and on_hand<>0""", loc=s.location_id)
            current = {b.identity_id: b.qty for b in opening.values()}
            for r in facts:
                if r.adj == "posted":
                    current[r.identity_id] = current.get(r.identity_id, 0) + r.delta
            if {b.identity_id:b.on_hand for b in balances} != {k:v for k,v in current.items() if v}:
                return "盘点期间存在无法对账的库存变化"
        for identity, b in (opening or {None: None}).items():
            expected[s.id, identity] = dict(p=plan.id, s=s.id, loc=s.location_id, i=identity,
                product=b.product_id if b else None, uom=b.uom if b else None,
                state="counted" if identity is not None and identity in seen else "pending")
    if len(observations) != len(rows("select id from count_result where plan_id=:p")):
        return "实盘与范围无法关联"
    conn.execute(sa.text("""insert into count_item
        (plan_id,scope_id,location_id,identity_id,product_id,uom,state)
        values (:p,:s,:loc,:i,:product,:uom,:state)"""), list(expected.values()))


def upgrade():
    conn = op.get_bind()
    op.add_column("count_plan", sa.Column("recovery_issue", sa.String(240)))
    # 0065 allowed several active empty checks. Only an unambiguous highest
    # round replaces earlier checks. Retain every observation and its audit.
    conn.execute(sa.text("""
        update count_result old set state='superseded'
        where old.identity_id is null and old.state='counted'
        and exists (select 1 from count_result newer where newer.plan_id=old.plan_id
          and newer.location_id=old.location_id and newer.scope_id=old.scope_id
          and newer.identity_id is null and newer.state='counted' and newer.round>old.round)
    """))
    ambiguous = conn.scalar(sa.text("""
        select plan_id from count_result where identity_id is null and state='counted'
        group by plan_id, location_id having count(*)>1 order by plan_id limit 1
    """))
    if ambiguous is not None:
        raise RuntimeError(f"计划 {ambiguous} 空库位最高轮次不唯一，需核实后再升级。")
    op.create_index("uq_count_empty_effective", "count_result", ["plan_id", "location_id"],
                    unique=True, postgresql_where=sa.text("identity_id is null and state='counted'"))
    plans = conn.execute(sa.text("""select * from count_plan p where not exists
        (select 1 from count_item i where i.plan_id=p.id) order by p.id""")).all()
    for plan in plans:
        issue = _recover(conn, plan)
        if issue:
            conn.execute(sa.text("update count_plan set recovery_issue=:issue where id=:p"),
                         {"issue": issue, "p": plan.id})
        print(f"[0066] 计划 {plan.id} {issue or '已恢复应盘项目'}")


def downgrade():
    if op.get_bind().scalar(sa.text("""select exists(
        select 1 from count_variance where state='superseded'
        union all select 1 from count_plan where recovery_issue is not null
        union all select 1 from count_result where identity_id is null)""")):
        raise RuntimeError("存在失效差异、空库位实盘或未核实范围，禁止不安全降级。")
    op.drop_index("uq_count_empty_effective", table_name="count_result")
    op.drop_column("count_plan", "recovery_issue")
