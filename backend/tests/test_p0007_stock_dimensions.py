"""守恒、重复命令与计量精度。"""
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from factoryflow.domain.models import Product, StockLedger, StockBalance
from factoryflow.domain.posting import PostingLine, compute_payload_hash
from factoryflow.errors import ValidationError
from factoryflow.services import inbound_service as inbound, outbound_service as outbound
from test_posting import receipt, do_post
from test_p00051_capability_http_matrix import uniq, http, call, scene
from test_p0007_counting_closure import world, _open, _staff, MANAGER_PERMS


@pytest.mark.parametrize("change", ["lot", "product", "owner", "reference"])
def test_conservation_by_identity_dimensions(db, two_locations, change):
    f = two_locations
    a, b, p = f.loc_a.id, f.loc_b.id, f.product.id
    other = Product(sku=uniq("alt"), name="另一物料", uom="EA", owner_id=f.owner.id)
    db.add(other)
    db.flush()
    source = do_post(db, [receipt(a, p, "5", batch="A")]).identity_ids[0]
    db.commit()
    first = PostingLine(a, p, D(-1), "EA", "move_out", identity_id=source)
    second = PostingLine(b, p, D(1), "EA", "move_in", batch="A")
    if change == "lot":
        second.batch = "B"
    if change == "product":
        second.product_id = other.id
    if change == "owner":
        from test_p0007_foundation import _owner
        second.owner_id = _owner(db, uniq("other")).id
    if change == "reference":
        second.identity_id = source
        second.product_id = other.id
    with pytest.raises(ValidationError):
        with db.begin_nested():
            do_post(db, [first, second], conserving=True)
    balance, = db.scalars(select(StockBalance).filter_by(identity_id=source))
    assert balance.on_hand == 5 and balance.location_id == a


def test_explicit_identity_preserves_lot_in_ledger_and_balance(db, two_locations):
    f = two_locations
    a, b, p = f.loc_a.id, f.loc_b.id, f.product.id
    identity = do_post(db, [receipt(a, p, "3", batch="BATCH")]).identity_ids[0]
    result = do_post(db, [PostingLine(a, p, D(-1), "EA", "move_out", identity_id=identity),
                          PostingLine(b, p, D(1), "EA", "move_in", identity_id=identity)], conserving=True)
    assert [r.batch for r in result.ledger_rows] == ["BATCH", "BATCH"]
    assert db.scalar(select(StockBalance).filter_by(location_id=b, identity_id=identity)).batch == "BATCH"


def test_receipt_hash_distinguishes_dimensions():
    base = compute_payload_hash([receipt(1, 2, "1")])
    for field in ({"owner_id": 1}, {"hu_id": 1}, {"serial_no": "S01"}, {"quality_status": "QUARANTINE"}):
        assert compute_payload_hash([receipt(1, 2, "1", **field)]) != base


@pytest.mark.parametrize("qty", ["0.12345", "1.5"])
def test_order_quantities_refuse_silent_rounding_or_fractional_pieces(db, structure, qty):
    f = structure
    args = dict(warehouse_id=f.warehouse.id, owner_id=f.owner.id, order_no=uniq("order"))
    with pytest.raises(ValidationError), db.begin_nested():
        inbound.create_inbound_order(db, lines=[inbound.InboundLineInput(
            product_id=f.product.id, expected_qty=D(qty), uom="EA")], **args)
    with pytest.raises(ValidationError), db.begin_nested():
        outbound.create_outbound_order(db, lines=[dict(product_id=f.product.id, qty=qty)], **args)


@pytest.mark.parametrize("qty,unit", [("1.2", "EA"), ("2.00005", "EA"), ("2", "KG")])
def test_count_refuses_wrong_unit_or_precision(db, world, qty, unit):
    client = http(db)
    mgr, _ = _staff(db, world, "count", MANAGER_PERMS)
    loc = world["locs"]["bin_b"].id
    plan = _open(client, mgr, world, scope_kind="locations", locations=[loc])
    resp = call(client, mgr, "CAP-CNT-002", dict(plan_id=plan["plan_id"], location_id=loc,
                identity_id=world["ids"]["b"], counted_qty=qty, uom=unit, command_ref=uniq("check")))
    assert resp.status_code == 422, resp.text
    from factoryflow.domain.counting import CountResult
    assert not db.scalar(select(CountResult.id).filter_by(plan_id=plan["plan_id"]))


