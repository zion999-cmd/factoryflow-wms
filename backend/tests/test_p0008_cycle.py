"""不自动开盘。按实际占用、分级、短拣与上次整位结案重判。"""

from sqlalchemy import select, func
from factoryflow.domain.counting import CountPlan, CountScope, CountVariance
from factoryflow.domain.models import StockBalance
from factoryflow.domain.task import TaskLine
from factoryflow.identity import (
    create_role,
    create_service_principal,
    grant_role,
    set_scopes,
    login,
)
from factoryflow.identity.permissions import ROLE_TEMPLATES
from test_p00051_capability_http_matrix import scene, call, uniq, http
from test_p0007_counting_closure import (
    world,
    _staff,
    _close,
    _review,
    _record,
    COUNTER_PERMS,
    REVIEWER_PERMS,
)
from test_p0008_duty import send, ok, due, publish, role
from test_p0007_pick_evidence import setup_pick


def prepare(db, scene, location):
    code, group = uniq("cycle"), uniq("role")
    a, pw = create_service_principal(db, code=code)
    create_role(
        db,
        code=group,
        permissions=set(
            next(t.permissions for t in ROLE_TEMPLATES if t.code == "cycle-service")
        ),
    )
    grant_role(db, code=code, role_code=group)
    wh, owner = scene["wh"].id, scene["ox"].id
    set_scopes(db, code=code, warehouse_ids={wh}, owner_ids={owner})
    db.commit()
    token = login(db, code=code, password=pw)["access_token"]
    db.commit()
    h = {"Authorization": "Bearer " + token}
    c, u = http(db), role(db, scene, "cycle-manager")
    scope = dict(warehouse_id=wh, owner_id=owner, kind="cycle")
    plan = dict(
        **scope,
        source_id=location,
        version=0,
        dispatch=False,
        worker_id=a.id,
        minutes=60,
        cycle=dict(A=5, B=15, C=30, UNCLASSIFIED=45, short=True),
    )
    row = publish(c, u, plan)

    def check():
        ticket = ok(send(c, h, 3, scope))
        assert ticket["schedule_id"] == row["schedule_id"]
        return ok(send(c, h, 4, dict(**scope, **ticket)))

    def open_proposal(item):
        return dict(
            **scope,
            schedule_id=row["schedule_id"],
            version=item["version"],
            digest=item["evidence"]["count"]["digest"],
            plan_no=uniq("ABC"),
            reason="核实整位",
        )

    return c, u, h, scope, row, check, open_proposal


def test_whole_location_evidence(db, world):
    site = world["locs"]["bin_a"].id
    c, u, h, scope, row, check, request = prepare(db, world, site)
    initial = check()
    facts = initial["evidence"]["count"]
    assert (facts["identities"], facts["status"], facts["classes"], facts["days"]) == (
        3,
        "due",
        ["UNCLASSIFIED"],
        45,
    )
    assert not db.scalar(select(CountScope.id).filter_by(location_id=site))
    due(db, row)
    again = check()
    assert again["evidence"]["count"] == facts
    assert send(c, u, 5, request(initial)).status_code == 409
    listed = ok(send(c, u, 1, dict(**scope, action="list")))
    assert listed["rows"][0]["inspection"]["count"] == facts
    assert send(c, h, 5, request(again)).status_code == 404
    args = request(again)
    assert send(c, u, 5, dict(args, digest="0" * 64)).status_code == 409
    ref = uniq("opening")
    result = ok(send(c, u, 5, args, ref))["evidence"]["plan"]
    assert result["items"] == 3 and result["policy"] == "cycle"
    assert send(c, u, 5, args, ref).json()["replayed"]
    assert send(c, u, 5, args).status_code == 409
    held = lambda: db.scalar(
        select(func.sum(StockBalance.held)).filter_by(location_id=site)
    )
    assert held() == 20
    due(db, row)
    assert check()["evidence"]["count"]["status"] == "busy"
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    pid = result["plan_id"]
    for key in ("l1", "l2", "hu"):
        identity = world["ids"][key]
        _record(c, counter, pid, site, identity, world["book"][identity])
    variances = list(db.scalars(select(CountVariance).filter_by(plan_id=pid)))
    assert len(variances) == 3
    for v in variances:
        assert _review(c, reviewer, v.id)["state"] == "closed"
    assert _close(c, u, pid)["state"] == "closed"
    assert held() == 0
    due(db, row)
    assert check()["evidence"]["count"]["status"] == "current"


