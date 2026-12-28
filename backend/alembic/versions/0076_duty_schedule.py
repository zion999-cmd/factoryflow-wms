"""Durable polling tickets and append-only responsibility records."""

from alembic import op
import sqlalchemy as sa

revision = "0076"
down_revision = "0075"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE duty_schedule(
        id serial PRIMARY KEY,
        warehouse_id integer NOT NULL REFERENCES warehouse(id),
        owner_id integer NOT NULL REFERENCES owner(id),
        kind varchar(24) NOT NULL,
        source_id integer NOT NULL CHECK(source_id>0),
        worker_id integer NOT NULL REFERENCES app_principal(id),
        issuer_id integer NOT NULL REFERENCES app_principal(id),
        settings jsonb NOT NULL,
        version integer NOT NULL CHECK(version>0),
        state varchar(16) NOT NULL CHECK(state IN ('active','paused','retry','attention')),
        due_at timestamptz NOT NULL,
        failures integer NOT NULL CHECK(failures>=0),
        UNIQUE(warehouse_id,owner_id,kind,source_id)
    )""")
    op.execute(
        "CREATE INDEX ix_duty_due ON duty_schedule(worker_id,due_at,id) WHERE state IN ('active','retry')"
    )
    op.execute("""
    CREATE TABLE duty_record(
        id serial PRIMARY KEY,
        schedule_id integer NOT NULL REFERENCES duty_schedule(id),
        version integer NOT NULL CHECK(version>0),
        due_at timestamptz NOT NULL,
        recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        actor varchar(64) NOT NULL,
        outcome varchar(24) NOT NULL,
        evidence jsonb NOT NULL,
        UNIQUE(schedule_id,version)
    )""")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT FROM duty_schedule)")):
        raise RuntimeError("已有值守责任，不能丢弃运行记录。")
    op.drop_table("duty_record")
    op.drop_table("duty_schedule")