def test_legacy_digest_needs_matching_effects(db, structure):
    from factoryflow.domain.errors import IdempotencyConflict
    from factoryflow.domain.posting import _payload_hash

    def fresh(**kw):
        return [receipt(structure.location.id, structure.product.id, "5", **kw)]

    ref = uniq("old")
    old = _payload_hash(fresh(), legacy=True)
    first = do_post(db, fresh(), command_ref=ref, payload_hash=old)
    db.commit()
    replay = do_post(db, fresh(), command_ref=ref)
    assert replay.replayed and first.command_id == replay.command_id
    with pytest.raises(IdempotencyConflict):
        do_post(db, fresh(quality_status="QUARANTINE"), command_ref=ref)
    assert len(list(db.scalars(select(StockLedger).filter_by(command_id=first.command_id)))) == 1


def test_split_pallet_cannot_commit(db, scene):
    from factoryflow.domain.errors import ConflictError
    from factoryflow.domain.models import Location
    from test_p00052_container_flows import _stock_in
    from test_p0007_hu_pick_split import hu_identity, hu_invariants

    pallet = _stock_in(db, scene, hu_type="pallet", qty=100)
    identity = hu_identity(db, pallet)
    other = Location(warehouse_id=scene["wh"].id, code=uniq("B2"), name="Bin 2", kind="bulk")
    db.add(other)
    db.commit()
    common = dict(product_id=identity.product_id, identity_id=identity.id, uom="EA", movement_type="move")
    ref = uniq("split")
    do_post(db, [PostingLine(location_id=scene["bin"].id, qty_change=D(-40), **common),
                 PostingLine(location_id=other.id, qty_change=D(40), **common)],
            command_ref=ref, conserving=True)
    with pytest.raises(ConflictError):
        db.commit()
    db.rollback()
    assert not hu_invariants(db, scene)
    assert db.scalar(select(StockBalance.on_hand).filter_by(
        identity_id=identity.id, location_id=scene["bin"].id)) == 100


@pytest.mark.parametrize("change", ["pin", "owner", "attempt", "piece", "hold"])
def test_reservation_and_hold_match_physical_request(db, two_locations, change):
    from factoryflow.domain.errors import IdempotencyConflict, ConflictError
    from factoryflow.services.reservation_service import create_reservation, create_hold

    f = two_locations
    a, b, p = f.loc_a.id, f.loc_b.id, f.product.id
    identity = do_post(db, [receipt(a, p, "5"), receipt(b, p, "5")]).identity_ids[0]
    db.commit()
    args = dict(source_type="outbound", source_id=uniq("src"), source_line="1",
                product_id=p, qty="2", uom="EA", warehouse_id=f.warehouse.id,
                owner_id=f.owner.id, command_ref=uniq("reserve"))
    if change == "piece":
        with pytest.raises(ValidationError):
            create_reservation(db, **dict(args, qty="0.5"))
        return
    if change == "hold":
        with pytest.raises(ValidationError):
            create_hold(db, scope="identity", location_id=a, identity_id=identity,
                        qty="1.5", uom="EA", reason_code="inspect", responsible="quality")
        return
    args["pins"] = [(a, identity, D(2))]
    first = create_reservation(db, **args)
    db.commit()
    assert first.id == create_reservation(db, **args).id
    if change == "attempt":
        args.update(command_ref=uniq("again"), qty="3", pins=[(a, identity, D(3))])
    elif change == "pin":
        args.update(pins=[(b, identity, D(2))])
    else:
        from test_p0007_foundation import _owner
        args.update(owner_id=_owner(db, uniq("owner")).id)
    with pytest.raises(ConflictError if change == "attempt" else IdempotencyConflict):
        create_reservation(db, **args)
    assert dict(db.execute(select(StockBalance.location_id, StockBalance.reserved)
                           .filter_by(identity_id=identity)).all()) == {a: 2, b: 0}


def test_posting_refuses_fractional_pieces_and_accepts_measured_stock(db, structure):
    f = structure
    loc, pid = f.location.id, f.product.id
    with pytest.raises(ValidationError):
        do_post(db, [receipt(loc, pid, "1.5")])
    db.rollback()
    weighted = Product(sku=uniq("weight"), name="称重件", uom="KG",
                       decimals_allowed=True, owner_id=f.owner.id)
    db.add(weighted)
    db.flush()
    result = do_post(db, [PostingLine(loc, weighted.id, D("2.0425"), "KG", "receipt")])
    assert result.ledger_rows[0].qty_change == D("2.0425")
    assert db.scalar(select(StockBalance.on_hand).filter_by(
        identity_id=result.identity_ids[0])) == D("2.0425")
