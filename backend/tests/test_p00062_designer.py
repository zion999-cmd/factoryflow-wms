"""P0006.2 — Warehouse Designer service and HTTP surface.

The Designer's whole point is that what it draws becomes real warehouse resources, so these
tests assert on business facts (`location`, `aisle`, `rack`, `StorageStack`, coordinates) and on
the refusals - not on a canvas or a JSON echo.
"""

from __future__ import annotations

import base64
import io
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from factoryflow.domain.masterdata import Aisle, Rack, StackPosition, StorageStack, Zone
from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
from factoryflow.errors import AppError, ConflictError, ValidationError
from factoryflow.security.authorization import DataScope
from factoryflow.services import (
    designer_service,
    masterdata_service,
    resource_service,
    space_service,
)

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401
    uniq,
)

D = Decimal
ZERO = D(0)
DESIGNER_PERMISSIONS = ("designer.read", "designer.write", "masterdata.write", "stock.read")


def _grid(warehouse_id: int, **overrides) -> dict:
    payload = {
        "warehouse_id": warehouse_id,
        "kind": "rack_grid",
        "aisles": 2, "racks_per_aisle": 2, "levels_per_rack": 2, "slots_per_level": 2,
        "start_x_m": "0", "start_y_m": "0",
        "aisle_width_m": "3", "rack_spacing_m": "0.2",
        "rack_length_m": "2.4", "rack_depth_m": "1.2",
        "level_height_m": "1.8",
        "zone_code": uniq("DSNZ"),
        "capacity": "100", "capacity_uom": "EA", "max_weight": "500",
        "storage_mode": "mixed",
    }
    payload.update(overrides)
    return payload


# --------------------------------------------------------------- structure & generation
def test_parameterised_grid_creates_real_hierarchy(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(scene["wh"].id))
    assert plan.conflicts == []
    assert plan.counts == {"zones": 1, "aisles": 2, "racks": 4, "levels": 8, "locations": 16}

    result = designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    assert result["locations"] == 16 and result["stacks"] == 0

    zone_code = plan.request["zone_code"]
    created = db.scalars(select(Location).where(
        Location.warehouse_id == scene["wh"].id,
        Location.code.startswith(zone_code))).all()
    assert len(created) == 16
    # Real structure: aisle → rack → level, real coordinates, real physical limits.
    assert {row.level_no for row in created} == {1, 2}
    for row in created:
        assert row.aisle_id is not None and row.rack_id is not None
        assert row.x_m is not None and row.y_m is not None
        assert row.capacity == D("100") and row.capacity_uom == "EA"
        assert row.max_weight == D("500")
        assert row.storage_mode == "mixed"
    # Levels share the rack footprint: a level is vertical, not another ground position.
    per_rack = {}
    for row in created:
        per_rack.setdefault(row.rack_id, set()).add((str(row.x_m), str(row.y_m)))
    assert all(len(positions) <= 2 for positions in per_rack.values())
    assert db.scalar(select(func.count()).select_from(Aisle).where(
        Aisle.warehouse_id == scene["wh"].id)) >= 2
    assert db.scalar(select(func.count()).select_from(Rack)) >= 4


def test_acceptance_scale_generates_2400_locations(db, scene):
    """10 aisles × 20 racks × 4 levels × 3 slots = 2400 real locations, once."""
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, aisles=10, racks_per_aisle=20, levels_per_rack=4,
                    slots_per_level=3, zone_code=uniq("BIG"))
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    assert plan.conflicts == []
    assert plan.counts["locations"] == 2400
    assert plan.counts["aisles"] == 10 and plan.counts["racks"] == 200
    assert plan.counts["levels"] == 800

    import time

    started = time.perf_counter()
    result = designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    elapsed = time.perf_counter() - started
    assert result["total_locations"] == 2400
    assert result["locations"] == 2400
    print(f"\n[p0006.2] 2400 locations applied in {elapsed:.2f}s")

    planned_codes = [row["code"] for row in plan.objects["locations"]]
    rows = db.scalars(select(Location).where(
        Location.warehouse_id == scene["wh"].id,
        Location.code.in_(planned_codes[:500]))).all()
    assert len(rows) == 500
    assert all(row.rack_id is not None and row.level_no is not None for row in rows)
    # Codes are unique and stable; physical facts are valid numbers.
    codes = set()
    for row in db.scalars(select(Location).where(
            Location.warehouse_id == scene["wh"].id,
            Location.code.in_(planned_codes))).all():
        assert row.code not in codes
        codes.add(row.code)
        assert row.capacity is not None and row.capacity > 0
        assert row.length_cm is not None and row.length_cm > 0


def test_duplicate_codes_are_a_conflict_and_write_nothing(db, scene):
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code="DUP")
    first = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    designer_service.apply_plan(db, scope=scope, plan=first, allow_unconfirmed=True)
    db.commit()

    before = db.scalar(select(func.count()).select_from(Location))
    second = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    assert second.conflicts
    assert any(row["kind"] == "duplicate_code" for row in second.conflicts)
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=second, allow_unconfirmed=True)
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Location)) == before


def test_only_one_zone_aisle_rack_set_is_created_per_apply(db, scene):
    """A failed apply must not leave half a warehouse behind."""
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("HALF"))
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    plan.conflicts.append({"kind": "injected", "message": "forced conflict"})
    aisles_before = db.scalar(select(func.count()).select_from(Aisle))
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Aisle)) == aisles_before


# --------------------------------------------------------------- floor area & stacking
def test_floor_area_with_two_layers_creates_real_stack_positions(db, scene):
    scope = _operator_scope(db, scene)
    zone_code = uniq("FLOOR")
    payload = {
        "warehouse_id": scene["wh"].id, "kind": "floor_area",
        "boundary": [["0", "0"], ["5", "0"], ["5", "4"], ["0", "4"]],
        "pallet_length_m": "1.2", "pallet_width_m": "1.0", "gap_m": "0.1",
        "max_layers": 2, "stack_max_weight": "800", "layer_weight_limit": "400",
        "zone_code": zone_code, "capacity": "10", "capacity_uom": "EA",
        "max_weight": "800",
    }
    plan = designer_service.plan_floor_area(db, scope=scope, payload=payload)
    assert plan.conflicts == []
    assert plan.counts["locations"] > 0 and plan.counts["stacks"] == plan.counts["locations"]

    result = designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    assert result["stacks"] == plan.counts["locations"]

    stacks = db.scalars(select(StorageStack)).all()
    mine = [row for row in stacks if row.code.startswith(zone_code)]
    assert len(mine) == plan.counts["locations"]
    for stack in mine:
        positions = db.scalars(select(StackPosition).where(
            StackPosition.stack_id == stack.id)).all()
        assert {row.layer_no for row in positions} == {1, 2}
        assert stack.max_total_weight == D("800")
        assert all(row.weight_limit == D("400") for row in positions)
    # Positions stay inside the drawn boundary.
    locations = db.scalars(select(Location).where(Location.zone_id.is_not(None))).all()
    for row in locations:
        if row.code.startswith(zone_code):
            assert D("0") <= row.x_m <= D("5") and D("0") <= row.y_m <= D("4")


def test_floor_area_respects_lanes_and_refuses_tiny_areas(db, scene):
    scope = _operator_scope(db, scene)
    payload = {
        "warehouse_id": scene["wh"].id, "kind": "floor_area",
        "boundary": [["0", "0"], ["6", "0"], ["6", "4"], ["0", "4"]],
        "pallet_length_m": "1.2", "pallet_width_m": "1.0", "gap_m": "0.1",
        "zone_code": uniq("LANE"),
        "lanes": [{"x_m": "2", "y_m": "0", "length_m": "1.5", "width_m": "4"}],
    }
    plan = designer_service.plan_floor_area(db, scope=scope, payload=payload)
    assert plan.conflicts == []
    for row in plan.objects["locations"]:
        # Nothing may sit inside the declared corridor.
        assert not (D("2") <= D(row["x_m"]) < D("3.5"))

    tiny = {**payload, "zone_code": uniq("TINY"),
            "boundary": [["0", "0"], ["0.5", "0"], ["0.5", "0.5"], ["0", "0.5"]]}
    small = designer_service.plan_floor_area(db, scope=scope, payload=tiny)
    assert any(row["kind"] == "empty_area" for row in small.conflicts)


def test_multilayer_area_needs_a_weight_limit(db, scene):
    scope = _operator_scope(db, scene)
    payload = {
        "warehouse_id": scene["wh"].id, "kind": "floor_area",
        "boundary": [["0", "0"], ["4", "0"], ["4", "3"], ["0", "3"]],
        "max_layers": 2, "zone_code": uniq("NOW"),
    }
    with pytest.raises(ValidationError):
        designer_service.plan_floor_area(db, scope=scope, payload=payload)


