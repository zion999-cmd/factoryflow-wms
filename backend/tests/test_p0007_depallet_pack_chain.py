"""脱托链（整托 → 脱托散件 → 装箱容器 → 撤装回散件）的完整身份转换与精确证明。

A pallet is picked in part (I-B6): the picked pieces become loose staged stock and the pallet
keeps only what was not picked. From there the pieces can be packed into a box, taken out again
and packed once more - each step a real identity transition whose proof is one specific posting:

* the pick posting recorded on the staging binding (and its pick task line of *this* allocation)
  proves that the loose stock came off this allocation's container;
* the packing event and its two conserving rows prove that the box holds that loose stock, or
  the loose stock the pick produced;
* unpacking returns to the identity that was packed - the loose pieces, never the pallet.
"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.outbound import (
    OutboundAllocation,
    OutboundLine,
    PackingUnit,
    StagingBinding,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.services import (
    equipment_service,
    hu_service,
    inventory_service,
    outbound_service,
    packing_unit_service,
    reservation_service,
    stack_service,
    staging_pack_service,
    task_service,
)
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage
from test_p00052_container_flows import _stock_in
from test_p0007_packing import draft, ok, open_box, pack, pick
from test_p00053_resources import _weigh

PREVIEW, APPLY = "CAP-OUT-017", "CAP-OUT-018"


# --------------------------------------------------------------------------- helpers

def invariants(db, scene) -> list[dict]:
    return (task_service.task_invariant_violations(db)
            + inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id)
            + outbound_service.outbound_invariant_violations(db))


def balance(db, location, identity_id):
    from factoryflow.domain.models import StockBalance

    db.expire_all()
    return db.scalar(select(StockBalance).where(
        StockBalance.location_id == location.id, StockBalance.identity_id == identity_id))


def identity_of(db, identity_id):
    from factoryflow.domain.models import InventoryIdentity

    db.expire_all()
    return db.get(InventoryIdentity, identity_id)


def warehouse_on_hand(db, scene) -> D:
    """On-hand in this test's own warehouse (other tests share the database)."""
    from factoryflow.domain.models import Location, StockBalance

    db.expire_all()
    return D(db.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0))
        .join(Location, Location.id == StockBalance.location_id)
        .where(Location.warehouse_id == scene["wh"].id)) or 0)


def depalletised(db, scene):
    """A pallet of 100 with 40 picked to the stage: the pieces are loose stock now."""
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    order_id, binding = pick(db, scene, client, auth, stage, 40)
    db.expire_all()
    return client, auth, stage, pallet, order_id, binding


def stop_residual(client, auth, order_id):
    plan = ok(client, auth, PREVIEW, {"order_id": order_id, "action": "stop"})
    return ok(client, auth, APPLY, {"order_id": order_id, "action": "stop",
                                    "digest": plan["digest"], "reason": "客户确认余量不再交付"})


# ----------------------------------------------- 1. depalletised -> packed -> unpacked -> shipped

