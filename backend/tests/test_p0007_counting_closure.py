"""P0007 §5.12 / §12 盘点与库存调整完整业务闭环（真实 PostgreSQL、真实岗位账号、HTTP 网关）。

岗位职责分离：
* 主管 `manager`：开计划、分派、关单（count.write / count.read / count.execute / count.approve / count.post）
* 盘点员 `counter`：只有 count.execute —— 只能看盲盘工作台并实盘，看不到账面与差异
* 复核员 `reviewer`：count.review / count.read —— 复核差异、查看账面证据
* 审批人：经真实审批接口独立批准（approval.decide），与盘点员、复核员互不相同
"""
from __future__ import annotations

from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.counting import (
    CountAdjustment, CountItem, CountPlan, CountResult, CountScope, CountVariance,
)
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Lot, Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import StockHold
from factoryflow.identity import (
    create_principal, create_role, grant_role, login, set_role_active, set_scopes,
)
from factoryflow.services import (
    count_service, hu_service, inventory_service, outbound_service, reservation_service,
    task_service,
)
from factoryflow.services.count_service import CountError
from test_p00051_capability_http_matrix import PASSWORD, call, http, uniq

D = D
COUNTER_PERMS = ("count.execute",)
REVIEWER_PERMS = ("count.review", "count.read")
MANAGER_PERMS = ("count.write", "count.read", "count.execute", "count.approve", "count.post")


@pytest.fixture()
def world(db):
    u = uuid4().hex[:6]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([site, wh])
    db.flush()
    wh.site_id = site.id
    ox = Owner(code=f"OX{u}", name="X")
    oy = Owner(code=f"OY{u}", name="Y")
    db.add_all([ox, oy])
    db.flush()
    zone_a = Zone(warehouse_id=wh.id, code=f"ZA{u}", name="Zone A", kind="bulk")
    zone_b = Zone(warehouse_id=wh.id, code=f"ZB{u}", name="Zone B", kind="bulk")
    db.add_all([zone_a, zone_b])
    db.flush()
    locs = {
        "bin_a": Location(warehouse_id=wh.id, code=f"A{u}", name="A", kind="bulk",
                          zone_id=zone_a.id, pick_sequence=1),
        "bin_b": Location(warehouse_id=wh.id, code=f"B{u}", name="B", kind="bulk",
                          zone_id=zone_a.id, pick_sequence=2),
        "empty": Location(warehouse_id=wh.id, code=f"E{u}", name="Empty", kind="bulk",
                          zone_id=zone_b.id, pick_sequence=3),
    }
    db.add_all(locs.values())
    db.flush()
    p1 = Product(sku=f"P1{u}", name="Batch item", uom="EA", owner_id=ox.id, batch_tracked=True)
    p2 = Product(sku=f"P2{u}", name="Piece item", uom="EA", owner_id=ox.id)
    db.add_all([p1, p2])
    db.commit()

    def receive(location, product, qty, *, batch=None, hu=None, owner=None):
        line = PostingLine(location_id=location.id, product_id=product.id,
                           qty_change=D(qty), uom="EA", movement_type="receipt",
                           owner_id=(owner or ox).id, batch=batch, hu_id=hu.id if hu else None)
        result = post(db, command_ref=uniq("rcv"),
                      payload_hash=compute_payload_hash([line]), lines=[line])
        db.commit()
        return db.get(InventoryIdentity, result.identity_ids[0])

    # bin_a: p1 lot L1 x10, p1 lot L2 x6, p2 x4 in one HU container; bin_b: p2 x5; empty: nothing
    l1 = f"L1-{u}"
    l2 = f"L2-{u}"
    id_l1 = receive(locs["bin_a"], p1, 10, batch=l1)
    id_l2 = receive(locs["bin_a"], p1, 6, batch=l2)
    container = hu_service.create_hu(db, code=f"HU{u}", owner_id=ox.id, hu_type="pallet",
                                     warehouse_id=wh.id)
    container.location_id = locs["bin_a"].id
    db.commit()
    id_hu = receive(locs["bin_a"], p2, 4, hu=container)
    id_b = receive(locs["bin_b"], p2, 5)
    db.commit()
    return {"wh": wh, "ox": ox, "oy": oy, "zone_a": zone_a, "zone_b": zone_b,
            "product": p1, "p2": p2, "locs": locs, "container": container,
            "book": {id_l1.id: "10", id_l2.id: "6", id_hu.id: "4", id_b.id: "5"},
            "ids": {"l1": id_l1.id, "l2": id_l2.id, "hu": id_hu.id, "b": id_b.id}}


def _staff(db, world, prefix, permissions):
    code = uniq(prefix)
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = f"{code}-role"
    create_role(db, code=role, permissions=set(permissions))
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code, warehouse_ids={world["wh"].id}, owner_ids={world["ox"].id})
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    return {"Authorization": f"Bearer {token}"}, code


def _open(client, manager, world, **payload):
    response = call(client, manager, "CAP-CNT-001", {
        "plan_no": uniq("CP"), "warehouse_id": world["wh"].id, **payload})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _record(client, headers, plan_id, location_id, identity_id, counted, *, recount=False):
    payload = {"plan_id": plan_id, "location_id": location_id, "counted_qty": str(counted),
               "command_ref": uniq("cnt"), "recount": recount}
    if identity_id is not None:
        payload["identity_id"] = identity_id
    response = call(client, headers, "CAP-CNT-002", payload)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _variance_of(db, plan_id, identity_id):
    db.expire_all()
    return db.scalar(select(CountVariance).join(
        CountResult, CountResult.id == CountVariance.count_result_id).where(
        CountVariance.plan_id == plan_id, CountVariance.identity_id == identity_id,
        CountResult.state == "counted"))


