"""P0004.2-A capability surface tests (§6, §7 第 7 项).

The point of these tests is that the contract, the permission gate, the approval
gate and the real service all agree. In particular:

  * every declared inbound capability has a handler and a help document;
  * a declared effect matches what the handler actually does;
  * CAP-IN-011 (accept over-receipt) is unreachable without a *verified* grant,
    and a payload claiming `authorized_by` is not authority;
  * calling CAP-IN-008 twice with one `command_ref` stocks once.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from factoryflow.capabilities import ContractError, SideEffect
from factoryflow.capabilities.approval import InMemoryApprovalRegistry, ApprovalToken
from factoryflow.testing import verified_test_context
from factoryflow.capabilities.client import (
    CapabilityClient,
    RejectingVerifier,
    verify_handler_consistency,
)
from factoryflow.capabilities.contracts import make_handlers
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.services import inbound_service

D = Decimal
INBOUND_IDS = [f"CAP-IN-{n:03d}" for n in range(5, 12)]


def uniq(prefix="x"):
    return f"{prefix}-{uuid4().hex[:10]}"


@pytest.fixture()
def client_fixture(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([site, wh])
    db.flush()
    wh.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=f"DOCK{u}", name="Dock", kind="dock", zone_id=zone.id)
    db.add(dock)
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return db, SimpleNamespace(warehouse=wh, owner=owner, dock=dock, product=product)


def make_client(db, permissions, *, site=None):
    """Capability client bound to a verified context (RP-01 W3).

    The inbound/pick-putaway surface is scope-wired, so a client without a
    verified context can no longer call it; the permissions under test are
    unchanged, only the identity/scope source is now the trusted one.
    """
    scope = {}
    if site is not None:
        scope = {
            "warehouse_ids": {site.warehouse.id},
            "owner_ids": {site.owner.id},
        }
    return CapabilityClient(
        db,
        context=verified_test_context(permissions=set(permissions), **scope),
        registry=build_registry(),
    )


def test_all_inbound_capabilities_are_wired_and_documented():
    registry = build_registry()
    handlers = make_handlers(None)
    assert verify_handler_consistency(registry, handlers) == []
    for capability_id in INBOUND_IDS:
        contract = registry.get(capability_id)
        assert contract.capability_id == capability_id
        assert contract.documentation_ref, f"{capability_id} has no help reference"


def test_only_accepting_an_over_receipt_is_high_risk():
    registry = build_registry()
    high = {c.capability_id for c in registry.all() if c.side_effect_level == SideEffect.HIGH_RISK}
    assert "CAP-IN-011" in high
    for capability_id in ("CAP-IN-005", "CAP-IN-009"):
        assert registry.get(capability_id).side_effect_level == SideEffect.READ
    for capability_id in ("CAP-IN-006", "CAP-IN-007", "CAP-IN-008", "CAP-IN-010"):
        assert registry.get(capability_id).side_effect_level == SideEffect.WRITE


def test_create_order_and_receive_through_the_capability_surface(client_fixture):
    db, yard = client_fixture
    client = make_client(
        db, {"inbound.write", "inbound.receive", "inbound.read"}, site=yard
    )

    created = client.invoke(
        "CAP-IN-006",
        {
            "order_no": uniq("IN"),
            "owner_id": yard.owner.id,
            "warehouse_id": yard.warehouse.id,
            "dispatch": True,
            "lines": [{"product_id": yard.product.id, "expected_qty": "100"}],
        },
    )
    assert created["state"] == "open"

    receipt = client.invoke(
        "CAP-IN-007",
        {
            "receipt_no": uniq("RCV"),
            "inbound_order_id": created["inbound_order_id"],
            "dock_location_id": yard.dock.id,
        },
    )
    assert receipt["state"] == "arrived"

    command_ref = uniq("cmd")
    confirmation = client.invoke(
        "CAP-IN-008",
        {
            "receipt_id": receipt["receipt_id"],
            "line_no": 1,
            "qty": "60",
            "command_ref": command_ref,
        },
    )
    assert confirmation["accepted_qty"] == "60.0000"
    assert confirmation["replayed"] is False

    replay = client.invoke(
        "CAP-IN-008",
        {
            "receipt_id": receipt["receipt_id"],
            "line_no": 1,
            "qty": "60",
            "command_ref": command_ref,
        },
    )
    assert replay["replayed"] is True

    # CAP-IN-005 is not admitted yet (W4-0), so the view goes through the service
    # the handler calls. The workflow being asserted is unchanged.
    view = inbound_service.receipt_view(db, receipt_id=receipt["receipt_id"])
    assert view is not None
    assert view["lines"][0]["accepted_qty"] == "60.0000"
    assert inbound_service.on_hand(
        db, warehouse_id=yard.warehouse.id, product_id=yard.product.id
    ) == D("60")


def test_missing_permission_is_refused_before_any_work(client_fixture):
    db, yard = client_fixture
    client = make_client(db, {"inbound.read"}, site=yard)
    with pytest.raises(ContractError, match="missing permissions"):
        client.invoke(
            "CAP-IN-006",
            {
                "order_no": uniq("IN"),
                "owner_id": yard.owner.id,
                "warehouse_id": yard.warehouse.id,
                "lines": [{"product_id": yard.product.id, "expected_qty": "10"}],
            },
        )


def _variance_setup(db, yard):
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=yard.owner.id,
        warehouse_id=yard.warehouse.id,
        lines=[
            inbound_service.InboundLineInput(
                product_id=yard.product.id, expected_qty=D(100)
            )
        ],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db,
        receipt_no=uniq("RCV"),
        inbound_order_id=order.id,
        dock_location_id=yard.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    for qty in ("60", "55"):
        inbound_service.confirm_receipt_line(
            db,
            receipt_id=receipt.id,
            line_no=1,
            qty=D(qty),
            command_ref=uniq("cmd"),
        )
    db.commit()
    return receipt, db.scalar(
        text("SELECT id FROM receipt_variance WHERE receipt_id = :r"),
        {"r": receipt.id},
    )


def test_over_receipt_accept_is_unreachable_without_a_verified_grant(client_fixture):
    db, yard = client_fixture
    receipt, variance_id = _variance_setup(db, yard)

    # CAP-IN-011 is not admitted yet (W4-0): the admission gate refuses before the
    # approval check, so the approval semantics are exercised on the legacy
    # in-process path, which is internal regression only - not production evidence.
    client = CapabilityClient(
        db,
        granted={"inbound.decide.over_receipt", "inbound.read"},
        registry=build_registry(),
        approval_verifier=RejectingVerifier(),
    )
    assert isinstance(client.approval_verifier, RejectingVerifier)
    with pytest.raises(Exception) as excinfo:
        client.invoke(
            "CAP-IN-011",
            {"variance_id": variance_id, "reason": "supplier over-shipped"},
            approval=ApprovalToken(token="forged", signature="forged"),
        )
    assert "approval" in str(excinfo.value).lower()

    # Claiming authority in the payload is not authority either.
    with pytest.raises(Exception):
        client.invoke(
            "CAP-IN-011",
            {
                "variance_id": variance_id,
                "reason": "supplier over-shipped",
                "authorized_by": "duty-manager",
            },
        )

    assert inbound_service.on_hand(
        db, warehouse_id=yard.warehouse.id, product_id=yard.product.id
    ) == D("100")


_TEST_ADMISSION = {}


def _acceptance_scope(db, variance_id):
    """The grant must bind the facts of this acceptance, not only the variance id."""
    from factoryflow.domain.inbound import ReceiptVariance

    variance = db.get(ReceiptVariance, variance_id)
    return {"receipt_line_id": variance.receipt_line_id, "qty": str(variance.qty),
            "action": "accept"}


def test_over_receipt_accept_works_with_a_real_grant(client_fixture):
    db, yard = client_fixture
    receipt, variance_id = _variance_setup(db, yard)

    registry = InMemoryApprovalRegistry(secret=b"x" * 32, ttl=timedelta(minutes=5))
    token = registry.issue(
        capability_id="CAP-IN-011",
        approver="duty-manager",
        scope={**{"variance_id": variance_id}, **_acceptance_scope(db, variance_id)},
    )
    from factoryflow.testing import TestAdmissionClient

    client = TestAdmissionClient(
        db, admitted={"CAP-IN-011"},
        context=verified_test_context(
            permissions={"inbound.decide.over_receipt", "inbound.read"},
            warehouse_ids={yard.warehouse.id}, owner_ids={yard.owner.id},
        ),

        registry=build_registry(),
        approval_verifier=registry,
    )
    result = client.invoke(
        "CAP-IN-011",
        {"variance_id": variance_id, "reason": "supplier over-shipped"},
        approval=ApprovalToken(token=token.token, signature=token.signature),
    )
    db.commit()
    assert result["state"] == "accepted"
    assert result["approval_grant_id"]
    assert inbound_service.on_hand(
        db, warehouse_id=yard.warehouse.id, product_id=yard.product.id
    ) == D("115")


def test_refusing_a_variance_needs_no_approval(client_fixture):
    db, yard = client_fixture
    receipt, variance_id = _variance_setup(db, yard)
    # CAP-IN-010 is scope-wired (W4-2A) but not admitted yet, so the isolation-only
    # test assembly is used; the pre-existing refusal semantics are unchanged.
    from factoryflow.testing import TestAdmissionClient

    client = TestAdmissionClient(
        db,
        admitted={"CAP-IN-010"},
        context=verified_test_context(
            permissions={"inbound.decide", "inbound.read"},
            warehouse_ids={yard.warehouse.id},
            owner_ids={yard.owner.id},
        ),
        registry=build_registry(),
    )
    result = client.invoke(
        "CAP-IN-010", {"variance_id": variance_id, "reason_code": "supplier_error"}
    )
    db.commit()
    assert result["state"] == "rejected"
    assert inbound_service.on_hand(
        db, warehouse_id=yard.warehouse.id, product_id=yard.product.id
    ) == D("100")

    # CAP-IN-009 is not admitted yet (W4-0); call the service the handler calls.
    variances = {"variances": inbound_service.open_variances(db, receipt_id=receipt.id)}
    assert variances["variances"][0]["state"] == "rejected"


def test_over_receipt_approval_must_bind_the_variance(client_fixture):
    """A grant that names no variance is not an approval of any variance."""
    db, yard = client_fixture
    receipt, variance_id = _variance_setup(db, yard)

    registry = InMemoryApprovalRegistry(secret=b"y" * 32, ttl=timedelta(minutes=5))
    client = CapabilityClient(
        db,
        granted={"inbound.decide.over_receipt"},
        registry=build_registry(),
        approval_verifier=registry,
    )

    # scope omitted entirely
    empty = registry.issue(capability_id="CAP-IN-011", approver="duty-manager")
    with pytest.raises(Exception) as excinfo:
        client.invoke(
            "CAP-IN-011",
            {"variance_id": variance_id, "reason": "supplier over-shipped"},
            approval=ApprovalToken(token=empty.token, signature=empty.signature),
        )
    assert "bind" in str(excinfo.value).lower()

    # scope bound to a different variance
    other = registry.issue(
        capability_id="CAP-IN-011", approver="duty-manager", scope={"variance_id": 999999}
    )
    with pytest.raises(Exception) as excinfo:
        client.invoke(
            "CAP-IN-011",
            {"variance_id": variance_id, "reason": "supplier over-shipped"},
            approval=ApprovalToken(token=other.token, signature=other.signature),
        )
    assert "bind" in str(excinfo.value).lower()

    assert inbound_service.on_hand(
        db, warehouse_id=yard.warehouse.id, product_id=yard.product.id
    ) == D("100")


def test_high_risk_contracts_declare_their_binding_fields():
    registry = build_registry()
    for capability_id in ("CAP-IN-011", "CAP-INV-016"):
        contract = registry.get(capability_id)
        assert contract.side_effect_level == SideEffect.HIGH_RISK
        assert contract.approval_scope_fields, capability_id
        assert capability_id not in contract.approval_scope_fields
    for capability_id in ("CAP-IN-005", "CAP-IN-008", "CAP-IN-010"):
        assert registry.get(capability_id).approval_scope_fields == ()