def test_depalletised_pieces_pack_unpack_repack_seal_and_ship(db, scene):
    client, auth, stage, pallet, order_id, binding = depalletised(db, scene)
    loose = identity_of(db, binding.identity_id)
    pallet_identity = db.scalar(select(OutboundAllocation).where(
        OutboundAllocation.id == binding.allocation_id)).identity_id
    assert loose.hu_id is None and loose.id != pallet_identity

    # --- pack 20 of the 40 loose pieces into a box (the allocation stays on the pallet)
    code, box = open_box(db, scene, client, auth)
    first = ok(client, auth, "CAP-OUT-012", pack(code, order_id, binding.id, 20))
    db.expire_all()
    loose_binding = db.get(StagingBinding, binding.id)
    packed = db.get(StagingBinding, first["binding_id"])
    assert (loose_binding.qty, loose_binding.identity_id, loose_binding.hu_id) == (
        D("20"), loose.id, None)
    assert (packed.qty, packed.hu_id, packed.packing_unit_id) == (D("20"), box.id, first["unit"]["id"])
    box_identity = packed.identity_id
    assert identity_of(db, box_identity).hu_id == box.id
    assert balance(db, stage, box_identity).on_hand == D("20")
    assert balance(db, stage, loose.id).on_hand == D("20")
    allocation = db.get(OutboundAllocation, binding.allocation_id)
    # the proof is the pick posting recorded on both rows (split by packing keeps provenance)
    assert loose_binding.pick_command_id is not None
    assert packed.pick_command_id == loose_binding.pick_command_id
    assert staging_pack_service.valid_binding(db, allocation, packed)

    # --- unpack: the pieces go back to the loose identity they were packed from, not the pallet
    ok(client, auth, "CAP-OUT-012", pack(code, order_id, packed.id, 20, unload=True))
    db.expire_all()
    unpacked = db.get(StagingBinding, packed.id)
    assert (unpacked.identity_id, unpacked.hu_id, unpacked.packing_unit_id) == (loose.id, None, None)
    assert identity_of(db, unpacked.identity_id).hu_id is None, "not the pallet identity"
    assert balance(db, stage, loose.id).on_hand == D("40")
    assert balance(db, stage, loose.id).reserved == D("40")
    assert hu_service.contents(db, box) == []
    assert staging_pack_service.valid_binding(db, allocation, unpacked)
    assert invariants(db, scene) == []

    # --- pack again, seal, link and ship the 20
    again = ok(client, auth, "CAP-OUT-012", pack(code, order_id, unpacked.id, 20))
    db.expire_all()
    shipped_binding = db.get(StagingBinding, again["binding_id"])
    assert shipped_binding.identity_id == box_identity and shipped_binding.hu_id == box.id
    ok(client, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    shipment = ok(client, auth, "CAP-WEB-010", draft(order_id, shipped_binding.id, 20))
    ok(client, auth, "CAP-OUT-012", {"action": "link_shipment", "code": code,
                                     "shipment_id": shipment["shipment_id"]})
    ok(client, auth, "CAP-OUT-005", {"shipment_id": shipment["shipment_id"]})
    db.expire_all()
    assert db.get(PackingUnit, first["unit"]["id"]).state == "shipped"
    assert hu_service.contents(db, box) == []
    assert balance(db, stage, box_identity) is None or balance(db, stage, box_identity).on_hand == 0
    # 20 pieces left the building; the other 20 are still loose at the stage on the same claim
    assert balance(db, stage, loose.id).on_hand == D("20")
    assert balance(db, scene["bin"], pallet_identity).on_hand == D("60")

    # --- put the remaining 20 back onto their pallet (returns to the pallet identity)
    plan = ok(client, auth, "CAP-OUT-020", {"order_id": order_id})
    assert plan["returns"][0]["hu_code"] == pallet.code
    observed = [{k: row[k] for k in ("step", "to_code", "qty", "hu_code", "serial_no")
                 if row[k] is not None} for row in plan["returns"]]
    ok(client, auth, "CAP-OUT-021", {"order_id": order_id, "digest": plan["digest"],
                                     "reason": "余量退回原托", "observed": observed})
    db.expire_all()
    assert hu_service.content_total(db, db.get(HandlingUnit, pallet.id)) == D("80")
    assert balance(db, scene["bin"], pallet_identity).on_hand == D("80")

    # --- the residual demand is waived (余量处置), and the whole chain conserved the stock
    stop_residual(client, auth, order_id)
    db.expire_all()
    order_line = db.get(OutboundLine, db.get(OutboundAllocation, binding.allocation_id).order_line_id)
    assert (order_line.shipped_qty, order_line.waived_qty) == (D("20"), D("20"))
    total = warehouse_on_hand(db, scene)
    assert total == D("80"), "100 on the pallet minus the 20 really shipped"
    assert invariants(db, scene) == []


# -------------------------------------------------------- 2. two orders on one pallet: separate proofs

def test_two_orders_on_one_pallet_keep_separate_pick_proofs(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    first_order, first = pick(db, scene, client, auth, stage, 40)
    second_order, second = pick(db, scene, client, auth, stage, 30)

    db.expire_all()
    # both picks stage onto the same loose identity, but each binding has its own proof
    assert first.identity_id == second.identity_id
    assert first.pick_command_id != second.pick_command_id
    first_alloc = db.get(OutboundAllocation, first.allocation_id)
    second_alloc = db.get(OutboundAllocation, second.allocation_id)
    assert staging_pack_service.valid_binding(db, first_alloc, first)
    assert staging_pack_service.valid_binding(db, second_alloc, second)

    # An order's binding cannot borrow the other order's pick posting as its proof, nor
    # prove anything without one. The forged values live only in a savepoint that is rolled
    # back: no forged fact is ever committed, and the test session holds no write lock when
    # the HTTP calls below run (a second connection would otherwise wait on it forever).
    tamper = db.begin_nested()
    try:
        borrowed = db.get(StagingBinding, second.id)
        borrowed.pick_command_id = first.pick_command_id
        db.flush()
        assert not staging_pack_service.valid_binding(db, second_alloc, borrowed)
        borrowed.pick_command_id = None
        db.flush()
        assert not staging_pack_service.valid_binding(db, second_alloc, borrowed)
    finally:
        tamper.rollback()
    db.rollback()
    db.expire_all()
    assert db.get(StagingBinding, second.id).pick_command_id == second.pick_command_id
    assert staging_pack_service.valid_binding(
        db, db.get(OutboundAllocation, second.allocation_id), db.get(StagingBinding, second.id))

    # packing order A's 20 leaves order B's claim and proof exactly as they were
    code, box = open_box(db, scene, client, auth)
    packed = ok(client, auth, "CAP-OUT-012", pack(code, first_order, first.id, 20))
    db.expire_all()
    assert staging_pack_service.valid_binding(
        db, db.get(OutboundAllocation, second.allocation_id), db.get(StagingBinding, second.id))
    assert balance(db, stage, second.identity_id).on_hand == D("50")
    assert balance(db, stage, second.identity_id).reserved == D("50"), "20 (A) + 30 (B)"
    # order B cannot pack or unpack order A's binding
    assert call(client, auth, "CAP-OUT-012", pack(code, second_order, first.id, 10)).status_code == 409
    assert call(client, auth, "CAP-OUT-012", pack(code, second_order, packed["binding_id"], 20,
                                                   unload=True)).status_code == 409

    # order B takes its 30 back to the pallet, order A's packed 20 stays in its box
    second_plan = ok(client, auth, "CAP-OUT-020", {"order_id": second_order})
    observed = [{k: row[k] for k in ("step", "to_code", "qty", "hu_code", "serial_no")
                 if row[k] is not None} for row in second_plan["returns"]]
    ok(client, auth, "CAP-OUT-021", {"order_id": second_order, "digest": second_plan["digest"],
                                     "reason": "B 单退回原托", "observed": observed})
    db.expire_all()
    # 100 on the pallet, 40 (A) and 30 (B) picked off it, 30 of B's put back: 60 on the pallet
    assert hu_service.content_total(db, db.get(HandlingUnit, pallet.id)) == D("60")
    assert balance(db, stage, second.identity_id).on_hand == D("20"), "only A's loose 20 left"
    assert balance(db, stage, second.identity_id).reserved == D("20")
    assert invariants(db, scene) == []


# -------------------------------------------------- 3. multi-product and multi-lot containers

def test_mixed_pallet_is_picked_by_real_identity(db, scene):
    """A pallet holding two products: picking one product whole is still a split, not a move."""
    from factoryflow.domain.masterdata import Lot
    from factoryflow.domain.models import InventoryIdentity, Product

    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=60)          # first product, 60
    other = Product(sku=uniq("SKU2"), name="Second", uom="EA", owner_id=scene["ox"].id,
                    batch_tracked=True)
    db.add(other)
    db.flush()
    lot = Lot(product_id=other.id, code=uniq("LOT"))
    db.add(lot)
    db.flush()
    line = PostingLine(location_id=scene["bin"].id, product_id=other.id, qty_change=D("40"),
                       uom="EA", movement_type="receipt", owner_id=scene["ox"].id,
                       hu_id=pallet.id, batch=lot.code)
    post(db, command_ref=uniq("rcv2"), payload_hash=compute_payload_hash([line]), lines=[line])
    db.commit()
    db.expire_all()
    second_identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == other.id))
    assert hu_service.content_total(db, db.get(HandlingUnit, pallet.id)) == D("100")

    # order 1: pick the first product's 60 (all of that identity, but not all of the pallet)
    order_one = ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "60"}]})["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ok(client, auth, cap, {"order_id": order_one, "command_ref": uniq("res")})
    task = outbound_service.create_pick_task(db, order_id=order_one, staging_location_id=stage.id)
    db.commit()
    ok(client, auth, "CAP-TASK-008", {"task_id": task.id, "assignee": "picker"})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id, "line_no": task.lines[0].line_no})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id})
    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == scene["bin"].id, "the pallet still holds the other product"
    assert hu_service.content_total(db, pallet) == D("40")
    assert hu_service.contents(db, pallet)[0]["product_id"] == other.id
    staged = db.scalars(select(StagingBinding).join(OutboundLine).where(
        OutboundLine.order_id == order_one)).one()
    assert identity_of(db, staged.identity_id).hu_id is None
    assert identity_of(db, staged.identity_id).product_id == scene["product"].id
    assert balance(db, stage, staged.identity_id).on_hand == D("60")
    assert invariants(db, scene) == []

    # now the pallet holds only the second product's 40: picking all of it moves the pallet
    _o, second_binding = _pick_specific(db, scene, client, auth, stage, other.id, 40)
    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == stage.id, "now the whole content is picked: the pallet moves"
    assert second_binding.identity_id == second_identity.id
    assert second_binding.hu_id == pallet.id
    assert invariants(db, scene) == []