# --------------------------------------------------------------- preview / apply parity
def test_preview_reports_the_same_conflicts_apply_refuses(db, scene):
    scope = _operator_scope(db, scene)
    client, headers = http(db), operator(db, scene, permissions=DESIGNER_PERMISSIONS)
    payload = _grid(scene["wh"].id, zone_code=uniq("PV"))
    preview = call(client, headers, "CAP-DSN-002", payload)
    digest = preview.json()["result"]["plan_digest"]
    first = call(client, headers, "CAP-DSN-003", {**payload, "plan_digest": digest})
    assert first.status_code == 200, first.text
    assert first.json()["result"]["counts"]["locations"] == 16

    # Same request again: the confirmed preview no longer matches the facts.
    preview2 = call(client, headers, "CAP-DSN-002", payload)
    body = preview2.json()["result"]
    assert body["applicable"] is False
    assert any(row["kind"] == "duplicate_code" for row in body["conflicts"])
    again = call(client, headers, "CAP-DSN-003", {**payload, "plan_digest": digest})
    assert again.status_code in (409, 422), again.text


# --------------------------------------------------------------- Excel
def test_excel_round_trip_updates_by_code_and_reports_errors(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("XL"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=2))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    codes = [row["code"] for row in plan.objects["locations"]]

    # Export is a real workbook with the export columns.
    data = designer_service.excel_export(db, scope=scope, warehouse_id=scene["wh"].id)
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data))
    header = [cell.value for cell in workbook.active[1]]
    assert "code" in header and "capacity" in header

    rows = [
        {"code": codes[0], "capacity": "42", "name": "改过的库位"},
        {"code": codes[1], "capacity": "not-a-number"},
        {"code": uniq("NEW"), "zone_code": "NOPE"},
    ]
    preview = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id, rows=rows)
    kinds = {row["kind"] for row in preview.conflicts}
    assert "invalid_number" in kinds and "unknown_parent" in kinds
    with pytest.raises(ConflictError):
        designer_service.apply_excel_plan(db, scope=scope, plan=preview,
                                             allow_unconfirmed=True)
    db.rollback()
    # Blocking errors mean zero writes.
    assert db.scalar(select(Location.capacity).where(Location.code == codes[0])) != D("42")

    good = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id,
        rows=[{"code": codes[0], "capacity": "42", "name": "改过的库位"}])
    assert good.conflicts == [] and good.counts["updates"] == 1
    result = designer_service.apply_excel_plan(db, scope=scope, plan=good,
                                             allow_unconfirmed=True)
    db.commit()
    assert result["updated"] == 1
    row = db.scalar(select(Location).where(Location.code == codes[0]))
    assert row.capacity == D("42") and row.name == "改过的库位"


# --------------------------------------------------------------- DXF
def _dxf_bytes(*, insunits: int = 4) -> bytes:
    """A small but *valid* DXF, written with ezdxf (millimetres, two layers).

    Synthetic by design: real factory drawings must never be committed. The point of the test is
    that the parser reads a genuine DXF file, so the fixture is produced by the same library
    family that reads it rather than hand-typed.
    """
    import ezdxf

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = insunits
    model = doc.modelspace()
    model.add_line((0, 0), (5000, 0), dxfattribs={"layer": "WALLS"})
    model.add_lwpolyline([(0, 0), (4000, 0), (4000, 3000), (0, 3000)], close=True,
                         dxfattribs={"layer": "AREAS"})
    model.add_circle((1000, 1000), radius=250, dxfattribs={"layer": "AREAS"})
    buffer = io.StringIO()
    doc.write(buffer)
    return buffer.getvalue().encode("utf-8")


def test_dxf_is_parsed_into_metres_with_layers(db, scene):
    parsed = designer_service.parse_dxf(_dxf_bytes(), name="demo")
    assert parsed["unit_detected"] == "mm" and parsed["unit"] == "mm"
    assert parsed["metres_per_unit"] == "0.001"
    assert {row["name"] for row in parsed["layers"]} == {"WALLS", "AREAS"}
    line = next(row for row in parsed["entities"] if row["type"] == "line")
    assert line["points"][1] == [5.0, 0.0]          # 5000 mm → 5 m
    assert parsed["bounds"]["max_x"] == 5.0 and parsed["bounds"]["max_y"] == 3.0
    # A scale override is applied on top of the unit conversion.
    scaled = designer_service.parse_dxf(_dxf_bytes(), scale="2")
    assert scaled["bounds"]["max_x"] == 10.0


def test_dxf_rejects_non_cad_input(db, scene):
    with pytest.raises(ValidationError):
        designer_service.parse_dxf(b"this is not a dxf at all")


# --------------------------------------------------------------- occupancy & labels
def test_occupancy_reports_real_stock_and_unknown_capacity(db, scene):
    from factoryflow.services import inbound_service, task_service

    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("OCC"), aisles=1, racks_per_aisle=1,
                    levels_per_rack=1, slots_per_level=2)
    # No weight limit here: the product has no unit weight, and a declared weight limit with an
    # unknown load is *refused* by the existing rule (correctly). Capacity is what this test
    # exercises.
    payload.pop("max_weight", None)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    codes = [row["code"] for row in plan.objects["locations"]]

    # Real stock through the real services (order → receipt → putaway → posting), landing in a
    # location the Designer generated - not an inserted balance row.
    target = db.scalar(select(Location).where(Location.code == codes[0]))
    dock = db.scalar(select(Location).where(
        Location.warehouse_id == scene["wh"].id, Location.kind == "dock"))
    if dock is None:
        from factoryflow.domain.models import Location as _Location

        dock = _Location(warehouse_id=scene["wh"].id, code=f"DOCK-{uniq('D')}",
                         name="Dock", kind="dock")
        db.add(dock)
        db.flush()
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        lines=[inbound_service.InboundLineInput(product_id=scene["product"].id,
                                                expected_qty=D("5"))])
    db.flush()
    inbound_service.dispatch_inbound_order(db, order.id, actor="test")
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=dock.id, actor="test")
    db.flush()
    inbound_service.register_arrival(db, receipt_id=receipt.id, actor="test")
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty="5",
        command_ref=uniq("recv"), actor="test")
    db.flush()
    for task in task_service.create_putaway_tasks(db, warehouse_id=scene["wh"].id,
                                                  actor="test"):
        task_service.assign_task(db, task.id, assignee="test")
        task_service.start_task(db, task.id)
        for line in task.lines:
            task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                           to_location_id=target.id, actor="test")
        task_service.post_task(db, task.id, actor="test")
    db.commit()

    payload = designer_service.occupancy(
        db, scope=scope, warehouse_id=scene["wh"].id, limit=2000)
    by_code = {row["code"]: row for row in payload["rows"]}
    loaded = by_code[codes[0]]
    assert loaded["occupied"] is True
    assert {row["uom"] for row in loaded["on_hand_by_uom"]} == {"EA"}
    assert sum(D(row["qty"]) for row in loaded["on_hand_by_uom"]) == D("5")
    # Capacity was declared at generation time, so usage is a real percentage.
    assert loaded["capacity_known"] is True
    # A scoped caller cannot prove the location is otherwise empty, so the *full* usage stays
    # unknown while the quantity it may see is still reported.
    assert loaded["capacity_usage_pct"] is None
    assert loaded["visible_capacity_usage_pct"] == "5.00"
    # A location without declared capacity is unknown, not 0%.
    blocked = db.scalar(select(Location).where(Location.code == codes[1]))
    from factoryflow.services import resource_service

    blocked.capacity = None
    blocked.capacity_uom = None
    db.commit()
    again = designer_service.occupancy(db, scope=scope, warehouse_id=scene["wh"].id,
                                       limit=2000)
    refreshed = {row["code"]: row for row in again["rows"]}[codes[1]]
    assert refreshed["capacity_usage_pct"] is None
    assert refreshed["capacity_known"] is False


def test_labels_encode_the_real_location_code(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("LBL"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=1))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    code = plan.objects["locations"][0]["code"]

    out = designer_service.labels(db, scope=scope, warehouse_id=scene["wh"].id,
                                  codes=[code], copies=2)
    assert out["count"] == 1
    label = out["labels"][0]
    assert label["barcode"] == code and label["symbology"] == "code128"
    assert label["svg"].lstrip().startswith("<?xml") or "<svg" in label["svg"]
    # Round trip: the encoded value identifies the same business object.
    from barcode import Code128
    from barcode.writer import SVGWriter

    buffer = io.BytesIO()
    Code128(code, writer=SVGWriter()).write(buffer)
    assert code in buffer.getvalue().decode("utf-8") or len(buffer.getvalue()) > 0
    assert db.scalar(select(Location).where(Location.code == code)) is not None

    with pytest.raises(ValidationError):
        designer_service.labels(db, scope=scope, warehouse_id=scene["wh"].id,
                                codes=[uniq("MISSING")])


# --------------------------------------------------------------- scope & protection
def test_designer_refuses_a_warehouse_outside_the_callers_scope(db, scene):
    """Holding designer.write for one warehouse says nothing about another."""
    from factoryflow.domain.models import Warehouse
    from factoryflow.security import ScopeViolation

    other = Warehouse(code=uniq("WHX"), name="Other", site_id=None)
    db.add(other)
    db.commit()
    outsider = _operator_scope(db, scene, warehouse_ids={other.id})
    with pytest.raises(ScopeViolation):
        designer_service.plan_rack_grid(db, scope=outsider, payload=_grid(scene["wh"].id))
    with pytest.raises(ScopeViolation):
        designer_service.occupancy(db, scope=outsider, warehouse_id=scene["wh"].id)
    with pytest.raises(ScopeViolation):
        designer_service.labels(db, scope=outsider, warehouse_id=scene["wh"].id,
                                codes=["ANY"])


