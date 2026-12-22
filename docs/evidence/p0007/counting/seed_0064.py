"""在临时测试库以 ce007b2 的业务代码造真实历史。运行说明见同目录 README。"""
import os
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from factoryflow.testing import assert_safe_test_database
from test_counting import wh, stock_into, grant_for, uniq, CountVariance, count_service as cs

url = os.environ["FFWMS_DATABASE_URL"]
assert_safe_test_database(make_url(url).database)
with Session(create_engine(url)) as db:
    assert db.scalar(text("select version_num from alembic_version")) == "0064"
    assert not db.scalar(text("select count(*) from count_plan"))
    for label in ("start", "partial", "posted", "closed", "cancel", "empty", "ambiguous"):
        w = wh.__wrapped__(db)
        if label != "empty":
            item = stock_into(db, w, 10)
        locations = [w.bin_a.id]
        if label in ("partial", "posted"):
            stock_into(db, w, 5, location=w.bin_b)
            locations.append(w.bin_b.id)
        plan = cs.create_count_plan(db, plan_no=label, warehouse_id=w.warehouse.id,
                                    locations=locations)
        db.commit()
        if label in ("partial", "posted", "closed", "ambiguous"):
            for _ in range(2 if label == "ambiguous" else 1):
                result = cs.record_count(db, plan_id=plan.id, location_id=w.bin_a.id,
                    identity_id=item.id, counted_qty=8, counted_by="counter", command_ref=uniq())
                db.commit()
            if label in ("posted", "closed"):
                var = db.scalar(select(CountVariance).where(CountVariance.count_result_id == result.id))
                cs.review_variance(db, var.id, reviewed_by="reviewer", reason_code="loss")
                db.commit()
                adj = cs.approve_adjustment(db, var.id, grant=grant_for(var), command_ref=uniq())
                db.commit()
                cs.post_adjustment(db, adj.id)
                db.commit()
        if label == "closed":
            cs.close_plan(db, plan.id)
        if label == "cancel":
            cs.cancel_plan(db, plan.id, reason="停工")
        db.commit()
        print(label, plan.state)
