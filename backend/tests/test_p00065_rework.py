from test_p00065_runtime import station, scene, inbound, ROOT


def test_plain_goal_needs_both_receipts(station):
    _, _, seq, ask, _, read, _ = station
    seq.extend([("CAP_WEB_002", {}), "我已全部完成", "已核对"])
    result = read(ask("先查询出库单，再查询库存。"))
    assert result["state"] == "failed"
    assert [e["key"] for e in result["events"] if e["kind"] == "tool"] == [
        "CAP-WEB-002"
    ]


def test_receipts_are_not_model_summaries():
    from factoryflow.copilot.worker import safe_result

    rows = [{"n": n} for n in range(27)]
    assert safe_result({"rows": rows})["rows"] == rows


from test_p00051_capability_http_matrix import operator, call, uniq
from test_p00051_third_review import _delegated_agent
from factoryflow.identity import revoke_delegation
from sqlalchemy import select
from factoryflow.domain.inbound import InboundOrder


def offer(c, u, items, ref="batch"):
    return c.post(
        ROOT + "/plans",
        headers=u,
        json=dict(
            client_ref=ref,
            goal="采购计划",
            template="propose_steps",
            arguments={"steps": items},
        ),
    )


def test_single_confirmation_resumes_without_second_creation(
    station, scene, db, monkeypatch
):
    c, u, seq, ask, act, read, path = station
    a, b = inbound(scene), inbound(scene)
    steps = [dict(key="CAP-IN-006", payload=o) for o in (a, b)]
    first = offer(c, u, steps).json()
    key = ROOT + "/jobs/" + first["id"]
    assert first["state"] == "waiting_confirmation"
    assert offer(c, u, steps).json()["id"] == first["id"]
    assert offer(c, u, steps[::-1]).status_code == 409
    assert offer(c, u, steps + steps, "dup").status_code == 422
    assert (
        offer(c, u, steps + [dict(key="CAP-IN-008", payload={})], "phys").status_code
        == 422
    )
    orders = select(InboundOrder.order_no).where(
        InboundOrder.order_no.in_([a["order_no"], b["order_no"]])
    )
    assert not db.scalar(orders)
    monkeypatch.setenv("FFWMS_AI_STEPS_PER_RUN", "1")
    assert act(key, "confirm").status_code == 200
    paused = read(key)
    assert paused["state"] == "stopped" and [s["status"] for s in paused["steps"]] == [
        "succeeded",
        "stopped",
    ]
    assert list(db.scalars(orders)) == [a["order_no"]]
    assert act(key, "resume").status_code == 200
    assert read(key)["state"] == "succeeded"
    assert act(key, "resume").status_code == 409
    assert sorted(db.scalars(orders)) == sorted([a["order_no"], b["order_no"]])
    assert len([e for e in read(key)["events"] if e["kind"] == "plan_confirmed"]) == 1


def test_agent_proposes_human_reviews_original_agent_resumes(station, scene, db):
    c, u, seq, ask, act, read, path = station
    parent = read("/v1/auth/me")["principal_id"]
    agent, headers = _delegated_agent(
        db, scene, user_code=parent, permissions={"inbound.write"}
    )
    data = inbound(scene)
    assert call(c, headers, "CAP-IN-006", data).status_code == 404
    offered = offer(c, headers, [dict(key="CAP-IN-006", payload=data)])
    assert offered.status_code == 200, offered.text
    job = offered.json()
    key = ROOT + "/jobs/" + job["id"]
    assert (
        c.post(
            key + "/confirm", headers=headers, json={"revision": job["revision"]}
        ).status_code
        == 403
    )
    assert (
        c.post(
            key + "/resume", headers=headers, json={"revision": job["revision"]}
        ).status_code
        == 409
    )
    other = operator(db, scene)
    target = ROOT + "/reviews/" + job["id"]
    assert c.get(ROOT + "/reviews", headers=other).json() == []
    (entry,) = read(ROOT + "/reviews")
    decision = dict(accept=True, revision=entry["revision"], digest=entry["digest"])
    assert c.post(target, headers=other, json=decision).status_code == 404
    assert (
        c.post(target, headers=u, json=dict(decision, digest="wrong")).status_code
        == 409
    )
    released = c.post(target, headers=u, json=decision)
    assert released.status_code == 200, released.text
    assert c.post(target, headers=u, json=decision).status_code == 409
    assert not db.scalar(select(InboundOrder).filter_by(order_no=data["order_no"]))
    assert (
        c.post(
            key + "/resume",
            headers=headers,
            json={"revision": released.json()["revision"]},
        ).status_code
        == 200
    )
    outcome = c.get(key, headers=headers).json()
    assert outcome["state"] == "succeeded", outcome
    assert db.scalar(select(InboundOrder).filter_by(order_no=data["order_no"]))
    assert call(c, headers, "CAP-IN-006", data).status_code == 404
    revoke_delegation(db, agent_code=agent, delegator_code=parent)
    db.commit()
    assert c.get(key, headers=headers).status_code == 401