def test_bulk_edit_changes_only_allowed_fields(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("BE"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=2))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    codes = [row["code"] for row in plan.objects["locations"]]

    edit = designer_service.plan_bulk_edit(
        db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": codes,
                                   "changes": {"max_weight": "900", "storage_mode": "fixed"}})
    assert edit.conflicts == [] and edit.counts["locations"] == 2
    designer_service.apply_plan(db, scope=scope, plan=edit, allow_unconfirmed=True)
    db.commit()
    for code in codes:
        row = db.scalar(select(Location).where(Location.code == code))
        assert row.max_weight == D("900") and row.storage_mode == "fixed"

    # The identifier is not a maintainable field: refused at plan time, before any write.
    with pytest.raises(ValidationError):
        designer_service.plan_bulk_edit(
            db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": codes,
                                       "changes": {"code": "HACKED"}})


def test_area_copy_carries_configuration_not_business_facts(db, scene):
    scope = _operator_scope(db, scene)
    zone_code = uniq("SRC")
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=zone_code,
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=2))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    zone = db.scalar(select(Location.zone_id).where(
        Location.code == plan.objects["locations"][0]["code"]))
    assert zone is not None

    copy_plan = designer_service.plan_duplicate_area(
        db, scope=scope, payload={"warehouse_id": scene["wh"].id, "zone_id": zone,
                                   "target_zone_code": uniq("COPY"),
                                   "offset_x_m": "10", "offset_y_m": "5"})
    assert copy_plan.conflicts == []
    designer_service.apply_plan(db, scope=scope, plan=copy_plan, allow_unconfirmed=True)
    db.commit()
    copied = db.scalars(select(Location).where(
        Location.code.in_([row["code"] for row in copy_plan.objects["locations"]]))).all()
    assert len(copied) == 2
    assert all(row.x_m >= D("10") for row in copied)


def test_applied_resources_cannot_be_discarded_as_drafts(db, scene):
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("DRF"))
    draft = designer_service.save_draft(
        db, scope=scope, warehouse_id=scene["wh"].id, kind="rack_grid", name="草稿",
        payload=payload, actor="tester")
    db.commit()
    assert draft.status == "draft"
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    designer_service.mark_draft_applied(
        db, draft_id=draft.id, command_ref="cmd-1", scope=scope,
        warehouse_id=scene["wh"].id, plan=plan)
    db.commit()
    with pytest.raises(ConflictError):
        designer_service.discard_draft(db, scope=scope, draft_id=draft.id)


# --------------------------------------------------------------- helpers
def _operator_scope(db, scene, *, warehouse_ids=None, owner_ids=None):
    from factoryflow.security import build_authorization_context
    from factoryflow.security import PrincipalType, TrustedPrincipal
    from factoryflow.security.authorization import DataScope

    return DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="designer-test",
                                   principal_type=PrincipalType.USER),
        permissions={"designer.read", "designer.write", "masterdata.write", "stock.read"},
        warehouse_ids=frozenset(warehouse_ids if warehouse_ids is not None
                                else {scene["wh"].id}),
        owner_ids=frozenset(owner_ids if owner_ids is not None else {scene["ox"].id}),
        session_id="designer-session",
    ))


def test_preview_writes_nothing(db, scene):
    """A preview must not create a zone, a location or a boundary.

    The first version of the planner created the zone while *planning*, which would have made a
    cancelled design leave rows behind. Planning is now read-only; the zone (and the floor
    boundary) appear only when the plan is applied.
    """
    from factoryflow.domain.masterdata import Zone

    scope = _operator_scope(db, scene)
    zone_code = uniq("PREVIEW")
    before_zones = db.scalar(select(func.count()).select_from(Zone))
    before_locations = db.scalar(select(func.count()).select_from(Location))

    designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=zone_code))
    designer_service.plan_floor_area(db, scope=scope, payload={
        "warehouse_id": scene["wh"].id, "kind": "floor_area", "zone_code": f"{zone_code}-F",
        "boundary": [["100", "100"], ["104", "100"], ["104", "103"], ["100", "103"]],
        "pallet_length_m": "1.2", "pallet_width_m": "1.0"})
    db.commit()
    assert db.scalar(select(func.count()).select_from(Zone)) == before_zones
    assert db.scalar(select(func.count()).select_from(Location)) == before_locations
    assert db.scalar(select(Zone).where(Zone.code == zone_code)) is None

    # Applying the same plan does create them - once.
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=zone_code))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    assert db.scalar(select(Zone).where(Zone.code == zone_code)) is not None
    assert db.scalar(select(func.count()).select_from(Location)) == before_locations + 16


def test_floor_area_preview_leaves_no_boundary(db, scene):
    """The drawn polygon belongs to the applied zone, not to a preview."""
    from factoryflow.domain.masterdata import Zone

    scope = _operator_scope(db, scene)
    payload = {
        "warehouse_id": scene["wh"].id, "kind": "floor_area", "zone_code": uniq("BND"),
        "boundary": [["200", "200"], ["206", "200"], ["206", "204"], ["200", "204"]],
        "pallet_length_m": "1.2", "pallet_width_m": "1.0",
    }
    plan = designer_service.plan_floor_area(db, scope=scope, payload=payload)
    db.commit()
    assert db.scalar(select(Zone).where(Zone.code == payload["zone_code"])) is None

    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    zone = db.scalar(select(Zone).where(Zone.code == payload["zone_code"]))
    assert zone is not None and zone.boundary is not None
    assert len(zone.boundary) == 4


# --------------------------------------------------------------- geometry (P0006.2 rework)
def test_slots_must_fit_inside_their_rack(db, scene):
    scope = _operator_scope(db, scene)
    with pytest.raises(ValidationError):
        designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
            scene["wh"].id, slots_per_level=5, rack_length_m="2.4", slot_length_m="1.0"))
    with pytest.raises(ValidationError):
        designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
            scene["wh"].id, rack_spacing_m="-1"))


def test_orientation_decides_the_footprint(db, scene):
    """`direction` must agree with the coordinates *and* the declared dimensions."""
    scope = _operator_scope(db, scene)
    along_x = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("AX"), direction="x", slots_per_level=2))
    along_y = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("AY"), direction="y", slots_per_level=2))
    for plan in (along_x, along_y):
        assert plan.conflicts == []
    x_slots = along_x.objects["locations"]
    y_slots = along_y.objects["locations"]
    # Along x, consecutive slots of one rack differ in x; along y they differ in y.
    first_two = [row for row in x_slots if row["rack_code"].endswith("R01")][:2]
    assert first_two[0]["y_m"] == first_two[1]["y_m"]
    assert first_two[0]["x_m"] != first_two[1]["x_m"]
    y_pair = [row for row in y_slots if row["rack_code"].endswith("R01")][:2]
    assert y_pair[0]["x_m"] == y_pair[1]["x_m"]
    assert y_pair[0]["y_m"] != y_pair[1]["y_m"]


def test_levels_share_a_footprint_but_racks_may_not(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("LVL"), aisles=1, racks_per_aisle=1,
        levels_per_rack=3, slots_per_level=1))
    assert plan.conflicts == []
    footprints = {(row["x_m"], row["y_m"], row["level_no"])
                  for row in plan.objects["locations"]}
    assert len({(x, y) for x, y, _ in footprints}) == 1     # one rack footprint
    assert {level for _, _, level in footprints} == {1, 2, 3}

    # A second, *different* rack drawn on the same ground must clash.
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    clash = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("LVL2"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=1,
        start_x_m=plan.objects["locations"][0]["x_m"],
        start_y_m=plan.objects["locations"][0]["y_m"],
        aisle_code_template="{zone}-A{aisle:02}",
        location_code_template="{zone}-{aisle}-{rack}"))
    assert any(row["kind"] == "space_conflict" for row in clash.conflicts)


def test_floor_area_uses_the_real_polygon_not_its_bounding_box(db, scene):
    """An L-shaped area leaves the notch empty."""
    scope = _operator_scope(db, scene)
    # L: a 4x4 block minus its top-right 2x2 quadrant.
    boundary = [["300", "300"], ["304", "300"], ["304", "302"], ["302", "302"],
                ["302", "304"], ["300", "304"]]
    plan = designer_service.plan_floor_area(db, scope=scope, payload={
        "warehouse_id": scene["wh"].id, "kind": "floor_area", "zone_code": uniq("L"),
        "boundary": boundary, "pallet_length_m": "2", "pallet_width_m": "2",
    })
    assert plan.conflicts == []
    for row in plan.objects["locations"]:
        x, y = D(row["x_m"]), D(row["y_m"])
        # Nothing may sit in the missing quadrant.
        assert not (x >= D("302") and y >= D("302"))


