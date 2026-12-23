"""仅追加经配置发布核实的生产需求归属。既有消息与工单保持原样。"""
from alembic import op
import sqlalchemy as sa

revision = "0071"
down_revision = "0070"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE integration_demand_link (
          id bigserial PRIMARY KEY,
          warehouse_id integer NOT NULL REFERENCES warehouse(id),
          owner_id integer NOT NULL REFERENCES owner(id),
          route_id integer NOT NULL, mapping_version integer NOT NULL,
          FOREIGN KEY(route_id, mapping_version) REFERENCES integration_release(route_id, version),
          external_ref varchar(64) NOT NULL CHECK(length(trim(external_ref)) > 0),
          demand_id varchar(64) NOT NULL CHECK(length(trim(demand_id)) > 0),
          role varchar(12) NOT NULL CHECK(role IN ('authority','reference')),
          UNIQUE(route_id, external_ref)
        )""")
    op.execute("""CREATE UNIQUE INDEX uq_integration_demand_authority
        ON integration_demand_link (warehouse_id, owner_id, demand_id) WHERE role='authority'""")
    op.execute("""CREATE TRIGGER integration_demand_link_immutable
        BEFORE UPDATE OR DELETE ON integration_demand_link FOR EACH ROW EXECUTE FUNCTION block_change()""")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM integration_route WHERE kind='production')")):
        raise RuntimeError("已有生产需求路由，不可降级丢失归属保护。请按停写备份恢复。")
    op.drop_table("integration_demand_link")