def _review(client, reviewer, variance_id, *, accept=True, reason="counted difference",
            evidence="photo:bin"):
    response = call(client, reviewer, "CAP-CNT-003", {
        "variance_id": variance_id, "accept": accept, "reason_code": reason,
        "evidence_ref": evidence})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _independent_approval(db, client, world, requester, capability_id, payload):
    """File an approval request and approve it through the real API as a separate person."""
    created = client.post("/v1/approvals", headers=requester, json={
        "capability_id": capability_id, "payload": payload})
    assert created.status_code == 200, created.text
    approval_id = created.json()["approval_id"]
    code = uniq("appr")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("arole")
    create_role(db, code=role, permissions={"approval.decide"})
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code, warehouse_ids={world["wh"].id}, owner_ids={world["ox"].id})
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    decided = client.post(f"/v1/approvals/{approval_id}/decide",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"approve": True})
    assert decided.status_code == 200, decided.text
    return approval_id, code


def _approve_and_post(db, client, world, manager, variance_id):
    payload = {"variance_id": variance_id, "command_ref": uniq("adj"),
               "reason": "approved count adjustment"}
    approval_id, _approver = _independent_approval(db, client, world, manager,
                                                   "CAP-CNT-009", payload)
    approved = call(client, manager, "CAP-CNT-009", payload, approval=approval_id)
    assert approved.status_code == 200, approved.text
    adjustment_id = approved.json()["result"]["adjustment_id"]
    posted = call(client, manager, "CAP-CNT-010", {"adjustment_id": adjustment_id})
    assert posted.status_code == 200, posted.text
    return adjustment_id


def _close(client, manager, plan_id, *, close=True, reason="盘点完成"):
    response = call(client, manager, "CAP-CNT-011", {
        "plan_id": plan_id, "close": close, "reason": reason})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _on_hand(db, identity_id, location_id):
    db.expire_all()
    row = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity_id, StockBalance.location_id == location_id))
    return D(row.on_hand) if row else D(0)


def _invariants(db, world):
    """Every invariant for this test's own world (other tests share the database)."""
    problems = (inventory_service.invariant_violations(db, warehouse_id=world["wh"].id)
                + outbound_service.outbound_invariant_violations(db)
                + task_service.task_invariant_violations(db))
    db.expire_all()
    plan_ids = set(db.scalars(select(CountPlan.id).where(
        CountPlan.warehouse_id == world["wh"].id)).all())
    variance_ids = set(db.scalars(select(CountVariance.id).where(
        CountVariance.plan_id.in_(plan_ids))).all())
    result_ids = set(db.scalars(select(CountResult.id).where(
        CountResult.plan_id.in_(plan_ids))).all())
    adjustment_ids = set(db.scalars(select(CountAdjustment.id).where(
        CountAdjustment.plan_id.in_(plan_ids))).all())
    for row in count_service.count_invariant_violations(db):
        if (row.get("count_plan_id") in plan_ids
                or row.get("count_variance_id") in variance_ids
                or row.get("count_result_id") in result_ids
                or row.get("count_adjustment_id") in adjustment_ids):
            problems.append(row)
    return problems


# ============================================================ 1. 范围、策略、分派与实盘
def test_warehouse_zone_product_ranges_resolve_and_store_expected_items(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, counter_code = _staff(db, world, "cnt", COUNTER_PERMS)

    whole = _open(client, manager, world, scope_kind="warehouse", policy="full")
    assert whole["scopes"] == 3 and whole["items"] == 5  # 4 identities + 1 empty location check
    plan = db.get(CountPlan, whole["plan_id"])
    assert (plan.scope_kind, plan.policy) == ("warehouse", "full")
    items = db.scalars(select(CountItem).where(CountItem.plan_id == plan.id)).all()
    assert len(items) == 5
    empty_item = [row for row in items if row.identity_id is None]
    assert len(empty_item) == 1 and empty_item[0].location_id == world["locs"]["empty"].id
    assert db.scalar(select(func.count()).select_from(CountScope).where(
        CountScope.plan_id == plan.id)) == 3
    # the whole scope is frozen with the existing hold mechanism
    assert db.scalar(select(func.count()).select_from(StockHold).join(
        CountScope, CountScope.id == StockHold.count_scope_id).where(
        CountScope.plan_id == plan.id, StockHold.state == "open")) == 4
    _close(client, manager, whole["plan_id"], close=False, reason="range probe")

    zone = _open(client, manager, world, scope_kind="zone", zone_id=world["zone_a"].id)
    assert zone["scopes"] == 2 and zone["items"] == 4  # bin_a has 3 identities, bin_b has 1
    _close(client, manager, zone["plan_id"], close=False, reason="range probe")

    product = _open(client, manager, world, scope_kind="product",
                    product_id=world["p2"].id)
    assert product["scopes"] == 2 and product["items"] == 2  # p2 at bin_a (HU) and bin_b only
    _close(client, manager, product["plan_id"], close=False, reason="range probe")

    # --- assignment & claim: real principals, the counter records under their own login
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[world["locs"]["bin_b"].id])["plan_id"]
    assigned = call(client, manager, "CAP-CNT-014", {"plan_id": plan_id,
                                                     "assignee": counter_code})
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["result"]["assigned_to"] == counter_code
    claimed = call(client, counter, "CAP-CNT-015", {"plan_id": plan_id})
    assert claimed.status_code == 200 and claimed.json()["result"]["claimed_at"]
    db.expire_all()
    assert db.get(CountPlan, plan_id).claimed_at is not None

    # another counter may not record for a task assigned to someone else
    other, _ = _staff(db, world, "cnt2", COUNTER_PERMS)
    refused = call(client, other, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": world["locs"]["bin_b"].id,
        "identity_id": world["ids"]["b"], "counted_qty": "5", "command_ref": uniq("x")})
    assert refused.status_code == 409, refused.text
    # nor can someone be assigned who is not an active authorised user
    bad = call(client, manager, "CAP-CNT-014", {"plan_id": plan_id, "assignee": "ghost-user"})
    assert bad.status_code == 422, bad.text
    # the assigned counter records the count under their verified identity
    recorded = _record(client, counter, plan_id, world["locs"]["bin_b"].id,
                       world["ids"]["b"], 5)
    assert D(recorded["counted_qty"]) == D(5)
    db.expire_all()
    result = db.get(CountResult, recorded["result_id"])
    assert result.counted_by == counter_code, "operator comes from the verified login"
    _close(client, manager, plan_id, close=False, reason="assign probe")


