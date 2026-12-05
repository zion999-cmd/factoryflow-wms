"""P0005.2 — packing unit lifecycle, repacking and box-level traceability over HTTP."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit, HuRelation
from factoryflow.domain.models import InventoryIdentity, StockBalance, StockLedger
from factoryflow.domain.outbound import PackingUnit, Shipment
from factoryflow.services import hu_service, outbound_service, packing_unit_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00051_http_outbound import _stage, _stocked  # noqa: F401  (fixtures)

D = Decimal


def _on_hand(db) -> Decimal:
    return sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))


def _hu_for(db, scene, identity):
    return db.get(HandlingUnit, identity.hu_id) if identity.hu_id else None


def _stocked_hu(db, scene, qty=10):
    """Stock loaded into an HU with no open reservation: the case unpack/repack handles."""
    _stage(db, scene)
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type="pallet", warehouse_id=scene["wh"].id)
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    lines = [PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                         qty_change=D(qty), uom="EA", movement_type="receipt",
                         owner_id=scene["ox"].id, hu_id=hu.id)]
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash(lines),
         lines=lines)
    db.commit()
    hu.location_id = scene["bin"].id
    db.commit()
    assert hu_service.content_total(db, hu, include_nested=True) == D(qty)
    return hu


def _prepared(db, client, headers, scene, qty=20):
    """Stock loaded into an HU, picked to the stage, plus a draft shipment."""
    stage = _stage(db, scene)
    _stocked(db, client, headers, scene, qty)
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type="pallet", warehouse_id=scene["wh"].id)
    db.commit()
    if identity.hu_id is None:
        balance = db.scalar(select(StockBalance).where(
            StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
        hu_service.load(db, hu=hu, location_id=balance.location_id,
                        identity_id=identity.id, qty=D(qty), command_ref=uniq("load"))
        db.commit()
        hu.location_id = balance.location_id
        identity = db.scalar(select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene["product"].id,
            InventoryIdentity.hu_id == hu.id, InventoryIdentity.owner_id == scene["ox"].id))
        db.commit()
    assert hu_service.content_total(db, hu, include_nested=True) == D(qty), \
        "the HU really carries the stock before packing starts"

    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": str(qty)}]})
    assert order.status_code == 200, order.text
    order_id = order.json()["result"]["order_id"]
    assert call(client, headers, "CAP-OUT-002", {"order_id": order_id,
                                                "command_ref": uniq("a")}).status_code == 200
    assert call(client, headers, "CAP-OUT-003", {"order_id": order_id,
                                                "command_ref": uniq("r")}).status_code == 200
    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                             staging_location_id=stage.id)
    db.commit()
    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "picker"})
    from factoryflow.domain.task import TaskLine

    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    call(client, headers, "CAP-OUT-004", {"task_id": pick.id, "line_no": line_no})
    assert call(client, headers, "CAP-OUT-004", {"task_id": pick.id}).status_code == 200
    db.expire_all()
    order_view = call(client, headers, "CAP-OUT-009", {"order_id": order_id}).json()[
        "result"]["order"]
    binding = order_view["lines"][0]["bindings"][0]
    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding["id"], "qty": D(qty)}], actor="test",
    )
    db.commit()
    db.expire_all()
    return stage, identity, order_id, order_view, shipment, hu


def test_packing_unit_lifecycle_conserves_stock(db, scene):
    client, headers = http(db), operator(db, scene)
    stage, identity, order_id, _view, shipment, hu = _prepared(db, client, headers, scene, 20)
    total_before = _on_hand(db)
    code = uniq("PU")

    opened = call(client, headers, "CAP-OUT-012", {"action": "open", "code": code,
                                                  "hu_id": hu.id})
    assert opened.status_code == 200, opened.text
    assert opened.json()["result"]["unit"]["state"] == "open"

    sealed = call(client, headers, "CAP-OUT-012", {"action": "seal", "code": code})
    assert sealed.status_code == 200, sealed.text
    assert D(sealed.json()["result"]["content"]) == D(20)
    # Sealing is a fact, not a stock move.
    assert _on_hand(db) == total_before

    reopened = call(client, headers, "CAP-OUT-012", {"action": "reopen", "code": code,
                                                    "reason": "count mismatch"})
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["result"]["unit"]["state"] == "open"
    assert call(client, headers, "CAP-OUT-012",
                {"action": "seal", "code": code}).status_code == 200

    linked = call(client, headers, "CAP-OUT-012", {
        "action": "link_shipment", "code": code, "shipment_id": shipment.id})
    assert linked.status_code == 200, linked.text
    assert linked.json()["result"]["unit"]["shipment"]["shipment_no"] == shipment.shipment_no

    shipped = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment.id})
    assert shipped.status_code == 200, shipped.text
    db.expire_all()
    unit = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    assert unit.state == "shipped", "the shipment carries its boxes with it"
    assert _on_hand(db) == total_before - D(20)

    # Box-level trace in both directions: the unit still knows its HU and shipment,
    # and after shipping it no longer claims to hold stock.
    trace = call(client, headers, "CAP-OUT-012", {"action": "describe", "code": code})
    assert trace.status_code == 200
    described = trace.json()["result"]["unit"]
    assert described["shipment"]["shipment_no"] == shipment.shipment_no
    assert described["shipment"]["state"] == "shipped"
    assert described["hu"]["code"] == hu.code
    assert described["contents"] == [], "shipped stock is gone; the trace is not a ledger"
    assert any(row["kind"] in ("load", "pick", "merge", "repack")
               for row in described["relations"])
    from factoryflow.audit.models import AuditEvent

    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert {"packing_unit.opened", "packing_unit.sealed", "packing_unit.reopened",
            "packing_unit.linked"} <= actions


def test_seal_refuses_empty_hu_and_spec_mismatch(db, scene):
    client, headers = http(db), operator(db, scene)
    stage, identity, _order, _view, _shipment, hu = _prepared(db, client, headers, scene, 12)

    empty = HandlingUnit(code=uniq("EMPTY"), owner_id=scene["ox"].id,
                        hu_type="pallet", warehouse_id=scene["wh"].id, status="empty")
    db.add(empty)
    db.commit()
    db.add(PackingUnit(code=uniq("PU"), hu_id=empty.id, warehouse_id=scene["wh"].id,
                       state="open"))
    db.commit()
    code = db.scalars(select(PackingUnit).where(PackingUnit.hu_id == empty.id)).first().code
    refused = call(client, headers, "CAP-OUT-012", {"action": "seal", "code": code})
    assert refused.status_code in (400, 422), refused.text
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == code)).state == "open"

    # A spec that declares another quantity is refused rather than silently accepted.
    from factoryflow.services import packaging_service

    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                         code=uniq("BOX"), qty_per=D(5),
                                         uom=scene["product"].uom)
    db.commit()
    mismatch = call(client, headers, "CAP-OUT-012", {
        "action": "open", "code": uniq("PU"), "hu_id": hu.id,
        "packaging_spec_id": spec.id})
    assert mismatch.status_code == 200, mismatch.text
    mismatch_code = mismatch.json()["result"]["unit"]["code"]
    # 1 box of 5 against 12 units of content: refused, nothing sealed.
    bad = call(client, headers, "CAP-OUT-012", {"action": "seal", "code": mismatch_code})
    assert bad.status_code == 422, bad.text
    assert "spec declares" in bad.text
    db.expire_all()
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == mismatch_code)).state == "open"

    # A spec that does match seals the box, and the successful match is asserted exactly.
    # The retried unit is cancelled first: one HU carries one live packing unit.
    assert call(client, headers, "CAP-OUT-012",
                {"action": "cancel", "code": mismatch_code,
                 "reason": "spec correction"}).status_code == 200
    exact = packaging_service.create_spec(db, product_id=scene["product"].id,
                                          code=uniq("BOX4"), qty_per=D(4),
                                          uom=scene["product"].uom)
    db.commit()
    matched = call(client, headers, "CAP-OUT-012", {
        "action": "open", "code": uniq("PU"), "hu_id": hu.id,
        "packaging_spec_id": exact.id})
    assert matched.status_code == 200, matched.text
    matched_code = matched.json()["result"]["unit"]["code"]
    sealed = call(client, headers, "CAP-OUT-012", {
        "action": "seal", "code": matched_code, "packages": "3"})
    assert sealed.status_code == 200, sealed.text
    assert D(sealed.json()["result"]["content"]) == D(12)
    db.expire_all()
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == matched_code)).state == "sealed"


def test_unpack_moves_stock_and_closes_the_unit(db, scene):
    client, headers = http(db), operator(db, scene)
    hu = _stocked_hu(db, scene, 8)
    target = HandlingUnit(code=uniq("TGT"), owner_id=scene["ox"].id, hu_type="pallet",
                         warehouse_id=scene["wh"].id, status="empty",
                         location_id=hu.location_id)
    db.add(target)
    db.commit()
    code = uniq("PU")
    call(client, headers, "CAP-OUT-012", {"action": "open", "code": code, "hu_id": hu.id})
    call(client, headers, "CAP-OUT-012", {"action": "seal", "code": code})
    before = _on_hand(db)

    unpacked = call(client, headers, "CAP-OUT-012", {
        "action": "unpack", "code": code, "target_hu_id": target.id})
    assert unpacked.status_code == 200, unpacked.text
    assert D(unpacked.json()["result"]["moved"]) == D(8)
    db.expire_all()
    assert _on_hand(db) == before, "unpacking conserves quantity"
    assert hu_service.content_total(db, hu, include_nested=True) == D(0)
    assert hu_service.content_total(db, target, include_nested=True) == D(8)
    assert db.scalar(select(PackingUnit).where(PackingUnit.code == code)).state == "unpacked"
    # A closed unit refuses further use.
    assert call(client, headers, "CAP-OUT-012", {"action": "seal", "code": code}).status_code \
        in (400, 422)


def test_repack_creates_a_replacement_and_records_the_chain(db, scene):
    client, headers = http(db), operator(db, scene)
    hu = _stocked_hu(db, scene, 10)
    code, new_code = uniq("PU"), uniq("HU")
    call(client, headers, "CAP-OUT-012", {"action": "open", "code": code, "hu_id": hu.id})
    before = _on_hand(db)
    repacked = call(client, headers, "CAP-OUT-012", {
        "action": "repack", "code": code, "new_code": new_code, "hu_type": "carton"})
    assert repacked.status_code == 200, repacked.text
    assert D(repacked.json()["result"]["moved"]) == D(10)
    db.expire_all()
    assert _on_hand(db) == before, "repacking conserves quantity"
    old = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    new = db.scalar(select(PackingUnit).where(PackingUnit.code == f"{new_code}#PU"))
    assert old.state == "repacked" and new.state == "open"
    assert new.repack_of_id == old.id
    relations = db.scalars(select(HuRelation)).all()
    assert any(row.from_hu_id == hu.id and row.kind in ("merge", "repack")
               for row in relations), "the HU move is recorded"
    trace = call(client, headers, "CAP-OUT-012", {"action": "describe",
                                                 "code": new.code}).json()["result"]["unit"]
    assert trace["repack_of"] == old.id
    assert D(sum(D(item["qty"]) for item in trace["contents"])) == D(10)


def test_cancel_is_refused_after_shipping(db, scene):
    client, headers = http(db), operator(db, scene)
    stage, identity, _order, _view, shipment, hu = _prepared(db, client, headers, scene, 4)
    code = uniq("PU")
    call(client, headers, "CAP-OUT-012", {"action": "open", "code": code, "hu_id": hu.id})
    call(client, headers, "CAP-OUT-012", {"action": "seal", "code": code})
    call(client, headers, "CAP-OUT-012", {"action": "link_shipment", "code": code,
                                          "shipment_id": shipment.id})
    assert call(client, headers, "CAP-OUT-005",
                {"shipment_id": shipment.id}).status_code == 200
    db.expire_all()
    refused = call(client, headers, "CAP-OUT-012", {"action": "cancel", "code": code,
                                                   "reason": "customer cancelled"})
    assert refused.status_code in (400, 409, 422), refused.text
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == code)).state == "shipped"

    # A unit that never shipped can still be cancelled, and its stock is untouched.
    other_hu = hu
    second = uniq("PU")
    call(client, headers, "CAP-OUT-012", {"action": "open", "code": second,
                                         "hu_id": other_hu.id})
    assert call(client, headers, "CAP-OUT-012", {"action": "cancel", "code": second,
                                                "reason": "wrong box"}).status_code == 200


def test_packing_requires_permission_and_scope(db, scene):
    client, headers = http(db), operator(db, scene)
    stage, identity, _order, _view, _shipment, hu = _prepared(db, client, headers, scene, 6)
    reader = operator(db, scene, permissions=("stock.read",))
    code = uniq("PU")
    assert call(client, reader, "CAP-OUT-012", {"action": "open", "code": code,
                                               "hu_id": hu.id}).status_code == 404

    # A principal that owns a different owner scope cannot pack someone else's HU: the
    # refusal is a 404 (not "forbidden with details") so nothing leaks about the HU.
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other owner")
    db.add(other)
    db.commit()
    foreign = operator(db, scene, owner=other.id)
    refused = call(client, foreign, "CAP-OUT-012",
                   {"action": "open", "code": uniq("PU"), "hu_id": hu.id})
    assert refused.status_code in (403, 404), refused.text
    assert hu.code not in refused.text


def test_repack_is_refused_while_the_hu_carries_open_allocations(db, scene):
    """A box under an open outbound allocation cannot be repacked behind its back."""
    client, headers = http(db), operator(db, scene)
    stage, identity, order_id, _view, _shipment, hu = _prepared(db, client, headers,
                                                                scene, 5)
    code = uniq("PU")
    assert call(client, headers, "CAP-OUT-012",
                {"action": "open", "code": code, "hu_id": hu.id}).status_code == 200
    refused = call(client, headers, "CAP-OUT-012", {
        "action": "repack", "code": code, "new_code": uniq("HU")})
    assert refused.status_code == 409, refused.text
    assert "allocation" in refused.text
    db.expire_all()
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == code)).state == "open"
