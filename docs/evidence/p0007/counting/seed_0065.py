"""用原 0065 连续核实同一个空库位，保留升级前的有效状态。"""
import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from factoryflow.testing import assert_safe_test_database
from test_counting import wh, count_service as cs, uniq

url = os.environ["FFWMS_DATABASE_URL"]
assert_safe_test_database(make_url(url).database)
with Session(create_engine(url)) as db:
    assert db.scalar(text("select version_num from alembic_version")) == "0065"
    assert not db.scalar(text("select count(*) from count_plan"))
    w = wh.__wrapped__(db)
    p = cs.create_count_plan(db, plan_no="repeat-empty", warehouse_id=w.warehouse.id,
                             locations=[w.bin_a.id])
    db.commit()
    for n in range(3):
        cs.record_count(db, plan_id=p.id, location_id=w.bin_a.id, identity_id=None,
                        counted_qty=0, counted_by="counter", recount=n > 0, command_ref=uniq())
        db.commit()
    assert list(db.scalars(text("select state from count_result order by round"))) == ["counted"] * 3
    print("0065 空库位连续核实，三轮均有效")