def _pick_specific(db, scene, client, auth, stage, product_id: int, qty: int):
    """Pick one named product (its own outbound line) and return (order_id, binding)."""
    order_id = ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": product_id, "qty": str(qty)}]})["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ok(client, auth, cap, {"order_id": order_id, "command_ref": uniq("res")})
    task = outbound_service.create_pick_task(db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    ok(client, auth, "CAP-TASK-008", {"task_id": task.id, "assignee": "picker"})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id, "line_no": task.lines[0].line_no})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id})
    db.expire_all()
    binding = db.scalars(select(StagingBinding).join(OutboundLine).where(
        OutboundLine.order_id == order_id)).one()
    return order_id, binding


def test_multi_lot_pallet_keeps_each_lot_when_picked_in_part(db, scene):
    """Two lots on one pallet: a partial pick of one lot stages that lot only."""
    from factoryflow.domain.masterdata import Lot
    from factoryflow.domain.models import InventoryIdentity

    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    product = db.get(type(scene["product"]), scene["product"].id)
    product.batch_tracked = True
    pallet = _stock_in(db, scene, hu_type="pallet", qty=30)      # lot-less 30
    lot_a, lot_b = Lot(product_id=product.id, code=uniq("LA")), Lot(product_id=product.id,
                                                                    code=uniq("LB"))
    db.add_all([lot_a, lot_b])
    db.flush()
    for lot, qty in ((lot_a, 40), (lot_b, 30)):
        line = PostingLine(location_id=scene["bin"].id, product_id=product.id,
                           qty_change=D(qty), uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id, hu_id=pallet.id, batch=lot.code)
        post(db, command_ref=uniq("lot"), payload_hash=compute_payload_hash([line]), lines=[line])
    db.commit()
    db.expire_all()
    lot_a_identity = db.scalar(select(InventoryIdentity).where(InventoryIdentity.lot_id == lot_a.id))
    assert lot_a_identity is not None
    assert hu_service.content_total(db, db.get(HandlingUnit, pallet.id)) == D("100")

    _order, binding = _pick_specific_lot(db, scene, client, auth, stage, lot_a.code, 25)
    db.expire_all()
    staged = identity_of(db, binding.identity_id)
    assert staged.hu_id is None and staged.lot_id == lot_a.id, "the picked pieces keep their lot"
    assert balance(db, stage, staged.id).on_hand == D("25")
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == scene["bin"].id
    assert hu_service.content_total(db, pallet) == D("75")
    remaining = {item["lot_id"]: D(item["qty"]) for item in hu_service.contents(db, pallet)}
    assert remaining == {None: D("30"), lot_a.id: D("15"), lot_b.id: D("30")}
    assert invariants(db, scene) == []


