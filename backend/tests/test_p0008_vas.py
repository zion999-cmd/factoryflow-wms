"""真实库存上的贴标、检查、组包、换装、异常与回滚。"""

import pytest
from sqlalchemy import select, func
from factoryflow.domain.task import WarehouseTask, TaskEvidence
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.services import (
    task_service,
    inventory_service,
    vas,
    printing,
    equipment_service,
)
from test_p00051_capability_http_matrix import scene, operator, uniq, call
from test_p0007_incident_repack import box
from test_p0008_kitting import setup_kit


def send(c, auth, body, ref=None):
    code = {"book": 2, "cancel": 2, "pack": 4}.get(body["action"], 3)
    return c.post(
        f"/v1/capabilities/CAP-VAS-00{code}",
        headers=auth,
        json=dict(payload=body, command_ref=ref or uniq("vas")),
    )


def ok(c, auth, body, ref=None):
    r = send(c, auth, body, ref)
    assert r.status_code == 200, r.text
    return r.json()["result"]


def ready(db, scene, op):
    c, _, plan = setup_kit(db, scene)
    planner = operator(db, scene, permissions=vas.BOOK)
    worker = operator(db, scene, permissions=vas.PACK)
    base = dict(warehouse_id=plan["warehouse_id"], owner_id=plan["owner_id"])
    parts = plan["components"][: 2 if op == "bundle" else 1]
    body = dict(
        base,
        action="book",
        number=uniq("A"),
        operation=op,
        instruction="逐件核实",
        location_id=scene["bin"].id,
        rows=[dict(identity_id=r["identity_id"], qty=r["qty"]) for r in parts],
    )
    if op in vas.PACKING:
        kind = equipment_service.create_hu_type(
            db, code=uniq("VAS")[:15], mixing_policy="MIXED_PRODUCT"
        )
        body["target_id"] = box(db, scene, kind=kind.code).id
    return c, planner, worker, body


def command(b, t, action, **extra):
    return dict(
        warehouse_id=b["warehouse_id"],
        owner_id=b["owner_id"],
        task_id=t["task_id"],
        version=t["version"],
        action=action,
        **extra,
    )


def finish(b, t):
    op = b["operation"]
    result = command(
        b,
        t,
        "pack" if op in vas.PACKING else "finish",
        location=t["location"],
        evidence="扫描并核对完成",
        observed=[
            {k: r[k] for k in ("sku", "lot", "hu", "serial", "qty") if r[k]}
            for r in t["rows"]
        ],
    )
    if t["target"]:
        result.update(target=t["target"])
    if op == "label":
        result["label"] = printing._label("", "product", t["rows"][0]["sku"])
    return result


def facts(db, b):
    db.expire_all()
    w = b["warehouse_id"]
    return (
        db.scalar(select(func.sum(StockBalance.on_hand)).filter_by(warehouse_id=w)),
        db.scalar(select(func.count(StockLedger.id)).filter_by(warehouse_id=w)),
    )


@pytest.mark.parametrize("op", ["check", "label", "bundle", "repack"])
def test_task_flow(db, scene, op):
    c, planner, worker, b = ready(db, scene, op)
    before = facts(db, b)
    task = ok(c, planner, b)
    assert task["state"] == "created"
    assert send(c, planner, b).status_code == 409
    assert (
        call(
            c,
            operator(db, scene),
            "CAP-TASK-010",
            dict(task_id=task["task_id"], line_no=1, to_location_id=scene["bin2"].id),
        ).status_code
        == 409
    )
    claimed = ok(c, worker, command(b, task, "claim"))
    assert send(c, worker, command(b, task, "claim")).status_code == 409
    data = finish(b, claimed)
    assert send(c, worker, dict(data, location="无此地")).status_code == 409
    if op == "label":
        assert send(c, worker, dict(data, label="未经核对")).status_code == 409
    assert facts(db, b) == before
    ref = uniq("execute")
    closed = ok(c, worker, data, ref)
    assert (
        closed["state"] == "closed" and closed["proof"]["evidence"] == data["evidence"]
    )
    assert send(c, worker, data, ref).json()["replayed"]
    assert send(c, worker, data).status_code == 409
    assert (
        send(c, planner, command(b, closed, "cancel", reason="作废")).status_code == 409
    )
    assert facts(db, b) == (
        20,
        before[1] + (2 * len(b["rows"]) if op in vas.PACKING else 0),
    )
    query = dict(
        warehouse_id=b["warehouse_id"], owner_id=b["owner_id"], search=b["number"]
    )
    result = call(c, worker, "CAP-VAS-001", query).json()["result"]
    assert result == dict(total=1, rows=[closed])
    outsider = operator(db, scene, owner=scene["oy"].id)
    assert call(c, outsider, "CAP-VAS-001", query).status_code == 404
    assert db.scalar(
        select(TaskEvidence.id).filter_by(
            actor=claimed["assignee"], value=data["evidence"]
        )
    )
    assert not task_service.task_invariant_violations(db)
    assert not inventory_service.invariant_violations(
        db, warehouse_id=b["warehouse_id"]
    )


def test_problem_is_not_a_quality_decision(db, scene):
    c, planner, worker, b = ready(db, scene, "check")
    before = facts(db, b)
    task = ok(c, planner, b)
    taken = ok(c, worker, command(b, task, "claim"))
    another = operator(db, scene, permissions=vas.WORK)
    assert send(c, another, finish(b, taken)).status_code == 403
    problem = ok(c, worker, command(b, taken, "problem", reason="发现破损，暂停核查"))
    assert problem["state"] == "exception"
    assert send(c, worker, finish(b, problem)).status_code == 409
    cancel = ok(c, planner, command(b, problem, "cancel", reason="转异常调查"))
    assert cancel["state"] == "cancelled" and not cancel["proof"]
    assert facts(db, b) == before


