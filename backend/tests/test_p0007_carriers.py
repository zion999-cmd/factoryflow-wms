"""用 HU 实际拣货与发运验证仓内、无仓观测分离。"""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from factoryflow.services import equipment_service as equipment, packing_unit_service as packing
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00052_rework import _draft_shipment, _hu, _shipped_setup
from test_p0007_document_review import ok
from test_p0007_metrics import metric


def test_actual_carrier_cycle(db, scene):
    client, auth, stage, hu, identity = _shipped_setup(db, scene, 5)
    code = uniq("PLT")
    payload = dict(carrier_code=code)
    wh = metric(scene, "carrier", group="detail", search=code, ascending=True)
    pool = wh | {"topic": "carrier_pool"}
    ok(client, auth, "CAP-HU-009", dict(payload, action="register", owner_id=scene["ox"].id,
                                      carrier_type="pallet"))
    equipment.bind_carrier(db, carrier_code=code, hu=hu)
    db.flush()
    assert db.scalar(text("SELECT count(*) FROM carrier_observation WHERE carrier_code=:c"), {"c": code}) == 2
    db.rollback()
    assert ok(client, auth, "CAP-RPT-020", wh)["total"] == 0
    ok(client, auth, "CAP-HU-009", dict(payload, action="bind", hu_code=hu.code))
    shipment = _draft_shipment(db, scene, client, auth, stage, identity, 5)
    unit = packing.open_unit(db, code=uniq("PU"), hu=hu)
    packing.seal_unit(db, unit=unit)
    db.commit()
    packing.link_shipment(db, unit=unit, shipment=shipment)
    db.commit()
    ok(client, auth, "CAP-OUT-005", {"shipment_id": shipment.id})
    ok(client, auth, "CAP-HU-009", dict(payload, action="recover"))
    log = ok(client, auth, "CAP-RPT-020", wh)
    assert [r["category"] for r in log["rows"]] == ["bind", "move", "depart"]
    first, move, leave = log["rows"]
    assert all(r["stage"] == hu.code and r["reference"] == code for r in log["rows"])
    assert move["previous_location"] == first["location_code"] and move["origin"] == scene["wh"].code
    assert move["location_code"] == stage.code and move["actual"] == "1"
    assert leave["state"] == "departed"
    assert ok(client, auth, "CAP-RPT-020", wh | {"search": hu.code})["total"] == 3
    summary = ok(client, auth, "CAP-RPT-020", wh | {"group": "stage"})
    row, = summary["rows"]
    assert row["actual"] == "1" and row["planned"] == "3" and row["percent"] == "33.33"
    assert [r["category"] for r in ok(client, auth, "CAP-RPT-021", pool)["rows"]] == ["register", "recover"]
    read = operator(db, scene, permissions={"stock.read"})
    assert call(client, read, "CAP-RPT-021", pool).status_code == 404
    assert call(client, auth, "CAP-RPT-021", wh).status_code == 400
    assert ok(client, read, "CAP-RPT-020", wh)["total"] == 3
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("UPDATE carrier_observation SET state='available' WHERE carrier_code=:c"), {"c": code})
    db.rollback()


def test_unbind_and_retire_do_not_erase_usage(db, scene):
    client, auth = http(db), operator(db, scene)
    hu = _hu(db, scene)
    code = uniq("PLT")
    for name, props in [("register", dict(owner_id=scene["ox"].id, carrier_type="pallet")),
                        ("bind", dict(hu_code=hu.code)), ("unbind", {}), ("retire", {})]:
        ok(client, auth, "CAP-HU-009", dict(action=name, carrier_code=code, **props))
    wh = metric(scene, "carrier", group="detail", search=code)
    rows = ok(client, auth, "CAP-RPT-020", wh)["rows"]
    assert [(r["category"], r["stage"]) for r in rows] == [("unbind", hu.code), ("bind", hu.code)]
    assert ok(client, auth, "CAP-RPT-021", wh | {"topic": "carrier_pool"})["rows"][0]["category"] == "retire"
    other = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, other, "CAP-RPT-020", wh | {"owner_id": scene["oy"].id})["total"] == 0
    assert call(client, other, "CAP-RPT-020", wh).status_code == 404
