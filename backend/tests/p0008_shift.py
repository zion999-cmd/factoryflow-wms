"""Read-only stock verification by a fresh shift on a synthetic plant after restart."""

import os
from decimal import Decimal
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from factoryflow.domain.models import Warehouse
from factoryflow.domain.masterdata import Owner
from p0008_plant import database, Desk, http, ROOT, uniq, endpoint


def inquiry(desk, goal, scope):
    if desk.agent:
        with endpoint(desk.client) as url:
            return desk.remote(url, dict(natural=True, goal=goal, scope=scope))
    c, u = desk.client, desk.manager
    thread = c.post(ROOT + "/threads", headers=u, json=dict(title="交班盘核")).json()[
        "id"
    ]
    response = c.post(
        ROOT + f"/threads/{thread}/jobs",
        headers=u,
        json=dict(client_ref=uniq("check"), goal=goal),
    )
    assert response.status_code == 200
    path = ROOT + "/jobs/" + response.json()["id"]
    job = c.get(path, headers=u).json()
    print(
        job["state"],
        job["tokens"],
        [(e["kind"], e.get("key")) for e in job["events"]],
        flush=True,
    )
    assert job["state"] == "succeeded" and job["tokens"] > 0
    tools = [
        e for e in job["events"] if e["kind"] == "tool" and e["key"] == "CAP-WEB-003"
    ]
    assert tools and not job.get("pending")
    return c.get(path + "/receipts/" + tools[-1]["ref"], headers=u).json()["result"]


def check(db, site, context):
    wh, owner = site["wh"].id, site["ox"].id
    d = Desk(db, http(db), site)
    goal = f"{context}。查询库存，仓库编号 {wh}，货主编号 {owner}。只按指定仓和货主查，不含空库存。返回当前页原始回执，我来核对，无需分析。"
    result = inquiry(d, goal, dict(warehouse_id=wh, owner_id=owner))
    with Session(db.get_bind()) as oracle:
        oracle.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        )
        expected = oracle.execute(
            text("""select b.location_id,b.identity_id,b.on_hand,b.reserved,b.held,i.quality_status,i.hu_id
          from stock_balance b join inventory_identity i on i.id=b.identity_id
          where b.warehouse_id=:w and i.owner_id=:o and b.on_hand>0 order by 1,2"""),
            {"w": wh, "o": owner},
        ).all()

    def unpack(result):
        assert result["total"] == len(expected)
        return [
            (
                i["location_id"],
                i["identity_id"],
                Decimal(i["on_hand"]),
                Decimal(i["reserved"]),
                Decimal(i["held"]),
                i["quality_status"],
                i["hu_id"],
            )
            for i in result["rows"]
        ]

    assert expected and unpack(result) == expected
    # Independently compare every page with the original live receipt.
    pages = []
    for i in range(0, len(expected), 7):
        res = d.client.post(
            "/v1/capabilities/CAP-WEB-003",
            headers=d.agent or d.manager,
            json=dict(payload=dict(warehouse_id=wh, owner_id=owner, limit=7, offset=i)),
        )
        assert res.status_code == 200
        pages.extend(unpack(res.json()["result"]))
    assert pages == expected
    print(
        "交班库存逐项一致", len(expected), "页数", (len(expected) + 6) // 7, flush=True
    )


if __name__ == "__main__":
    os.environ.pop("FFWMS_AI_KEY", None)
    os.environ.update(
        FFWMS_AI_ENDPOINT="http://127.0.0.1:11434/api/chat",
        FFWMS_AI_PROTOCOL="ollama",
        FFWMS_AI_MODEL="qwen3.5:0.8b",
        FFWMS_AI_ROUNDS="4",
    )
    engine = create_engine(database())
    with Session(engine) as db:
        (wh,) = db.scalars(select(Warehouse).where(Warehouse.code.not_like("W2-%")))
        (owner,) = db.scalars(select(Owner).where(Owner.code.like("OX%")))
        check(
            db,
            dict(wh=wh, ox=owner),
            os.environ.get("FFWMS_PLANT_SHIFT", "原桶本班已经退回，交接前核对账面数量"),
        )
    engine.dispose()
