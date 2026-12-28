"""策略必须显式写入，按仓和货主重验。"""
from datetime import date, timedelta

from sqlalchemy import select

from factoryflow.domain.masterdata import AbcClass, StrategyConfig
from factoryflow.domain.models import Warehouse
from factoryflow.services import slotting_service
from factoryflow.services.locks import acquire_scope_lock
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00054_space_abc_slotting import _ship
from test_p0007_putaway import after_wait

READ = ("stock.read",)
WRITE = (*READ, "strategy.manage")


def change(client, headers, data, key="CAP-RES-015", ref=None):
    return client.post("/v1/capabilities/" + key, headers=headers,
                       json={"command_ref": ref or uniq("chg"), "payload": data})


def target(scene):
    return {"warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id}


def compute(scene):
    return dict(target(scene), action="compute",
                period_start=str(date.today() - timedelta(days=2)),
                period_end=str(date.today() + timedelta(days=1)))


def test_read_does_not_configure_or_compute(db, scene):
    _ship(db, scene, scene["product"], 3, None)
    client, user = http(db), operator(db, scene, permissions=READ)
    config = dict(target(scene), action="set_config", weights={"distance": 80})
    for old, new, data in [
        ("CAP-RES-013", "CAP-RES-015", config),
        ("CAP-ANA-001", "CAP-ANA-002", compute(scene)),
    ]:
        assert call(client, user, old, data).status_code == 400
        assert change(client, user, data, new).status_code == 404
    assert call(client, user, "CAP-RES-013", dict(target(scene), action="get_config")).status_code == 200
    assert call(client, user, "CAP-ANA-001", dict(target(scene), action="list")).json()["result"]["rows"] == []
    for cls in (StrategyConfig, AbcClass):
        assert db.scalar(select(cls).where(cls.warehouse_id == scene["wh"].id)) is None


def test_disabled_version_and_replay(db, scene):
    client, user = http(db), operator(db, scene, permissions=WRITE)
    data = dict(target(scene), action="set_config", expected_version=0, weights={"distance": 80})
    assert call(client, user, "CAP-RES-015", data).status_code == 422
    ref = uniq("policy")
    first = change(client, user, data, ref=ref)
    assert first.status_code == 200, first.text
    assert first.json()["result"]["strategy"]["version"] == 1
    assert change(client, user, data, ref=ref).json()["replayed"] is True
    assert change(client, user, data).status_code == 409
    assert change(client, user, dict(data, expected_version=1), ref=ref).status_code == 409
    state = dict(target(scene), action="set_config", enabled=False, expected_version=1)
    assert change(client, user, state).status_code == 200
    snap = call(client, user, "CAP-RES-013", dict(target(scene), action="get_config")).json()["result"]["strategy"]
    assert not snap["enabled"] and snap["version"] == 2 and snap["weights"]["distance"] == 80
    assert change(client, user, dict(state, enabled=True, expected_version=2)).json()["result"]["strategy"]["version"] == 3
    other = operator(db, scene, permissions=WRITE, owner=scene["oy"].id)
    assert change(client, other, data, ref=ref).status_code == 404
    assert change(client, other, data).status_code == 404
    assert slotting_service.config_of(db, **target(scene))["version"] == 3


def test_create_rechecks_after_warehouse_lock(engine, db, scene):
    client, user = http(db), operator(db, scene, permissions=WRITE)
    data = dict(target(scene), action="set_config", expected_version=0, weights={"distance": 80})
    acquire_scope_lock(db, data["warehouse_id"])
    slotting_service.set_config(db, **target(scene), weights={"distance": 30})
    after_wait(engine, db, lambda: change(client, user, data))
    assert slotting_service.config_of(db, **target(scene))["weights"]["distance"] == 30


def test_abc_does_not_import_other_warehouse_or_reset_override(db, scene):
    client, user = http(db), operator(db, scene, permissions=WRITE)
    _ship(db, scene, scene["product"], 3, None)
    warehouse = Warehouse(code=uniq("other"), name="Other")
    db.add(warehouse)
    db.commit()
    second = operator(db, dict(scene, wh=warehouse), permissions=WRITE)
    data = compute(scene)
    key = "CAP-ANA-002"
    assert change(client, second, dict(data, warehouse_id=warehouse.id), key).json()["result"]["rows"] == []
    got = change(client, user, data, key)
    assert got.status_code == 200, got.text
    row, = got.json()["result"]["rows"]
    assert row["auto_class"] == "A"
    manual = dict(target(scene), action="set_manual_class", abc_id=row["id"], manual_class="C",
                  expected_manual_class=None)
    assert change(client, second, dict(manual, warehouse_id=warehouse.id), key).status_code == 404
    assert change(client, user, manual, key).status_code == 200
    assert change(client, user, manual, key).status_code == 409
    again, = change(client, user, data, key).json()["result"]["rows"]
    assert again["id"] == row["id"] and again["effective_class"] == "C"
    assert change(client, user, dict(data, period_end="2026-02-31"), key).status_code == 422


def test_gateway_rejects_accidental_read_writes(db, scene, monkeypatch):
    """Deliberate fault injection into an otherwise valid authenticated query."""
    client, user = http(db), operator(db, scene, permissions=READ)
    cfg = dict(target(scene), action="get_config")

    def wrong(session, **ids):
        slotting_service.set_config(session, **ids, weights={"distance": 1})
        return {}

    monkeypatch.setattr(slotting_service, "config_of", wrong)
    rejected = call(client, user, "CAP-RES-013", cfg)
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["error"] == "contract_violation"
    assert db.scalar(select(StrategyConfig).where(
        StrategyConfig.warehouse_id == scene["wh"].id)) is None


def test_role_and_effect_contracts_are_consistent(db):
    from factoryflow.capabilities.contracts import build_registry, make_handlers
    from factoryflow.capabilities.client import verify_handler_consistency
    from factoryflow.api.tool_policy import mode

    registry = build_registry()
    handlers = make_handlers(db)
    assert verify_handler_consistency(registry, handlers) == []
    for contract in registry.all():
        assert callable(handlers[contract.capability_id])
        if contract.side_effect_level == "read":
            assert not any(effect.startswith("write:") for effect in contract.effects)
        if contract.side_effect_level in ("write", "high_risk"):
            assert not all(p.endswith(".read") for p in contract.permissions), contract.capability_id
    for key in ("CAP-RES-015", "CAP-ANA-002"):
        assert mode(registry.get(key)) == "human"