def test_new_plan_does_not_accept_forward_refs_or_mixed_mutation(station, scene):
    c, u, *_ = station
    assert (
        offer(
            c,
            u,
            [
                dict(
                    key="CAP-IN-006",
                    payload=dict(inbound(scene), owner_id=dict(from_step=2, path="id")),
                )
            ],
        ).status_code
        == 422
    )
    assert (
        offer(
            c,
            u,
            [
                dict(
                    key="CAP-RES-013",
                    payload=dict(action="set_config", warehouse_id=scene["wh"].id),
                )
            ],
        ).status_code
        == 422
    )


def test_rejected_and_changed_plans_do_not_advance(station, scene, db, monkeypatch):
    from factoryflow.copilot.models import Run

    c, u, seq, ask, act, read, path = station
    a, b = inbound(scene), inbound(scene)
    items = [dict(key="CAP-IN-006", payload=x) for x in (a, b)]
    job = offer(c, u, items).json()
    key = ROOT + "/jobs/" + job["id"]
    row = db.get(Run, job["id"])
    row.page = dict(row.page, plan=list(reversed(row.page["plan"])))
    db.commit()
    assert act(key, "confirm").status_code == 409
    assert not db.scalar(select(InboundOrder).filter_by(order_no=a["order_no"]))
    assert not db.scalar(select(InboundOrder).filter_by(order_no=b["order_no"]))


def test_inventory_receipt_has_all_fourteen_rows(station, scene, db):
    from test_p00051_capability_http_matrix import Product, StockBalance

    client, user, seq, ask, act, read, _ = station
    products = [
        Product(sku=uniq("IT"), name="零件", uom="EA", owner_id=scene["ox"].id)
        for _ in range(14)
    ]
    db.add_all(products)
    db.commit()
    ids = {p.id for p in products}
    order = call(
        client,
        user,
        "CAP-IN-006",
        dict(
            inbound(scene),
            dispatch=True,
            lines=[dict(product_id=p.id, expected_qty="1") for p in products],
        ),
    ).json()["result"]
    dock = scene["dock"].id
    receipt = call(
        client,
        user,
        "CAP-IN-007",
        dict(
            receipt_no=uniq("RC"),
            inbound_order_id=order["inbound_order_id"],
            dock_location_id=dock,
        ),
    ).json()["result"]
    for n in range(1, 15):
        assert (
            call(
                client,
                user,
                "CAP-IN-008",
                dict(
                    receipt_id=receipt["receipt_id"],
                    line_no=n,
                    qty="1",
                    command_ref=uniq("RC"),
                ),
            ).status_code
            == 200
        )
    assert len(list(db.scalars(select(StockBalance).filter_by(location_id=dock)))) == 14
    seq.extend(
        [("CAP_WEB_003", {"warehouse_id": scene["wh"].id, "limit": 40}), "请查看回执"]
    )
    key = ask("查询库存")
    job = read(key)
    (event,) = [e for e in job["events"] if e["kind"] == "tool"]
    assert event["partial"] and len(event["result"]["rows"]) == 12
    url = key + "/receipts/" + event["ref"]
    original = read(url)["result"]["rows"]
    assert len(original) == 14 and {r["product_id"] for r in original} == ids
    pages = [read(url + f"?section=rows&offset={n}&limit=10") for n in [0, 10]]
    assert pages[0]["total"] == 14 and pages[0]["rows"] + pages[1]["rows"] == original
    assert client.get(url, headers=operator(db, scene)).status_code == 404
    seq.extend(
        [("CAP_WEB_003", {"warehouse_id": scene["wh"].id, "limit": 4}), "已完成"]
    )
    incomplete = read(ask("查询库存并分析全部库存合计", "more"))
    assert incomplete["state"] == "failed"
    seq.extend([("CAP_WEB_003", {"warehouse_id": scene["wh"].id}), "请查看原始回执"])
    receipt = read(ask("查询库存，返回当前页原始回执，我来核对，无需分析。", "receipt"))
    assert receipt["state"] == "succeeded"
    (saved,) = [e for e in receipt["events"] if e["kind"] == "tool"]
    assert saved["partial"] and saved["result"]["total"] == 14
    seq.extend([("CAP_WEB_003", {"warehouse_id": scene["wh"].id, "limit": 4}), "已完成"])
    mixed = read(ask("查询库存，无需分析，给我总计。", "total"))
    assert mixed["state"] == "failed"


