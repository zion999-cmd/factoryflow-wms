"""0067 退货实收关联、检验、现场交接和反馈凭证。"""
from alembic import op
import sqlalchemy as sa

revision = "0067"
down_revision = "0066"
branch_labels = depends_on = None


def upgrade():
    op.create_table("reverse_step",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("return_order.id")),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("reverse_document.id")),
        sa.Column("receipt_id", sa.Integer, sa.ForeignKey("return_receipt.id")),
        sa.Column("line_no", sa.Integer),
        sa.Column("ledger_id", sa.Integer, sa.ForeignKey("stock_ledger.id")),
        sa.Column("allocation_id", sa.Integer, sa.ForeignKey("reservation_allocation.id")),
        sa.Column("quality_ref", sa.String(64)),
        sa.Column("block_id", sa.Integer, sa.ForeignKey("reverse_step.id"), unique=True),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4)),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("evidence", sa.String(200), nullable=False),
        sa.Column("command_ref", sa.String(64), nullable=False, unique=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("(order_id is null) <> (document_id is null)", name="ck_reverse_step_parent"),
        sa.CheckConstraint("qty is null or qty>0", name="ck_reverse_step_qty"))
    for key in ("order_id", "document_id", "ledger_id"):
        op.create_index("ix_reverse_step_" + key, "reverse_step", [key])
    # Only exact command + one matching ledger entry. Never infer an inspection
    # from a current balance or the existence of another quality movement.
    op.execute("""
        insert into reverse_step(order_id,receipt_id,line_no,ledger_id,action,qty,actor,evidence,
                                 command_ref,digest,created_at)
        select o.id,r.id,f.line_no,l.id,'receive',l.qty_change,l.actor,r.receipt_no,
               'receipt:'||l.id,'legacy',l.at
        from return_order o join return_receipt r on r.return_order_id=o.id
        join return_line f on f.order_id=o.id
        join shipment_line s on s.id=f.shipment_line_id and s.shipment_id=o.shipment_id
        join posting_command c on c.command_ref='return:'||r.receipt_no||':'||f.line_no
        join stock_ledger l on l.command_id=c.id
        join inventory_identity i on i.id=l.identity_id
        join inventory_identity src on src.id=s.identity_id
        where l.movement_type='return_receipt' and l.location_id=r.location_id and l.qty_change>0
          and l.warehouse_id=o.warehouse_id and r.warehouse_id=o.warehouse_id and l.owner_id=o.owner_id
          and i.owner_id=o.owner_id and i.product_id=f.product_id and l.product_id=f.product_id
          and i.quality_status='QUARANTINE' and i.uom=f.uom and l.uom=f.uom and s.uom=f.uom
          and src.owner_id=i.owner_id and src.product_id=i.product_id and s.state='shipped'
          and src.lot_id is not distinct from i.lot_id and src.serial_id is not distinct from i.serial_id
          and not exists(select 1 from stock_ledger x where x.command_id=c.id and x.id<>l.id)
    """)


def downgrade():
    if op.get_bind().scalar(sa.text("select exists(select 1 from reverse_step where digest <> 'legacy')")):
        raise RuntimeError("存在逆向实绩，禁止丢弃检验、占用或发运凭证。")
    op.drop_table("reverse_step")
