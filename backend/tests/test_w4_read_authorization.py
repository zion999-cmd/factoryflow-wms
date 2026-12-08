"""RP-01 W4-1A — six read capabilities, authorised against real PostgreSQL.

Two warehouses, two owners, the same SKU, plus a mixed-owner task and cross-owner
documents. Each capability is checked for: normal read, cross-owner refusal,
cross-warehouse refusal, missing-scope refusal, composite-object refusal, and that a
refusal changes no business fact. List queries prove the filter is in SQL.

The six are exercised through the **controlled test assembly** (a verified context
built by the test factory); they are deliberately NOT added to the production
admission allowlist until the independent review passes.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.models import Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
SIX = ("CAP-IN-005", "CAP-IN-009", "CAP-OUT-009", "CAP-PA-006", "CAP-RET-006", "CAP-TASK-012")


# --------------------------------------------------------------------- fixture
def _world(db):
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.masterdata import Owner, Site, Zone
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh_a = Warehouse(code=f"WA{u}", name="A")
    wh_b = Warehouse(code=f"WB{u}", name="B")
    db.add_all([site, wh_a, wh_b])
    db.flush()
    owner_x = Owner(code=f"OX{u}", name="X")
    owner_y = Owner(code=f"OY{u}", name="Y")
    db.add_all([owner_x, owner_y])
    db.flush()
    loc = {}
    dock = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        db.add(zone)
        db.flush()
        loc[wh.id] = Location(
            warehouse_id=wh.id, code=f"L{wh.id}", name="Bulk", kind="bulk",
            zone_id=zone.id, pick_sequence=1,
        )
        dock[wh.id] = Location(
            warehouse_id=wh.id, code=f"D{wh.id}", name="Dock", kind="dock",
            zone_id=zone.id, pick_sequence=2,
        )
        db.add_all([loc[wh.id], dock[wh.id]])
        db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.flush()
    for owner, qty in ((owner_x, D(40)), (owner_y, D(30))):
        for wh in (wh_a, wh_b):
            hu = HandlingUnit(
                code=f"HU{u}-{owner.id}-{wh.id}", owner_id=owner.id,
                warehouse_id=wh.id, hu_type="pallet", status="open",
            )
            db.add(hu)
            db.flush()
            lines = [
                PostingLine(
                    location_id=loc[wh.id].id, product_id=product.id, qty_change=qty,
                    uom="EA", movement_type="receipt", owner_id=owner.id, hu_id=hu.id,
                )
            ]
            post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
                 payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, owner_x=owner_x, owner_y=owner_y,
                product=product, loc=loc, dock=dock)


@pytest.fixture()
def world(db):
    return _world(db)


def _ctx(db, *, wh, owner, permissions=("inbound.read", "outbound.read", "task.read",
                                        "return.read", "stock.read")):
    """Ordinary production client: the six are formally admitted (W4-1A-ADMIT)."""
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids={wh},
            owner_ids={owner},
        ),
        registry=build_registry(),
    )


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return (
        count(StockBalance),
        count(StockLedger),
        db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))).scalar_one(),
    )


def _receipt_for(db, world, *, owner, wh):
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=owner.id, warehouse_id=wh.id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
        dock_location_id=world["dock"][wh.id].id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(5), command_ref=f"c-{uuid4().hex[:8]}",
        hu_allocations=[],
    )
    db.commit()
    return order, receipt


# ------------------------------------------------------------- CAP-IN-005
def test_in005_receipt_authorised(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-IN-005", {"receipt_id": receipt.id}
    )
    assert view["kind"] == "receipt"
    assert view["document"]["state"] in ("receiving", "received")


def test_in005_branch_contracts_are_exact(db, world):
    """The three branches keep the W4-0 response shape (W4-1A.1 F04)."""
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    client = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id)

    receipt_branch = client.invoke("CAP-IN-005", {"receipt_id": receipt.id})
    assert set(receipt_branch) == {"kind", "document"} and receipt_branch["kind"] == "receipt"

    order_branch = client.invoke("CAP-IN-005", {"inbound_order_id": order.id})
    assert set(order_branch) == {"kind", "document"}
    assert order_branch["kind"] == "inbound_order"
    assert order_branch["document"]["id"] == order.id

    putaway_branch = client.invoke("CAP-IN-005", {"warehouse_id": world["wh_a"].id})
    assert set(putaway_branch) == {"kind", "document"}
    assert putaway_branch["kind"] == "pending_putaway"
    assert set(putaway_branch["document"]) == {"demands"}


def test_in005_receipt_of_other_owner_is_refused(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-IN-005", {"receipt_id": receipt.id}
        )
    assert _facts(db) == before


def test_in005_receipt_in_other_warehouse_is_refused(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_b"])
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-IN-005", {"receipt_id": receipt.id}
        )


def test_in005_putaway_demand_filtered_in_sql(db, world):
    from factoryflow.domain.inbound import PutawayDemand

    _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    total = db.execute(
        select(func.count()).select_from(PutawayDemand)
    ).scalar_one()
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-IN-005", {"warehouse_id": world["wh_a"].id}
    )
    assert view["kind"] == "pending_putaway"
    demands = view["document"]["demands"]
    assert demands, "own demand is visible"
    assert len(demands) < total, "the SQL filter drops the other owner"
    identities = {d["identity_id"] for d in demands}
    from factoryflow.domain.models import InventoryIdentity

    owners = set(
        db.execute(
            select(InventoryIdentity.owner_id).where(InventoryIdentity.id.in_(identities))
        ).scalars()
    )
    assert owners == {world["owner_x"].id}


# ------------------------------------------------------------- CAP-IN-009
def test_in009_variances_authorised_and_filtered(db, world):
    from factoryflow.domain.inbound import ReceiptVariance
    from factoryflow.services import inbound_service

    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    other_order, other_receipt = _receipt_for(
        db, world, owner=world["owner_y"], wh=world["wh_a"]
    )
    # Short receipts produce a variance row for each receipt (no stock movement).
    db.add_all(
        [
            ReceiptVariance(
                receipt_id=receipt.id, receipt_line_id=receipt.lines[0].id,
                kind="short_receipt", qty=D(1), uom="EA", state="open",
                reason_code="short",
            ),
            ReceiptVariance(
                receipt_id=other_receipt.id,
                receipt_line_id=other_receipt.lines[0].id,
                kind="short_receipt", qty=D(1), uom="EA", state="open",
                reason_code="short",
            ),
        ]
    )
    db.commit()

    all_variances = inbound_service.open_variances(db)
    mine = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-IN-009", {}
    )["variances"]
    assert len(all_variances) >= 2
    assert len(mine) < len(all_variances), "SQL filter removes the other owner's rows"
    assert all(v["receipt_id"] == receipt.id for v in mine)


def test_in009_receipt_of_other_owner_is_refused(db, world):
    order, other = _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-IN-009", {"receipt_id": other.id}
        )


# ------------------------------------------------------------- CAP-OUT-009
def _outbound(db, world, *, owner, wh):
    from factoryflow.services import outbound_service

    return outbound_service.create_outbound_order(
        db, order_no=f"OUT-{uuid4().hex[:8]}", warehouse_id=wh.id, owner_id=owner.id,
        lines=[{"product_id": world["product"].id, "qty": D(5)}],
    )


def test_out009_order_authorised(db, world):
    order = _outbound(db, world, owner=world["owner_x"], wh=world["wh_a"])
    db.commit()
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-OUT-009", {"order_id": order.id}
    )
    assert view["order"]["order_no"] == order.order_no


def test_out009_order_of_other_owner_is_refused(db, world):
    order = _outbound(db, world, owner=world["owner_y"], wh=world["wh_a"])
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-OUT-009", {"order_id": order.id}
        )
    assert _facts(db) == before


def test_out009_order_in_other_warehouse_is_refused(db, world):
    order = _outbound(db, world, owner=world["owner_x"], wh=world["wh_b"])
    db.commit()
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-OUT-009", {"order_id": order.id}
        )


def test_out009_composite_view_with_foreign_line_is_refused(db, world):
    """An allocation pointing at another owner's stock refuses the whole view."""
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.outbound import OutboundAllocation

    order = _outbound(db, world, owner=world["owner_x"], wh=world["wh_a"])
    db.flush()
    foreign_identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner_y"].id)
    ).scalars().first()
    db.add(
        OutboundAllocation(
            order_line_id=order.lines[0].id, identity_id=foreign_identity,
            location_id=world["loc"][world["wh_a"].id].id, qty=D(1), uom="EA",
            state="allocated", command_ref=f"cmd-{uuid4().hex[:8]}",
        )
    )
    db.commit()
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-OUT-009", {"order_id": order.id}
        )


