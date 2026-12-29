"""Reconcile controlled summaries with physical tests and original document quantities."""

from decimal import Decimal as D
from test_p00051_capability_http_matrix import scene, operator, uniq
from test_p00055_cross_warehouse import (
    two_warehouses,
    client_and_headers,
    stock_in_warehouse,
    start_cross_warehouse,
    line_no_of,
)
from test_p0007_counting_closure import world
from test_p0009_flow_rules import designer
from test_p0009_report_design import args, ok, CAP
from test_p0009_events import drum_roundtrip
from test_p0008_crossdock import setup_dock, bound
import test_p0008_vas as vas
import test_p0008_kitting as kit
import test_p0009_flow_runtime as flows


def totals(c, h, s, name, *columns):
    (a,) = ok(c, h, CAP, args(s, name, list(columns), "summary"))["rows"]
    return [D(a[k]) for k in columns]


def test_drum(db, scene):
    c, h, drum = drum_roundtrip(db, scene)
    assert totals(
        c,
        h,
        scene,
        "materials",
        "prepared",
        "delivered",
        "handed",
        "returned",
        "issued",
        "consumed",
    ) == [16, 16, 10, 6, 4, 4]
    assert totals(c, h, scene, "consume", "consumed", "events") == [4, 1]
    assert totals(c, h, scene, "containers", "amount") == [1]
    assert totals(c, h, scene, "sku", "incoming", "outgoing", "closing") == [10, 4, 6]
    rows = ok(
        c, h, CAP, args(scene, "position", ["closing"], "summary", groups=["hu", "lot"])
    )["rows"]
    (row,) = rows
    assert row["hu"] == drum.code and D(row["closing"]) == 6
    (current,) = ok(c, h, CAP, args(scene, "balance", ["hu", "on_hand", "reserved"]))[
        "rows"
    ]
    assert (
        current["hu"] == drum.code
        and D(current["on_hand"]) == 6
        and D(current["reserved"]) == 6
    )


def test_kit_compensation(db, scene):
    c, h, plan = kit.setup_kit(db, scene)

    def post(body):
        return kit.done(c, h, body, kit.approve(db, c, scene, h, body))

    undo = kit.reverse(plan, post(plan))
    assert totals(c, h, scene, "kits", "increase", "decrease") == [3, 9]
    post(undo)
    rows = ok(c, h, CAP, args(scene, "kits", ["qty"], "summary", groups=["sku"]))[
        "rows"
    ]
    assert len(rows) == 3 and all(D(r["qty"]) == 0 for r in rows)
    assert kit.balances(db, plan) == [10, 10, 0]


def test_vas(db, scene):
    c, planner, worker, b = vas.ready(db, scene, "bundle")
    h = operator(db, scene)
    task = vas.ok(c, planner, b)
    claimed = vas.ok(c, worker, vas.command(b, task, "claim"))
    vas.ok(c, worker, vas.finish(b, claimed))
    qty = sum(D(r["qty"]) for r in b["rows"])
    assert (
        totals(c, h, scene, "vas", "planned_qty", "confirmed_qty", "posted_qty")
        == [qty] * 3
    )
    assert totals(c, h, scene, "balance", "on_hand") == [20]


def test_dock_split(db, scene):
    c, h, receipt, p = setup_dock(db, scene)
    bound(c, h, p, uniq("split"))
    assert totals(c, h, scene, "dock", "routed", "picked", "shipped") == [6, 0, 0]
    assert totals(c, h, scene, "balance", "on_hand", "reserved") == [10, 6]


def test_counting_report(db, world, designer):
    flows.approved_count(db, world, designer)
    c = flows.counting.http(db)
    h, _ = flows.counting._staff(db, world, "verify", ["stock.read", "count.read"])
    assert totals(c, h, world, "adjustments", "gain", "loss", "delta") == [0, 3, -3]
    a, b = totals(c, h, world, "count_progress", "expected", "complete")
    assert a == b and a > 0


def test_cross_warehouse(db, two_warehouses):
    w = two_warehouses
    c, h, s = client_and_headers(db, w)
    item = stock_in_warehouse(db, w, s, 10)
    order, task = start_cross_warehouse(db, c, h, w, item, 10)
    dest = dict(s, wh=w["target"])
    ok(
        c,
        h,
        "CAP-IE-005",
        dict(
            order_id=order,
            task_id=task,
            line_no=line_no_of(db, task),
            warehouse_id=dest["wh"].id,
            action="receive",
            qty="4",
        ),
    )
    ok(c, h, "CAP-MV-001", dict(task_id=task))
    assert totals(c, h, s, "transfers", "qty") == [-4]
    assert totals(c, h, dest, "transfers", "qty") == [4]
    assert totals(c, h, s, "balance", "on_hand") == [6]
    assert totals(c, h, dest, "balance", "on_hand") == [4]
