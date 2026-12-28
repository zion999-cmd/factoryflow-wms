"""Run only against a fresh private restore of the pressure test, after table comparison."""

import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx2 as httpx
from sqlalchemy import create_engine, text, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from factoryflow.approvals import ApiCommand
from factoryflow.domain.outbound import OutboundOrder
from p0008_live import instances
from p0008_plant import database
from p0008_volume import dimensions


def verify(db):
    wh, owner, _, _, products = dimensions(db)
    sql = """with actual as (
      select location_id, identity_id, product_id, warehouse_id, uom, sum(qty_change) as qty
      from stock_ledger group by 1,2,3,4,5
    )
    select count(*), sum(on_hand), count(*) filter (
    where on_hand is distinct from qty or qty is null or on_hand <= 0 or reserved<>0 or held<>0)
    from stock_balance full join actual using(location_id,identity_id,product_id,warehouse_id,uom)"""
    assert db.execute(text(sql)).one() == (52000, 5026000, 0)
    original = db.scalars(
        select(ApiCommand)
        .filter_by(capability_id="CAP-OUT-008", principal_id="staff0")
        .order_by(ApiCommand.id)
    ).first()
    ref, result = original.command_ref, original.result
    # Resolve the replay target by its command rather than by "last" order.
    oid = result["order_id"]
    assert db.get(OutboundOrder, oid).state == "cancelled"
    db.rollback()
    code, password = (
        (Path(os.environ["FFWMS_REHEARSAL"]) / "accounts")
        .read_text()
        .splitlines()[0]
        .split()
    )
    assert code == "staff0"
    with instances(Path(os.environ["FFWMS_SAMPLE"])) as pair:
        for i, url in enumerate(pair):
            with httpx.Client(base_url=url, trust_env=False, timeout=30) as c:
                token = c.post(
                    "/v1/auth/login", json=dict(code=code, password=password)
                ).json()["access_token"]
                c.headers["Authorization"] = "Bearer " + token

                def invoke(cap, payload, key=None):
                    body = dict(payload=payload)
                    if key:
                        body.update(command_ref=key)
                    r = c.post("/v1/capabilities/CAP-" + cap, json=body)
                    assert r.status_code == 200, (cap, r.status_code)
                    return r.json()

                page = invoke("WEB-003", dict(warehouse_id=wh, limit=20))["result"]
                assert (
                    page["total"] == 50000
                    and Decimal(page["range_on_hand_by_uom"][0]["qty"]) == 5000000
                )
                replay = invoke("OUT-008", dict(order_id=oid, reason="计划撤回"), ref)
                assert replay["replayed"] and replay["result"] == result
                if not i:
                    new = invoke(
                        "OUT-001",
                        dict(
                            warehouse_id=wh,
                            owner_id=owner,
                            order_no=uuid4().hex,
                            lines=[dict(product_id=products[1], qty="1")],
                        ),
                        uuid4().hex,
                    )["result"]["order_id"]
                else:
                    invoke(
                        "OUT-008", dict(order_id=new, reason="恢复演练"), uuid4().hex
                    )
    assert db.get(OutboundOrder, new).state == "cancelled" and new != oid
    assert db.execute(text(sql)).one() == (52000, 5026000, 0)
    print("52000 账实相符，双实例均重放原撤单，新单跨实例接续", new)


if __name__ == "__main__":
    url = database()
    assert make_url(url).database.startswith("factoryflow_test_v1_plantrecovered")
    with Session(create_engine(url)) as conn:
        verify(conn)