# ------------------------------------------------------------- CAP-PA-006
def _task(db, world, *, owners):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import TaskLine, WarehouseTask

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=world["wh_a"].id,
        state="in_progress",
    )
    db.add(task)
    db.flush()
    for i, owner in enumerate(owners, start=1):
        identity = db.execute(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id == owner.id, InventoryIdentity.hu_id.is_(None)
            )
        ).scalars().first()
        if identity is None:
            # loose stock for this owner (the fixture's HU stock is whole-pallet)
            from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

            lines = [
                PostingLine(
                    location_id=world["loc"][world["wh_a"].id].id,
                    product_id=world["product"].id, qty_change=D(40), uom="EA",
                    movement_type="receipt", owner_id=owner.id,
                )
            ]
            post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
                 payload_hash=compute_payload_hash(lines), lines=lines)
            db.flush()
            identity = db.execute(
                select(InventoryIdentity.id).where(
                    InventoryIdentity.owner_id == owner.id, InventoryIdentity.hu_id.is_(None)
                )
            ).scalars().first()
        db.add(
            TaskLine(
                task_id=task.id, line_no=i, product_id=world["product"].id,
                identity_id=identity, hu_id=None, qty=D(5), uom="EA",
                from_location_id=world["loc"][world["wh_a"].id].id,
                actual_to_location_id=world["loc"][world["wh_a"].id].id,
                state="confirmed", confirmed_qty=D(5),
            )
        )
    db.commit()
    return task