def _pick_specific_lot(db, scene, client, auth, stage, lot_code: str, qty: int):
    order_id = ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": str(qty), "lot_code": lot_code}]})[
        "order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ok(client, auth, cap, {"order_id": order_id, "command_ref": uniq("res")})
    task = outbound_service.create_pick_task(db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    ok(client, auth, "CAP-TASK-008", {"task_id": task.id, "assignee": "picker"})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id, "line_no": task.lines[0].line_no})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id})
    db.expire_all()
    binding = db.scalars(select(StagingBinding).join(OutboundLine).where(
        OutboundLine.order_id == order_id)).one()
    return order_id, binding


# ------------------------------------------- 4. sealed and nested containers cannot be picked

def test_sealed_container_cannot_be_picked_from(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    carton = _stock_in(db, scene, hu_type="carton", qty=50)
    unit = packing_unit_service.open_unit(db, code=uniq("PU"), hu=carton)
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    order_id = ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "20"}]})["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ok(client, auth, cap, {"order_id": order_id, "command_ref": uniq("res")})
    task = outbound_service.create_pick_task(db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    ok(client, auth, "CAP-TASK-008", {"task_id": task.id, "assignee": "picker"})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id, "line_no": task.lines[0].line_no})
    refused = call(client, auth, "CAP-OUT-004", {"task_id": task.id})
    assert refused.status_code == 409, refused.text
    assert "sealed" in refused.text
    db.expire_all()
    assert hu_service.content_total(db, db.get(HandlingUnit, carton.id)) == D("50")
    assert db.get(HandlingUnit, carton.id).location_id == scene["bin"].id
    assert not db.scalars(select(StagingBinding).join(OutboundLine).where(
        OutboundLine.order_id == order_id)).all()
    assert invariants(db, scene) == []


