"""Private Copilot threads and recoverable runs; no WMS facts are rewritten."""
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE assistant_thread (
            id varchar(36) PRIMARY KEY,
            user_id integer NOT NULL REFERENCES app_principal(id),
            title varchar(100) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_assistant_owner ON assistant_thread(user_id,created_at DESC)")
    op.execute("""
        CREATE TABLE assistant_run (
            id varchar(36) PRIMARY KEY,
            thread_id varchar(36) NOT NULL REFERENCES assistant_thread(id),
            client_ref varchar(64) NOT NULL,
            state varchar(24) NOT NULL CHECK(state IN
             ('running','waiting_confirmation','waiting_approval','unknown','stopped','failed','succeeded')),
            revision integer NOT NULL DEFAULT 1,
            boundary jsonb NOT NULL, goal text NOT NULL, page jsonb NOT NULL,
            events jsonb NOT NULL, pending jsonb, draft text NOT NULL DEFAULT '',
            attempts integer NOT NULL DEFAULT 0, tokens integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(thread_id, client_ref)
        )
    """)
    op.execute("CREATE INDEX ix_assistant_runs ON assistant_run(thread_id,created_at)")
    op.execute("""CREATE UNIQUE INDEX uq_assistant_active ON assistant_run(thread_id)
                  WHERE state IN ('running','waiting_confirmation','waiting_approval','unknown')""")


def downgrade():
    if op.get_bind().exec_driver_sql("select exists(select 1 from assistant_thread)").scalar():
        raise RuntimeError("已有助手会话，禁止删除历史。请先备份并按旧版恢复流程操作。")
    op.drop_table("assistant_run")
    op.drop_table("assistant_thread")