def test_pa006_task_of_own_owner_is_visible(db, world):
    task = _task(db, world, owners=[world["owner_x"]])
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-PA-006", {"task_id": task.id}
    )
    assert view["document"]["id"] == task.id


def test_pa006_mixed_owner_task_is_invisible_even_for_its_first_owner(db, world):
    task = _task(db, world, owners=[world["owner_x"], world["owner_y"]])
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-PA-006", {"task_id": task.id}
        )


def test_pa006_listing_filters_in_sql(db, world):
    task_x = _task(db, world, owners=[world["owner_x"]])
    task_mixed = _task(db, world, owners=[world["owner_x"], world["owner_y"]])
    listing = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-PA-006", {"warehouse_id": world["wh_a"].id}
    )["tasks"]
    ids = {t["id"] for t in listing}
    assert task_x.id in ids
    assert task_mixed.id not in ids, "a mixed-owner task is not partially listed"


def test_pa006_missing_owner_scope_is_refused(db, world):
    task = _task(db, world, owners=[world["owner_x"]])
    client = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"task.read"}, warehouse_ids={world["wh_a"].id}
        ),
        registry=build_registry(),
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-PA-006", {"task_id": task.id})


# ------------------------------------------------------------- CAP-RET-006
def _return_order(db, world, *, owner, wh):
    from factoryflow.services import return_service

    return return_service.create_return_order(
        db, order_no=f"RET-{uuid4().hex[:8]}", warehouse_id=wh.id, owner_id=owner.id,
        lines=[{"product_id": world["product"].id, "qty": D(5)}],
    )


def test_ret006_return_order_authorised(db, world):
    order = _return_order(db, world, owner=world["owner_x"], wh=world["wh_a"])
    db.commit()
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-RET-006", {"return_order_id": order.id}
    )
    assert view["document"]["order_no"] == order.order_no


def test_ret006_return_of_other_owner_is_refused(db, world):
    order = _return_order(db, world, owner=world["owner_y"], wh=world["wh_a"])
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"return_order_id": order.id}
        )
    assert _facts(db) == before


def test_ret006_reverse_document_with_foreign_identity_is_refused(db, world):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.returns import ReverseDocument, ReverseLine

    foreign_identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner_y"].id)
    ).scalars().first()
    document = ReverseDocument(
        doc_no=f"RD-{uuid4().hex[:8]}", kind="scrap", warehouse_id=world["wh_a"].id,
        state="draft",
    )
    db.add(document)
    db.flush()
    db.add(
        ReverseLine(
            document_id=document.id, line_no=1, identity_id=foreign_identity,
            location_id=world["loc"][world["wh_a"].id].id, qty=D(1), uom="EA",
        )
    )
    db.commit()
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


# ------------------------------------------------------------- CAP-TASK-012
def test_task012_diagnosis_authorised(db, world):
    from factoryflow.services import transfer_service

    task = _task(db, world, owners=[world["owner_x"]])
    transfer_service.start_transfer_task(db, task.id)
    db.commit()
    result = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-TASK-012", {"task_id": task.id}
    )
    assert result["concludes_arrival"] is False, "diagnosis never concludes an outcome"


def test_task012_diagnosis_of_other_owner_task_is_refused(db, world):
    from factoryflow.services import transfer_service

    task = _task(db, world, owners=[world["owner_y"]])
    transfer_service.start_transfer_task(db, task.id)
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-TASK-012", {"task_id": task.id}
        )
    assert _facts(db) == before


