"""拣货与容器物理一致性（I-B6）：整托随实物走，部分拣货产生真实的脱托身份。

The defect this file pins down: a pick of part of a pallet used to post `-q` at the bin and
`+q` at the staging location on the *same* identity and HU, so one physical pallet stood in two
places. The rule is what a warehouse actually does:

* picking the whole container moves the container (its identity keeps the HU);
* picking part of a container takes those pieces out of it - they arrive as loose stock, a
  separate identity, and the claim follows them;
* picking loose stock is unchanged.

Every step asserts the container's position, the balances, the claim and the shared inventory
invariants, so a regression cannot hide behind a later test.
"""
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.models import InventoryIdentity, Location, StockBalance, StockLedger
from factoryflow.domain.outbound import OutboundAllocation, OutboundLine, StagingBinding
from factoryflow.domain.reservation import ReservationAllocation
from factoryflow.errors import AppError
from factoryflow.services import hu_service, inventory_service, outbound_service, task_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p00052_container_flows import _stock_in
from test_p0007_packing import draft, ok, pick, snapshot

PREVIEW, APPLY = "CAP-OUT-020", "CAP-OUT-021"


def _task_id(db, order_id):
    from factoryflow.domain.task import TaskLine, WarehouseTask

    db.expire_all()
    return db.scalar(
        select(WarehouseTask.id)
        .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
        .join(OutboundAllocation, OutboundAllocation.id == TaskLine.outbound_allocation_id)
        .join(OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id)
        .where(OutboundLine.order_id == order_id).limit(1))


def hu_invariants(db, scene) -> list[dict]:
    return task_service.task_invariant_violations(db)


def imbalances(db, scene) -> list[dict]:
    return inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id)


def balance(db, location, identity_id):
    db.expire_all()
    return db.scalar(select(StockBalance).where(
        StockBalance.location_id == location.id, StockBalance.identity_id == identity_id))


def hu_identity(db, hu) -> InventoryIdentity:
    db.expire_all()
    return db.scalars(select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)).one()


def loose_identity(db, scene) -> InventoryIdentity | None:
    db.expire_all()
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id,
        InventoryIdentity.hu_id.is_(None)))


def _plan(cli, auth, order_id):
    return ok(cli, auth, PREVIEW, {"order_id": order_id})


def _accept(cli, auth, order_id):
    plan = _plan(cli, auth, order_id)
    data = {"order_id": order_id, "digest": plan["digest"],
            "reason": "未发实物退回原位",
            "observed": [{k: row[k] for k in ("step", "to_code", "qty", "hu_code", "serial_no")
                          if row[k] is not None} for row in plan["returns"]]}
    return plan, data, ok(cli, auth, APPLY, data)


# ---------------------------------------------------------------- partial pick from a pallet

def test_partial_pick_leaves_the_pallet_in_one_place_and_stages_loose_pieces(db, scene):
    """100 in a pallet, pick 40: bin 60 still on the pallet, stage 40 loose, no I-B6."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    in_pallet = hu_identity(db, pallet)

    order_id, binding = pick(db, scene, cli, auth, stage, 40)

    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == scene["bin"].id, "the pallet stays where its remaining stock is"
    assert hu_service.content_total(db, pallet) == D("60")
    in_pallet = db.get(InventoryIdentity, in_pallet.id)
    assert in_pallet.hu_id == pallet.id, "the remaining pieces are still on the same pallet"
    assert balance(db, scene["bin"], in_pallet.id).on_hand == D("60")
    assert balance(db, scene["bin"], in_pallet.id).reserved == D("0")

    staged = db.get(InventoryIdentity, binding.identity_id)
    assert staged.hu_id is None, "the picked pieces left the pallet: loose stock at the stage"
    assert staged.id != in_pallet.id
    assert binding.hu_id is None and binding.qty == D("40") and binding.state == "bound"
    stage_row = balance(db, stage, staged.id)
    assert (stage_row.on_hand, stage_row.reserved) == (D("40"), D("40")), "the claim follows the stock"

    # exactly one conserving pick posting: out of the pallet's identity, into the loose one
    rows = db.scalars(select(StockLedger).where(
        StockLedger.movement_type == "pick",
        StockLedger.identity_id.in_([in_pallet.id, staged.id]))).all()
    assert {(row.identity_id, row.location_id, row.qty_change) for row in rows} == {
        (in_pallet.id, scene["bin"].id, D("-40")),
        (staged.id, stage.id, D("40")),
    }
    assert len({row.command_id for row in rows}) == 1
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


def test_whole_pallet_pick_moves_the_container_and_keeps_its_identity(db, scene):
    """Picking all of a pallet's stock moves the pallet itself."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=30)
    in_pallet = hu_identity(db, pallet)

    _order, binding = pick(db, scene, cli, auth, stage, 30)

    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == stage.id, "a pallet picked as a whole stands at the stage"
    assert binding.identity_id == in_pallet.id and binding.hu_id == pallet.id
    assert loose_identity(db, scene) is None, "nothing was taken out of the pallet"
    row = balance(db, stage, in_pallet.id)
    assert (row.on_hand, row.reserved) == (D("30"), D("30"))
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


