"""库内路由与主数据岗位。"""

import pytest
from sqlalchemy import select
from factoryflow.domain.models import Warehouse, Location
from factoryflow.domain.masterdata import Aisle, Zone, Workstation, Rack
from test_p00051_capability_http_matrix import scene, http, call, operator, uniq
from test_p0008_strategy import target, change, WRITE


@pytest.mark.parametrize("action", ["set_coordinates", "create_rack", "set_zone_space"])
def test_only_authorized_resource(db, scene, action):
    client, auth = http(db), operator(db, scene, permissions=["masterdata.write"])
    other = Warehouse(code=uniq("W"), name="另外一仓")
    db.add(other)
    db.flush()
    loc = Location(warehouse_id=other.id, code=uniq("L"), name="货位", kind="shelf")
    aisle = Aisle(warehouse_id=other.id, code=uniq("A"))
    zone = Zone(warehouse_id=other.id, code=uniq("Z"), name="区域")
    db.add_all([loc, aisle, zone])
    db.commit()
    key, values = {
        "set_coordinates": ("012", dict(location_id=loc.id, x_m="4", y_m="5")),
        "set_zone_space": ("012", dict(zone_id=zone.id, x_m="4", y_m="5")),
        "create_rack": ("008", dict(aisle_id=aisle.id, code=uniq("rack"))),
    }[action]
    r = call(
        client,
        auth,
        "CAP-RES-" + key,
        dict(values, action=action, warehouse_id=scene["wh"].id),
    )
    assert r.status_code == 404
    db.expire_all()
    assert loc.x_m is None and zone.x_m is None
    assert db.scalar(select(Rack.id).filter_by(aisle_id=aisle.id)) is None


def route_data(db, scene):
    area = Zone(
        warehouse_id=scene["wh"].id, code=uniq("B"), name="快速拣货", kind="bulk"
    )
    db.add(area)
    db.flush()
    scene["bin2"].zone_id = area.id
    db.commit()
    return dict(
        target(scene),
        product_id=scene["product"].id,
        action="set_route",
        expected_version=0,
        enabled=True,
        pick_zone=area.id,
        putaway_zone=area.id,
    )


def test_real_dock_to_routed_zone_and_sale(db, scene):
    from factoryflow.domain.models import StockBalance
    from factoryflow.domain.task import TaskLine
    from test_p00054_acceptance import _receive_task
    from test_p00051_http_outbound import _stage, _stocked

    data = route_data(db, scene)
    client, auth = http(db), operator(db, scene)
    _stocked(db, client, auth, scene, 8)
    manager = operator(db, scene, permissions=WRITE)
    ref = uniq("pref")
    r = change(client, manager, data, ref=ref)
    assert r.status_code == 200, r.text
    assert change(client, manager, data, ref=ref).json()["replayed"]
    assert change(client, manager, data).status_code == 409
    task = _receive_task(db, client, auth, scene, 5)
    db.expire_all()
    line = db.scalar(select(TaskLine).filter_by(task_id=task))
    assert line.suggested_location_id == scene["bin2"].id
    assert (
        call(
            client, auth, "CAP-TASK-008", dict(task_id=task, assignee="clerk")
        ).status_code
        == 200
    )
    assert (
        call(
            client,
            auth,
            "CAP-TASK-010",
            dict(
                task_id=task,
                line_no=line.line_no,
                qty="5",
                to_location_id=scene["bin2"].id,
            ),
        ).status_code
        == 200
    )
    assert call(client, auth, "CAP-PA-005", dict(task_id=task)).status_code == 200
    stage = _stage(db, scene)
    order = call(
        client,
        auth,
        "CAP-OUT-001",
        dict(
            target(scene),
            order_no=uniq("sale"),
            staging_location_id=stage.id,
            lines=[dict(product_id=data["product_id"], qty="7")],
        ),
    ).json()["result"]["order_id"]
    for code in ("002", "003"):
        response = call(
            client,
            auth,
            "CAP-OUT-" + code,
            dict(order_id=order, command_ref=uniq("order")),
        )
        assert response.status_code == 200, response.text
    db.expire_all()
    for key, expected in (("bin", 2), ("bin2", 5)):
        assert (
            db.scalar(
                select(StockBalance.reserved).filter_by(location_id=scene[key].id)
            )
            == expected
        )
    disabled = {k: v for k, v in data.items() if k not in ("putaway_zone", "pick_zone")}
    off = change(client, manager, dict(disabled, expected_version=1, enabled=False))
    assert off.json()["result"]["route"]["enabled"] is False
    assert (
        change(client, manager, dict(data, expected_version=2)).json()["result"][
            "route"
        ]["version"]
        == 3
    )