# ------------------------------------------------------------- admission state
def test_the_six_are_formally_admitted_after_independent_review():
    """W4-1A-ADMIT: admitted only after ChatGPT's PASS on W4-1A.2."""
    for capability_id in SIX:
        assert capability_id in ADMITTED_CAPABILITIES
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}


def test_schemas_are_unchanged_for_the_six():
    registry = {c.capability_id: c for c in build_registry().all()}
    assert set(registry["CAP-IN-005"].input_schema["properties"]) == {
        "receipt_id", "inbound_order_id", "warehouse_id",
    }
    assert set(registry["CAP-PA-006"].input_schema["properties"]) == {"task_id", "warehouse_id"}
    assert set(registry["CAP-TASK-012"].input_schema["properties"]) == {"task_id"}
    assert registry["CAP-IN-005"].permissions == ("inbound.read",)


# ================== W4-1A.1 additions (F01 / F02 / F03) =====================
# --- F01: no process-global test admission ---------------------------------
def _all_owners(db):
    """A whole-warehouse rebuild is authorised per warehouse and every owner in it."""
    from factoryflow.domain.masterdata import Owner as _Owner

    return set(db.scalars(select(_Owner.id)).all())


def test_f01_two_test_clients_have_independent_admission(db, world):
    a = TestAdmissionClient(
        db, admitted={"CAP-INV-015"},
        context=verified_test_context(permissions={"stock.read", "stock.reconcile"},
                                      warehouse_ids={world["wh_a"].id},
                                      owner_ids=_all_owners(db)),
        registry=build_registry(),
    )
    b = TestAdmissionClient(
        db, admitted={"CAP-INV-016"},
        context=verified_test_context(permissions={"stock.reconcile", "stock.reconcile.apply"},
                                      warehouse_ids={world["wh_a"].id},
                                      owner_ids=_all_owners(db)),
        registry=build_registry(),
    )
    # Each admits only its own capability...
    from factoryflow.security import CapabilityNotAdmitted

    with pytest.raises(CapabilityNotAdmitted):
        a.invoke("CAP-INV-016", {"warehouse_id": world["wh_a"].id})
    with pytest.raises(CapabilityNotAdmitted):
        b.invoke("CAP-INV-015", {"warehouse_id": world["wh_a"].id})
    # ...and neither leaks into the other.
    # Each is admitted on its own instance, so each reaches its handler (which may
    # still refuse on permissions or approval - the gate is what is under test).
    from factoryflow.capabilities import ContractError
    from factoryflow.capabilities.approval import ApprovalError

    assert a.invoke("CAP-INV-015", {"warehouse_id": world["wh_a"].id})
    with pytest.raises((ApprovalError, ContractError)):
        b.invoke("CAP-INV-016", {"warehouse_id": world["wh_a"].id, "reason": "probe"})


def test_f01_plain_client_still_refuses_an_unadmitted_capability(db, world):
    """Instance-level test admission does not leak into a plain client (F01)."""
    from factoryflow.security import CapabilityNotAdmitted

    TestAdmissionClient(
        db, admitted={"CAP-TST-999"},
        context=verified_test_context(permissions={"stock.read", "stock.reconcile"},
                                      warehouse_ids={world["wh_a"].id},
                                      owner_ids={world["owner_x"].id}),
        registry=build_registry(),
    )
    from factoryflow.security import CapabilityNotAdmitted, require_admission

    with pytest.raises(CapabilityNotAdmitted):
        require_admission("CAP-TST-999")
    plain = CapabilityClient(
        db,
        context=verified_test_context(permissions={"stock.read", "stock.reconcile"},
                                      warehouse_ids={world["wh_a"].id},
                                      owner_ids={world["owner_x"].id}),
        registry=build_registry(),
    )
    # INV-015 is admitted now (W4-5-ADMIT-3): the plain client reaches its handler,
    # which still authorises the whole warehouse and refuses this scope.
    with pytest.raises(ScopeViolation):
        plain.invoke("CAP-INV-015", {"warehouse_id": world["wh_a"].id})


def test_f01_test_assembly_is_refused_in_production(db, world, monkeypatch):
    from factoryflow.config import Environment, settings

    monkeypatch.setattr(settings, "environment", Environment.PRODUCTION, raising=False)
    with pytest.raises(RuntimeError, match="not available in production"):
        TestAdmissionClient(db, admitted={"CAP-INV-015"},
                            context=verified_test_context(permissions={"inbound.read"}),
                            registry=build_registry())