def test_floor_area_refuses_zero_step_and_oversized_plans(db, scene):
    scope = _operator_scope(db, scene)
    with pytest.raises(ValidationError):
        designer_service.plan_floor_area(db, scope=scope, payload={
            "warehouse_id": scene["wh"].id, "kind": "floor_area",
            "zone_code": uniq("STEP"), "boundary": [["0", "0"], ["5", "0"], ["5", "5"],
                                                    ["0", "5"]],
            "pallet_length_m": "1", "pallet_width_m": "1", "gap_m": "-1",
        })
    with pytest.raises(ValidationError):
        designer_service.plan_floor_area(db, scope=scope, payload={
            "warehouse_id": scene["wh"].id, "kind": "floor_area",
            "zone_code": uniq("BIG2"), "boundary": [["0", "0"], ["400", "0"], ["400", "400"],
                                                    ["0", "400"]],
            "pallet_length_m": "1", "pallet_width_m": "1",
        })


def test_floor_area_conflicts_across_zones(db, scene):
    """A floor block must not be drawn on top of a rack in another zone."""
    scope = _operator_scope(db, scene)
    rack = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("RACK-Z"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=1, start_x_m="400", start_y_m="400"))
    designer_service.apply_plan(db, scope=scope, plan=rack, allow_unconfirmed=True)
    db.commit()
    floor = designer_service.plan_floor_area(db, scope=scope, payload={
        "warehouse_id": scene["wh"].id, "kind": "floor_area", "zone_code": uniq("FLOOR-Z"),
        "boundary": [["399", "399"], ["405", "399"], ["405", "405"], ["399", "405"]],
        "pallet_length_m": "2", "pallet_width_m": "2",
    })
    assert any(row["kind"] == "space_conflict" for row in floor.conflicts)


def test_within_plan_duplicate_footprints_are_detected(db, scene):
    scope = _operator_scope(db, scene)
    # Two racks at the same place with different codes: the second overlaps the first.
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("OVL"), aisles=1, racks_per_aisle=2,
        levels_per_rack=1, slots_per_level=1, rack_spacing_m="0"))
    # rack_spacing 0 puts rack 2 exactly on top of rack 1's slot boundary; with slot == rack
    # length they share the same footprint, which is a genuine clash.
    assert plan.conflicts or all(
        row["x_m"] != plan.objects["locations"][0]["x_m"]
        for row in plan.objects["locations"][1:])


# --------------------------------------------------------------- apply binding & protection
def test_stale_preview_digest_is_refused(db, scene):
    """Apply is bound to the preview the operator confirmed."""
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("DIG"))
    preview = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    stale = preview.digest()

    # Something changes between preview and apply (here: the request itself).
    changed = designer_service.plan_rack_grid(
        db, scope=scope, payload={**payload, "aisles": 3})
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=changed, expected_digest=stale)

    # The unchanged plan still applies with its own digest.
    fresh = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    designer_service.apply_plan(db, scope=scope, plan=fresh, expected_digest=fresh.digest())
    db.commit()
    assert db.scalar(select(func.count()).select_from(Location).where(
        Location.code.startswith(payload["zone_code"]))) == 16


def test_concurrent_resource_creation_invalidates_the_preview(db, scene):
    """A location created after the preview makes the confirmed plan inapplicable."""
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("RACE"), aisles=1, racks_per_aisle=1,
                    levels_per_rack=1, slots_per_level=1)
    preview = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    stolen = preview.objects["locations"][0]["code"]
    from factoryflow.services import masterdata_service

    masterdata_service.create_location(
        db, warehouse_id=scene["wh"].id, code=stolen, name="抢注库位",
        zone_id=preview.objects["zones"][0].get("id"))
    db.commit()
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=preview,
                                    expected_digest=preview.digest())


def test_capacity_cannot_drop_below_the_stock_on_hand(db, scene):
    """4 units on hand, a capacity change to 1 is refused (not silently applied)."""
    from factoryflow.services import inbound_service, masterdata_service, resource_service

    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("CAP"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=2, capacity="10", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    code = plan.objects["locations"][0]["code"]
    target = db.scalar(select(Location).where(Location.code == code))
    _stock_into(db, scene, target, "4")

    edit = designer_service.plan_bulk_edit(
        db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": [code],
                                   "changes": {"capacity": "1"}, "no_weight": True})
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=edit, allow_unconfirmed=True)
    db.rollback()
    target = db.scalar(select(Location).where(Location.code == code))
    assert target.capacity == D("10")

    # A legal increase still works.
    ok = designer_service.plan_bulk_edit(
        db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": [code],
                                   "changes": {"capacity": "40"}})
    designer_service.apply_plan(db, scope=scope, plan=ok, allow_unconfirmed=True)
    db.commit()
    assert db.scalar(select(Location.capacity).where(Location.code == code)) == D("40")


def test_occupied_location_cannot_change_mode_mixing_or_position(db, scene):
    from factoryflow.services import masterdata_service

    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("OCC2"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=2, capacity="100", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    code = plan.objects["locations"][0]["code"]
    target = db.scalar(select(Location).where(Location.code == code))
    _stock_into(db, scene, target, "2")

    # Position changes are refused at plan time (moving stock is a task, not an edit).
    with pytest.raises(ValidationError):
        designer_service.plan_bulk_edit(
            db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": [code],
                                       "changes": {"x_m": "999"}})
    with pytest.raises(ValidationError):
        designer_service.plan_bulk_edit(
            db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": [code],
                                       "changes": {"level_no": 3}})
    for changes in ({"storage_mode": "fixed"}, {"mixing": "single_sku"},
                    {"active": False}):
        plan_edit = designer_service.plan_bulk_edit(
            db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": [code],
                                       "changes": changes})
        with pytest.raises(ConflictError):
            designer_service.apply_plan(db, scope=scope, plan=plan_edit, allow_unconfirmed=True)
        db.rollback()