def test_nested_container_cannot_be_picked_in_part_or_out_of_its_parent(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    child = _stock_in(db, scene, hu_type="carton", qty=20)
    parent = hu_service.create_hu(db, code=uniq("PAR"), owner_id=scene["ox"].id,
                                  hu_type="pallet", warehouse_id=scene["wh"].id)
    parent.location_id = scene["bin"].id
    db.commit()
    hu_service.nest(db, hu=child, parent=parent)
    db.commit()
    order_id = ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "10"}]})["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ok(client, auth, cap, {"order_id": order_id, "command_ref": uniq("res")})
    task = outbound_service.create_pick_task(db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    ok(client, auth, "CAP-TASK-008", {"task_id": task.id, "assignee": "picker"})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id, "line_no": task.lines[0].line_no})
    refused = call(client, auth, "CAP-OUT-004", {"task_id": task.id})
    assert refused.status_code == 422, refused.text
    assert "嵌套" in refused.text
    db.expire_all()
    assert db.get(HandlingUnit, child.id).location_id == scene["bin"].id
    assert db.get(HandlingUnit, child.id).parent_hu_id == parent.id
    assert hu_service.content_total(db, db.get(HandlingUnit, child.id)) == D("20")
    assert not db.scalars(select(StagingBinding).join(OutboundLine).where(
        OutboundLine.order_id == order_id)).all()
    assert invariants(db, scene) == []


# ------------------------------------- 5. returning to the container: reachability, state, freeze

def _own_pallet(db, scene, qty=100):
    """A pallet of its own HU type, so disabling that type cannot disturb other tests."""
    plt = equipment_service.create_hu_type(
        db, code=uniq("PLT"), name="Pallet", mixing_policy="MIXED_PRODUCT",
        tare_weight_kg=D("10"), max_bearing_weight_kg=D("500"))
    db.commit()
    pallet = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                  hu_type=plt.code, warehouse_id=scene["wh"].id)
    pallet.location_id = scene["bin"].id
    db.commit()
    line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                       qty_change=D(qty), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=pallet.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]), lines=[line])
    db.commit()
    db.expire_all()
    return plt, db.get(HandlingUnit, pallet.id)


def putback_request(client, auth, order_id):
    plan = ok(client, auth, "CAP-OUT-020", {"order_id": order_id})
    return {"order_id": order_id, "digest": plan["digest"], "reason": "余量退回原托",
            "observed": [{k: row[k] for k in ("step", "to_code", "qty", "hu_code",
                                               "serial_no") if row[k] is not None}
                         for row in plan["returns"]]}