def test_f01_no_global_override_survives_in_the_security_module():
    import factoryflow.security as security

    assert not hasattr(security, "_TEST_ADMISSION"), "no process-global admission switch"
    assert set(security.ADMITTED_CAPABILITIES) == {
        c.capability_id for c in build_registry().all()}, (
        "the allowlist is exactly the registered contracts "
        "(historical batch + P0006.1/P0006.2 additions)")
    for capability_id in SIX:
        assert capability_id in security.ADMITTED_CAPABILITIES


def test_f01_no_constructor_bypass_parameter_exists():
    import inspect

    from factoryflow.capabilities.client import CapabilityClient as CC

    params = set(inspect.signature(CC.__init__).parameters)
    for forbidden in ("admitted", "admitted_capabilities", "skip_admission", "allow_unadmitted"):
        assert forbidden not in params


# --- F02: strict task listing ----------------------------------------------
def _task_with(db, world, *, lines):
    """Build a task whose lines are described by `lines` dicts."""
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import TaskLine, WarehouseTask

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=world["wh_a"].id,
        state="in_progress",
    )
    db.add(task)
    db.flush()
    for i, spec in enumerate(lines, start=1):
        owner = spec.get("owner")
        identity = None
        if spec.get("hu_id") is not None:
            # A real task line carries the identity that lives on that HU.
            identity = db.execute(
                select(InventoryIdentity.id).where(InventoryIdentity.hu_id == spec["hu_id"])
            ).scalars().first()
        elif owner is not None:
            identity = db.execute(
                select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner.id)
            ).scalars().first()
        db.add(
            TaskLine(
                task_id=task.id, line_no=i, product_id=world["product"].id,
                identity_id=spec.get("identity_id", identity),
                hu_id=spec.get("hu_id"), qty=D(5), uom="EA",
                from_location_id=spec.get("from_loc", world["loc"][world["wh_a"].id].id),
                suggested_location_id=spec.get("suggested"),
                actual_to_location_id=spec.get("actual"),
                state="confirmed", confirmed_qty=D(5),
            )
        )
    db.commit()
    return task


def _visible_task_ids(db, world, *, owner):
    listing = _ctx(db, wh=world["wh_a"].id, owner=owner.id).invoke(
        "CAP-PA-006", {"warehouse_id": world["wh_a"].id}
    )["tasks"]
    return {t["id"] for t in listing}


def test_f02_task_without_lines_is_invisible(db, world):
    from factoryflow.domain.task import WarehouseTask

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=world["wh_a"].id,
        state="created",
    )
    db.add(task)
    db.commit()
    assert task.id not in _visible_task_ids(db, world, owner=world["owner_x"])


def test_f02_identity_guard_is_in_the_sql_predicate(db, world):
    """A dangling identity cannot be inserted (NOT NULL + FK), so the guard is
    asserted at the predicate level: it is part of the task SQL, not Python code."""
    from factoryflow.security.authorization import DataScope

    scope = DataScope(
        warehouse_ids=frozenset({world["wh_a"].id}), owner_ids=frozenset({world["owner_x"].id})
    )
    from factoryflow.domain.task import WarehouseTask

    predicates = scope.predicates(WarehouseTask)
    sql = " ".join(str(p) for p in predicates)
    assert "identity_id IS NULL" in sql, "a null identity is excluded by SQL"
    assert "NOT (EXISTS" in sql, "every line must resolve to an in-scope identity"


def test_f02_second_line_of_another_owner_hides_the_task(db, world):
    task = _task_with(
        db, world,
        lines=[{"owner": world["owner_x"]}, {"owner": world["owner_y"]}],
    )
    assert task.id not in _visible_task_ids(db, world, owner=world["owner_x"])


def test_f02_foreign_suggested_target_hides_the_task(db, world):
    task = _task_with(
        db, world,
        lines=[{"owner": world["owner_x"], "suggested": world["loc"][world["wh_b"].id].id}],
    )
    assert task.id not in _visible_task_ids(db, world, owner=world["owner_x"])


def test_f02_foreign_actual_target_hides_the_task(db, world):
    task = _task_with(
        db, world,
        lines=[{"owner": world["owner_x"], "actual": world["loc"][world["wh_b"].id].id}],
    )
    assert task.id not in _visible_task_ids(db, world, owner=world["owner_x"])


def test_f02_hu_of_another_owner_hides_the_task(db, world):
    from factoryflow.domain.hu import HandlingUnit

    foreign_hu = db.execute(
        select(HandlingUnit).where(HandlingUnit.owner_id == world["owner_y"].id)
    ).scalars().first()
    task = _task_with(
        db, world, lines=[{"owner": world["owner_x"], "hu_id": foreign_hu.id}],
    )
    assert task.id not in _visible_task_ids(db, world, owner=world["owner_x"])