def test_failed_step_does_not_repeat_prior_order(station, scene, db):
    c, u, _, _, act, read, _ = station
    a = inbound(scene)
    b = dict(inbound(scene), owner_id=scene["oy"].id)
    third = inbound(scene)
    start = offer(
        c, u, [dict(key="CAP-IN-006", payload=o) for o in (a, b, third)]
    ).json()
    path = ROOT + "/jobs/" + start["id"]
    assert act(path, "confirm").status_code == 200
    for _ in range(2):
        current = read(path)
        assert [s["status"] for s in current["steps"]] == [
            "succeeded",
            "failed",
            "pending",
        ]
        assert act(path, "resume").status_code == 200
    assert list(
        db.scalars(
            select(InboundOrder.order_no).where(
                InboundOrder.order_no.in_([o["order_no"] for o in (a, b, third)])
            )
        )
    ) == [a["order_no"]]


def test_ordinary_chinese_goal_requires_domain_evidence():
    from types import SimpleNamespace
    from factoryflow.copilot.tools import checklist

    def missing(goal, *keys):
        run = SimpleNamespace(
            goal=goal, events=[dict(key="CAP-" + k, kind="tool") for k in keys]
        )
        return checklist(run)[1]

    assert missing("创建采购入库单和销售出库单", "IN-006") == ["CAP-OUT-001"]
    assert missing("查询出库单及库存", "WEB-002") == ["CAP-WEB-003"]
    assert missing("创建入库单甲，再创建入库单乙", "IN-006") == ["CAP-IN-006"]
    assert missing("创建入库单，然后确认收货", "IN-006") == ["CAP-IN-008"]


def test_policy_inventory_and_action_boundaries():
    from collections import Counter
    from factoryflow.api.capability_api import _registry
    from factoryflow.api.tool_policy import ACTIONS, allowed_action, mode
    from factoryflow.security import ADMITTED_CAPABILITIES

    registry = {c.capability_id: c for c in _registry().all()}
    counts = Counter(mode(c) for c in registry.values())
    assert counts == dict(query=88, proposal=36, approval=2, human=96)
    split = {f"CAP-RPT-{n:03d}":level for n,level in enumerate(
        ("query","query","proposal","query","human","human"),23)}
    assert {k:mode(registry[k]) for k in split} == split
    assert Counter(mode(c) for k,c in registry.items() if k not in split) == dict(
        query=85, proposal=35, approval=2, human=94)
    assert ACTIONS["CAP-RPT-025"] == {"save"}
    assert ACTIONS["CAP-RPT-026"] == {"partners","rules","batches","detail"}
    for action in ("generate","publish","pause","resume","review"):
        assert not allowed_action("CAP-RPT-025", {"action":action})
    for k, c in registry.items():
        if mode(c) != "human":
            assert k in ADMITTED_CAPABILITIES
        if mode(c) == "query":
            assert c.side_effect_level == "read" and not c.approval_scope_fields
        if k in ACTIONS:
            verbs = set()
            for variant in c.input_schema.get("oneOf", [c.input_schema]):
                verb = variant["properties"]["action"]
                verbs.update(verb["enum"] if "enum" in verb else [verb["const"]])
            assert ACTIONS[k] <= verbs
    for k in (
        "IN-008",
        "CNT-002",
        "TASK-010",
        "OUT-004",
        "OUT-005",
        "DOC-004",
        "CFG-006",
        "INC-003",
        "INC-004",
    ):
        assert mode(registry["CAP-" + k]) == "human"
    for key, forbidden in [
        ("PROD-005", "consume"),
        ("IN-014", "arrive"),
        ("WEB-016", "load"),
        ("RES-013", "set_config"),
        ("IE-001", "confirm_task"),
    ]:
        assert not allowed_action("CAP-" + key, {"action": forbidden})
    assert not allowed_action("CAP-RET-004", {"post": True})