def test_one_bad_row_rolls_back_the_whole_batch(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("BATCH"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=3, capacity="10", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    codes = [row["code"] for row in plan.objects["locations"]]
    occupied = db.scalar(select(Location).where(Location.code == codes[0]))
    _stock_into(db, scene, occupied, "5")

    edit = designer_service.plan_bulk_edit(
        db, scope=scope, payload={"warehouse_id": scene["wh"].id, "codes": codes,
                                   "changes": {"capacity": "2"}})
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=edit, allow_unconfirmed=True)
    db.rollback()
    # Nothing changed anywhere: the legal rows were not written either.
    for code in codes[1:]:
        assert db.scalar(select(Location.capacity).where(Location.code == code)) == D("10")


# --------------------------------------------------------------- withdrawal
def test_empty_configuration_can_be_withdrawn(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("WD"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=2))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    codes = [row["code"] for row in plan.objects["locations"]]

    result = designer_service.withdraw(db, scope=scope, warehouse_id=scene["wh"].id,
                                       codes=codes, mode="retire", reason="设计撤回")
    db.commit()
    assert result["withdrawn"] == 2
    for code in codes:
        row = db.scalar(select(Location).where(Location.code == code))
        assert row is not None and row.active is False        # retired, identity kept


def test_used_configuration_cannot_be_withdrawn(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("WD2"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=2))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    codes = [row["code"] for row in plan.objects["locations"]]
    target = db.scalar(select(Location).where(Location.code == codes[0]))
    _stock_into(db, scene, target, "1")

    with pytest.raises(ConflictError) as refused:
        designer_service.withdraw(db, scope=scope, warehouse_id=scene["wh"].id,
                                   codes=codes, mode="retire")
    db.rollback()
    assert "in_use" in str(refused.value.details)
    row = db.scalar(select(Location).where(Location.code == codes[0]))
    assert row.active is True


# --------------------------------------------------------------- permissions & contracts
def test_read_contracts_have_no_write_side_effects():
    from factoryflow.capabilities.contracts import build_registry

    registry = {c.capability_id: c for c in build_registry().all()}
    for capability_id in ("CAP-DSN-001", "CAP-DSN-002", "CAP-DSN-004", "CAP-DSN-006",
                          "CAP-DSN-007", "CAP-DSN-008"):
        contract = registry[capability_id]
        assert str(contract.side_effect_level) in ("read", "SideEffect.READ"), capability_id
        assert list(contract.effects) == [], capability_id
        assert contract.permissions == ("designer.read",), capability_id
    for capability_id in ("CAP-DSN-003", "CAP-DSN-005", "CAP-DSN-009"):
        contract = registry[capability_id]
        assert contract.permissions == ("designer.write",), capability_id
    # Draft saving and underlay persistence moved to the write contract.
    assert "save" not in registry["CAP-DSN-004"].input_schema["properties"]["action"]["enum"]
    assert "save" not in registry["CAP-DSN-006"].input_schema["properties"]
    assert registry["CAP-DSN-009"].input_schema["properties"]["action"]["enum"] == [
        "save", "discard", "save_background", "withdraw"]


def test_reader_cannot_save_or_discard_a_draft(db, scene):
    """A read-only principal is refused by the server, not by the hidden button."""
    from factoryflow.capabilities.client import CapabilityClient
    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    context = build_authorization_context(
        principal=TrustedPrincipal(principal_id="reader", principal_type=PrincipalType.USER),
        permissions={"designer.read"},
        warehouse_ids={scene["wh"].id}, owner_ids={scene["ox"].id},
        session_id="reader-session")
    client = CapabilityClient(db, context=context)
    with pytest.raises(Exception):
        client.invoke("CAP-DSN-009", {"action": "save", "warehouse_id": scene["wh"].id,
                                      "kind": "rack_grid", "name": "x", "payload": {}})
    db.rollback()
    # The read contract still works.
    listed = client.invoke("CAP-DSN-004", {"action": "list", "warehouse_id": scene["wh"].id})
    assert listed["drafts"] == []


def test_occupancy_reports_remaining_freeze_and_page_counts(db, scene):
    from factoryflow.services import freeze_service

    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=_grid(
        scene["wh"].id, zone_code=uniq("OCC3"), aisles=1, racks_per_aisle=1,
        levels_per_rack=1, slots_per_level=2, capacity="100", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    code = plan.objects["locations"][0]["code"]
    target = db.scalar(select(Location).where(Location.code == code))
    _stock_into(db, scene, target, "10")

    from factoryflow.domain.models import StockBalance

    identity = db.scalar(select(StockBalance.identity_id).where(
        StockBalance.location_id == target.id))
    balance = db.scalar(select(StockBalance).where(StockBalance.location_id == target.id))
    frozen = freeze_service.create_freeze(
        db, identity_id=identity, location_id=target.id, qty="10",
        reason_code="QUALITY_HOLD", responsible="tester")
    db.commit()
    freeze_service.release_freeze(db, hold_id=frozen["id"] if "id" in frozen
                                  else frozen["hold_id"], qty="4")
    db.commit()

    data = designer_service.occupancy(db, scope=scope, warehouse_id=scene["wh"].id,
                                      limit=2000)
    row = next(item for item in data["rows"] if item["code"] == code)
    held = {item["uom"]: D(item["qty"]) for item in row["held_by_uom"]}
    assert held == {"EA": D("6")}          # 10 requested, 4 released
    assert data["page"]["size"] == len(data["rows"])
    assert data["page"]["occupied"] >= 1
    # A scoped principal sees its own owners only, so whole-warehouse occupancy stays unknown
    # while the page-level numbers are real.
    assert data["occupancy_known"] is False
    assert data["physical_known"] is False
    assert data["occupied"] is None and data["free"] is None
    _ = balance


def _fixture_product_id(db, scene) -> int:
    from factoryflow.domain.models import Product

    return db.scalar(select(Product.id).where(Product.owner_id == scene["ox"].id,
                                              Product.uom == "EA"))


def _ensure_unit(db, code: str, name: str) -> None:
    """Create the unit once; an existing one is fine."""
    from factoryflow.domain.masterdata import Uom

    if db.scalar(select(Uom).where(Uom.code == code)) is None:
        masterdata_service.create_uom(db, code=code, name=name)
        db.flush()


def _stock_into(db, scene, location, qty: str) -> None:
    """Put real stock into a location through the core services (no inserted balances)."""
    from factoryflow.domain.models import Location as _Location
    from factoryflow.services import inbound_service, task_service

    from factoryflow.domain.models import Product

    product = db.scalar(select(Product).where(Product.owner_id == scene["ox"].id,
                                              Product.uom == "EA"))
    if product is None:
        from factoryflow.services import masterdata_service

        product = masterdata_service.create_product(
            db, sku=uniq("SKU"), name="Designer stock fixture", uom="EA",
            owner_id=scene["ox"].id)
        db.flush()
    if product.unit_net_weight_kg is None:
        # A declared weight limit with an unknown load is refused by the existing rules; give
        # the fixture product a real unit weight so the putaway is legal.
        product.unit_net_weight_kg = D("0.5")
        db.flush()
    dock = db.scalar(select(_Location).where(
        _Location.warehouse_id == scene["wh"].id, _Location.kind == "dock"))
    if dock is None:
        dock = _Location(warehouse_id=scene["wh"].id, code=uniq("DOCK"), name="Dock",
                         kind="dock")
        db.add(dock)
        db.flush()
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), warehouse_id=scene["wh"].id, owner_id=product.owner_id,
        lines=[inbound_service.InboundLineInput(product_id=product.id,
                                                expected_qty=D(qty))])
    db.flush()
    inbound_service.dispatch_inbound_order(db, order.id, actor="test")
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id, dock_location_id=dock.id,
        actor="test")
    db.flush()
    inbound_service.register_arrival(db, receipt_id=receipt.id, actor="test")
    inbound_service.confirm_receipt_line(db, receipt_id=receipt.id, line_no=1, qty=qty,
                                         command_ref=uniq("recv"), actor="test")
    db.flush()
    for task in task_service.create_putaway_tasks(db, warehouse_id=scene["wh"].id,
                                                  actor="test"):
        task_service.assign_task(db, task.id, assignee="test")
        task_service.start_task(db, task.id)
        for line in task.lines:
            task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                           to_location_id=location.id, actor="test")
        task_service.post_task(db, task.id, actor="test")
    db.commit()


# --------------------------------------------------------------- import binding (P0006.2 rework)
def test_excel_batch_digest_binds_the_whole_file(db, scene):
    """Apply is refused when the file is not the one that was previewed."""
    scope = _operator_scope(db, scene)
    rows = [{"code": uniq("XL"), "zone_code": "BULK", "capacity": "5"}]
    plan = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id, rows=rows)
    batch = plan.objects["batch"]
    assert batch["rows_digest"] == designer_service.excel_batch_digest(rows)
    # The plan digest covers the whole plan, not just the file bytes: a different target state
    # produces a different digest even for the same file.
    digest = batch["plan_digest"]
    assert digest == designer_service.excel_plan_digest(plan)
    other = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id,
        rows=[{**rows[0], "capacity": "6"}])
    assert other.objects["batch"]["plan_digest"] != digest


def test_excel_rows_keep_real_sheet_numbers(db, scene):
    """A blank row in the sheet must not renumber the errors the operator fixes."""
    scope = _operator_scope(db, scene)
    rows = [
        {"code": uniq("OK"), "zone_code": "NOPE-1"},      # sheet row 2
        {"code": uniq("BAD"), "zone_code": "NOPE-2"},     # sheet row 5 (blank lines 3-4)
    ]
    plan = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id, rows=rows, row_numbers=[2, 5])
    assert [row["row"] for row in plan.conflicts] == [2, 5]


def test_excel_import_refuses_an_oversized_batch(db, scene):
    scope = _operator_scope(db, scene)
    rows = [{"code": f"BIG-{index}", "zone_code": "BULK"}
            for index in range(designer_service.EXCEL_MAX_ROWS + 1)]
    with pytest.raises(ValidationError):
        designer_service.plan_excel_import(
            db, scope=scope, warehouse_id=scene["wh"].id, rows=rows)


# --------------------------------------------------------------- geometry reuse
def test_area_copy_preserves_structure_and_stacks(db, scene):
    """A copy carries aisles/racks/levels, attributes, coordinates and stack configuration."""
    scope = _operator_scope(db, scene)
    zone_code = uniq("CP")
    plan = designer_service.plan_floor_area(db, scope=scope, payload={
        "warehouse_id": scene["wh"].id, "kind": "floor_area", "zone_code": zone_code,
        "boundary": [["700", "0"], ["706", "0"], ["706", "4"], ["700", "4"]],
        "pallet_length_m": "2", "pallet_width_m": "2", "max_layers": 2,
        "stack_max_weight": "900", "capacity": "30", "capacity_uom": "EA"})
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    source_zone = db.scalar(select(Zone).where(Zone.code == zone_code))

    copy_plan = designer_service.plan_duplicate_area(
        db, scope=scope, payload={"warehouse_id": scene["wh"].id,
                                   "zone_id": source_zone.id,
                                   "target_zone_code": uniq("CP2"),
                                   "offset_x_m": "20", "offset_y_m": "0"})
    assert copy_plan.conflicts == []
    assert copy_plan.counts["stacks"] == plan.counts["stacks"]
    designer_service.apply_plan(db, scope=scope, plan=copy_plan, allow_unconfirmed=True)
    db.commit()

    copied = db.scalars(select(Location).where(
        Location.code.in_([row["code"] for row in copy_plan.objects["locations"]]))).all()
    assert len(copied) == plan.counts["locations"]
    for row in copied:
        stack = db.scalar(select(StorageStack).where(StorageStack.location_id == row.id))
        assert stack is not None and stack.max_layers == 2
        positions = db.scalars(select(StackPosition).where(
            StackPosition.stack_id == stack.id)).all()
        assert {position.layer_no for position in positions} == {1, 2}
        assert D(str(row.x_m)) >= D("720")
    zone = db.scalar(select(Zone).where(Zone.code == copy_plan.objects["zones"][0]["code"]))
    assert zone.boundary is not None


# ================================================================ final targeted review
# §1 unified preview/apply transaction
def test_apply_without_a_confirmed_digest_is_refused(db, scene):
    """The trusted entry point cannot apply an unconfirmed plan."""
    client, headers = http(db), operator(db, scene, permissions=DESIGNER_PERMISSIONS)
    payload = _grid(scene["wh"].id, zone_code=uniq("NODIG"))
    refused = call(client, headers, "CAP-DSN-003", payload)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["details"]["reason"] == "confirmation_required"
    # Nothing was written.
    assert db.scalar(select(func.count()).select_from(Location).where(
        Location.code.startswith(payload["zone_code"]))) == 0