def test_f02_fully_authorised_multi_line_task_is_visible(db, world):
    task = _task_with(
        db, world,
        lines=[
            {"owner": world["owner_x"]},
            {"owner": world["owner_x"], "suggested": world["loc"][world["wh_a"].id].id,
             "actual": world["loc"][world["wh_a"].id].id},
        ],
    )
    assert task.id in _visible_task_ids(db, world, owner=world["owner_x"])


# --- F03: reverse document completeness ------------------------------------
def _reverse_document(db, world, *, lines, receipt_id=None, warehouse_id=None):
    from factoryflow.domain.returns import ReverseDocument, ReverseLine

    document = ReverseDocument(
        doc_no=f"RD-{uuid4().hex[:8]}", kind="scrap",
        warehouse_id=warehouse_id or world["wh_a"].id, receipt_id=receipt_id, state="draft",
    )
    db.add(document)
    db.flush()
    for i, spec in enumerate(lines, start=1):
        db.add(
            ReverseLine(
                document_id=document.id, line_no=i,
                identity_id=spec.get("identity_id"), location_id=spec.get("location_id"),
                hu_id=spec.get("hu_id"), qty=D(1), uom="EA",
            )
        )
    db.commit()
    return document


def _identity_of(db, owner):
    from factoryflow.domain.models import InventoryIdentity

    return db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner.id)
    ).scalars().first()


def test_f03_reverse_document_with_other_owner_receipt_is_refused(db, world):
    """A named origin receipt that is out of scope cannot be skipped."""
    order, receipt = _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    identity = _identity_of(db, world["owner_x"])
    document = _reverse_document(
        db, world,
        lines=[{"identity_id": identity, "location_id": world["loc"][world["wh_a"].id].id}],
        receipt_id=receipt.id,
    )
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


def test_f03_reverse_document_whose_lines_disagree_with_its_receipt_is_refused(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    identity = _identity_of(db, world["owner_y"])
    document = _reverse_document(
        db, world,
        lines=[{"identity_id": identity, "location_id": world["loc"][world["wh_a"].id].id}],
        receipt_id=receipt.id,
    )
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


def test_f03_reverse_document_with_foreign_location_is_refused(db, world):
    identity = _identity_of(db, world["owner_x"])
    document = _reverse_document(
        db, world,
        lines=[{"identity_id": identity, "location_id": world["loc"][world["wh_b"].id].id}],
    )
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


def test_f03_reverse_document_with_foreign_hu_is_refused(db, world):
    from factoryflow.domain.hu import HandlingUnit

    identity = _identity_of(db, world["owner_x"])
    foreign_hu = db.execute(
        select(HandlingUnit).where(HandlingUnit.owner_id == world["owner_y"].id)
    ).scalars().first()
    document = _reverse_document(
        db, world,
        lines=[{
            "identity_id": identity,
            "location_id": world["loc"][world["wh_a"].id].id,
            "hu_id": foreign_hu.id,
        }],
    )
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


def test_f03_reverse_document_with_hu_from_another_warehouse_is_refused(db, world):
    from factoryflow.domain.hu import HandlingUnit

    identity = _identity_of(db, world["owner_x"])
    other_wh_hu = db.execute(
        select(HandlingUnit).where(
            HandlingUnit.owner_id == world["owner_x"].id,
            HandlingUnit.warehouse_id == world["wh_b"].id,
        )
    ).scalars().first()
    document = _reverse_document(
        db, world,
        lines=[{
            "identity_id": identity,
            "location_id": world["loc"][world["wh_a"].id].id,
            "hu_id": other_wh_hu.id,
        }],
    )
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


def test_f03_mixed_owner_document_is_refused_without_a_receipt(db, world):
    document = _reverse_document(
        db, world,
        lines=[
            {"identity_id": _identity_of(db, world["owner_x"]),
             "location_id": world["loc"][world["wh_a"].id].id},
            {"identity_id": _identity_of(db, world["owner_y"]),
             "location_id": world["loc"][world["wh_a"].id].id},
        ],
    )
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


def test_f03_empty_reverse_document_is_refused(db, world):
    document = _reverse_document(db, world, lines=[])
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


def test_f03_fully_authorised_document_is_returned(db, world):
    identity = _identity_of(db, world["owner_x"])
    document = _reverse_document(
        db, world,
        lines=[{"identity_id": identity, "location_id": world["loc"][world["wh_a"].id].id}],
    )
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-RET-006", {"reverse_document_id": document.id}
    )
    assert view["kind"] == "reverse" and len(view["document"]["lines"]) == 1