def test_cycle_and_spot_policies_select_due_locations(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)

    cycle = _open(client, manager, world, scope_kind="warehouse", policy="cycle")
    assert cycle["scopes"] == 2 and cycle["items"] == 4  # only occupied locations, no empty check
    db.expire_all()
    cycle_locations = {row.location_id for row in db.scalars(select(CountScope).where(
        CountScope.plan_id == cycle["plan_id"])).all()}
    assert cycle_locations == {world["locs"]["bin_a"].id, world["locs"]["bin_b"].id}
    _close(client, manager, cycle["plan_id"], close=False, reason="policy probe")

    no_sample = call(client, manager, "CAP-CNT-001", {
        "plan_no": uniq("CP"), "warehouse_id": world["wh"].id,
        "scope_kind": "warehouse", "policy": "spot"})
    assert no_sample.status_code == 422, no_sample.text

    spot = _open(client, manager, world, scope_kind="warehouse", policy="spot", sample_size=1)
    assert spot["scopes"] == 1
    db.expire_all()
    spot_scope = db.scalar(select(CountScope).where(CountScope.plan_id == spot["plan_id"]))
    # never counted before -> deterministic least-recently-counted order, then pick_sequence
    assert spot_scope.location_id == world["locs"]["bin_a"].id
    _close(client, manager, spot["plan_id"], close=False, reason="policy probe")

    # a second spot round moves to the location counted longest ago
    spot_again = _open(client, manager, world, scope_kind="warehouse", policy="spot",
                       sample_size=1)
    db.expire_all()
    second = db.scalar(select(CountScope).where(CountScope.plan_id == spot_again["plan_id"]))
    assert second.location_id == world["locs"]["bin_b"].id
    _close(client, manager, spot_again["plan_id"], close=False, reason="policy probe")

    # a cycle range with no stock is refused, not silently turned into an empty plan
    empty_cycle = call(client, manager, "CAP-CNT-001", {
        "plan_no": uniq("CP"), "warehouse_id": world["wh"].id,
        "scope_kind": "locations", "locations": [world["locs"]["empty"].id],
        "policy": "cycle"})
    assert empty_cycle.status_code == 422, empty_cycle.text


# ============================================================ 2. 多物料多批次多 HU 零差异关闭
def test_multi_material_lot_hu_zero_difference_closes_normally(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[world["locs"]["bin_a"].id])["plan_id"]
    assert len(db.scalars(select(CountItem).where(CountItem.plan_id == plan_id)).all()) == 3

    for identity_id in (world["ids"]["l1"], world["ids"]["l2"], world["ids"]["hu"]):
        counted = world["book"][identity_id]
        _record(client, counter, plan_id, world["locs"]["bin_a"].id, identity_id, counted)
    db.expire_all()
    variances = db.scalars(select(CountVariance).where(CountVariance.plan_id == plan_id)).all()
    assert len(variances) == 3 and all(row.delta == 0 for row in variances)
    for variance in variances:
        outcome = _review(client, reviewer, variance.id, reason="matching count")
        assert outcome["state"] == "closed", "a matching count is settled by the review"

    closed = _close(client, manager, plan_id)
    assert closed["state"] == "closed"
    db.expire_all()
    assert all(row.state == "released" for row in db.scalars(select(CountScope).where(
        CountScope.plan_id == plan_id)).all())
    assert all(hold.state == "released" for hold in db.scalars(select(StockHold).join(
        CountScope, CountScope.id == StockHold.count_scope_id).where(
        CountScope.plan_id == plan_id)).all())
    # multi-lot identities and the HU's position are untouched by a zero-difference count
    assert _on_hand(db, world["ids"]["l1"], world["locs"]["bin_a"].id) == D(10)
    assert _on_hand(db, world["ids"]["l2"], world["locs"]["bin_a"].id) == D(6)
    assert _on_hand(db, world["ids"]["hu"], world["locs"]["bin_a"].id) == D(4)
    assert db.get(HandlingUnit, world["container"].id).location_id == world["locs"]["bin_a"].id
    accuracy = call(client, manager, "CAP-CNT-013", {"plan_id": plan_id}).json()["result"]
    assert accuracy["accuracy"] == [{"uom": "EA", "counted_items": 3, "accurate_items": 3,
                                     "accuracy_percent": "100.00"}]
    assert accuracy["progress"]["pending_items"] == 0
    assert _invariants(db, world) == []


