"""保护来源、授权分页、数量守恒、陈旧页面和并发释放。"""
from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.domain.models import StockBalance
from factoryflow.domain.reservation import StockHold
from factoryflow.services import freeze_service
from test_p00051_capability_http_matrix import call, operator, scene, uniq
from test_p0007_document_review import ok
from test_p0007_incidents import setup, stock, WRITE
from test_p0007_putaway import after_wait

READ, CHANGE = "CAP-INV-017", "CAP-IE-002"


def freeze(data, qty):
    return {"action": "freeze", "identity_id": data["identity_id"], "location_id": data["location_id"],
            "qty": str(qty), "reason_code": "复核", "responsible": "值班员"}


def release(row):
    return {"action": "release", "hold_id": row["hold_id"],
            "expected": {key: row[key] for key in ("identity_id", "location_id", "remaining")}}


def test_scoped_protection_source_and_partial_release(db, scene):
    client, auth, data = setup(db, scene)
    report = ok(client, auth, WRITE, data)
    created = ok(client, auth, CHANGE, dict(freeze(data, 5), reason_code="stock_incident"))
    key = created["result"]["hold_id"]
    filters = {"warehouse_id": scene["wh"].id, "state": "open", "limit": 1, "search": scene["product"].sku}
    foreign = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, foreign, READ, filters) == {"rows": [], "total": 0}
    assert call(client, foreign, CHANGE, {"action": "list", "warehouse_id": scene["wh"].id,
                                        "owner_id": scene["ox"].id}).status_code == 404
    page = ok(client, auth, READ, filters)
    assert page["total"] == 2 and len(page["rows"]) == 1
    manual, = page["rows"]
    assert manual["hold_id"] == key and manual["source"] == "manual"
    second = dict(filters, offset=1)
    case, = ok(client, auth, READ, second)["rows"]
    assert case["source"] == "incident" and case["incident_id"] == report["id"]
    limited = operator(db, scene, permissions={"stock.read", "count.write"})
    minimal, = ok(client, limited, READ, second)["rows"]
    assert minimal["source"] == "incident" and "incident_id" not in minimal and "reference" not in minimal
    assert call(client, limited, CHANGE, release(minimal)).status_code == 409
    assert call(client, foreign, CHANGE, release(manual)).status_code == 404
    assert call(client, auth, CHANGE, dict(release(manual), qty="0.00001")).status_code == 422
    if not scene["product"].decimals_allowed:
        assert call(client, auth, CHANGE, freeze(data, "0.5")).status_code == 422
        assert call(client, auth, CHANGE, dict(release(manual), qty="0.5")).status_code == 422
    ok(client, auth, CHANGE, dict(release(manual), qty="2"))
    assert stock(db, data) == (10, 7, 0, [])
    assert db.get(StockHold, key).allocated_qty == 3
    assert call(client, auth, CHANGE, release(manual)).status_code == 409
    current, = ok(client, auth, READ, filters)["rows"]
    assert (D(current["remaining"]), D(current["released"]), D(current["qty"])) == (3, 2, 5)
    ok(client, auth, CHANGE, dict(release(current), qty="3"))
    closed, = ok(client, auth, READ, dict(filters, state="released"))["rows"]
    assert D(closed["remaining"]) == 0 and D(closed["released"]) == 5 and closed["released_at"]
    assert stock(db, data) == (10, 4, 0, [])


def test_filter_before_cutoff_and_exact_legacy_list(db, scene):
    client, auth, data = setup(db, scene)
    original = ok(client, auth, CHANGE, freeze(data, 2))["result"]
    for i in range(201):
        hold = freeze_service.create_freeze(db, identity_id=data["identity_id"], location_id=data["location_id"],
            qty="1", reason_code="复核", responsible=uniq("person"))
        freeze_service.release_freeze(db, hold_id=hold["hold_id"])
    db.commit()
    wh = scene["wh"].id
    rows = ok(client, auth, CHANGE, {"action": "list", "warehouse_id": wh})["rows"]
    assert [r["hold_id"] for r in rows] == [original["hold_id"]]
    result = ok(client, auth, READ, {"warehouse_id": wh, "offset": 200, "limit": 10})
    assert result["total"] == 202 and len(result["rows"]) == 2
    assert result["rows"][-1]["hold_id"] == original["hold_id"]
    assert stock(db, data) == (10, 2, 0, [])


def test_two_releases_recheck_after_scope_lock(db, scene, engine):
    client, auth, data = setup(db, scene)
    row = ok(client, auth, CHANGE, freeze(data, 7))["result"]
    key = row["hold_id"]
    db.get(StockHold, key)
    freeze_service.release_freeze(db, hold_id=key, qty="2")
    after_wait(engine, db, lambda: call(client, auth, CHANGE, dict(release(row), qty="2")))
    assert stock(db, data) == (10, 5, 0, [])
    assert db.get(StockHold, key).allocated_qty == 5
    assert db.scalar(select(StockBalance.held).where(StockBalance.identity_id == data["identity_id"],
                                                   StockBalance.location_id == data["location_id"])) == 5


def test_manual_replay_requires_current_scope_and_warehouse(db, scene):
    from factoryflow.approvals import ApiCommand
    from factoryflow.identity import set_scopes

    client, auth, data = setup(db, scene)
    path = "/v1/capabilities/" + CHANGE
    request = {"command_ref": uniq("freeze"), "payload": freeze(data, 5)}
    first = client.post(path, headers=auth, json=request)
    assert first.status_code == 200, first.text
    assert client.post(path, headers=auth, json=request).json()["replayed"]
    assert stock(db, data) == (10, 5, 0, [])
    assert call(client, auth, CHANGE, {"action": "list", "warehouse_id": scene["wh"].id + 1000}).status_code == 404
    assert call(client, auth, CHANGE, {"action": "list"}).status_code == 422
    assert call(client, auth, CHANGE, dict(freeze(data, 1), qty="NaN")).status_code == 422
    principal = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == request["command_ref"]))
    set_scopes(db, code=principal, owner_ids={scene["oy"].id})
    db.commit()
    assert client.post(path, headers=auth, json=request).status_code == 404
    assert ok(client, auth, READ, {"warehouse_id": scene["wh"].id}) == {"rows": [], "total": 0}
    assert stock(db, data) == (10, 5, 0, [])
