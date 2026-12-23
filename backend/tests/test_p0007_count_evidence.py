"""大范围管理证据与盲盘实物查找。"""
from factoryflow.domain.models import Location
from test_p0007_counting_closure import world, _staff, _open, MANAGER_PERMS
from test_p00051_capability_http_matrix import call, http


def test_full_plan_all_locations_accessible(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "manage", MANAGER_PERMS)
    wh = world["wh"].id
    db.add_all(Location(warehouse_id=wh, code=f"S-{i}", name="货位", kind="bulk",
                        zone_id=world["zone_a"].id) for i in range(201))
    db.commit()
    plan = _open(client, manager, world, scope_kind="warehouse", policy="full")
    assert plan["scopes"] == 204
    response = call(client, manager, "CAP-WEB-005", {"plan_id": plan["plan_id"]})
    assert response.status_code == 200, response.text
    row, = response.json()["result"]["rows"]
    assert len({s["location_id"] for s in row["scopes"]}) == row["scope_count"] == 204
    assert len(row["items"]) == row["item_count"] == 206
    details = [i["identity"] for i in row["items"] if i["identity"]]
    assert sum(bool(detail["lot"]) for detail in details) == 2
    assert {d["owner"] for d in details} == {world["ox"].code}
    assert world["container"].code in {d["hu"] for d in details}
    summary, = call(client, manager, "CAP-WEB-005", {
        "plan_id": plan["plan_id"], "summary_only": True}).json()["result"]["rows"]
    for key in ("item_count", "scope_count", "pending_item_count", "open_variance_count"):
        assert summary[key] == row[key]
    assert summary["items"] == summary["scopes"] == []


def test_blind_finding_search_hides_quantities_and_unrelated_hu(db, world):
    from test_p0007_counting_closure import COUNTER_PERMS, _record
    client = http(db)
    manager, _ = _staff(db, world, "owner", MANAGER_PERMS)
    counter, _ = _staff(db, world, "count", COUNTER_PERMS)
    empty = world["locs"]["empty"].id
    plan_id = _open(client, manager, world, scope_kind="locations", locations=[empty])["plan_id"]
    request = dict(plan_id=plan_id, location_id=empty, finding_sku=world["p2"].sku)
    result = call(client, counter, "CAP-CNT-012", request).json()["result"]
    found, = result["identities"]
    assert set(found) == {"identity_id", "sku", "owner", "lot", "serial", "hu", "quality", "uom"}
    assert found["identity_id"] == world["ids"]["b"]
    assert result["total"] == 1
    _record(client, counter, plan_id, empty, found["identity_id"], 1)
    assert call(client, counter, "CAP-CNT-012", request).json()["result"] == result
    assert call(client, counter, "CAP-CNT-012", request | {
        "location_id": world["locs"]["bin_a"].id}).status_code == 422