# ============================================================ 3. 盲盘：读取与录入都不带账面
def test_blind_counting_hides_book_and_difference_from_the_counter(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, counter_code = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[world["locs"]["bin_a"].id])["plan_id"]

    def forbidden_keys(document):
        found = []

        def walk(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in ("book_qty", "delta", "variance", "variances", "variance_id",
                               "book", "difference"):
                        found.append(key)
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(document)
        return found

    worklist = call(client, counter, "CAP-CNT-012", {"plan_id": plan_id})
    assert worklist.status_code == 200, worklist.text
    body = worklist.json()["result"]
    assert forbidden_keys(body) == [], "the blind worklist must not carry book or difference"
    assert body["plan"]["assigned_to"] is None
    assert len(body["items"]) == 3 and all(row["state"] == "pending" for row in body["items"])
    assert all(row["result"] is None for row in body["items"])
    assert {row["uom"] for row in body["items"]} == {"EA"}
    assert "10" not in str([row.get("result") for row in body["items"]])

    # the counter can neither read the full plan nor the accuracy view (needs count.read)
    for capability_id, payload in (("CAP-CNT-008", {"plan_id": plan_id}),
                                   ("CAP-CNT-013", {"plan_id": plan_id}),
                                   ("CAP-WEB-005", {"plan_id": plan_id})):
        refused = call(client, counter, capability_id, payload)
        assert refused.status_code in (403, 404), refused.text

    # recording itself stays blind too
    recorded = _record(client, counter, plan_id, world["locs"]["bin_a"].id,
                       world["ids"]["l1"], 8)
    assert set(recorded) <= {"result_id", "counted_qty", "uom", "round", "state"}
    assert forbidden_keys(recorded) == []

    after = call(client, counter, "CAP-CNT-012", {"plan_id": plan_id}).json()["result"]
    item = next(row for row in after["items"] if row["identity_id"] == world["ids"]["l1"])
    assert item["state"] == "counted"
    assert item["result"]["counted_qty"] == "8.0000" and item["result"]["round"] == 1
    assert item["result"]["counted_by"] == counter_code
    assert forbidden_keys(after) == []
    assert after["progress"] == {"expected_items": 3, "counted_items": 1, "pending_items": 2}

    # the reviewer sees the book snapshot and the real difference
    view = call(client, reviewer, "CAP-CNT-008", {"plan_id": plan_id}).json()["result"]["plan"]
    variance = next(row for row in view["variances"] if row["identity_id"] == world["ids"]["l1"])
    assert D(variance["delta"]) == D(-2)
    assert D(next(row for row in view["results"]
                  if row["identity_id"] == world["ids"]["l1"])["book_qty"]) == D(10)
    assert _close(client, manager, plan_id, close=False, reason="blind probe")["state"] == "cancelled"


# ============================================================ 4. 盘盈盘亏与复盘只替代对应项目
def test_overage_shortage_and_recount_supersedes_only_that_item(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    location = world["locs"]["bin_a"].id
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[location])["plan_id"]

    _record(client, counter, plan_id, location, world["ids"]["l1"], 12)   # +2 overage
    _record(client, counter, plan_id, location, world["ids"]["l2"], 4)    # -2 shortage
    _record(client, counter, plan_id, location, world["ids"]["hu"], 4)    # matching
    over = _variance_of(db, plan_id, world["ids"]["l1"])
    short = _variance_of(db, plan_id, world["ids"]["l2"])
    assert (D(over.delta), D(short.delta)) == (D(2), D(-2))

    # review the overage, approve the adjustment (not yet posted)
    _review(client, reviewer, over.id, reason="found extra pieces")
    payload = {"variance_id": over.id, "command_ref": uniq("adj"), "reason": "overage approved"}
    approval_id, _approver = _independent_approval(db, client, world, manager,
                                                   "CAP-CNT-009", payload)
    approved = call(client, manager, "CAP-CNT-009", payload, approval=approval_id)
    assert approved.status_code == 200, approved.text
    old_adjustment_id = approved.json()["result"]["adjustment_id"]
    db.expire_all()
    assert db.get(CountAdjustment, old_adjustment_id).state == "approved"
    short_open_id = short.id

    # recount ONLY the shortage item: its old record, variance and approved-unposted
    # adjustment are superseded/cancelled; the other items are untouched
    recount = _record(client, counter, plan_id, location, world["ids"]["l2"], 6, recount=True)
    assert recount["round"] == 2
    db.expire_all()
    assert db.get(CountVariance, short_open_id).state == "superseded"
    first = db.scalar(select(CountResult).where(
        CountResult.plan_id == plan_id, CountResult.identity_id == world["ids"]["l2"],
        CountResult.round == 1))
    assert first.state == "superseded" and D(first.counted_qty) == D(4)
    new_short = _variance_of(db, plan_id, world["ids"]["l2"])
    assert new_short.id != short_open_id and D(new_short.delta) == D(0)
    assert db.get(CountVariance, over.id).state == "approved", "another item's variance stays"
    assert db.get(CountAdjustment, old_adjustment_id).state == "approved", \
        "another item's adjustment stays approved"
    # the other items' active results are still the rounds that were there before
    assert _variance_of(db, plan_id, world["ids"]["hu"]).state == "open"

    # the superseded item's approval no longer applies: its own recount closed the diff
    _review(client, reviewer, new_short.id, reason="recount matched")
    db.expire_all()
    assert db.get(CountVariance, new_short.id).state == "closed"

    # recounting the item that has an approved adjustment cancels that adjustment
    _record(client, counter, plan_id, location, world["ids"]["l1"], 10, recount=True)
    db.expire_all()
    assert db.get(CountVariance, over.id).state == "superseded"
    assert db.get(CountAdjustment, old_adjustment_id).state == "cancelled"
    resolved = _variance_of(db, plan_id, world["ids"]["l1"])
    assert D(resolved.delta) == D(0)
    _review(client, reviewer, resolved.id, reason="recount matched")
    db.expire_all()
    # replay of the old approval for the superseded variance is refused
    replay = call(client, manager, "CAP-CNT-009", payload, approval=approval_id)
    assert replay.status_code in (400, 409, 422), replay.text

    # the matching item still has to be reviewed before a normal close
    remaining = _variance_of(db, plan_id, world["ids"]["hu"])
    _review(client, reviewer, remaining.id, reason="matching")
    closed = _close(client, manager, plan_id)
    assert closed["state"] == "closed"
    accuracy = call(client, manager, "CAP-CNT-013", {"plan_id": plan_id}).json()["result"]
    assert accuracy["accuracy"] == [{"uom": "EA", "counted_items": 3, "accurate_items": 3,
                                     "accuracy_percent": "100.00"}]
    assert accuracy["progress"]["revised_items"] == 2
    assert _invariants(db, world) == []


# ============================================================ 5. 审批、独立过账与完整追溯
def test_review_independent_approval_posting_close_and_trace(db, world):
    client = http(db)
    manager, manager_code = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, counter_code = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, reviewer_code = _staff(db, world, "rev", REVIEWER_PERMS)
    location = world["locs"]["bin_a"].id
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[location])["plan_id"]
    _record(client, counter, plan_id, location, world["ids"]["l1"], 7)     # short 3
    _record(client, counter, plan_id, location, world["ids"]["l2"], 6)
    _record(client, counter, plan_id, location, world["ids"]["hu"], 4)

    # reviewer cannot be the counter
    self_review = call(client, counter, "CAP-CNT-003", {
        "variance_id": _variance_of(db, plan_id, world["ids"]["l1"]).id,
        "reason_code": "miscount"})
    assert self_review.status_code in (403, 404), self_review.text

    short = _variance_of(db, plan_id, world["ids"]["l1"])
    reviewed = _review(client, reviewer, short.id, reason="damaged in storage",
                       evidence="photo:L1")
    assert reviewed["state"] == "reviewed"
    db.expire_all()
    row = db.get(CountVariance, short.id)
    assert (row.reviewed_by, row.reason_code, row.review_evidence) == (
        reviewer_code, "damaged in storage", "photo:L1")
    assert row.reviewed_at is not None

    # the approver must be independent of both counter and reviewer (service-level proof:
    # a grant issued in the reviewer's own name is refused)
    fake = ApprovalGrant(grant_id=uniq("g"), capability_id="CAP-CNT-009",
                         approver=reviewer_code,
                         scope={"variance_id": short.id, "delta": str(short.delta),
                                "action": "adjust"})
    with pytest.raises(CountError, match="职责分离"):
        count_service.approve_adjustment(db, short.id, grant=fake,
                                         command_ref=uniq("adj"))
    db.rollback()

    payload = {"variance_id": short.id, "command_ref": uniq("adj"),
               "reason": "approved count adjustment"}
    approval_id, approver_code = _independent_approval(db, client, world, manager,
                                                       "CAP-CNT-009", payload)
    assert approver_code not in (counter_code, reviewer_code)
    approved = call(client, manager, "CAP-CNT-009", payload, approval=approval_id)
    assert approved.status_code == 200, approved.text
    adjustment_id = approved.json()["result"]["adjustment_id"]
    db.expire_all()
    adjustment = db.get(CountAdjustment, adjustment_id)
    assert adjustment.state == "approved" and adjustment.approved_by == approver_code
    assert _on_hand(db, world["ids"]["l1"], location) == D(10), "approval moves nothing"

    posted = call(client, manager, "CAP-CNT-010", {"adjustment_id": adjustment_id})
    assert posted.status_code == 200 and posted.json()["result"]["state"] == "posted"
    assert _on_hand(db, world["ids"]["l1"], location) == D(7)
    ledger = db.scalars(select(StockLedger).where(
        StockLedger.identity_id == world["ids"]["l1"],
        StockLedger.movement_type == "count_adjustment")).all()
    assert len(ledger) == 1 and ledger[0].qty_change == D(-3)
    assert db.get(CountVariance, short.id).state == "closed"
    # replay of the posting changes nothing
    again = call(client, manager, "CAP-CNT-010", {"adjustment_id": adjustment_id})
    assert again.status_code == 200 and again.json()["result"]["replayed"] is True
    assert len(db.scalars(select(StockLedger).where(
        StockLedger.identity_id == world["ids"]["l1"],
        StockLedger.movement_type == "count_adjustment")).all()) == 1

    for identity_id in (world["ids"]["l2"], world["ids"]["hu"]):
        _review(client, reviewer, _variance_of(db, plan_id, identity_id).id, reason="matching")
    closed = _close(client, manager, plan_id)
    assert closed["state"] == "closed"
    view = call(client, reviewer, "CAP-CNT-008", {"plan_id": plan_id}).json()["result"]["plan"]
    result = next(row for row in view["results"] if row["identity_id"] == world["ids"]["l1"])
    assert (result["counted_by"], result["round"], result["state"]) == (counter_code, 1, "counted")
    var = next(row for row in view["variances"] if row["id"] == short.id)
    assert (var["state"], var["reviewed_by"]) == ("closed", reviewer_code)
    assert var["reason_code"] == "damaged in storage"
    adj = next(row for row in view["adjustments"] if row["id"] == adjustment_id)
    assert adj["state"] == "posted" and adj["approval_grant_id"] == approval_id
    assert adj["approved_by"] == approver_code and adj["posted_at"]
    accuracy = call(client, manager, "CAP-CNT-013", {"plan_id": plan_id}).json()["result"]
    assert accuracy["accuracy"] == [{"uom": "EA", "counted_items": 3, "accurate_items": 2,
                                     "accuracy_percent": "66.67"}]
    assert _invariants(db, world) == []