def test_pick_short_uses_execution_not_order_deficit(db, scene):
    client, auth, key, tid = setup_pick(db, scene)
    line = db.scalar(select(TaskLine).filter_by(task_id=tid, line_no=1))
    site = line.from_location_id
    c, u, h, scope, row, check, request = prepare(db, scene, site)
    item = check()
    assert item["evidence"]["count"]["status"] == "due"
    res = call(
        client,
        auth,
        "CAP-OUT-004",
        dict(task_id=tid, line_no=1, qty="3", short_reason="damage"),
    )
    assert res.status_code == 200, res.text
    assert send(c, u, 5, request(item)).status_code == 409
    due(db, row)
    data = check()["evidence"]["count"]
    assert data["status"] == "short" and data["events"][0]["reason"] == "damage"
    assert not db.scalar(
        select(CountPlan.id).filter_by(warehouse_id=scope["warehouse_id"])
    )


def test_cancelled_not_completed(db, world):
    site = world["locs"]["bin_b"].id
    c, u, h, scope, row, check, request = prepare(db, world, site)
    plan = ok(send(c, u, 5, request(check())))["evidence"]["plan"]
    assert _close(c, u, plan["plan_id"], close=False)["state"] == "cancelled"
    due(db, row)
    assert check()["evidence"]["count"]["status"] == "due"


def test_real_class_and_manual_override_invalidate_old_suggestion(db, scene):
    from test_p0008_strategy import _ship, change, compute, target, WRITE
    from test_p00051_capability_http_matrix import operator
    from test_p00054_ops import _rule_with_stock

    _ship(db, scene, scene["product"], 3, None)
    rule, start, end = _rule_with_stock(db, scene)
    client = http(db)
    analyst = operator(db, scene, permissions=WRITE)
    cap = "CAP-ANA-002"
    (abc,) = change(client, analyst, compute(scene), cap).json()["result"]["rows"]
    c, u, h, scope, row, check, request = prepare(db, scene, start.id)
    item = check()
    facts = item["evidence"]["count"]
    assert (facts["classes"], facts["days"]) == (["A"], 5)
    override = dict(
        target(scene),
        action="set_manual_class",
        abc_id=abc["id"],
        manual_class="C",
        expected_manual_class=None,
    )
    assert change(client, analyst, override, cap).status_code == 200
    assert send(c, u, 5, request(item)).status_code == 409
    due(db, row)
    current = check()["evidence"]["count"]
    assert (current["classes"], current["days"]) == (["C"], 30)
    assert current["since"] != facts["since"]


def test_mixed_owner_no_implicit_trim(db, world):
    from factoryflow.domain.posting import post, PostingLine, compute_payload_hash
    from factoryflow.domain.models import Product
    from decimal import Decimal

    site = world["locs"]["bin_b"].id
    c, u, h, scope, row, check, request = prepare(db, world, site)
    item = check()
    other = Product(sku=uniq("other"), name="other", uom="EA", owner_id=world["oy"].id)
    db.add(other)
    db.flush()
    lines = [
        PostingLine(
            location_id=site,
            product_id=other.id,
            owner_id=world["oy"].id,
            uom="EA",
            qty_change=Decimal(2),
            movement_type="receipt",
        )
    ]
    post(
        db,
        command_ref=uniq("rcv"),
        payload_hash=compute_payload_hash(lines),
        lines=lines,
    )
    db.commit()
    assert send(c, u, 5, request(item)).status_code == 404  # ScopeViolation
    due(db, row)
    assert check()["state"] == "attention"
    assert not db.scalar(select(CountScope.id).filter_by(location_id=site))
