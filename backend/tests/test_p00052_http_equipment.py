"""P0005.2 — HU types and carriers through the standard HTTP capability API."""

from __future__ import annotations

from sqlalchemy import select

from factoryflow.audit.models import AuditEvent
from factoryflow.domain.hu import Carrier, HuType, HandlingUnit

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

PERMISSIONS = ("hu.write", "carrier.write", "stock.read")


def test_hu_type_maintenance_over_http(db, scene):
    client = http(db)
    headers = operator(db, scene, permissions=PERMISSIONS)

    created = call(client, headers, "CAP-HU-008", {
        "action": "create", "code": uniq("TOT"), "name": "Tote",
        "mixing_policy": "SINGLE_PRODUCT", "can_hold": ["carton"],
        "max_weight_kg": "25"})
    assert created.status_code == 200, created.text
    body = created.json()["result"]
    code = body["hu_type"]["code"]
    row = db.scalar(select(HuType).where(HuType.code == code))
    assert row is not None and row.mixing_policy == "SINGLE_PRODUCT"
    assert row.name == "Tote"

    listed = call(client, headers, "CAP-HU-008", {"action": "list"})
    assert listed.status_code == 200
    assert code in {item["code"] for item in listed.json()["result"]["hu_types"]}

    disabled = call(client, headers, "CAP-HU-008", {"action": "disable", "code": code})
    assert disabled.status_code == 200
    db.expire_all()
    assert db.scalar(select(HuType.status).where(HuType.code == code)) == "disabled"

    # Refusal: an unknown mixing policy is not silently accepted.
    bad = call(client, headers, "CAP-HU-008", {
        "action": "create", "code": uniq("BAD"), "mixing_policy": "MIXED_OWNER"})
    assert bad.status_code in (400, 422), bad.text

    # Audit: the creation and the status change are recorded against the caller.
    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert "hu_type.created" in actions and "hu_type.status_changed" in actions


def test_carrier_lifecycle_over_http(db, scene):
    client = http(db)
    headers = operator(db, scene, permissions=PERMISSIONS)
    carrier_code = uniq("CAR")
    hu = HandlingUnit(code=uniq("HU"), owner_id=scene["ox"].id,
                      warehouse_id=scene["wh"].id, location_id=scene["bin"].id,
                      hu_type="pallet", hu_type_code="pallet", status="active")
    db.add(hu)
    db.commit()

    registered = call(client, headers, "CAP-HU-009", {
        "action": "register", "carrier_code": carrier_code,
        "carrier_type": "pallet", "model": "EPAL-1200x800"})
    assert registered.status_code == 200, registered.text
    assert db.scalar(select(Carrier.carrier_status).where(
        Carrier.code == carrier_code)) == "available"

    bound = call(client, headers, "CAP-HU-009", {
        "action": "bind", "carrier_code": carrier_code, "hu_code": hu.code})
    assert bound.status_code == 200, bound.text
    db.expire_all()
    assert db.scalar(select(Carrier.carrier_status).where(
        Carrier.code == carrier_code)) == "occupied"
    assert db.scalar(select(HandlingUnit.carrier_id).where(
        HandlingUnit.id == hu.id)) == db.scalar(
            select(Carrier.id).where(Carrier.code == carrier_code))

    # A second HU cannot take the same physical carrier.
    other = HandlingUnit(code=uniq("HU2"), owner_id=scene["ox"].id,
                         warehouse_id=scene["wh"].id, location_id=scene["bin"].id,
                         hu_type="pallet", hu_type_code="pallet", status="active")
    db.add(other)
    db.commit()
    conflict = call(client, headers, "CAP-HU-009", {
        "action": "bind", "carrier_code": carrier_code, "hu_code": other.code})
    assert conflict.status_code in (409, 422), conflict.text

    released = call(client, headers, "CAP-HU-009", {
        "action": "unbind", "carrier_code": carrier_code, "reason": "returned"})
    assert released.status_code == 200
    db.expire_all()
    assert db.scalar(select(Carrier.current_hu_id).where(
        Carrier.code == carrier_code)) is None
    assert db.scalar(select(HandlingUnit.carrier_id).where(
        HandlingUnit.id == hu.id)) is None

    retired = call(client, headers, "CAP-HU-009", {
        "action": "retire", "carrier_code": carrier_code})
    assert retired.status_code == 200
    db.expire_all()
    assert db.scalar(select(Carrier.carrier_status).where(
        Carrier.code == carrier_code)) == "retired"
    refused = call(client, headers, "CAP-HU-009", {
        "action": "bind", "carrier_code": carrier_code, "hu_code": other.code})
    assert refused.status_code in (409, 422), refused.text

    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert {"carrier.registered", "carrier.bound", "carrier.unbound",
            "carrier.retired"} <= actions


def test_equipment_requires_permission_and_scope(db, scene):
    client = http(db)
    reader = operator(db, scene, permissions=("stock.read",))
    assert call(client, reader, "CAP-HU-008", {"action": "list"}).status_code == 404
    assert call(client, reader, "CAP-HU-009", {"action": "list"}).status_code == 404

    # A carrier writer without the owner scope cannot bind a foreign HU.
    narrowed = operator(db, scene, permissions=PERMISSIONS,
                        )
    hu = HandlingUnit(code=uniq("HUX"), owner_id=scene["oy"].id,
                      warehouse_id=scene["wh"].id, location_id=scene["bin"].id,
                      hu_type="pallet", hu_type_code="pallet", status="active")
    db.add(hu)
    db.commit()
    carrier = uniq("CARX")
    call(client, narrowed, "CAP-HU-009", {"action": "register",
                                          "carrier_code": carrier})
    denied = call(client, narrowed, "CAP-HU-009", {
        "action": "bind", "carrier_code": carrier, "hu_code": hu.code})
    assert denied.status_code in (403, 404), denied.text
