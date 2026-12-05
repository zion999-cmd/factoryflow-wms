"""P0005.2 — concurrent packing, repeated submission and failed-repack rollback."""

from __future__ import annotations

import threading
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.outbound import PackingUnit
from factoryflow.services import hu_service, packing_unit_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)

D = Decimal


def test_two_terminals_cannot_pack_the_same_hu(db, scene):
    """The database decides: one live packing unit per HU, even under a race."""
    client, headers = http(db), operator(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=4)
    results: list[tuple[int, str]] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        local = TestClient(client.app, raise_server_exceptions=False)
        response = local.post(
            "/v1/capabilities/CAP-OUT-012", headers=headers,
            json={"payload": {"action": "open", "code": f"RACE-{index}-{uniq('x')}",
                              "hu_id": pallet.id}},
        )
        with lock:
            results.append((response.status_code, response.text[:120]))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    codes = sorted(code for code, _ in results)
    assert codes.count(200) == 1, results
    assert codes.count(409) + codes.count(400) >= 1, results
    db.expire_all()
    live = db.scalars(select(PackingUnit).where(
        PackingUnit.hu_id == pallet.id,
        PackingUnit.state.in_(("open", "sealed")))).all()
    assert len(live) == 1, "exactly one unit owns the pallet"
    assert hu_service.content_total(db, pallet, include_nested=True) == D(4)


def test_repeated_seal_is_refused_and_stock_is_untouched(db, scene):
    client, headers = http(db), operator(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=7)
    code = uniq("PU")
    assert call(client, headers, "CAP-OUT-012",
                {"action": "open", "code": code, "hu_id": pallet.id}).status_code == 200
    first = call(client, headers, "CAP-OUT-012", {"action": "seal", "code": code})
    assert first.status_code == 200, first.text
    before = hu_service.content_total(db, pallet, include_nested=True)

    second = call(client, headers, "CAP-OUT-012", {"action": "seal", "code": code})
    assert second.status_code in (400, 422), second.text
    db.expire_all()
    assert hu_service.content_total(db, pallet, include_nested=True) == before
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == code)).state == "sealed"


def test_failed_repack_leaves_the_stock_where_it_was(db, scene, monkeypatch):
    """A repack that fails mid-way rolls back: no orphan target, no lost content."""
    client, headers = http(db), operator(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=9)
    code, new_code = uniq("PU"), uniq("HU")
    assert call(client, headers, "CAP-OUT-012",
                {"action": "open", "code": code, "hu_id": pallet.id}).status_code == 200

    def explode(*args, **kwargs):
        raise RuntimeError("conveyor fault")

    monkeypatch.setattr(hu_service, "merge_hus", explode)
    failed = call(client, headers, "CAP-OUT-012", {
        "action": "repack", "code": code, "new_code": new_code})
    assert failed.status_code >= 400, failed.text

    db.expire_all()
    assert hu_service.content_total(db, pallet, include_nested=True) == D(9)
    unit = db.scalar(select(PackingUnit).where(PackingUnit.code == code))
    assert unit.state == "open", "a failed repack does not close the unit"
    target = db.scalar(select(HandlingUnit).where(HandlingUnit.code == new_code))
    # The target HU may exist, but it must not hold stock of the pallet's content.
    if target is not None:
        assert hu_service.content_total(db, target, include_nested=True) == D(0)


def test_failed_unpack_keeps_the_unit_open(db, scene, monkeypatch):
    client, headers = http(db), operator(db, scene)
    pallet = _stock_in(db, scene, hu_type="pallet", qty=3)
    target = hu_service.create_hu(db, code=uniq("TGT"), owner_id=scene["ox"].id,
                                 hu_type="pallet", warehouse_id=scene["wh"].id)
    target.location_id = scene["bin"].id
    db.commit()
    code = uniq("PU")
    call(client, headers, "CAP-OUT-012", {"action": "open", "code": code,
                                         "hu_id": pallet.id})

    def explode(*args, **kwargs):
        raise RuntimeError("scanner offline")

    monkeypatch.setattr(hu_service, "merge_hus", explode)
    failed = call(client, headers, "CAP-OUT-012", {
        "action": "unpack", "code": code, "target_hu_id": target.id})
    assert failed.status_code >= 400, failed.text
    db.expire_all()
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == code)).state == "open"
    assert hu_service.content_total(db, pallet, include_nested=True) == D(3)