def test_late_bundle_failure_and_retry(db, scene, monkeypatch):
    from factoryflow.errors import ConflictError

    c, planner, worker, b = ready(db, scene, "bundle")
    before = facts(db, b)
    task = ok(c, planner, b)
    taken = ok(c, worker, command(b, task, "claim"))
    data = finish(b, taken)
    ref = uniq("again")
    orig = vas._move

    def reject(*args):
        result = orig(*args)
        if args[5].line_no == 2:
            raise ConflictError("末行故障")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(vas, "_move", reject)
        assert send(c, worker, data, ref).status_code == 409
    assert facts(db, b) == before
    assert db.get(WarehouseTask, task["task_id"]).state == "in_progress"
    assert len(ok(c, worker, data, ref)["proof"]["commands"]) == 2


def test_cancel_waits_for_pack_commit(engine, db, scene, monkeypatch):
    from test_p00051_capability_http_matrix import http
    from test_p0007_review_concurrency import _start, _pid_of
    import threading
    from time import monotonic
    from sqlalchemy import text

    c, planner, worker_auth, b = ready(db, scene, "repack")
    before = facts(db, b)
    taken = ok(c, worker_auth, command(b, ok(c, planner, b), "claim"))
    data = finish(b, taken)
    cancel = command(b, taken, "cancel", reason="已撤销需求")
    entered, release = threading.Event(), threading.Event()
    holder = []
    original = vas._move

    def pause(session, *args):
        result = original(session, *args)
        holder.append(_pid_of(session))
        entered.set()
        assert release.wait(30)
        return result

    monkeypatch.setattr(vas, "_move", pause)
    worker, first = _start(lambda: send(c, worker_auth, data))
    try:
        assert entered.wait(15), first
        other, second = _start(lambda: send(http(db), planner, cancel))
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(
                text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() and wait_event_type='Lock' and :holder=any(pg_blocking_pids(pid)))"
                ),
                dict(holder=holder[0]),
            ):
                observer.rollback()
                assert monotonic() < deadline, second
    finally:
        release.set()
    for thread, res, code in [(worker, first, 200), (other, second, 409)]:
        thread.join(timeout=20)
        assert res.get("result") == "ok", res
        assert res["value"].status_code == code, res["value"].text
    assert len(holder) == 1 and facts(db, b) == (20, before[1] + 2)
    assert db.get(WarehouseTask, taken["task_id"]).state == "closed"


def test_partial_change_of_container(db, scene):
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity
    from decimal import Decimal

    c, planner, worker, b = ready(db, scene, "repack")
    before = facts(db, b)

    def execute(batch):
        taken = ok(c, worker, command(batch, ok(c, planner, batch), "claim"))
        return ok(c, worker, finish(batch, taken))["proof"]["commands"][0][
            "identity_id"
        ]

    inside = execute(b)
    original = db.get(HandlingUnit, b["target_id"])
    dest = box(db, scene, kind=original.hu_type)
    changed = execute(
        dict(
            b,
            number=uniq("change"),
            rows=[dict(identity_id=inside, qty="1")],
            target_id=dest.id,
        )
    )
    assert facts(db, b) == (20, before[1] + 4)
    for key, hu, qty in (
        (inside, original, Decimal(b["rows"][0]["qty"]) - 1),
        (changed, dest, 1),
    ):
        assert db.get(InventoryIdentity, key).hu_id == hu.id
        assert hu.location_id == b["location_id"]
        assert (
            db.scalar(
                select(StockBalance.on_hand).filter_by(
                    identity_id=key, location_id=b["location_id"]
                )
            )
            == qty
        )
    assert not inventory_service.invariant_violations(
        db, warehouse_id=b["warehouse_id"]
    )


def test_long_scan_and_revoked_replay(db, scene):
    from factoryflow.identity import (
        AppPrincipal,
        AppRole,
        AppPrincipalRole,
        revoke_role,
    )

    scene["product"].sku = "制造零件" * 10 + uniq("part")
    db.commit()
    c, planner, worker, b = ready(db, scene, "label")
    t = ok(c, worker, command(b, ok(c, planner, b), "claim"))
    ref = uniq("scanned")
    data = finish(b, t)
    assert len(data["label"]) > 200
    row = ok(c, worker, data, ref)
    assert row["proof"]["label"] == data["label"]
    assert row["proof"]["observed"] == data["observed"]
    assert db.scalar(
        select(TaskEvidence.id).filter_by(
            kind="scan", actor=t["assignee"], value=scene["product"].sku
        )
    )
    role = db.scalar(
        select(AppRole.code)
        .join(AppPrincipalRole)
        .join(AppPrincipal)
        .where(AppPrincipal.code == t["assignee"])
    )
    revoke_role(db, code=t["assignee"], role_code=role)
    db.commit()
    assert send(c, worker, data, ref).status_code == 404


def test_packing_requires_the_full_role(db, scene):
    c, planner, worker, b = ready(db, scene, "repack")
    task = ok(c, planner, b)
    weak = operator(db, scene, permissions=vas.WORK)
    assert send(c, weak, command(b, task, "claim")).status_code == 403
    taken = ok(c, worker, command(b, task, "claim"))
    assert (
        send(
            c,
            worker,
            {
                k: v
                for k, v in dict(finish(b, taken), action="finish").items()
                if k != "target"
            },
        ).status_code
        == 409
    )
    assert ok(c, worker, finish(b, taken))["state"] == "closed"
