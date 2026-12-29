"""Verify exact gateway receipts, not the assistant's prose."""

from decimal import Decimal as D
from sqlalchemy import text
from test_p00051_capability_http_matrix import scene, operator, uniq, http
from test_p00065_runtime import ROOT, station
from test_p0007_document_review import ok
from test_p0009_events import drum_roundtrip
from test_p0009_statements import setup, upload, line, stock


def goal(c, h, s, question, **more):
    thread = c.post(ROOT + "/threads", headers=h, json={"title": "管理分析"})
    assert thread.status_code == 200
    page = dict(module="reports", warehouse_id=s["wh"].id, owner_id=s["ox"].id)
    page.update(more)
    body = dict(goal=question, page=page, client_ref=uniq("management"))
    response = c.post(
        ROOT + "/threads/" + thread.json()["id"] + "/jobs", headers=h, json=body
    )
    assert response.status_code == 200, response.text
    path = ROOT + "/jobs/" + response.json()["id"]
    job = c.get(path, headers=h)
    assert job.status_code == 200, job.text
    return path, job.json()


def evidence(c, h, s, question, **more):
    path, job = goal(c, h, s, question, **more)
    assert job["state"] == "succeeded", (
        job["state"],
        job["events"][-1]["message"],
        [(e["kind"], e["message"]) for e in job["events"]],
    )
    (event,) = [e for e in job["events"] if e["kind"] == "tool"]
    (usage,) = [e for e in job["events"] if e["kind"] == "usage"]
    assert job["tokens"] > 0 and job["draft"] and not job["pending"]
    resp = c.get(path + "/receipts/" + event["ref"], headers=h)
    assert resp.status_code == 200
    data = resp.json()
    assert (
        data["result"]
        == c.get("/v1/commands/" + event["ref"], headers=h).json()["result"]
    )
    print(
        question,
        event["key"],
        "usage",
        usage.get("reported"),
        "answer chars",
        len(job["draft"]),
        flush=True,
    )
    return data["result"]


def drum(db, s):
    c, _, unit = drum_roundtrip(db, s)
    h = operator(db, s)
    before = stock(db, dict(warehouse_id=s["wh"].id))
    current = evidence(c, h, s, "请按容器汇总库存，生成多维库存报表")
    (row,) = current["rows"]
    assert row["hu"] == unit.code and D(row["on_hand"]) == D(row["reserved"]) == 6
    data = evidence(c, h, s, "分析本月物料收发存，生成标准报表")
    (row,) = data["rows"]
    assert data["since"] and data["until"] and D(row["closing"]) == 6
    assert D(row["incoming"]) - D(row["outgoing"]) == 6
    trace = evidence(c, h, s, "请追溯原桶 " + unit.code + " 的库存变化")
    assert trace["rows"] and all(e["hu"] == unit.code for e in trace["rows"])
    orders = evidence(c, h, s, "分析本月工单的备料、消耗及退料")
    assert sum(D(r["consumed"]) for r in orders["rows"]) == 4
    assert sum(D(r["returned"]) for r in orders["rows"]) == 6
    assert stock(db, dict(warehouse_id=s["wh"].id)) == before


def signoff(db, s):
    c, a, scope, rule, _, _ = setup(db, s, "customer")
    batch = upload(
        c,
        a,
        scope,
        rule,
        line("2", "return", 3) + line("1", "order", 8) + line("3", "delivery", 4),
    )
    h = operator(db, s)
    sales = evidence(c, h, s, "按客户统计本月订单履约")
    (row,) = sales["rows"]
    assert D(row["ordered"]) == 8 and D(row["shipped"]) == 5
    assert row["customer"] == db.scalar(
        text("select code from partner where id=:partner_id"), scope
    )
    report = evidence(
        c,
        h,
        s,
        "解释当前对账批次的客户签收差异",
        kind="customer_statement",
        object_id=f"{scope['partner_id']}-{batch['batch_id']}",
    )
    (row,) = report["data"]["rows"]
    assert row["status"] == "different" and D(row["delta"]["delivery"]) == -1
    assert D(row["internal"]["net"]) == 2 and D(row["external"]["net"]) == 1
    assert not report["data"]["batch"]["review"]


def readiness(db, s):
    c, h = http(db), operator(db, s)
    check = evidence(c, h, s, "检查工厂配置缺失，给出上线准备与岗位推荐")
    assert check["warehouse"]["code"] == s["wh"].code
    assert check["summary"]["blockers"] == sum(
        x["status"] == "blocker" for x in check["checks"]
    )


def test_drum(station, db, scene):
    station[2].extend(["按原始回执核实"] * 4)
    drum(db, scene)


def test_statement(station, db, scene):
    station[2].extend(["查询完成"] * 2)
    signoff(db, scene)


def test_check(station, db, scene):
    station[2].append("配置分析")
    readiness(db, scene)


def test_scope_denied(station, db, scene):
    denials(db, scene)


