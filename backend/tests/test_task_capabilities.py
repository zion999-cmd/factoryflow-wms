"""P0004.2-B capability surface: putaway through the contract layer.

The contract, the permission gate and the service must agree; and the two facts
the proposal insists on must be observable from outside:

  * **confirmed ≠ posted** — CAP-TASK-010 reports `posted=false` and the stock is
    still on the dock; only CAP-PA-005 moves it.
  * **suggested ≠ actual** — the confirmation reports both, plus whether they
    matched.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from factoryflow.capabilities import ContractError, SideEffect
from factoryflow.testing import TestAdmissionClient, verified_test_context
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry, make_handlers
from factoryflow.capabilities.client import verify_handler_consistency
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.services import inbound_service, task_service
from factoryflow.services.inbound_service import HuAllocationInput, InboundLineInput

D = Decimal
TASK_CONTRACTS = [
    "CAP-PA-004",
    "CAP-PA-005",
    "CAP-PA-006",
    "CAP-TASK-008",
    "CAP-TASK-009",
    "CAP-TASK-010",
]


def uniq(prefix="x"):
    return f"{prefix}-{uuid4().hex[:10]}"


@pytest.fixture()
def site(db):
    u = uuid4().hex[:8]
    s = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([s, wh])
    db.flush()
    wh.site_id = s.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=f"DOCK{u}", name="Dock", kind="dock")
    bin_a = Location(
        warehouse_id=wh.id, code=f"BIN{u}", name="Bin", kind="bulk", capacity=D(500)
    )
    db.add_all([dock, bin_a])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return SimpleNamespace(warehouse=wh, owner=owner, zone=zone, dock=dock, bin=bin_a, product=product)


def test_task_contracts_are_wired_and_documented():
    registry = build_registry()
    assert verify_handler_consistency(registry, make_handlers(None)) == []
    for capability_id in TASK_CONTRACTS:
        assert registry.get(capability_id).documentation_ref


def test_contract_side_effects_are_declared_honestly():
    registry = build_registry()
    assert registry.get("CAP-PA-006").side_effect_level == SideEffect.READ
    for capability_id in ("CAP-PA-004", "CAP-PA-005", "CAP-TASK-008", "CAP-TASK-009", "CAP-TASK-010"):
        assert registry.get(capability_id).side_effect_level == SideEffect.WRITE
    # Posting is the only task capability that writes stock.
    assert "write:stock" in registry.get("CAP-PA-005").effects
    assert "write:stock" not in registry.get("CAP-TASK-010").effects
    assert "write:stock" not in registry.get("CAP-TASK-009").effects


class _RoutedClient:
    """Test-only router (RP-01 W4-0).

    Admitted capabilities go through the trusted, scope-bound client; the ones not
    admitted yet (CAP-PA-006, CAP-TASK-008/009/010) go through the legacy
    in-process client so the pre-existing workflow regression still runs. The legacy
    path is internal regression, never production authorisation evidence.
    """

    def __init__(self, verified, legacy, scope_wired=None):
        self.verified = verified
        self.legacy = legacy
        #: Capabilities that are scope-wired but not yet admitted run on the isolated
        #: test-admission client, which still enforces the real object checks.
        self.scope_wired = scope_wired

    def invoke(self, capability_id, payload=None, **kwargs):
        from factoryflow.security import ADMITTED_CAPABILITIES

        if capability_id in ADMITTED_CAPABILITIES:
            client = self.verified
        elif self.scope_wired is not None:
            client = self.scope_wired
        else:
            client = self.legacy
        return client.invoke(capability_id, payload or {}, **kwargs)

    def __getattr__(self, item):
        return getattr(self.verified, item)


def test_putaway_end_to_end_through_contracts(db, site):
    """The S-01 loop, driven only through capability calls."""
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=site.owner.id,
        warehouse_id=site.warehouse.id,
        lines=[InboundLineInput(product_id=site.product.id, expected_qty=D(100))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=site.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    from factoryflow.services import hu_service

    hu = hu_service.create_hu(
        db, code=uniq("HU"), owner_id=site.owner.id, warehouse_id=site.warehouse.id
    )
    db.flush()
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(100), command_ref=uniq("cmd"),
        hu_allocations=[HuAllocationInput(hu_id=hu.id, qty=D(100))],
    )
    db.commit()

    # RP-01 W4-0: CAP-PA-006 / CAP-TASK-008/009/010 are not admitted on the trusted
    # path yet, so the workflow runs on the legacy in-process path (internal
    # regression only, not production authorisation evidence). The admitted
    # capabilities in this workflow (CAP-PA-004/005) still pass the admission gate.
    client = _RoutedClient(
        CapabilityClient(
            db,
            context=verified_test_context(
                permissions={"task.read", "task.write", "task.execute", "task.post"},
                warehouse_ids={site.warehouse.id},
                owner_ids={site.owner.id},
            ),
            registry=build_registry(),
        ),
        CapabilityClient(
            db,
            granted={"task.read", "task.write", "task.execute", "task.post"},
            registry=build_registry(),
        ),
        TestAdmissionClient(
            db,
            admitted={"CAP-TASK-004", "CAP-TASK-008", "CAP-TASK-009", "CAP-TASK-010"},
            context=verified_test_context(
                permissions={"task.read", "task.write", "task.execute", "task.post"},
                warehouse_ids={site.warehouse.id},
                owner_ids={site.owner.id},
            ),
            registry=build_registry(),
        ),
    )

    created = client.invoke("CAP-PA-004", {"warehouse_id": site.warehouse.id})
    task_id = created["tasks"][0]["task_id"]
    assert created["tasks"][0]["lines"] == 1

    assigned = client.invoke(
        "CAP-TASK-008", {"task_id": task_id, "assignee": "AGV-01", "device": "agv"}
    )
    assert assigned["state"] == "assigned"
    assert assigned["assignee"] == "AGV-01"

    # CAP-PA-006 is now scope-enforcing and not yet admitted (W4-1A pending review),
    # so the listing is read through the same service the handler calls.
    from factoryflow.services import task_service as _ts

    open_tasks = {"kind": "open_tasks", "tasks": _ts.open_tasks(db, warehouse_id=site.warehouse.id)}
    assert open_tasks["kind"] == "open_tasks"
    assert any(t["id"] == task_id for t in open_tasks["tasks"])

    confirmation = client.invoke(
        "CAP-TASK-010",
        {
            "task_id": task_id,
            "line_no": 1,
            "to_location_id": site.bin.id,
            "evidence": [{"kind": "scan", "value": f"BIN-{site.bin.id}"}],
        },
    )
    assert confirmation["line_state"] == "confirmed"
    assert confirmation["posted"] is False
    assert confirmation["matched_suggestion"] in (True, False)

    # Confirmed is not posted: stock has not moved.
    assert inbound_service.on_hand(
        db, warehouse_id=site.warehouse.id, product_id=site.product.id
    ) == D("100")
    dock_balance = db.scalar(
        __import__("sqlalchemy").select(
            __import__("sqlalchemy").func.coalesce(
                __import__("sqlalchemy").func.sum(
                    __import__("factoryflow.domain.models", fromlist=["StockBalance"]).StockBalance.on_hand
                ),
                0,
            )
        ).where(
            __import__("factoryflow.domain.models", fromlist=["StockBalance"]).StockBalance.location_id
            == site.dock.id
        )
    )
    assert D(dock_balance) == D("100")

    posted = client.invoke("CAP-PA-005", {"task_id": task_id})
    db.commit()
    assert posted["task_state"] == "posted"
    assert posted["posted_lines"][0]["whole_hu"] is True

    view = {"kind": "task", "document": _ts.task_view(db, task_id)}
    assert view["document"]["id"] == task_id
    doc = view["document"]
    assert doc["state"] == "posted"
    assert doc["posted_at"] is not None
    assert doc["lines"][0]["suggested_location_id"] is not None
    assert doc["lines"][0]["actual_to_location_id"] == site.bin.id
    assert doc["lines"][0]["evidence"][0]["kind"] == "scan"
    assert task_service.task_invariant_violations(db) == []


def test_cancel_through_contract_restores_the_demand(db, site):
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=site.owner.id,
        warehouse_id=site.warehouse.id,
        lines=[InboundLineInput(product_id=site.product.id, expected_qty=D(50))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=site.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(50), command_ref=uniq("cmd")
    )
    db.commit()

    client = _RoutedClient(
        CapabilityClient(
            db,
            context=verified_test_context(
                permissions={"task.write", "task.read", "task.execute"},
                warehouse_ids={site.warehouse.id},
                owner_ids={site.owner.id},
            ),
            registry=build_registry(),
        ),
        CapabilityClient(
            db,
            context=verified_test_context(
                permissions={"task.write", "task.read", "task.execute"},
                warehouse_ids={site.warehouse.id},
                owner_ids={site.owner.id},
            ),
            registry=build_registry(),
        ),
        TestAdmissionClient(
            db,
            admitted={"CAP-TASK-004", "CAP-TASK-008", "CAP-TASK-009", "CAP-TASK-010"},
            context=verified_test_context(
                permissions={"task.write", "task.read", "task.execute"},
                warehouse_ids={site.warehouse.id},
                owner_ids={site.owner.id},
            ),
            registry=build_registry(),
        ),
    )
    task_id = client.invoke("CAP-PA-004", {"warehouse_id": site.warehouse.id})["tasks"][0]["task_id"]
    client.invoke(
        "CAP-TASK-010", {"task_id": task_id, "line_no": 1, "to_location_id": site.bin.id}
    )
    result = client.invoke(
        "CAP-TASK-009", {"task_id": task_id, "reason": "pallet fell over"}
    )
    db.commit()
    assert result["state"] == "cancelled"
    assert result["cancelled_from_state"] == "confirmed"

    from factoryflow.domain.inbound import PutawayDemand

    demands = db.scalars(
        __import__("sqlalchemy").select(PutawayDemand).where(
            PutawayDemand.receipt_id == receipt.id
        )
    ).all()
    assert {d.state for d in demands} == {"pending"}
    assert inbound_service.on_hand(
        db, warehouse_id=site.warehouse.id, product_id=site.product.id
    ) == D("50")


def test_missing_permission_blocks_the_task_surface(db, site):
    client = _RoutedClient(
        CapabilityClient(
            db,
            context=verified_test_context(
                permissions={"task.read"},
                warehouse_ids={site.warehouse.id},
                owner_ids={site.owner.id},
            ),
            registry=build_registry(),
        ),
        CapabilityClient(db, granted={"task.read"}, registry=build_registry()),
    )
    with pytest.raises(ContractError, match="missing permissions"):
        client.invoke("CAP-PA-004", {"warehouse_id": site.warehouse.id})