def test_return_to_container_refuses_unreachable_inactive_or_frozen(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    plt, pallet = _own_pallet(db, scene, 100)
    order_id, binding = pick(db, scene, client, auth, stage, 40)
    pallet_identity = db.scalar(select(OutboundAllocation).where(
        OutboundAllocation.id == binding.allocation_id)).identity_id
    payload = putback_request(client, auth, order_id)

    # 1) the container type is disabled -> not a valid destination
    equipment_service.set_hu_type_status(db, code=plt.code, status="disabled")
    db.commit()
    refused = call(client, auth, "CAP-OUT-021", payload)
    assert refused.status_code == 422, refused.text
    assert "cannot be loaded" in refused.text
    equipment_service.set_hu_type_status(db, code=plt.code, status="active")
    db.commit()

    # 2) the pallet is buried under another container in a stack -> unreachable. A third, free
    # layer exists, so the refusal is about the pallet being blocked (reachability), not about
    # the stack being full.
    stack = stack_service.create_stack(db, location_id=scene["bin"].id, code=uniq("S"),
                                       max_layers=3, max_total_weight=D("2000"))
    for layer in (1, 2, 3):
        stack_service.set_position(db, stack_id=stack.id, layer_no=layer,
                                   weight_limit=D("1000"))
    upper = hu_service.create_hu(db, code=uniq("UPHU"), owner_id=scene["ox"].id,
                                 hu_type=plt.code, warehouse_id=scene["wh"].id)
    upper.location_id = scene["bin"].id
    db.flush()
    stack_service.place(db, hu=pallet, location_id=scene["bin"].id, layer_no=1)
    stack_service.place(db, hu=upper, location_id=scene["bin"].id, layer_no=2)
    db.commit()
    db.expire_all()
    assert stack_service.reachability(db, db.get(HandlingUnit, pallet.id))["state"] == \
        "BLOCKED_BY_ABOVE"
    refused = call(client, auth, "CAP-OUT-021", payload)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "EQUIPMENT_RULE_VIOLATION"
    db.expire_all()
    assert hu_service.content_total(db, db.get(HandlingUnit, pallet.id)) == D("60")
    assert balance(db, stage, binding.identity_id).on_hand == D("40")
    stack_service.release(db, hu=upper)
    stack_service.release(db, hu=pallet)
    upper = db.get(HandlingUnit, upper.id)
    upper.location_id = None
    db.commit()

    # 3) the pallet's stock is frozen by a hold -> the pieces cannot be loaded onto it
    reservation_service.create_hold(
        db, scope="identity", qty="60", uom="EA", reason_code="qc", responsible="qa",
        location_id=scene["bin"].id, identity_id=pallet_identity)
    db.commit()
    refused = call(client, auth, "CAP-OUT-021", payload)
    assert refused.status_code == 409, refused.text
    assert "冻结" in refused.text
    db.expire_all()
    assert hu_service.content_total(db, db.get(HandlingUnit, pallet.id)) == D("60")
    assert balance(db, stage, binding.identity_id).on_hand == D("40")
    assert balance(db, stage, binding.identity_id).reserved == D("40")
    assert invariants(db, scene) == []


# -------------------------------------------------------------- 6. a refused step changes nothing

def test_pack_refusal_leaves_the_split_and_the_proof_intact(db, scene):
    client, auth, stage, pallet, order_id, binding = depalletised(db, scene)
    code, box = open_box(db, scene, client, auth)
    first = ok(client, auth, "CAP-OUT-012", pack(code, order_id, binding.id, 20))
    ok(client, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    db.expire_all()
    assert db.get(PackingUnit, first["unit"]["id"]).state == "sealed"
    before_loose = balance(db, stage, binding.identity_id).on_hand
    before_box = hu_service.content_total(db, db.get(HandlingUnit, box.id))
    assert (before_loose, before_box) == (D("20"), D("20"))

    # a closed box cannot take the rest of the pick
    refused = call(client, auth, "CAP-OUT-012", pack(code, order_id, binding.id, 20))
    assert refused.status_code == 409, refused.text
    db.expire_all()
    assert balance(db, stage, binding.identity_id).on_hand == before_loose
    assert balance(db, stage, binding.identity_id).reserved == D("20")
    assert db.get(StagingBinding, binding.id).qty == D("20")
    assert db.get(StagingBinding, binding.id).identity_id == binding.identity_id
    assert db.get(StagingBinding, binding.id).hu_id is None
    allocation = db.get(OutboundAllocation, binding.allocation_id)
    assert staging_pack_service.valid_binding(db, allocation, db.get(StagingBinding, binding.id))
    assert hu_service.content_total(db, db.get(HandlingUnit, box.id)) == before_box
    assert invariants(db, scene) == []