def test_station_distance_conflict_and_disable(db, scene):
    client, master = http(db), operator(db, scene, permissions=["masterdata.write"])
    reader = operator(db, scene, permissions=["stock.read"])
    wh = scene["wh"].id
    loc = scene["bin"]
    code = uniq("P")
    create = dict(
        warehouse_id=wh,
        action="create_workstation",
        code=code,
        kind="picking",
        location_ids=[loc.id],
    )
    assert change(client, master, create, "CAP-RES-008").status_code == 200

    def lookup():
        r = call(
            client,
            reader,
            "CAP-RES-013",
            dict(target(scene), action="stations", search=code, location_id=loc.id),
        )
        assert r.status_code == 200, r.text
        return r.json()["result"]["rows"][0]

    old = lookup()["distance"]
    assert old == dict(kind="unknown", source=None, distance_m=None, known=False)
    entry = dict(
        action="set_distance",
        warehouse_id=wh,
        from_ref=loc.code,
        to_kind="workstation",
        to_ref=code,
        expected_distance=old,
        distance_kind="travel",
        source="测距凭据",
        distance_m="6.75",
    )
    assert change(client, reader, entry, "CAP-RES-012").status_code == 404

    def measure(**kw):
        return change(client, master, dict(entry, **kw), "CAP-RES-012")

    assert measure().status_code == 200
    assert measure(distance_m="0").status_code == 409
    current = lookup()["distance"]
    assert current == dict(
        kind="travel", source="测距凭据", known=True, distance_m="6.750"
    )
    assert measure(distance_m="7.1", expected_distance=current).status_code == 200
    assert (
        change(
            client,
            master,
            dict(
                action="set_active",
                entity="workstation",
                code=code,
                warehouse_id=wh,
                active=False,
            ),
            "CAP-RES-008",
        ).status_code
        == 200
    )
    assert not lookup()["active"]
    assert measure(expected_distance=lookup()["distance"]).status_code == 409


def test_route_refusals_and_legal_fallback(db, scene):
    client, manager = http(db), operator(db, scene, permissions=WRITE)
    data = route_data(db, scene)
    foreign = operator(db, scene, permissions=WRITE, owner=scene["oy"].id)
    assert change(client, foreign, data).status_code == 404
    assert change(client, manager, dict(data, pick_zone=9999999)).status_code == 404
    assert change(client, manager, data).status_code == 200
    get = dict(target(scene), action="route", product_id=data["product_id"])
    assert (
        call(client, manager, "CAP-RES-013", get).json()["result"]["route"]["version"]
        == 1
    )
    scene["bin2"].active = False
    db.commit()
    for enabled in (True, False):
        cmd = dict(
            target(scene),
            action="set_config",
            expected_version=0 if enabled else 1,
            enabled=enabled,
        )
        assert change(client, manager, cmd).status_code == 200
        ask = dict(get, action="recommend", qty="2", uom="EA")
        result = call(client, manager, "CAP-RES-013", ask).json()["result"]
        assert result["recommended"]["location_id"] == scene["bin"].id
        assert all(r["location_id"] != scene["bin2"].id for r in result["candidates"])


def test_expiry_precedes_preferred_pick_zone(db, scene):
    from test_p0007_shelf_life import batch, ok
    from factoryflow.domain.models import StockBalance

    data = route_data(db, scene)
    for key, days in (("bin2", 50), ("bin", 15)):
        c, auth, lot, receipt = batch(db, scene, days)
        ok(c, auth, "CAP-IN-008", receipt)
        task = ok(c, auth, "CAP-PA-004", {"warehouse_id": scene["wh"].id})["tasks"][0][
            "task_id"
        ]
        ok(c, auth, "CAP-TASK-008", dict(task_id=task, assignee="clerk"))
        ok(
            c,
            auth,
            "CAP-TASK-010",
            dict(task_id=task, line_no=1, to_location_id=scene[key].id),
        )
        ok(c, auth, "CAP-PA-005", dict(task_id=task))
    assert change(c, auth, data).status_code == 200
    order = ok(
        c,
        auth,
        "CAP-OUT-001",
        dict(
            target(scene),
            order_no=uniq("SO"),
            lines=[dict(product_id=lot.product_id, qty="8")],
        ),
    )["order_id"]
    for code in ("002", "003"):
        ok(
            c,
            auth,
            "CAP-OUT-" + code,
            dict(order_id=order, command_ref=uniq("reserve")),
        )
    db.expire_all()
    for key, expected in (("bin", 8), ("bin2", 0)):
        assert (
            db.scalar(
                select(StockBalance.reserved).filter_by(location_id=scene[key].id)
            )
            == expected
        )


def test_route_waits_and_rejects_stale_version(engine, db, scene):
    from factoryflow.services.locks import acquire_scope_lock
    from factoryflow.services import warehouse_route
    from test_p0007_putaway import after_wait

    c, auth = http(db), operator(db, scene, permissions=WRITE)
    data = route_data(db, scene)
    prior = dict(data, pick_zone=scene["bin"].zone_id)
    actor = c.get("/v1/auth/me", headers=auth).json()["principal_id"]
    acquire_scope_lock(db, data["warehouse_id"])
    warehouse_route.configure(db, target(scene), actor, prior)
    after_wait(engine, db, lambda: change(c, auth, data))
    assert (
        warehouse_route.view(db, target(scene), data["product_id"])["pick_zone"]["id"]
        == prior["pick_zone"]
    )


def test_only_the_bound_station_changes(db, scene):
    c, auth = http(db), operator(db, scene, permissions=["masterdata.write"])
    other = Warehouse(code=uniq("W"), name="分站")
    db.add(other)
    db.flush()
    code = uniq("WS")
    stations = [
        Workstation(warehouse_id=w.id, code=code, kind="shipping")
        for w in [other, scene["wh"]]
    ]
    db.add_all(stations)
    db.commit()
    data = dict(action="set_active", entity="workstation", code=code, active=False)
    assert change(c, auth, data, "CAP-RES-008").status_code == 422
    assert (
        change(
            c, auth, dict(data, warehouse_id=scene["wh"].id), "CAP-RES-008"
        ).status_code
        == 200
    )
    db.expire_all()
    assert [s.active for s in stations] == [True, False]