def denials(db, scene):
    c, h = http(db), operator(db, scene)
    for user, owner in (
        (h, scene["oy"]),
        (operator(db, scene, permissions={"copilot.use"}), scene["ox"]),
    ):
        _, job = goal(c, user, scene, "按物料汇总库存", owner_id=owner.id)
        assert job["state"] == "failed" and not job["draft"]
        assert not any(e["kind"] in ("tool", "usage") for e in job["events"])

    from test_p00065_rework import offer

    for key in ("CAP-DOC-006", "CAP-IN-008"):
        assert offer(c, h, [dict(key=key, payload={})], uniq("deny")).status_code == 422


def test_period_and_filter(station, scene):
    c, h, seq = station[:3]
    seq.extend(["过期核实", "无发运"])
    assert not evidence(c, h, scene, "分析临期物料")["rows"]
    reply = evidence(c, h, scene, "按客户统计今日履约")
    assert reply["total"] == 0


from test_p00055_cross_warehouse import two_warehouses, operator_in, stock_in_warehouse


def branches(db, w):
    s = dict(wh=w["source"], ox=w["owner"])
    h = operator_in(
        db,
        warehouses=(w["source"], w["target"]),
        owners=[s["ox"].id],
        permissions=["copilot.use", "stock.read"],
    )
    c = http(db)
    for location, q in [("source", 13), ("target", 6)]:
        stock_in_warehouse(db, w, s, q, warehouse=location)
    path, job = goal(c, h, s, "查询本月各仓库实际收发存")
    assert job["state"] == "succeeded", job["events"][-1]["message"]
    events = [e for e in job["events"] if e["kind"] == "tool"]
    assert len(events) == 2
    seen = {}
    for e in events:
        result = c.get(path + "/receipts/" + e["ref"], headers=h).json()["result"]
        (row,) = result["rows"]
        assert D(row["incoming"]) == D(row["closing"])
        seen[result["warehouse_id"]] = D(row["closing"])
    assert seen == {w["source"].id: 13, w["target"].id: 6}
    assert job["tokens"] > 0
    print("两仓实际收发存", list(seen.values()), job["tokens"])
    from factoryflow.identity import set_scopes

    actor = c.get("/v1/auth/me", headers=h).json()["principal_id"]
    set_scopes(db, code=actor, warehouse_ids={w["target"].id}, owner_ids={s["ox"].id})
    db.commit()
    assert c.get(path, headers=h).status_code == 403
    for e in events:
        assert c.get(path + "/receipts/" + e["ref"], headers=h).status_code == 403


def test_branches(station, db, two_warehouses):
    station[2].append("逐仓核对")
    branches(db, two_warehouses)


def test_large_context_retains_all_rows(station, db, scene):
    station[2].append("自称已看完全部数据")
    many(db, scene)


def many(db, scene):
    from test_p0007_receipt import start
    from factoryflow.services.hu_service import create_hu

    c, h, _, rid = start(db, scene, multi=True)
    hus = [
        create_hu(
            db, code=uniq("BIN"), owner_id=scene["ox"].id, warehouse_id=scene["wh"].id
        )
        for _ in range(13)
    ]
    db.commit()
    for line_no, pieces in enumerate((hus[:10], hus[10:]), 1):
        ok(
            c,
            h,
            "CAP-IN-008",
            dict(
                receipt_id=rid,
                line_no=line_no,
                command_ref=uniq("split"),
                qty=str(len(pieces)),
                hu_allocations=[dict(hu_id=hu.id, qty="1") for hu in pieces],
            ),
        )
    path, job = goal(c, h, scene, "请按容器汇总库存")
    assert job["state"] == "stopped" and not job["draft"]
    (event,) = [e for e in job["events"] if e["kind"] == "tool"]
    (proof,) = [e for e in job["events"] if e["kind"] == "coverage"]
    assert proof["shown"] == 0 and proof["total"] == 13
    data = c.get(path + "/receipts/" + event["ref"], headers=h).json()["result"]
    assert len(data["rows"]) == 13 and sum(D(r["on_hand"]) for r in data["rows"]) == 13


def shortage(db, s):
    from test_p0007_production import WRITE, create

    c, h = http(db), operator(db, s)
    body = create(s)
    doc = ok(c, h, WRITE, body)
    ok(c, h, WRITE, dict(action="release", order_id=doc["id"], version=1))
    facts = evidence(c, h, s, "分析当前生产缺料和供应缺口")
    (row,) = facts["rows"]
    assert body["order_no"] in row["reference"] and D(row["basis"].split()[1]) == 10
    assert row["sku"] == s["product"].sku


def test_supply(station, db, scene):
    station[2].append("查询工单缺口")
    shortage(db, scene)


def test_read_local_reference(station, scene):
    c, h = station[:2]
    for query, source in [
        ("请解释业务流程及独立审批规则", "flows"),
        ("如何配置个人报表方案", "reports"),
        ("如何制定工厂初始化计划", "configuration"),
    ]:
        _, job = goal(c, h, scene, query)
        assert job["state"] == "succeeded" and job["tokens"] == 0
        (e,) = [e for e in job["events"] if e["kind"] == "tool"]
        assert (
            e["key"] == "CAP-KB-001"
            and e["result"]["rows"][0]["source"] == f"product/P0009-{source}.md"
        )