# ================= W4-1A.2 R01 / R02 (consistency of the rules) =============
def _ctx_multi(db, *, warehouses, owners, permissions=("task.read", "return.read")):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids=set(warehouses),
            owner_ids=set(owners),
        ),
        registry=build_registry(),
    )


def test_r01_task_listing_rejects_a_hu_from_another_warehouse(db, world):
    """A principal holding both warehouses must not list a task whose HU sits elsewhere.

    `authorize_task()` refuses this; the listing SQL must agree (R01).
    """
    from factoryflow.domain.hu import HandlingUnit

    hu_in_b = db.execute(
        select(HandlingUnit).where(
            HandlingUnit.owner_id == world["owner_x"].id,
            HandlingUnit.warehouse_id == world["wh_b"].id,
        )
    ).scalars().first()
    task = _task_with(
        db, world, lines=[{"owner": world["owner_x"], "hu_id": hu_in_b.id}],
    )

    both = _ctx_multi(
        db,
        warehouses={world["wh_a"].id, world["wh_b"].id},
        owners={world["owner_x"].id},
    )
    listed = {t["id"] for t in both.invoke(
        "CAP-PA-006", {"warehouse_id": world["wh_a"].id}
    )["tasks"]}
    assert task.id not in listed, "a cross-warehouse HU hides the task from the list"

    # ...and the single-object path agrees, which is the point of the rule.
    with pytest.raises(ScopeViolation):
        both.invoke("CAP-PA-006", {"task_id": task.id})


def test_r01_task_with_a_hu_of_its_own_warehouse_is_visible(db, world):
    from factoryflow.domain.hu import HandlingUnit

    hu_in_a = db.execute(
        select(HandlingUnit).where(
            HandlingUnit.owner_id == world["owner_x"].id,
            HandlingUnit.warehouse_id == world["wh_a"].id,
        )
    ).scalars().first()
    task = _task_with(
        db, world, lines=[{"owner": world["owner_x"], "hu_id": hu_in_a.id}],
    )
    client = _ctx_multi(
        db, warehouses={world["wh_a"].id, world["wh_b"].id}, owners={world["owner_x"].id}
    )
    listed = {t["id"] for t in client.invoke(
        "CAP-PA-006", {"warehouse_id": world["wh_a"].id}
    )["tasks"]}
    if task.id not in listed:
        from factoryflow.domain.task import TaskLine
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.domain.models import InventoryIdentity
        ln = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
        hu = db.get(HandlingUnit, ln.hu_id)
        ident = db.get(InventoryIdentity, ln.identity_id)
        raise AssertionError(
            f"task {task.id} line hu_id={ln.hu_id} hu_wh={hu.warehouse_id} hu_owner={hu.owner_id} "
            f"task_wh={task.warehouse_id} ident_owner={ident.owner_id} from={ln.from_location_id}"
        )
    assert task.id in listed


def test_r01_predicate_compares_the_hu_warehouse_to_the_task_warehouse(db, world):
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.security.authorization import DataScope

    scope = DataScope(
        warehouse_ids=frozenset({world["wh_a"].id, world["wh_b"].id}),
        owner_ids=frozenset({world["owner_x"].id}),
    )
    sql = " ".join(str(p) for p in scope.predicates(WarehouseTask))
    assert "handling_unit.warehouse_id = warehouse_task.warehouse_id" in sql, (
        "the HU must be in the task's warehouse, not merely in some authorised one"
    )


def test_r02_mixed_owner_document_is_refused_even_with_both_owners(db, world):
    """Holding X and Y does not make a document that mixes them sound (R02)."""
    document = _reverse_document(
        db, world,
        lines=[
            {"identity_id": _identity_of(db, world["owner_x"]),
             "location_id": world["loc"][world["wh_a"].id].id},
            {"identity_id": _identity_of(db, world["owner_y"]),
             "location_id": world["loc"][world["wh_a"].id].id},
        ],
    )
    both = _ctx_multi(
        db,
        warehouses={world["wh_a"].id},
        owners={world["owner_x"].id, world["owner_y"].id},
    )
    with pytest.raises(ScopeViolation):
        both.invoke("CAP-RET-006", {"reverse_document_id": document.id})


