"""0069 各路由版本、入站意图与出站反馈。存量业务单据不改写。"""
from alembic import op
import sqlalchemy as sa

revision = "0069"
down_revision = "0068"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE integration_route (
          id serial PRIMARY KEY, warehouse_id integer NOT NULL REFERENCES warehouse(id),
          owner_id integer NOT NULL REFERENCES owner(id), peer_id integer NOT NULL REFERENCES app_principal(id),
          kind varchar(16) NOT NULL CHECK(kind IN ('production','supply','device','snapshot')),
          version integer NOT NULL CHECK(version>0), enabled boolean NOT NULL,
          UNIQUE(warehouse_id,owner_id,peer_id,kind)
        )""")
    op.execute("""
        CREATE TABLE integration_release (
          id serial PRIMARY KEY, route_id integer NOT NULL REFERENCES integration_route(id),
          version integer NOT NULL CHECK(version>0), enabled boolean NOT NULL,
          mapping jsonb NOT NULL, digest varchar(64) NOT NULL, note varchar(240) NOT NULL,
          actor varchar(128) NOT NULL, published_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(route_id,version)
        )""")
    op.execute("""
        CREATE TABLE integration_inbox (
          id serial PRIMARY KEY, route_id integer NOT NULL, mapping_version integer NOT NULL,
          FOREIGN KEY(route_id,mapping_version) REFERENCES integration_release(route_id,version),
          message_id varchar(64) NOT NULL, idem varchar(64) NOT NULL, digest varchar(64) NOT NULL,
          external_ref varchar(64) NOT NULL, revision integer NOT NULL CHECK(revision>0),
          envelope jsonb NOT NULL, state varchar(16) NOT NULL
          CHECK(state IN ('received','waiting','failed','executed','rejected','disputed','resolved')),
          received_at timestamptz NOT NULL DEFAULT now(), attempts integer NOT NULL DEFAULT 0,
          version integer NOT NULL DEFAULT 1, reason varchar(64), result jsonb, handled_at timestamptz,
          UNIQUE(route_id,message_id), UNIQUE(route_id,idem)
        )""")
    op.execute("""CREATE UNIQUE INDEX uq_integration_revision ON integration_inbox
        (route_id,external_ref,revision) WHERE state <> 'rejected'""")
    op.execute("""CREATE INDEX ix_integration_queue ON integration_inbox(route_id,state,id)""")
    op.execute("""
        CREATE TABLE integration_outbox (
          id serial PRIMARY KEY, request_id integer NOT NULL REFERENCES integration_inbox(id),
          version integer NOT NULL, payload jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(), delivered_at timestamptz, confirmed_at timestamptz,
          attempts integer NOT NULL DEFAULT 0, comparison varchar(16), UNIQUE(request_id,version)
        )""")
    op.execute("""
        CREATE TABLE integration_check (
          id serial PRIMARY KEY, event_id integer NOT NULL REFERENCES integration_outbox(id),
          state varchar(16) NOT NULL CHECK(state IN ('different','matched','review','verified')),
          evidence jsonb NOT NULL, actor varchar(128) NOT NULL, checked_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.create_index("ix_integration_checks", "integration_check", ["event_id","id"])
    op.execute("""CREATE INDEX ix_integration_pending ON integration_outbox(request_id)
        WHERE confirmed_at IS NULL""")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM integration_route)")):
        raise RuntimeError("存在路由发布或业务消息，禁止降级丢失履约证据。")
    for table in ("integration_check", "integration_outbox", "integration_inbox", "integration_release", "integration_route"):
        op.drop_table(table)
