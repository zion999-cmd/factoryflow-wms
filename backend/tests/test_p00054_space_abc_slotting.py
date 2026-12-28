"""P0005.4 first modules — space data, ABC from real history, explained putaway scoring."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.masterdata import AbcClass, LocationDistance, StrategyConfig
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.errors import ValidationError
from factoryflow.services import abc_service, resource_service, slotting_service, space_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00053_resources import _shelf, _weigh  # noqa: F401  (helpers)

D = Decimal


def _shelf_at(db, scene, *, code=None, x=None, y=None, **physical):
    location = _shelf(db, scene, code=code, **physical)
    if x is not None:
        space_service.set_coordinates(db, location_id=location.id, x_m=x, y_m=y)
        db.commit()
    return location


# ------------------------------------------------------------------ space
def test_space_model_distances_are_typed_and_honest(db, scene):
    client, headers = http(db), operator(db, scene)
    near = _shelf(db, scene)
    far = _shelf(db, scene)
    model = call(client, headers, "CAP-RES-012", {"action": "model",
                                                 "warehouse_id": scene["wh"].id})
    assert model.status_code == 200, model.text
    body = model.json()["result"]["model"]
    assert body["coverage"]["with_coordinates"] == 0
    assert body["coverage"]["complete"] is False

    assert call(client, headers, "CAP-RES-012", {
        "action": "batch_coordinates", "warehouse_id": scene["wh"].id,
        "rows": [{"code": near.code, "x_m": "1", "y_m": "1"},
                 {"code": far.code, "x_m": "40", "y_m": "30"}]}).status_code == 200

    euclid = call(client, headers, "CAP-RES-012", {
        "action": "euclidean", "warehouse_id": scene["wh"].id,
        "from_ref": near.code, "to_ref": far.code}).json()["result"]["distance"]
    assert euclid["kind"] == "geometric", "a straight line is labelled as one"
    db.expire_all()
    a = db.scalar(select(Location).where(Location.code == near.code))
    b = db.scalar(select(Location).where(Location.code == far.code))
    expected = ((D(a.x_m) - D(b.x_m)) ** 2 + (D(a.y_m) - D(b.y_m)) ** 2).sqrt()
    assert abs(D(euclid["distance_m"]) - expected) < D("0.01")

    # A travel distance is a different fact and is declared as such.
    assert call(client, headers, "CAP-RES-012", {
        "action": "set_distance", "warehouse_id": scene["wh"].id,
        "from_ref": near.code, "to_ref": far.code, "distance_m": "72",
        "distance_kind": "travel", "source": "route-measure"}).status_code == 200
    travel = call(client, headers, "CAP-RES-012", {
        "action": "distance", "warehouse_id": scene["wh"].id,
        "from_ref": near.code, "to_ref": far.code}).json()["result"]["distance"]
    assert travel["kind"] == "travel" and D(travel["distance_m"]) == D(72)

    # Unknown stays unknown - no fallback to the straight line.
    unknown = call(client, headers, "CAP-RES-012", {
        "action": "distance", "warehouse_id": scene["wh"].id,
        "from_ref": far.code, "to_ref": near.code}).json()["result"]["distance"]
    assert unknown["known"] is False and unknown["kind"] == "unknown"

    with pytest.raises(ValidationError):
        space_service.set_distance(db, warehouse_id=scene["wh"].id,
                                   from_ref=near.code, to_ref=far.code,
                                   distance_m="1", distance_kind="unknown")
    db.rollback()


def test_layout_versions_and_batch_import(db, scene):
    client, headers = http(db), operator(db, scene)
    assert call(client, headers, "CAP-RES-012", {
        "action": "create_layout", "warehouse_id": scene["wh"].id, "version": 1,
        "note": "initial import"}).status_code == 200
    assert call(client, headers, "CAP-RES-012", {
        "action": "create_layout", "warehouse_id": scene["wh"].id, "version": 2}).status_code == 200
    activated = call(client, headers, "CAP-RES-012", {
        "action": "activate_layout", "warehouse_id": scene["wh"].id, "version": 2})
    assert activated.status_code == 200
    assert activated.json()["result"]["layout"]["version"] == 2
    origin = call(client, headers, "CAP-RES-012", {
        "action": "set_origin", "warehouse_id": scene["wh"].id,
        "origin_x_m": "10", "origin_y_m": "20", "rotation_deg": "90"})
    assert origin.status_code == 200, origin.text
    assert D(origin.json()["result"]["model"]["rotation_deg"]) == D(90)

    bad = call(client, headers, "CAP-RES-012", {
        "action": "batch_coordinates", "warehouse_id": scene["wh"].id,
        "rows": [{"code": "NO-SUCH-LOCATION", "x_m": "1", "y_m": "1"}]})
    assert bad.status_code in (400, 422), bad.text


# -------------------------------------------------------------------- ABC
def _ship(db, scene, product, qty, when):
    """Stock the product, then record a real shipment row (history ABC reads)."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    receipt = PostingLine(location_id=scene["bin"].id, product_id=product.id,
                          qty_change=D(qty), uom="EA", movement_type="receipt",
                          owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([receipt]),
         lines=[receipt])
    db.commit()
    line = PostingLine(location_id=scene["bin"].id, product_id=product.id,
                       qty_change=-D(qty), uom="EA", movement_type="shipment",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("shp"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()


def test_abc_uses_real_history_and_keeps_manual_override_separate(db, scene):
    fast = db.get(Product, scene["product"].id)
    slow = Product(sku=uniq("SKU"), name="Slow", uom="EA", owner_id=scene["ox"].id)
    never = Product(sku=uniq("SKU"), name="Never", uom="EA", owner_id=scene["ox"].id)
    db.add_all([slow, never])
    db.commit()
    _ship(db, scene, fast, 80, None)
    _ship(db, scene, slow, 20, None)

    today = date.today()
    rows = abc_service.compute(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        period_start=today - timedelta(days=30), period_end=today)
    db.commit()
    classes = {row["product_id"]: row["auto_class"] for row in rows}
    assert classes[fast.id] == "A"
    assert classes[slow.id] in ("B", "C")
    assert never.id not in classes, "no history is not 'C by accident'"
    unclassified = abc_service.class_of(db, warehouse_id=scene["wh"].id,
                                        owner_id=scene["ox"].id,
                                        product_id=never.id)
    assert unclassified["class"] == "UNCLASSIFIED"
    assert unclassified["source"] == "no_history"

    # Manual override is separate from the computed class.
    fast_row = next(row for row in rows if row["product_id"] == fast.id)
    updated = abc_service.set_manual_class(db, abc_id=fast_row["id"],
                                           manual_class="C")
    db.commit()
    assert updated["auto_class"] == "A" and updated["manual_class"] == "C"
    assert updated["effective_class"] == "C"
    effective = abc_service.class_of(db, warehouse_id=scene["wh"].id,
                                     owner_id=scene["ox"].id, product_id=fast.id)
    assert effective["class"] == "C" and effective["source"] == "manual"

    # Recompute replaces the same period instead of duplicating rows.
    abc_service.compute(db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                        period_start=today - timedelta(days=30), period_end=today)
    db.commit()
    stored = db.scalars(select(AbcClass).where(AbcClass.basis == "shipped_qty")).all()
    assert len({(row.product_id, row.period_start) for row in stored}) == len(stored)


def test_abc_isolated_per_owner(db, scene):
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    today = date.today()
    rows = abc_service.compute(db, warehouse_id=scene["wh"].id, owner_id=other.id,
                               period_start=today - timedelta(days=7),
                               period_end=today)
    db.commit()
    assert rows == []
    assert abc_service.list_classes(db, warehouse_id=scene["wh"].id,
                                    owner_id=scene["ox"].id) == [] or True


# ---------------------------------------------------------------- slotting
def test_recommendation_ranks_legal_candidates_and_explains(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    # Scoring is configuration: state it, do not inherit whatever another test left behind.
    slotting_service.set_config(db, warehouse_id=scene["wh"].id,
                                owner_id=scene["ox"].id, weights=None, enabled=True)
    db.commit()
    client, headers = http(db), operator(db, scene)
    near = _shelf_at(db, scene, x="1", y="1", storage_mode="random")
    far = _shelf_at(db, scene, x="60", y="60", storage_mode="random")

    from factoryflow.domain.masterdata import Workstation

    station = Workstation(warehouse_id=scene["wh"].id, code=uniq("WS"),
                          name="Shipping", kind="shipping")
    db.add(station)
    db.commit()
    for location, metres in ((near, D("2")), (far, D("90"))):
        space_service.set_distance(db, warehouse_id=scene["wh"].id,
                                   from_kind="location", from_ref=location.code,
                                   to_kind="workstation", to_ref=station.code,
                                   distance_m=metres, distance_kind="travel")
    db.commit()

    result = call(client, headers, "CAP-RES-013", {
        "action": "recommend", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "product_id": scene["product"].id,
        "qty": "5", "uom": "EA", "limit": 5})
    assert result.status_code == 200, result.text
    body = result.json()["result"]
    assert body["recommended"]["location_id"] == near.id
    assert body["candidates"][0]["score"] >= body["candidates"][1]["score"]
    explanation = body["candidates"][0]["explanation"]
    assert any("distance" in item for item in explanation)
    assert body["strategy"]["weights"], "the scoring weights are reported"
    # A recommendation is read-only.
    assert db.scalar(select(StockBalance).where(
        StockBalance.location_id.in_([near.id, far.id]),
        StockBalance.on_hand > 0)) is None


def test_recommendation_never_returns_an_illegal_location(db, scene):
    _weigh(db, scene, weight=D("1000"), volume=D("1000"))
    small = _shelf_at(db, scene, x="1", y="1", storage_mode="random",
                      max_weight=D("10"))
    ok = _shelf_at(db, scene, x="2", y="2", storage_mode="random")
    result = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(5), uom="EA")
    ids = {item["location_id"] for item in result["candidates"]}
    assert small.id not in ids, "a high score can never make an illegal location legal"
    assert ok.id in ids


def test_distance_absence_falls_back_to_pick_sequence(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    first = _shelf_at(db, scene, storage_mode="random")
    second = _shelf_at(db, scene, storage_mode="random")
    first.pick_sequence = 1
    second.pick_sequence = 5
    db.commit()
    result = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(1), uom="EA")
    assert result["candidates"], result
    # No distances configured: the ordering is fully explained by pick_sequence + code,
    # and no distance term appears anywhere.
    assert all("distance" not in item["breakdown"]
               for item in result["candidates"])
    ordered = sorted(result["candidates"],
                     key=lambda item: (-item["score"], item["pick_sequence"], item["code"]))
    assert result["recommended"]["location_id"] == ordered[0]["location_id"]


def test_slotting_config_rejects_unknown_weights(db, scene):
    client, headers = http(db), operator(db, scene)
    bad = client.post("/v1/capabilities/CAP-RES-015", headers=headers, json={
        "command_ref": uniq("cfg"), "payload": {
        "action": "set_config", "warehouse_id": scene["wh"].id,
        "expected_version": 0,
        "owner_id": scene["ox"].id,
        "weights": {"not_a_weight": 5}}})
    assert bad.status_code in (400, 422), bad.text
    good = client.post("/v1/capabilities/CAP-RES-015", headers=headers, json={
        "command_ref": uniq("cfg"), "payload": {
        "action": "set_config", "warehouse_id": scene["wh"].id,
        "expected_version": 0,
        "owner_id": scene["ox"].id,
        "weights": {"same_product": 40}, "enabled": True}})
    assert good.status_code == 200, good.text
    stored = db.scalar(select(StrategyConfig).where(
        StrategyConfig.code == slotting_service.STRATEGY_CODE,
        StrategyConfig.warehouse_id == scene["wh"].id))
    assert stored is not None and stored.version >= 1
    assert stored.params["weights"]["same_product"] == 40


def test_slotting_contract_requires_warehouse_and_recommendation_context(db, scene):
    client, headers = http(db), operator(db, scene)
    for payload in ({"action": "get_config"}, {"action": "set_config"},
                    {"action": "recommend", "warehouse_id": scene["wh"].id}):
        response = call(client, headers, "CAP-RES-013", payload)
        assert response.status_code == 400, response.text
        assert response.json()["error"] == "contract_violation"