# ============================================================ 6. 空库位与发现未入账实物
def test_empty_location_check_and_unbooked_finding(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    empty_loc = world["locs"]["empty"].id
    bin_a = world["locs"]["bin_a"].id
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[empty_loc, bin_a])["plan_id"]

    # an empty location is an explicit item: it is not "counted" just because book is 0
    assert _close(client, manager, plan_id, close=False, reason="probe")["state"] == "cancelled"

    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[empty_loc, bin_a])["plan_id"]
    db.expire_all()
    pending = call(client, manager, "CAP-CNT-011", {"plan_id": plan_id, "close": True})
    assert pending.status_code == 422, pending.text
    assert "pending item" in pending.text

    # recording a positive quantity on the empty check without an identity is refused
    bad = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": empty_loc, "counted_qty": "1",
        "command_ref": uniq("x")})
    assert bad.status_code in (409, 422), bad.text
    verified = _record(client, counter, plan_id, empty_loc, None, 0)
    assert verified["round"] == 1
    assert _variance_of(db, plan_id, None) is None, "no variance without an identity"
    # an identity-carrying count on that location is fine only if the location had stock
    # or the item is a genuine unplanned finding; the empty location has neither
    item = db.scalar(select(CountItem).where(
        CountItem.plan_id == plan_id, CountItem.location_id == empty_loc))
    assert item.state == "counted"

    # --- found stock the book did not know: a real, fully specified identity
    orphan = InventoryIdentity(product_id=world["p2"].id, owner_id=world["ox"].id, uom="EA",
                               quality_status="QUARANTINE")
    db.add(orphan)
    db.commit()
    found = _record(client, counter, plan_id, bin_a, orphan.id, 3)
    assert D(found["counted_qty"]) == D(3)
    db.expire_all()
    variance = _variance_of(db, plan_id, orphan.id)
    assert (D(variance.book_qty), D(variance.delta)) == (D(0), D(3))

    # batch-tracked goods need a real batch identity - counting does not invent one
    no_lot = InventoryIdentity(product_id=world["product"].id, owner_id=world["ox"].id,
                               uom="EA", quality_status="AVAILABLE")
    db.add(no_lot)
    db.commit()
    refused = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": bin_a, "identity_id": no_lot.id,
        "counted_qty": "2", "command_ref": uniq("x")})
    assert refused.status_code in (409, 422) and "批次" in refused.text

    # a container that physically stands at another location cannot be counted here
    far_hu = hu_service.create_hu(db, code=uniq("FAR"), owner_id=world["ox"].id,
                                  hu_type="pallet", warehouse_id=world["wh"].id)
    far_hu.location_id = world["locs"]["bin_b"].id
    db.commit()
    misplaced = InventoryIdentity(product_id=world["p2"].id, owner_id=world["ox"].id, uom="EA",
                                  quality_status="QUARANTINE", hu_id=far_hu.id)
    db.add(misplaced)
    db.commit()
    refused = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": bin_a,
        "identity_id": misplaced.id, "counted_qty": "1", "command_ref": uniq("x")})
    assert refused.status_code in (409, 422) and "容器" in refused.text, refused.text

    # settle the found item through the ordinary chain: review -> approve -> post
    _review(client, reviewer, variance.id, reason="unbooked stock found")
    _approve_and_post(db, client, world, manager, variance.id)
    db.expire_all()
    assert _on_hand(db, orphan.id, bin_a) == D(3)
    assert db.get(InventoryIdentity, orphan.id).quality_status == "QUARANTINE", \
        "counting never upgrades quality"
    for identity_id in (world["ids"]["l1"], world["ids"]["l2"], world["ids"]["hu"]):
        _record(client, counter, plan_id, bin_a, identity_id, world["book"][identity_id])
        _review(client, reviewer, _variance_of(db, plan_id, identity_id).id, reason="matching")
    closed = _close(client, manager, plan_id)
    assert closed["state"] == "closed"
    assert _invariants(db, world) == []


