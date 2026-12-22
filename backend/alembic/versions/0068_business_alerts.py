"""0068 预警规则、持续风险与责任记录，既有库存和作业不变。"""
from alembic import op
import sqlalchemy as sa

revision = "0068"
down_revision = "0067"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
      CREATE TABLE alert_rule (
        id serial PRIMARY KEY,
        warehouse_id integer NOT NULL REFERENCES warehouse(id),
        owner_id integer NOT NULL REFERENCES owner(id),
        kind varchar(32) NOT NULL,
        product_id integer REFERENCES product(id),
        threshold numeric(20,4) NOT NULL CHECK (threshold >= 0),
        severity varchar(16) NOT NULL CHECK (severity IN ('high','normal')),
        recipient integer NOT NULL REFERENCES app_principal(id),
        enabled boolean NOT NULL,
        version integer NOT NULL CHECK (version>0)
      )
    """)
    op.execute("""CREATE UNIQUE INDEX uq_alert_rule ON alert_rule
        (warehouse_id,owner_id,kind,COALESCE(product_id,0))""")
    op.execute("""
      CREATE TABLE business_alert (
        id serial PRIMARY KEY,
        rule_id integer NOT NULL REFERENCES alert_rule(id),
        source varchar(96) NOT NULL,
        evidence json NOT NULL,
        assignee integer NOT NULL REFERENCES app_principal(id),
        state varchar(16) NOT NULL CHECK (state IN ('open','handled','resolved')),
        version integer NOT NULL CHECK (version>0),
        detected_at timestamptz NOT NULL,
        checked_at timestamptz NOT NULL,
        resolved_at timestamptz,
        CHECK ((state='resolved') = (resolved_at IS NOT NULL))
      )
    """)
    op.execute("""CREATE UNIQUE INDEX uq_live_alert ON business_alert(rule_id,source)
        WHERE state <> 'resolved'""")
    op.execute("""
      CREATE TABLE alert_event (
        id serial PRIMARY KEY,
        rule_id integer NOT NULL REFERENCES alert_rule(id),
        alert_id integer REFERENCES business_alert(id),
        action varchar(24) NOT NULL,
        actor varchar(64) NOT NULL,
        note varchar(240) NOT NULL,
        evidence json NOT NULL,
        at timestamptz NOT NULL DEFAULT clock_timestamp()
      )
    """)
    op.create_index("ix_alert_event_case", "alert_event", ["alert_id", "id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM alert_rule)")):
        raise RuntimeError("已有预警规则或处置历史，请通过备份恢复，禁止丢弃证据。")
    for name in ("alert_event", "business_alert", "alert_rule"):
        op.drop_table(name)