def test_r02_single_owner_document_is_returned_with_both_owners(db, world):
    document = _reverse_document(
        db, world,
        lines=[
            {"identity_id": _identity_of(db, world["owner_x"]),
             "location_id": world["loc"][world["wh_a"].id].id},
            {"identity_id": _identity_of(db, world["owner_x"]),
             "location_id": world["loc"][world["wh_a"].id].id},
        ],
    )
    both = _ctx_multi(
        db,
        warehouses={world["wh_a"].id},
        owners={world["owner_x"].id, world["owner_y"].id},
    )
    view = both.invoke("CAP-RET-006", {"reverse_document_id": document.id})
    assert view["kind"] == "reverse" and len(view["document"]["lines"]) == 2


def test_r02_owner_disagreement_with_the_receipt_is_refused(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    document = _reverse_document(
        db, world,
        lines=[
            {"identity_id": _identity_of(db, world["owner_y"]),
             "location_id": world["loc"][world["wh_a"].id].id},
        ],
        receipt_id=receipt.id,
    )
    client = _ctx_multi(
        db,
        warehouses={world["wh_a"].id},
        owners={world["owner_x"].id, world["owner_y"].id},
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-RET-006", {"reverse_document_id": document.id})


# ============== W4-1A-ADMIT: production path acceptance ====================
# These use an **ordinary** CapabilityClient (no test assembly) and a context from
# the real verifier, proving the six are genuinely admitted and still authorised.
def test_admit_all_six_run_through_the_ordinary_client(db, world):
    from factoryflow.security import StaticTokenVerifier

    verifier = StaticTokenVerifier({
        "tok-read": {
            "principal_id": "u-read",
            "permissions": ["inbound.read", "outbound.read", "task.read",
                            "return.read", "stock.read"],
            "warehouse_ids": [world["wh_a"].id],
            "owner_ids": [world["owner_x"].id],
        }
    })
    client = CapabilityClient(
        db, context=verifier.verify("tok-read"), registry=build_registry()
    )
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    outbound = _outbound(db, world, owner=world["owner_x"], wh=world["wh_a"])
    task = _task_with(db, world, lines=[{"owner": world["owner_x"]}])
    ret = _return_order(db, world, owner=world["owner_x"], wh=world["wh_a"])
    db.commit()

    assert client.invoke("CAP-IN-005", {"receipt_id": receipt.id})["kind"] == "receipt"
    assert client.invoke("CAP-IN-009", {"receipt_id": receipt.id})["variances"] is not None
    assert client.invoke("CAP-OUT-009", {"order_id": outbound.id})["order"] is not None
    assert client.invoke("CAP-PA-006", {"task_id": task.id})["document"]["id"] == task.id
    assert client.invoke("CAP-PA-006", {"warehouse_id": world["wh_a"].id})["kind"] == "list"
    assert client.invoke("CAP-RET-006", {"return_order_id": ret.id})["kind"] == "return"
    assert client.invoke("CAP-TASK-012", {"task_id": task.id})["concludes_arrival"] is False


def test_admit_missing_action_permission_is_refused(db, world):
    from factoryflow.capabilities import ContractError

    client = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id,
                  permissions=("stock.read",))
    for capability_id, payload in (
        ("CAP-IN-005", {"warehouse_id": world["wh_a"].id}),
        ("CAP-OUT-009", {"order_id": 1}),
        ("CAP-PA-006", {"warehouse_id": world["wh_a"].id}),
        ("CAP-RET-006", {"return_order_id": 1}),
        ("CAP-TASK-012", {"task_id": 1}),
    ):
        with pytest.raises(ContractError, match="missing permissions"):
            client.invoke(capability_id, payload)


def test_admit_admission_does_not_replace_object_authorisation(db, world):
    """Admitted and permitted, but the other owner's objects stay invisible."""
    order, other_receipt = _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    client = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id)
    for capability_id, payload in (
        ("CAP-IN-005", {"receipt_id": other_receipt.id}),
        ("CAP-IN-009", {"receipt_id": other_receipt.id}),
    ):
        with pytest.raises(ScopeViolation):
            client.invoke(capability_id, payload)


def test_admit_the_remaining_remain_unadmitted(db, world):
    """W4-5-ADMIT-3 completed the allowlist; the gate still refuses unknown ids."""
    from factoryflow.security import ADMITTED_CAPABILITIES, CapabilityNotAdmitted, require_admission
    from factoryflow.capabilities.contracts import build_registry as _reg

    everything = {c.capability_id for c in _reg().all()}
    unadmitted = sorted(everything - ADMITTED_CAPABILITIES)
    assert len(unadmitted) == 0, f"unexpected: {unadmitted}"
    with pytest.raises(CapabilityNotAdmitted):
        require_admission("CAP-TST-999")
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
