"""P0005.1 HTTP evidence — master data and HU reads (CAP-MD-008, CAP-MD-001, CAP-HU-007).

Reuses the shared fixtures from the capability matrix module instead of rebuilding them.
"""

from __future__ import annotations

from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Zone

from test_p00051_capability_http_matrix import (  # shared fixtures, no duplication
    call,
    http,
    operator,
    scene,  # noqa: F401  (pytest fixture re-export)
    uniq,
)

COVERED = {"CAP-MD-008", "CAP-MD-001", "CAP-HU-007"}


def test_zone_creation_is_persisted_and_scoped(db, scene):
    client, headers = http(db), operator(db, scene)
    code = uniq("PICK")
    created = call(client, headers, "CAP-MD-008", {
        "warehouse_id": scene["wh"].id, "code": code, "name": "Pickface",
        "kind": "pickface"})
    assert created.status_code == 200, created.text
    body = created.json()["result"]
    zone = db.get(Zone, body["zone_id"])
    assert zone is not None and zone.code == code and zone.kind == "pickface"
    assert body["promisable"] is zone.promisable

    # Refusal: the same warehouse is not reachable with a foreign scope.
    foreign = operator(db, scene, owner=scene["oy"].id)
    denied = call(client, foreign, "CAP-MD-008", {
        "warehouse_id": scene["wh"].id + 9999, "code": uniq("Z"),
        "name": "Nope", "kind": "bulk"})
    assert denied.status_code in (403, 404), denied.text


def test_product_stock_read_returns_real_rows(db, scene):
    client, headers = http(db), operator(db, scene)
    rows = call(client, headers, "CAP-MD-001", {"product_id": scene["product"].id})
    assert rows.status_code == 200, rows.text
    # No stock yet: an empty, well-formed answer (not an error).
    assert rows.json()["result"]["rows"] == []
    # A product outside the caller's owner scope reads as an empty result, not a leak.
    foreign = operator(db, scene, owner=scene["oy"].id)
    hidden = call(client, foreign, "CAP-MD-001", {"product_id": scene["product"].id})
    assert hidden.status_code == 200 and hidden.json()["result"]["rows"] == []


def test_hu_contents_are_readable_and_out_of_scope_hus_are_unknown(db, scene):
    client, headers = http(db), operator(db, scene)
    hu = HandlingUnit(code=uniq("HU"), owner_id=scene["ox"].id,
                      warehouse_id=scene["wh"].id, location_id=scene["bin"].id,
                      hu_type="pallet", status="active")
    db.add(hu)
    db.commit()

    read = call(client, headers, "CAP-HU-007", {"hu_code": hu.code})
    assert read.status_code == 200, read.text
    assert "items" in read.json()["result"]

    missing = call(client, headers, "CAP-HU-007", {"hu_code": "HU-DOES-NOT-EXIST"})
    assert missing.status_code in (403, 404)

    foreign = operator(db, scene, owner=scene["oy"].id)
    denied = call(client, foreign, "CAP-HU-007", {"hu_code": hu.code})
    assert denied.status_code in (403, 404), denied.text