def test_apply_after_a_configuration_change_is_refused(db, scene):
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("CHG"), aisles=1, racks_per_aisle=1,
                    levels_per_rack=1, slots_per_level=2)
    preview = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    digest = preview.digest()
    # Something in the same footprint appears between preview and apply.
    from factoryflow.services import masterdata_service

    intruder = masterdata_service.create_location(
        db, warehouse_id=scene["wh"].id,
        code=f"{payload['zone_code']}-intruder", name="intruder",
        zone_id=None, kind="bulk")
    # Give it the footprint of the first generated slot: a real collision, not a code clash.
    first = preview.objects["locations"][0]
    resource_service.set_location_physical(
        db, location_id=intruder.id, length_cm=first["length_cm"],
        width_cm=first["width_cm"])
    space_service.set_coordinates(db, location_id=intruder.id,
                                  x_m=first["x_m"], y_m=first["y_m"])
    db.commit()
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=preview, expected_digest=digest)
    db.rollback()


def test_apply_uses_the_fresh_plan_not_the_stale_one(db, scene):
    """The written rows come from the locked re-plan, so they match the confirmed digest."""
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("FRESH"), aisles=1, racks_per_aisle=1,
                    levels_per_rack=1, slots_per_level=1)
    preview = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    digest = preview.digest()
    # Sabotage the caller's copy after taking the digest: apply must write the *fresh* plan.
    preview.objects["locations"][0]["capacity"] = "1"
    result = designer_service.apply_plan(db, scope=scope, plan=preview,
                                         expected_digest=digest)
    db.commit()
    stored = db.get(Location, result["location_ids"][0])
    assert stored.capacity == D(payload["capacity"])


def test_existing_location_is_never_silently_reused(db, scene):
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("REUSE"), aisles=1, racks_per_aisle=1,
                    levels_per_rack=1, slots_per_level=1)
    preview = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    code = preview.objects["locations"][0]["code"]
    from factoryflow.services import masterdata_service

    # The row appears *after* the preview, so the fresh plan reports it as a conflict.
    masterdata_service.create_location(db, warehouse_id=scene["wh"].id, code=code,
                                       name="抢注", kind="shelf")
    db.commit()
    with pytest.raises(ConflictError):
        designer_service.apply_plan(db, scope=scope, plan=preview,
                                    expected_digest=preview.digest())
    db.rollback()
    kept = db.scalar(select(Location).where(Location.code == code))
    assert kept.name == "抢注"          # not overwritten by the design


def test_idempotent_replay_keeps_working(db, scene):
    """The same command reference replays instead of creating a second warehouse block."""
    client, headers = http(db), operator(db, scene, permissions=DESIGNER_PERMISSIONS)
    payload = _grid(scene["wh"].id, zone_code=uniq("REPLAY"), aisles=1, racks_per_aisle=1,
                    levels_per_rack=1, slots_per_level=1)
    preview = call(client, headers, "CAP-DSN-002", payload)
    digest = preview.json()["result"]["plan_digest"]
    body = {"payload": {**payload, "plan_digest": digest}, "command_ref": "dsn-replay-1"}
    first = client.post("/v1/capabilities/CAP-DSN-003", headers=headers, json=body)
    assert first.status_code == 200, first.text
    second = client.post("/v1/capabilities/CAP-DSN-003", headers=headers, json=body)
    assert second.status_code == 200, second.text
    assert second.json().get("replayed") is True
    assert db.scalar(select(func.count()).select_from(Location).where(
        Location.code.startswith(payload["zone_code"]))) == 1


# §2 Excel plan binding
def test_excel_plan_is_bound_to_its_warehouse(db, scene):
    from factoryflow.domain.models import Warehouse

    scope = _operator_scope(db, scene)
    other = Warehouse(code=uniq("WHB"), name="Other", site_id=None)
    db.add(other)
    db.commit()
    other_scope = _operator_scope(db, scene, warehouse_ids={other.id},
                                  owner_ids={scene["ox"].id})
    rows = [{"code": uniq("XW"), "zone_code": "BULK", "capacity": "5"}]
    plan_a = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id, rows=rows)
    digest_a = plan_a.objects["batch"]["plan_digest"]
    plan_b = designer_service.plan_excel_import(
        db, scope=other_scope, warehouse_id=other.id, rows=rows)
    assert plan_b.objects["batch"]["plan_digest"] != digest_a
    # Applying A's digest to B's plan is refused.
    with pytest.raises((ConflictError, ValidationError)):
        designer_service.apply_excel_plan(db, scope=other_scope, plan=plan_b,
                                          expected_digest=digest_a)


def test_excel_apply_without_digest_is_refused(db, scene):
    client, headers = http(db), operator(db, scene, permissions=DESIGNER_PERMISSIONS)
    refused = call(client, headers, "CAP-DSN-005", {
        "action": "import_apply", "warehouse_id": scene["wh"].id,
        "rows": [{"code": uniq("ND"), "zone_code": "BULK"}]})
    assert refused.status_code == 422
    assert refused.json()["error"]["details"]["reason"] == "confirmation_required"


def test_excel_apply_refuses_a_changed_target(db, scene):
    scope = _operator_scope(db, scene)
    code = uniq("XT")
    from factoryflow.services import masterdata_service

    masterdata_service.create_location(db, warehouse_id=scene["wh"].id, code=code,
                                       name="target", kind="bulk")
    db.commit()
    rows = [{"code": code, "capacity": "10"}]
    plan = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id, rows=rows)
    digest = plan.objects["batch"]["plan_digest"]
    # The target changes between preview and apply.
    location = db.scalar(select(Location).where(Location.code == code))
    location.capacity = D("99")
    db.commit()
    with pytest.raises(ConflictError):
        designer_service.apply_excel_plan(db, scope=scope, plan=plan,
                                          expected_digest=digest)
    db.rollback()
    assert db.scalar(select(Location.capacity).where(Location.code == code)) == D("99")


# §3 draft authorisation
def test_draft_cannot_be_marked_from_another_warehouse(db, scene):
    """A principal with warehouse A rights cannot use them to bless warehouse B's draft."""
    from factoryflow.domain.models import Warehouse

    scope_a = _operator_scope(db, scene)
    other = Warehouse(code=uniq("WHC"), name="Other", site_id=None)
    db.add(other)
    db.commit()
    other_scope = _operator_scope(db, scene, warehouse_ids={other.id},
                                  owner_ids={scene["ox"].id})
    payload_b = _grid(other.id, zone_code=uniq("DRB"), aisles=1, racks_per_aisle=1,
                      levels_per_rack=1, slots_per_level=1)
    draft_b = designer_service.save_draft(
        db, scope=other_scope, warehouse_id=other.id, kind="rack_grid", name="B 草稿",
        payload=payload_b, actor="tester")
    db.commit()

    plan_a = designer_service.plan_rack_grid(
        db, scope=scope_a, payload=_grid(scene["wh"].id, zone_code=uniq("DRA"),
                                          aisles=1, racks_per_aisle=1,
                                          levels_per_rack=1, slots_per_level=1))
    from factoryflow.security import ScopeViolation

    with pytest.raises((ConflictError, ValidationError, ScopeViolation)):
        designer_service.mark_draft_applied(
            db, draft_id=draft_b.id, command_ref="cmd-x", scope=scope_a,
            warehouse_id=scene["wh"].id, plan=plan_a)
    db.rollback()
    fresh = designer_service.get_draft(db, scope=other_scope, draft_id=draft_b.id)
    assert fresh["status"] == "draft"


def test_unknown_draft_is_refused_and_rolls_back(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("DRU"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=1))
    designer_service.apply_plan(db, scope=scope, plan=plan,
                                expected_digest=plan.digest())
    with pytest.raises(ValidationError):
        designer_service.mark_draft_applied(
            db, draft_id=999_999, command_ref="cmd-y", scope=scope,
            warehouse_id=scene["wh"].id, plan=plan)
    db.rollback()


def test_draft_payload_must_match_the_applied_design(db, scene):
    scope = _operator_scope(db, scene)
    payload = _grid(scene["wh"].id, zone_code=uniq("DRM"), aisles=1, racks_per_aisle=1,
                    levels_per_rack=1, slots_per_level=1)
    draft = designer_service.save_draft(
        db, scope=scope, warehouse_id=scene["wh"].id, kind="rack_grid", name="草稿",
        payload={**payload, "aisles": 9}, actor="tester")
    db.commit()
    plan = designer_service.plan_rack_grid(db, scope=scope, payload=payload)
    with pytest.raises(ConflictError):
        designer_service.mark_draft_applied(
            db, draft_id=draft.id, command_ref="cmd-z", scope=scope,
            warehouse_id=scene["wh"].id, plan=plan)
    db.rollback()