# ============================================================ 7. 关闭条件
def test_close_refuses_pending_items_and_unposted_adjustments(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    location = world["locs"]["bin_a"].id
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[location])["plan_id"]

    pending = call(client, manager, "CAP-CNT-011", {"plan_id": plan_id, "close": True})
    assert pending.status_code == 422 and "pending item" in pending.text
    _record(client, counter, plan_id, location, world["ids"]["l1"], 8)
    pending = call(client, manager, "CAP-CNT-011", {"plan_id": plan_id, "close": True})
    assert pending.status_code == 422 and "pending item" in pending.text
    for identity_id in (world["ids"]["l2"], world["ids"]["hu"]):
        _record(client, counter, plan_id, location, identity_id, world["book"][identity_id])

    variance = _variance_of(db, plan_id, world["ids"]["l1"])
    unreviewed = call(client, manager, "CAP-CNT-011", {"plan_id": plan_id, "close": True})
    assert unreviewed.status_code == 422 and "unfinished variance" in unreviewed.text
    _review(client, reviewer, variance.id, reason="damaged")
    unreviewed = call(client, manager, "CAP-CNT-011", {"plan_id": plan_id, "close": True})
    assert unreviewed.status_code == 422
    payload = {"variance_id": variance.id, "command_ref": uniq("adj"), "reason": "approved"}
    approval_id, _approver = _independent_approval(db, client, world, manager,
                                                   "CAP-CNT-009", payload)
    approved = call(client, manager, "CAP-CNT-009", payload, approval=approval_id)
    assert approved.status_code == 200, approved.text
    unposted = call(client, manager, "CAP-CNT-011", {"plan_id": plan_id, "close": True})
    assert unposted.status_code == 422 and "not yet posted" in unposted.text
    db.expire_all()
    assert db.get(CountPlan, plan_id).state == "counting", "a refused close changes nothing"

    call(client, manager, "CAP-CNT-010",
         {"adjustment_id": approved.json()["result"]["adjustment_id"]})
    for identity_id in (world["ids"]["l2"], world["ids"]["hu"]):
        _review(client, reviewer, _variance_of(db, plan_id, identity_id).id, reason="matching")
    closed = _close(client, manager, plan_id)
    assert closed["state"] == "closed"


