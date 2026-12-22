"""推荐批量核查普通空位。逐位物理验证、实际占用和策略排序保持一致。"""
from decimal import Decimal as D

from sqlalchemy import event

from factoryflow.domain.masterdata import Workstation
from factoryflow.domain.models import Location
from factoryflow.services import resource_service, slotting_service, space_service
from test_p00051_capability_http_matrix import scene, uniq


def test_empty_bins_keep_physical_limits_without_per_bin_sql(db, scene):
    wh, owner, product = scene["wh"].id, scene["ox"].id, scene["product"]
    criteria = dict(warehouse_id=wh, owner_id=owner, product_id=product.id, qty="5", uom=product.uom)
    slotting_service.set_config(db, warehouse_id=wh, owner_id=owner, weights=None, enabled=True)
    product.unit_net_weight_kg = D("2")
    prefix = uniq("BANK")
    bins = [Location(warehouse_id=wh, code=f"{prefix}-{n:03}", name="库位", kind="bulk",
                     capacity=4 if n % 7 == 0 else 10, capacity_uom=product.uom,
                     max_weight=8 if n % 5 == 0 else 12, storage_mode="fixed" if n % 3 == 0 else "mixed")
            for n in range(64)]
    db.add_all(bins)
    station = Workstation(warehouse_id=wh, code=uniq("WS"), name="Shipping", kind="shipping")
    db.add(station)
    db.flush()
    for index, kind, metres in ((1, "workstation", "12"), (1, "location", "3"), (2, "location", "7")):
        space_service.set_distance(db, warehouse_id=wh, from_ref=bins[index].code,
                                   to_ref=station.code, to_kind=kind, distance_m=metres)
    db.commit()
    expected = {}
    for location in bins:
        verdict = resource_service.evaluate(db, location=location, **{k: v for k, v in criteria.items()
                                                                  if k != "warehouse_id"})
        if verdict["allowed"]:
            expected[location.code] = (verdict["facts"], resource_service.location_occupancy(db, location)["remaining"])
    assert 0 < len(expected) < len(bins)
    db.expunge_all()
    statements = []
    conn = db.connection()
    def count(*args):
        statements.append(args[2])
    event.listen(conn, "before_cursor_execute", count)
    try:
        result = slotting_service.recommend(db, **criteria, limit=200)
    finally:
        event.remove(conn, "before_cursor_execute", count)
    actual = {r["code"]: (r["facts"], r["remaining"]) for r in result["candidates"] if r["code"].startswith(prefix)}
    assert actual == expected
    by_code = {r["code"]: r for r in result["candidates"]}
    for index, metres in ((1, 12), (2, 7)):
        assert f"distance {metres}.000 m (travel)" in by_code[f"{prefix}-{index:03}"]["explanation"]
    assert "distance" not in by_code[f"{prefix}-004"]["breakdown"]
    assert len(statements) < 60, len(statements)