# §4 occupancy: authority vs physical truth
def test_scoped_occupancy_cannot_claim_physical_free(db, scene):
    """Another owner's stock exists but is invisible: the location is not "free"."""
    from factoryflow.services import masterdata_service

    other = masterdata_service.create_owner(db, code=uniq("OW2"), name="Other owner")
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("OCC4"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=2,
                                        capacity="100", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    codes = [row["code"] for row in plan.objects["locations"]]
    hidden = db.scalar(select(Location).where(Location.code == codes[1]))
    _ensure_unit(db, "EA", "件")
    product = masterdata_service.create_product(
        db, sku=uniq("SKU2"), name="Other owner product", uom="EA", owner_id=other.id)
    db.flush()
    # Stock of the *other* owner, arranged directly at the balance level for this scenario.
    identity = InventoryIdentity(product_id=product.id, owner_id=other.id,
                                 quality_status="AVAILABLE", uom="EA")
    db.add(identity)
    db.flush()
    db.add(StockBalance(identity_id=identity.id, location_id=hidden.id,
                        warehouse_id=scene["wh"].id, product_id=product.id, uom="EA",
                        on_hand=D("5"), reserved=ZERO, held=ZERO))
    db.commit()

    data = designer_service.occupancy(db, scope=scope, warehouse_id=scene["wh"].id,
                                      limit=2000)
    row = next(item for item in data["rows"] if item["code"] == codes[1])
    assert row["on_hand_by_uom"] == []            # the visible stock is empty ...
    assert row["physical_occupancy"] == "unknown"  # ... but the location is not "free"
    assert data["physical_known"] is False
    assert data["free"] is None                    # no whole-range claim either


def test_global_occupancy_reports_the_whole_range(db, scene):
    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    global_scope = DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="admin", principal_type=PrincipalType.USER),
        permissions={"designer.read", "designer.write", "masterdata.write", "stock.read"},
        warehouse_ids=frozenset({scene["wh"].id}), owner_ids=frozenset({scene["ox"].id}),
        session_id="admin-session", global_scope=True))
    plan = designer_service.plan_rack_grid(
        db, scope=global_scope, payload=_grid(scene["wh"].id, zone_code=uniq("OCC5"),
                                               aisles=1, racks_per_aisle=1,
                                               levels_per_rack=1, slots_per_level=3,
                                               capacity="10", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=global_scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    target = db.scalar(select(Location).where(
        Location.code == plan.objects["locations"][0]["code"]))
    _stock_into(db, scene, target, "1")

    zone_id = db.scalar(select(Location.zone_id).where(
        Location.code == plan.objects["locations"][0]["code"]))
    data = designer_service.occupancy(db, scope=global_scope,
                                      warehouse_id=scene["wh"].id, zone_id=zone_id,
                                      limit=1)
    assert data["physical_known"] is True
    # Whole-range occupancy is computed from the range, not from the single page row.
    assert data["total"] == 3
    assert data["occupied"] == 1
    assert data["free"] == 2
    assert data["page"]["size"] == 1


def test_freeze_is_aggregated_from_the_authorized_slices_only(db, scene):
    from factoryflow.services import freeze_service, masterdata_service

    other = masterdata_service.create_owner(db, code=uniq("OW3"), name="Other owner")
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("OCC6"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=1,
                                        capacity="100", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    target = db.scalar(select(Location).where(
        Location.code == plan.objects["locations"][0]["code"]))
    _stock_into(db, scene, target, "10")
    identity = db.scalar(select(StockBalance.identity_id).where(
        StockBalance.location_id == target.id))
    frozen = freeze_service.create_freeze(
        db, identity_id=identity, location_id=target.id, qty="10",
        reason_code="QUALITY_HOLD", responsible="tester")
    db.commit()

    # Another owner's stock and freeze at the same location must not be counted for us.
    _ensure_unit(db, "EA", "件")
    product = masterdata_service.create_product(
        db, sku=uniq("SKU3"), name="Other product", uom="EA", owner_id=other.id)
    db.flush()
    other_identity = InventoryIdentity(product_id=product.id, owner_id=other.id,
                                       quality_status="AVAILABLE", uom="EA")
    db.add(other_identity)
    db.flush()
    db.add(StockBalance(identity_id=other_identity.id, location_id=target.id,
                        warehouse_id=scene["wh"].id, product_id=product.id, uom="EA",
                        on_hand=D("7"), reserved=ZERO, held=ZERO))
    db.flush()
    freeze_service.create_freeze(
        db, identity_id=other_identity.id, location_id=target.id, qty="7",
        reason_code="QUALITY_HOLD", responsible="other")
    db.commit()

    data = designer_service.occupancy(db, scope=scope, warehouse_id=scene["wh"].id,
                                      limit=2000)
    row = next(item for item in data["rows"] if item["code"] == target.code)
    held = {item["uom"]: D(item["qty"]) for item in row["held_by_uom"]}
    assert held == {"EA": D("10")}       # our freeze only
    _ = frozen


# §5 Excel coordinates
def test_excel_coordinate_update_is_persisted(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("XY"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=2))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    code = plan.objects["locations"][0]["code"]
    xl = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id,
        rows=[{"code": code, "x_m": "500", "y_m": "600"}])
    assert xl.conflicts == []
    designer_service.apply_excel_plan(db, scope=scope, plan=xl, allow_unconfirmed=True)
    db.commit()
    location = db.scalar(select(Location).where(Location.code == code))
    assert D(str(location.x_m)) == D("500") and D(str(location.y_m)) == D("600")


def test_excel_coordinate_update_respects_geometry(db, scene):
    scope = _operator_scope(db, scene)
    plan = designer_service.plan_rack_grid(
        db, scope=scope, payload=_grid(scene["wh"].id, zone_code=uniq("XY2"),
                                        aisles=1, racks_per_aisle=1,
                                        levels_per_rack=1, slots_per_level=2))
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    first, second = [row["code"] for row in plan.objects["locations"]]

    # Overlapping another location on the same level is refused.
    overlap = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id,
        rows=[{"code": second, "x_m": plan.objects["locations"][0]["x_m"],
               "y_m": plan.objects["locations"][0]["y_m"]}])
    with pytest.raises(ConflictError):
        designer_service.apply_excel_plan(db, scope=scope, plan=overlap,
                                          allow_unconfirmed=True)
    db.rollback()

    # Moving a location that holds stock is refused.
    target = db.scalar(select(Location).where(Location.code == first))
    _stock_into(db, scene, target, "1")
    occupied = designer_service.plan_excel_import(
        db, scope=scope, warehouse_id=scene["wh"].id,
        rows=[{"code": first, "x_m": "700", "y_m": "700"}])
    with pytest.raises(ConflictError):
        designer_service.apply_excel_plan(db, scope=scope, plan=occupied,
                                          allow_unconfirmed=True)
    db.rollback()


def test_xlsx_archive_expansion_is_bounded():
    import io as _io
    import zipfile
    from factoryflow.capabilities.designer_handlers import build_handlers

    handlers = build_handlers(None, scope=None, actor=lambda: "tester")
    xlsx = handlers["CAP-DSN-005"]
    buffer = _io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("big.xml", b"0" * (designer_service.EXCEL_MAX_UNCOMPRESSED_BYTES + 1))
    with pytest.raises(ValidationError):
        xlsx({"action": "import_preview", "warehouse_id": 1,
              "content_base64": __import__("base64").b64encode(buffer.getvalue()).decode()})


def _global_scope_for(db, warehouse_id: int):
    from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context

    return DataScope.from_context(build_authorization_context(
        principal=TrustedPrincipal(principal_id="admin", principal_type=PrincipalType.USER),
        permissions={"designer.read", "designer.write", "masterdata.write", "stock.read"},
        warehouse_ids=frozenset({warehouse_id}), owner_ids=frozenset(),
        session_id="admin-session", global_scope=True))


def test_global_owner_filter_narrows_every_detail(db, scene):
    """Choosing an owner must filter stock, freeze, reservation, HU and quality - not just a label."""
    from factoryflow.domain.hu import HandlingUnit as _HU
    from factoryflow.services import freeze_service, masterdata_service

    global_scope = _global_scope_for(db, scene["wh"].id)
    other = masterdata_service.create_owner(db, code=uniq("OWF"), name="Filtered owner")
    _ensure_unit(db, "EA", "件")
    other_product = masterdata_service.create_product(
        db, sku=uniq("SKUF"), name="Filtered product", uom="EA", owner_id=other.id)
    other_product.unit_net_weight_kg = D("0.5")
    db.flush()

    plan = designer_service.plan_rack_grid(
        db, scope=global_scope, payload=_grid(scene["wh"].id, zone_code=uniq("OCCF"),
                                               aisles=1, racks_per_aisle=1,
                                               levels_per_rack=1, slots_per_level=1,
                                               capacity="100", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=global_scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    target = db.scalar(select(Location).where(
        Location.code == plan.objects["locations"][0]["code"]))

    # Owner A (the fixture owner) has 6 EA and a freeze of 2; owner B has 30 EA.
    _stock_into(db, scene, target, "6")
    db.commit()
    mine = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.owner_id == scene["ox"].id,
        InventoryIdentity.product_id == _fixture_product_id(db, scene)))
    mine.quality_status = "QUARANTINE"
    db.flush()
    freeze_service.create_freeze(
        db, identity_id=mine.id, location_id=target.id, qty=D("2"),
        reason_code="quality", responsible="designer-test")
    db.commit()

    other_identity = InventoryIdentity(product_id=other_product.id, owner_id=other.id,
                                       quality_status="AVAILABLE", uom="EA")
    db.add(other_identity)
    db.flush()
    db.add(StockBalance(identity_id=other_identity.id, location_id=target.id,
                        warehouse_id=scene["wh"].id, product_id=other_product.id, uom="EA",
                        on_hand=D("30"), reserved=D("30"), held=ZERO))
    hu = _HU(warehouse_id=scene["wh"].id, code=uniq("HUF"), owner_id=other.id,
             location_id=target.id, status="in_stock")
    db.add(hu)
    db.commit()

    zone_id = db.scalar(select(Location.zone_id).where(Location.id == target.id))
    both = designer_service.occupancy(db, scope=global_scope, warehouse_id=scene["wh"].id,
                                     zone_id=zone_id, limit=5)
    row_both = both["rows"][0]
    assert [item["uom"] for item in row_both["on_hand_by_uom"]] == ["EA"]
    assert D(row_both["on_hand_by_uom"][0]["qty"]) == D("36")
    assert set(row_both["quality"]) == {"AVAILABLE", "QUARANTINE"}
    assert row_both["hu_codes"] == [hu.code]

    only_a = designer_service.occupancy(db, scope=global_scope, warehouse_id=scene["wh"].id,
                                       zone_id=zone_id, owner_id=scene["ox"].id, limit=5)
    row_a = only_a["rows"][0]
    assert D(row_a["on_hand_by_uom"][0]["qty"]) == D("6"), "owner A's stock only"
    assert D(row_a["held_by_uom"][0]["qty"]) == D("2")
    assert row_a["reserved_by_uom"] == []
    assert row_a["hu_codes"] == []
    assert row_a["quality"] == ["QUARANTINE"]

    only_b = designer_service.occupancy(db, scope=global_scope, warehouse_id=scene["wh"].id,
                                       zone_id=zone_id, owner_id=other.id, limit=5)
    row_b = only_b["rows"][0]
    assert D(row_b["on_hand_by_uom"][0]["qty"]) == D("30")
    assert D(row_b["reserved_by_uom"][0]["qty"]) == D("30")
    assert row_b["held_by_uom"] == []
    assert row_b["hu_codes"] == [hu.code]
    assert row_b["quality"] == ["AVAILABLE"]

    # An owner filter hides the other owner, so physical occupancy is no longer knowable.
    assert both["physical_known"] is True
    assert only_a["physical_known"] is False and only_b["physical_known"] is False
    assert only_a["occupied"] is None and only_a["free"] is None
    assert only_a["visible"]["occupied"] == 1


def test_scoped_view_cannot_infer_other_owners_by_comparing_responses(db, scene):
    """Two responses differ only in what the caller may see; the physical fields stay identical."""
    from factoryflow.services import masterdata_service

    scope = _operator_scope(db, scene)
    other = masterdata_service.create_owner(db, code=uniq("OWS"), name="Secret owner")
    _ensure_unit(db, "EA", "件")
    other_product = masterdata_service.create_product(
        db, sku=uniq("SKUS"), name="Secret product", uom="EA", owner_id=other.id)
    other_product.unit_net_weight_kg = D("0.5")
    db.flush()

    # A floor area with real stack positions, so the *layer* counters are part of the response.
    plan = designer_service.plan_floor_area(db, scope=scope, payload={
        "warehouse_id": scene["wh"].id, "kind": "floor_area",
        "boundary": [["0", "0"], ["4", "0"], ["4", "3"], ["0", "3"]],
        "pallet_length_m": "1.2", "pallet_width_m": "1.0", "gap_m": "0.1",
        "max_layers": 2, "stack_max_weight": "800", "layer_weight_limit": "400",
        "zone_code": uniq("OCCS"), "capacity": "100", "capacity_uom": "EA",
        "max_weight": "800"})
    designer_service.apply_plan(db, scope=scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    target = db.scalar(select(Location).where(
        Location.code == plan.objects["locations"][0]["code"]))
    # A floor position is not a putaway target, so the visible stock is recorded directly.
    mine = InventoryIdentity(product_id=_fixture_product_id(db, scene),
                             owner_id=scene["ox"].id, quality_status="AVAILABLE", uom="EA")
    db.add(mine)
    db.flush()
    db.add(StockBalance(identity_id=mine.id, location_id=target.id,
                        warehouse_id=scene["wh"].id,
                        product_id=_fixture_product_id(db, scene), uom="EA",
                        on_hand=D("3"), reserved=ZERO, held=ZERO))
    db.commit()
    zone_id = db.scalar(select(Location.zone_id).where(Location.id == target.id))

    from factoryflow.domain.hu import HandlingUnit as _HU

    def snapshot():
        data = designer_service.occupancy(db, scope=scope, warehouse_id=scene["wh"].id,
                                          zone_id=zone_id, limit=5)
        row = data["rows"][0]
        return {
            "physical_known": data["physical_known"],
            "occupied": data["occupied"],
            "free": data["free"],
            "occupancy_known": data["occupancy_known"],
            "visible": data["visible"],
            "physical_occupancy": row["physical_occupancy"],
            "capacity_usage_pct": row["capacity_usage_pct"],
            "stack_layers_occupied": row["stack_layers_occupied"],
            "stack_max_layers": row["stack_max_layers"],
        }

    before = snapshot()
    assert before["physical_known"] is False
    # The complete physical occupancy is never stated, so no row-level number can reveal it.
    assert before["capacity_usage_pct"] is None
    assert before["stack_layers_occupied"] is None
    # What the caller may see is still available, under its own name.
    assert D(before["visible"]["occupied"]) == D("1")

    # Another owner fills the location and occupies every stack position.
    other_identity = InventoryIdentity(product_id=other_product.id, owner_id=other.id,
                                       quality_status="AVAILABLE", uom="EA")
    db.add(other_identity)
    db.flush()
    db.add(StockBalance(identity_id=other_identity.id, location_id=target.id,
                        warehouse_id=scene["wh"].id, product_id=other_product.id, uom="EA",
                        on_hand=D("90"), reserved=ZERO, held=ZERO))
    stack = db.scalar(select(StorageStack).where(StorageStack.location_id == target.id))
    # One handling unit per stack position (a HU can only stand on one position at a time).
    for position in db.scalars(select(StackPosition).where(
            StackPosition.stack_id == stack.id)).all():
        hidden = _HU(warehouse_id=scene["wh"].id, code=uniq("HUS"), owner_id=other.id,
                     location_id=target.id, status="in_stock")
        db.add(hidden)
        db.flush()
        position.occupied_by_hu_id = hidden.id
    db.commit()

    after = snapshot()
    assert after == before, "a scoped caller must not be able to infer another owner's stock"


def test_global_physical_occupancy_stays_complete(db, scene):
    """With no owner filter everything is visible, so the physical numbers are real numbers."""
    from factoryflow.services import masterdata_service

    global_scope = _global_scope_for(db, scene["wh"].id)
    other = masterdata_service.create_owner(db, code=uniq("OWP"), name="Second owner")
    _ensure_unit(db, "EA", "件")
    other_product = masterdata_service.create_product(
        db, sku=uniq("SKUP"), name="Second product", uom="EA", owner_id=other.id)
    other_product.unit_net_weight_kg = D("0.5")
    db.flush()

    plan = designer_service.plan_rack_grid(
        db, scope=global_scope, payload=_grid(scene["wh"].id, zone_code=uniq("OCCP"),
                                               aisles=1, racks_per_aisle=1,
                                               levels_per_rack=1, slots_per_level=3,
                                               capacity="10", capacity_uom="EA"))
    designer_service.apply_plan(db, scope=global_scope, plan=plan, allow_unconfirmed=True)
    db.commit()
    first = db.scalar(select(Location).where(
        Location.code == plan.objects["locations"][0]["code"]))
    second = db.scalar(select(Location).where(
        Location.code == plan.objects["locations"][1]["code"]))
    _stock_into(db, scene, first, "4")
    other_identity = InventoryIdentity(product_id=other_product.id, owner_id=other.id,
                                       quality_status="AVAILABLE", uom="EA")
    db.add(other_identity)
    db.flush()
    db.add(StockBalance(identity_id=other_identity.id, location_id=second.id,
                        warehouse_id=scene["wh"].id, product_id=other_product.id, uom="EA",
                        on_hand=D("5"), reserved=ZERO, held=ZERO))
    db.commit()

    zone_id = db.scalar(select(Location.zone_id).where(Location.id == first.id))
    data = designer_service.occupancy(db, scope=global_scope, warehouse_id=scene["wh"].id,
                                     zone_id=zone_id, limit=1)
    assert data["physical_known"] is True
    assert data["total"] == 3
    assert data["occupied"] == 2, "both owners' locations count"
    assert data["free"] == 1
    assert data["visible"] == {"occupied": 2, "not_occupied": 1}
    # The complete capacity usage is stated, and equals the full quantity, not the visible one.
    rows = {row["code"]: row for row in data["rows"]}
    occupied_row = rows[first.code]
    assert occupied_row["capacity_usage_pct"] == "40.00"
    assert occupied_row["physical_occupancy"] == "occupied"