# ============================================================ 8. 冲突、撤权、回滚与重放
def test_overlap_conflict_revocation_rollback_and_replay(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, counter_code = _staff(db, world, "cnt", COUNTER_PERMS)
    location = world["locs"]["bin_a"].id
    plan_id = _open(client, manager, world, scope_kind="locations",
                    locations=[location])["plan_id"]

    # overlapping range: refused by the database's active-scope index, nothing created
    before_plans = db.scalar(select(func.count()).select_from(CountPlan))
    overlap = call(client, manager, "CAP-CNT-001", {
        "plan_no": uniq("CP"), "warehouse_id": world["wh"].id,
        "scope_kind": "locations", "locations": [location]})
    assert overlap.status_code == 409, overlap.text
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(CountPlan)) == before_plans

    # whole-range authorisation: one foreign-owner location refuses the entire plan
    other_loc = Location(warehouse_id=world["wh"].id, code=uniq("F"),
                         name="Foreign", kind="bulk", zone_id=world["zone_a"].id)
    db.add(other_loc)
    db.commit()
    line = PostingLine(location_id=other_loc.id, product_id=world["p2"].id, qty_change=D(2),
                       uom="EA", movement_type="receipt", owner_id=world["oy"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]), lines=[line])
    db.commit()
    scopes_before = db.scalar(select(func.count()).select_from(CountScope))
    partial = call(client, manager, "CAP-CNT-001", {
        "plan_no": uniq("CP"), "warehouse_id": world["wh"].id,
        "scope_kind": "locations", "locations": [world["locs"]["bin_b"].id, other_loc.id]})
    assert partial.status_code in (403, 404), partial.text
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(CountScope)) == scopes_before, \
        "no partial plan or freeze is created"

    # idempotent replay of a count command; a changed payload under the same ref is refused
    ref = uniq("cnt")
    first = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": location, "identity_id": world["ids"]["l1"],
        "counted_qty": "10", "command_ref": ref})
    replay = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": location, "identity_id": world["ids"]["l1"],
        "counted_qty": "10", "command_ref": ref})
    assert first.status_code == replay.status_code == 200
    assert first.json()["result"]["result_id"] == replay.json()["result"]["result_id"]
    changed = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": location, "identity_id": world["ids"]["l1"],
        "counted_qty": "9", "command_ref": ref})
    assert changed.status_code == 409, changed.text
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(CountResult).where(
        CountResult.plan_id == plan_id)) == 1

    # failed attempt rolls back: a second (non-recount) record for a counted item is refused
    again = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": location, "identity_id": world["ids"]["l1"],
        "counted_qty": "8", "command_ref": uniq("cnt")})
    assert again.status_code == 409, again.text
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(CountVariance).where(
        CountVariance.plan_id == plan_id)) == 1, "the refused write left no variance"

    # revocation: the counter's role is disabled -> their next read and write are refused
    set_role_active(db, code=f"{counter_code}-role", active=False, expected_version=None)
    db.commit()
    revoked = call(client, counter, "CAP-CNT-012", {"plan_id": plan_id})
    assert revoked.status_code in (401, 403, 404), revoked.text
    revoked_write = call(client, counter, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": location, "identity_id": world["ids"]["l2"],
        "counted_qty": "6", "command_ref": uniq("cnt")})
    assert revoked_write.status_code in (401, 403, 404), revoked_write.text
    _close(client, manager, plan_id, close=False, reason="overlap probe")


