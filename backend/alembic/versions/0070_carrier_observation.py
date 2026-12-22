"""载具流转观测。只追加实测关系，不回写业务表或根据当前绑定推断历史。"""
from alembic import op
import sqlalchemy as sa

revision = "0070"
down_revision = "0069"
branch_labels = depends_on = None


def upgrade():
    op.execute("LOCK TABLE carrier, handling_unit IN SHARE ROW EXCLUSIVE MODE")
    broken = op.get_bind().scalar(sa.text("""
        SELECT count(*) FROM carrier c FULL JOIN handling_unit h
          ON c.current_hu_id=h.id AND h.carrier_id=c.id
         WHERE (c.current_hu_id IS NOT NULL AND h.id IS NULL)
            OR (h.carrier_id IS NOT NULL AND c.id IS NULL)
            OR (c.owner_id IS NOT NULL AND h.id IS NOT NULL AND c.owner_id IS DISTINCT FROM h.owner_id)
            OR ((c.current_hu_id IS NOT NULL) <> (c.carrier_status='occupied'))
    """))
    if broken:
        raise RuntimeError(f"载具绑定、归属或占用状态不一致，需核实 {broken} 条关联后再升级。")
    op.execute("""
        CREATE TABLE carrier_observation (
            id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT clock_timestamp(),
            carrier_id integer NOT NULL, carrier_code varchar(64) NOT NULL,
            owner_id integer, warehouse_id integer, previous_warehouse_id integer,
            hu_code varchar(64), location_code varchar(64), previous_location varchar(64),
            state varchar(16) NOT NULL, action varchar(16) NOT NULL
                CHECK(action IN ('opening','register','bind','unbind','move','depart','recover','retire','change'))
        )""")
    op.execute("""CREATE TRIGGER carrier_observation_append_only
        BEFORE UPDATE OR DELETE ON carrier_observation FOR EACH ROW EXECUTE FUNCTION block_change()""")
    op.execute("""CREATE INDEX ix_carrier_activity ON carrier_observation(owner_id,warehouse_id,at,id)""")
    op.execute("""
        INSERT INTO carrier_observation
          (carrier_id,carrier_code,owner_id,warehouse_id,hu_code,location_code,state,action)
        SELECT c.id,c.code,coalesce(c.owner_id,h.owner_id),h.warehouse_id,h.code,l.code,
               c.carrier_status,'opening'
          FROM carrier c LEFT JOIN handling_unit h ON h.id=c.current_hu_id AND h.carrier_id=c.id
            AND (c.owner_id IS NULL OR c.owner_id=h.owner_id)
          LEFT JOIN location l ON l.id=h.location_id AND l.warehouse_id=h.warehouse_id
         WHERE c.current_hu_id IS NULL OR h.id IS NOT NULL
    """)
    op.execute("""
        CREATE FUNCTION ff_carrier_transition() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            load_id integer;
            event text;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                load_id := NEW.current_hu_id;
                event := 'register';
            ELSE
                IF NEW.current_hu_id IS NOT DISTINCT FROM OLD.current_hu_id
                     AND NEW.carrier_status=OLD.carrier_status THEN RETURN NEW; END IF;
                load_id := coalesce(NEW.current_hu_id,OLD.current_hu_id);
                event := CASE WHEN NEW.carrier_status='departed' THEN 'depart'
                              WHEN NEW.carrier_status='retired' THEN 'retire'
                              WHEN NEW.current_hu_id IS NOT NULL THEN 'bind'
                              WHEN OLD.current_hu_id IS NOT NULL THEN 'unbind'
                              WHEN OLD.carrier_status='departed' THEN 'recover'
                              ELSE 'change' END;
            END IF;
            INSERT INTO carrier_observation
              (carrier_id,carrier_code,owner_id,warehouse_id,hu_code,location_code,state,action)
            SELECT NEW.id,NEW.code,coalesce(NEW.owner_id,h.owner_id),h.warehouse_id,h.code,l.code,
                   NEW.carrier_status,event
              FROM (SELECT 1) seed
              LEFT JOIN handling_unit h ON h.id=load_id AND (NEW.owner_id IS NULL OR NEW.owner_id=h.owner_id)
              LEFT JOIN location l ON l.id=h.location_id AND l.warehouse_id=h.warehouse_id
             WHERE load_id IS NULL OR h.id IS NOT NULL;
            RETURN NEW;
        END $$""")
    op.execute("""
        CREATE TRIGGER ff_observe_carrier AFTER INSERT OR UPDATE OF carrier_status,current_hu_id ON carrier
        FOR EACH ROW EXECUTE FUNCTION ff_carrier_transition()""")
    op.execute("""
        CREATE FUNCTION ff_carrier_position() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO carrier_observation
              (carrier_id,carrier_code,owner_id,warehouse_id,previous_warehouse_id,hu_code,
               location_code,previous_location,state,action)
            SELECT c.id,c.code,NEW.owner_id,NEW.warehouse_id,OLD.warehouse_id,NEW.code,
                   dest.code,src.code,c.carrier_status,'move'
              FROM carrier c
              LEFT JOIN location dest ON dest.id=NEW.location_id AND dest.warehouse_id=NEW.warehouse_id
              LEFT JOIN location src ON src.id=OLD.location_id AND src.warehouse_id=OLD.warehouse_id
             WHERE c.current_hu_id=NEW.id AND c.id=NEW.carrier_id AND NEW.owner_id=OLD.owner_id
               AND (c.owner_id IS NULL OR c.owner_id=NEW.owner_id);
            RETURN NEW;
        END $$""")
    op.execute("""
        CREATE TRIGGER ff_observe_carrier_position AFTER UPDATE OF location_id,warehouse_id ON handling_unit
        FOR EACH ROW WHEN (NEW.carrier_id IS NOT NULL AND NEW.carrier_id=OLD.carrier_id AND
          (NEW.location_id IS DISTINCT FROM OLD.location_id OR NEW.warehouse_id<>OLD.warehouse_id))
        EXECUTE FUNCTION ff_carrier_position()""")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM carrier_observation)")):
        raise RuntimeError("存在载具观测事实，禁止降级删除。")
    op.execute("DROP TRIGGER ff_observe_carrier_position ON handling_unit")
    op.execute("DROP TRIGGER ff_observe_carrier ON carrier")
    op.execute("DROP FUNCTION ff_carrier_position()")
    op.execute("DROP FUNCTION ff_carrier_transition()")
    op.drop_table("carrier_observation")