def test_loose_partial_pick_is_unchanged(db, scene):
    """Loose stock picked in part stays the same loose identity at the stage."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    identity = _stocked(db, cli, auth, scene, 10)

    _order, binding = pick(db, scene, cli, auth, stage, 4)

    assert binding.identity_id == identity.id and binding.hu_id is None
    assert balance(db, scene["bin"], identity.id).on_hand == D("6")
    row = balance(db, stage, identity.id)
    assert (row.on_hand, row.reserved) == (D("4"), D("4"))
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


def test_second_pick_of_the_same_pallet_stages_more_loose_pieces(db, scene):
    """Continuation: another order takes 20 more off the same pallet, claim by claim."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    first_order, first_binding = pick(db, scene, cli, auth, stage, 40)
    second_order, second_binding = pick(db, scene, cli, auth, stage, 20)

    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == scene["bin"].id
    assert hu_service.content_total(db, pallet) == D("40")
    # both picks land on the same loose identity at the stage; each order keeps its own claim
    assert first_binding.identity_id == second_binding.identity_id
    staged = db.get(InventoryIdentity, first_binding.identity_id)
    row = balance(db, stage, staged.id)
    assert (row.on_hand, row.reserved) == (D("60"), D("60"))
    claims = db.scalars(select(ReservationAllocation).where(
        ReservationAllocation.identity_id == staged.id)).all()
    assert sorted(claim.qty for claim in claims) == [D("20"), D("40")]
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


# ---------------------------------------------------- shipment, putback and cancellation

def test_partial_shipment_then_putback_returns_the_pieces_onto_the_pallet(db, scene):
    """Ship 20 of the 40 loose pieces, then put the other 20 back on their pallet."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    in_pallet = hu_identity(db, pallet)
    order_id, binding = pick(db, scene, cli, auth, stage, 40)
    staged = db.get(InventoryIdentity, binding.identity_id)

    shipment_id = ok(cli, auth, "CAP-WEB-010", draft(order_id, binding.id, 20))["shipment_id"]
    ok(cli, auth, "CAP-OUT-005", {"shipment_id": shipment_id})
    assert balance(db, stage, staged.id).on_hand == D("20")

    plan, data, result = _accept(cli, auth, order_id)
    assert plan["returns"][0]["hu_code"] == pallet.code, "the operator scans the pallet"
    assert D(plan["returns"][0]["qty"]) == D("20")
    assert result["returns"][0]["to_code"] == scene["bin"].code

    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == scene["bin"].id
    assert hu_service.content_total(db, pallet) == D("80"), "60 left on it + 20 returned"
    assert balance(db, scene["bin"], in_pallet.id).on_hand == D("80")
    assert balance(db, scene["bin"], in_pallet.id).reserved == D("20"), "the claim came back too"
    assert balance(db, stage, staged.id) is None or balance(db, stage, staged.id).on_hand == D("0")
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


def test_putback_refuses_when_the_pallet_is_no_longer_at_the_original_place(db, scene):
    """The pieces go back onto the pallet only while it still stands where they came from."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    order_id, binding = pick(db, scene, cli, auth, stage, 40)
    _plan_row, data, _ = _accept_plan_only(cli, auth, order_id)
    # move the pallet elsewhere through its own operation
    other = Location(warehouse_id=scene["wh"].id, code=uniq("B2"), name="Bin 2", kind="bulk")
    db.add(other)
    db.flush()
    hu_service.move(db, hu=pallet, to_location_id=other.id, command_ref=uniq("mv"), actor="test")
    db.commit()
    refused = call(cli, auth, APPLY, data)
    assert refused.status_code == 409, refused.text
    db.expire_all()
    assert balance(db, stage, binding.identity_id).on_hand == D("40")
    assert hu_service.content_total(db, db.get(HandlingUnit, pallet.id)) == D("60")


def _accept_plan_only(cli, auth, order_id):
    plan = _plan(cli, auth, order_id)
    data = {"order_id": order_id, "digest": plan["digest"], "reason": "未发实物退回原位",
            "observed": [{k: row[k] for k in ("step", "to_code", "qty", "hu_code", "serial_no")
                          if row[k] is not None} for row in plan["returns"]]}
    return plan, data, None