# ============================================================ 9. 其他冻结不受关闭与取消影响
def test_other_protections_survive_close_cancel_and_block_shortage_posting(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    bin_a = world["locs"]["bin_a"].id
    bin_b = world["locs"]["bin_b"].id

    # a quality hold on another location must survive this plan's close and a cancel
    quality = StockHold(scope="location", scope_ref="quality", location_id=bin_b,
                        identity_id=world["ids"]["b"], qty=D(1), uom="EA",
                        reason_code="quality", responsible="qa", state="open")
    db.add(quality)
    db.commit()

    plan_a = _open(client, manager, world, scope_kind="locations", locations=[bin_a])["plan_id"]
    plan_b = _open(client, manager, world, scope_kind="locations", locations=[bin_b])["plan_id"]
    for identity_id in (world["ids"]["l1"], world["ids"]["l2"], world["ids"]["hu"]):
        _record(client, counter, plan_a, bin_a, identity_id, world["book"][identity_id])
        _review(client, reviewer, _variance_of(db, plan_a, identity_id).id, reason="matching")
    assert _close(client, manager, plan_a)["state"] == "closed"
    db.expire_all()
    assert db.get(StockHold, quality.id).state == "open", "the quality hold is untouched"
    # plan A's close released only its own holds; plan B's freezes stay active
    assert all(hold.state == "open" for hold in db.scalars(select(StockHold).join(
        CountScope, CountScope.id == StockHold.count_scope_id).where(
        CountScope.plan_id == plan_b)).all() if hold.id != quality.id)
    assert _close(client, manager, plan_b, close=False, reason="cancel probe")["state"] == "cancelled"
    db.expire_all()
    assert db.get(StockHold, quality.id).state == "open"

    # counting can never be used to move stock that another hold protects
    plan_c = _open(client, manager, world, scope_kind="locations", locations=[bin_b])["plan_id"]
    _record(client, counter, plan_c, bin_b, world["ids"]["b"], 3)  # book 5 -> delta -2
    variance = _variance_of(db, plan_c, world["ids"]["b"])
    _review(client, reviewer, variance.id, reason="shortage while quality-held")
    payload = {"variance_id": variance.id, "command_ref": uniq("adj"), "reason": "short"}
    approval_id, _approver = _independent_approval(db, client, world, manager,
                                                   "CAP-CNT-009", payload)
    approved = call(client, manager, "CAP-CNT-009", payload, approval=approval_id)
    assert approved.status_code == 200, approved.text
    blocked = call(client, manager, "CAP-CNT-010",
                   {"adjustment_id": approved.json()["result"]["adjustment_id"]})
    assert blocked.status_code == 409, blocked.text
    db.expire_all()
    assert _on_hand(db, world["ids"]["b"], bin_b) == D(5), "no posting under another hold"
    # the plan can still be cancelled explicitly with its reason; evidence is kept
    cancelled = _close(client, manager, plan_c, close=False, reason="quality hold blocks adjustment")
    assert cancelled["state"] == "cancelled"
    db.expire_all()
    db.expire_all()
    assert db.get(CountVariance, variance.id).state == "approved", "the variance history stays"
    approved_adjustment = db.get(CountAdjustment,
                                  approved.json()["result"]["adjustment_id"])
    assert approved_adjustment.state == "cancelled", \
        "an unposted adjustment cannot stay postable after the plan was cancelled"
    assert db.get(StockHold, quality.id).state == "open"


# ============================================================ 10. 事实一致与取消保留历史
def test_facts_consistent_after_adjustment_and_cancel_keeps_history(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "rev", REVIEWER_PERMS)
    bin_a = world["locs"]["bin_a"].id
    container = world["container"]
    reserved_before = {row.identity_id: (str(row.reserved), str(row.held)) for row in
                       db.scalars(select(StockBalance).where(StockBalance.location_id == bin_a)).all()}
    plan_id = _open(client, manager, world, scope_kind="locations", locations=[bin_a])["plan_id"]
    # hu identity lives in a container: +1 found, then posted to the same HU
    _record(client, counter, plan_id, bin_a, world["ids"]["hu"], 5)   # book 4 -> +1
    _record(client, counter, plan_id, bin_a, world["ids"]["l1"], 10)
    _record(client, counter, plan_id, bin_a, world["ids"]["l2"], 6)
    variance = _variance_of(db, plan_id, world["ids"]["hu"])
    _review(client, reviewer, variance.id, reason="one extra in container")
    adjustment_id = _approve_and_post(db, client, world, manager, variance.id)
    db.expire_all()
    assert _on_hand(db, world["ids"]["hu"], bin_a) == D(5)
    assert db.get(HandlingUnit, container.id).location_id == bin_a, "HU stays where it stood"
    assert db.get(CountAdjustment, adjustment_id).state == "posted"
    ledger = db.scalars(select(StockLedger).where(
        StockLedger.identity_id == world["ids"]["hu"],
        StockLedger.movement_type == "count_adjustment")).all()
    assert len(ledger) == 1 and ledger[0].hu_id == container.id

    _review(client, reviewer, _variance_of(db, plan_id, world["ids"]["l1"]).id, reason="matching")
    # l2 is left unreviewed (delta 0, open): cancelling keeps the posted adjustment and evidence
    cancelled = _close(client, manager, plan_id, close=False, reason="shift ended early")
    assert cancelled["state"] == "cancelled"
    db.expire_all()
    assert _on_hand(db, world["ids"]["hu"], bin_a) == D(5)
    assert len(db.scalars(select(StockLedger).where(
        StockLedger.identity_id == world["ids"]["hu"],
        StockLedger.movement_type == "count_adjustment")).all()) == 1, \
        "cancelling never deletes a posted adjustment"
    results = db.scalars(select(CountResult).where(CountResult.plan_id == plan_id)).all()
    assert len(results) == 3, "count evidence is kept after cancellation"
    # reservations and holds untouched by the whole loop
    for row in db.scalars(select(StockBalance).where(StockBalance.location_id == bin_a)).all():
        assert str(row.reserved) == reserved_before[row.identity_id][0]
        assert str(row.held) == "0.0000", "the plan's own freeze was released"
    assert _invariants(db, world) == []