def test_cancelled_order_after_pick_puts_the_pieces_back(db, scene):
    """Cancelling an order whose loose pieces are still staged returns them to the pallet."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=60)
    in_pallet = hu_identity(db, pallet)
    order_id, binding = pick(db, scene, cli, auth, stage, 25)
    outbound_service.cancel_outbound_order(db, order_id, actor="test", reason="客户取消")
    db.commit()
    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    assert pallet.location_id == scene["bin"].id
    assert hu_service.content_total(db, pallet) == D("60"), "everything is back on the pallet"
    assert balance(db, scene["bin"], in_pallet.id).on_hand == D("60")
    assert balance(db, scene["bin"], in_pallet.id).reserved == D("0")
    staged_row = balance(db, stage, binding.identity_id)
    assert staged_row is None or staged_row.on_hand == D("0")
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


# ------------------------------------------------------------ replay, rollback and legacy data

def test_posting_a_posted_pick_again_changes_nothing(db, scene):
    """The posted task cannot be posted a second time, and no second move is invented."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=50)
    order_id, binding = pick(db, scene, cli, auth, stage, 20)
    in_pallet = hu_identity(db, pallet)
    rows = list(db.scalars(select(StockLedger.id).where(
        StockLedger.product_id == scene["product"].id).order_by(StockLedger.id)))
    again = call(cli, auth, "CAP-OUT-004", {"task_id": _task_id(db, order_id)})
    assert again.status_code == 409, again.text
    db.rollback()
    assert list(db.scalars(select(StockLedger.id).where(
        StockLedger.product_id == scene["product"].id).order_by(StockLedger.id))) == rows
    assert balance(db, scene["bin"], in_pallet.id).on_hand == D("30")
    assert balance(db, stage, binding.identity_id).on_hand == D("20")
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


def test_a_failed_posting_leaves_no_split_behind(db, scene, monkeypatch):
    """The split, the posting, the claim move and the binding are one transaction."""
    cli, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=70)
    in_pallet = hu_identity(db, pallet)
    order_id = ok(cli, auth, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "30"}]})["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ok(cli, auth, cap, {"order_id": order_id, "command_ref": uniq("res")})
    task = outbound_service.create_pick_task(db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    ok(cli, auth, "CAP-TASK-008", {"task_id": task.id, "assignee": "picker"})
    ok(cli, auth, "CAP-OUT-004", {"task_id": task.id, "line_no": task.lines[0].line_no})

    def boom(*args, **kwargs):
        raise AppError("claim move failed after the posting")

    monkeypatch.setattr(outbound_service, "_move_reservation_slice", boom)
    response = call(cli, auth, "CAP-OUT-004", {"task_id": task.id})
    assert response.status_code >= 400
    monkeypatch.undo()
    db.expire_all()
    assert loose_identity(db, scene) is None, "no loose identity survives a failed posting"
    pallet = db.get(HandlingUnit, pallet.id)
    assert hu_service.content_total(db, pallet) == D("70")
    assert pallet.location_id == scene["bin"].id
    assert balance(db, scene["bin"], in_pallet.id).on_hand == D("70")
    assert balance(db, scene["bin"], in_pallet.id).reserved == D("30"), "the claim never moved"
    assert db.scalars(select(StagingBinding).join(
        OutboundAllocation, OutboundAllocation.id == StagingBinding.allocation_id
    ).join(OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id).where(
        OutboundLine.order_id == order_id)).all() == []
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []
    # and the task can still be posted once the cause is gone
    assert ok(cli, auth, "CAP-OUT-004", {"task_id": task.id})["posted_lines"]
    assert db.get(HandlingUnit, pallet.id).location_id == scene["bin"].id
    assert hu_invariants(db, scene) == [] and imbalances(db, scene) == []


def test_existing_split_data_is_reported_not_repaired(db, scene):
    """Legacy data with one container in two places is diagnosed, never silently rewritten."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    cli, auth = http(db), operator(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    identity = hu_identity(db, pallet)
    other = Location(warehouse_id=scene["wh"].id, code=uniq("B2"), name="Bin 2", kind="bulk")
    db.add(other)
    db.flush()
    # The shape the old pick posting produced: same identity and HU at two locations.
    common = dict(product_id=scene["product"].id, uom="EA", movement_type="pick",
                  actor="test", identity_id=identity.id, hu_id=pallet.id)
    lines = [PostingLine(location_id=scene["bin"].id, qty_change=D("-40"), **common),
             PostingLine(location_id=other.id, qty_change=D("40"), **common)]
    post(db, command_ref=uniq("legacy"), payload_hash=compute_payload_hash(lines),
         lines=lines, conserving=True)
    db.flush()

    problems = hu_invariants(db, scene)
    assert any(p["invariant"] == "I-B6-hu-position-mismatch" and p["hu_id"] == pallet.id
               for p in problems)
    db.expire_all()
    pallet = db.get(HandlingUnit, pallet.id)
    before = pallet.location_id
    assert hu_service.sync_position(db, pallet) is None
    assert pallet.location_id == before, "the position is not guessed; the report names it"
    assert hu_service.content_total(db, pallet) == D("100")
    # This scenario fabricates a legacy defect on purpose; it is rolled back so the shared test
    # database is not left with a broken invariant for later suites.
    db.rollback()
