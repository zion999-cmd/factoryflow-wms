"""配置、过账与读取的实际入口。保留权限、原命令回读和资源归属。"""


# pytest 需在本模块发现并注入下列跨域夹具。
# ruff: noqa: F401, F811
from test_p0007_integration import link
from test_p00055_cross_warehouse import two_warehouses
from sqlalchemy import select
from factoryflow.domain.models import Product
from test_p00051_capability_http_matrix import http, operator, scene, uniq
from test_p0007_foundation import _ensure_uom


def access(db, scene, rights):
    client = http(db)
    user = operator(db, scene, permissions=rights, extra_owners=[scene["oy"].id])

    def send(cap, *, write=False, **payload):
        body = dict(payload=payload)
        if write:
            body.update(command_ref=uniq("action"))

        def run():
            return client.post("/v1/capabilities/CAP-" + cap, headers=user, json=body)

        response = run()
        assert response.status_code == 200, (cap, response.text[:500])
        data = response.json()["result"]
        if write:
            again = run()
            assert again.status_code == 200, again.text
            assert again.json()["replayed"] and again.json()["result"] == data
        return data

    return send


def test_setup_and_partner_actions(db, scene):
    _ensure_uom(db)
    send = access(
        db, scene, ["masterdata.read", "masterdata.write", "config.manage", "*.global"]
    )
    group = "product.category"
    code = uniq("CAT")
    assert send("CFG-001", action="list_groups")["groups"]
    assert send("CFG-005", action="list_templates")["templates"]
    record = send(
        "CFG-002", write=True, action="create", group=group, code=code, name="油品"
    )["item"]
    assert record["version"] == 1
    for version, action in enumerate(("update", "disable", "enable"), 1):
        row = send(
            "CFG-002",
            write=True,
            action=action,
            group=group,
            code=code,
            expected_version=version,
            **(dict(name="生产用油") if version == 1 else {}),
        )["item"]
        assert (
            row["name"] == "生产用油"
            and row["version"] == version + 1
            and row["active"] == (version != 2)
        )
        assert send("CFG-001", action="describe", code=code, group=group)["item"] == row
    assert send("CFG-001", action="list_items", group=group, search=code)["total"] == 1
    a, b = scene["ox"].id, scene["oy"].id
    name = uniq("VENDOR")
    row = send(
        "CFG-007",
        write=True,
        action="create",
        roles=["SUPPLIER"],
        code=name,
        name="油品供应商",
        linked_owner_ids=[a],
    )["row"]
    for action, extra in [
        ("update", dict(name="材料供应商")),
        ("attach_owner", dict(linked_owner_id=b)),
        ("detach_owner", dict(linked_owner_id=b)),
        ("disable", {}),
        ("enable", {}),
    ]:
        v = row["version"]
        row = send(
            "CFG-007",
            write=True,
            action=action,
            id=row["id"],
            expected_version=v,
            **extra,
        )["row"]
        assert row["version"] == v + 1 and row["active"] == (action != "disable")
        assert set(row["owner_ids"]) == ({a, b} if action == "attach_owner" else {a})
        assert row["name"] == "材料供应商"
    for action, p in [
        ("list", dict(search=name)),
        ("by_ids", dict(ids=[row["id"]])),
        ("describe", dict(id=row["id"])),
    ]:
        data = send("CFG-003", action=action, entity="partner", **p)
        assert (data["row"] if action == "describe" else data["rows"][0])["id"] == row[
            "id"
        ]
    sku = uniq("PART")
    payload = dict(
        dataset="product", rows=[dict(code=sku, name="散装", uom="EA", owner_id=a)]
    )
    preview = send("CFG-008", **payload)
    q = select(Product).filter_by(sku=sku)
    assert preview["summary"]["create"] == 1 and db.scalar(q) is None
    written = send("CFG-009", write=True, expected_digest=preview["digest"], **payload)
    assert written["created"] == 1 and db.scalars(q).one().owner_id == a


def test_planning_has_no_inventory_effect(db, scene):
    from test_p0007_document_review import rule, approver, configure, ok, submit_payload
    from test_p0007_production import create, submit
    from test_p0007_fulfilment import document
    from factoryflow.domain.models import StockLedger

    c, user = http(db), operator(db, scene)
    _, role = approver(db, scene)
    for kind in ["outbound", "production"]:
        scope = dict(kind=kind, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)
        configure(c, user, rule(scene, [role], kind))
        assert ok(c, user, "CAP-DOC-005", dict(**scope, action="read"))["version"] == 1
    key = ok(c, user, "CAP-OUT-001", document(scene))["order_id"]
    job = ok(c, user, "CAP-PROD-002", create(scene))["id"]
    for action, status in [
        ("submit", "pending"),
        ("remind", "pending"),
        ("withdraw", "withdrawn"),
    ]:
        req = submit_payload(c, user, key, action, outbound=True)
        assert ok(c, user, "CAP-DOC-003", req)["state"] == status
        assert submit(c, user, job, action)["state"] == status
    assert (
        db.scalar(select(StockLedger.id).filter_by(warehouse_id=scene["wh"].id)) is None
    )


def test_master_and_resource_evidence(db, scene):
    wh, ox, loc = scene["wh"].id, scene["ox"].id, scene["bin"]
    product = scene["product"]
    product.serial_controlled = True
    db.commit()
    send = access(
        db, scene, ["masterdata.read", "masterdata.write", "stock.read", "*.global"]
    )
    code = uniq("SER")
    assert (
        send(
            "MD-011",
            write=True,
            action="create_serial",
            product_id=product.id,
            serial_no=code,
        )["serial"]["serial_no"]
        == code
    )
    assert send("MD-006", action="list", product_id=product.id, owner_id=ox)[
        "rows"
    ] == [
        dict(
            product_id=product.id,
            sku=product.sku,
            uom="EA",
            owner_id=ox,
            serial_policy="single_piece",
        )
    ]
    assert isinstance(send("MD-010", action="list")["conversions"], list)
    assert (
        send(
            "ANA-001",
            action="class_of",
            warehouse_id=wh,
            owner_id=ox,
            product_id=product.id,
        )["classification"]["class"]
        == "UNCLASSIFIED"
    )
    assert loc.id in {
        r["id"] for r in send("RES-008", action="list", warehouse_id=wh)["rows"]
    }
    assert (
        send(
            "RES-012",
            write=True,
            action="set_zone_space",
            warehouse_id=wh,
            zone_id=loc.zone_id,
            x_m="2",
            y_m="4",
        )["zone"]["id"]
        == loc.zone_id
    )
    assert (
        send(
            "RES-012",
            write=True,
            action="set_coordinates",
            warehouse_id=wh,
            location_id=loc.id,
            x_m="3",
            y_m="6",
        )["location"]["id"]
        == loc.id
    )
    assert (
        send(
            "RES-008",
            write=True,
            action="add_restriction",
            warehouse_id=wh,
            location_id=loc.id,
            restriction_kind="product",
            ref_code=product.sku,
        )["id"]
        > 0
    )
    db.refresh(loc)
    assert (loc.x_m, loc.y_m) == (3, 6)


def test_putback_cancel_then_switch_rule(db, scene):
    from test_p00054_ops import _rule_with_stock, _on_hand
    from factoryflow.domain.models import InventoryIdentity

    rule, source, shelf = _rule_with_stock(db, scene, pick_qty=20)
    wh, ox = scene["wh"].id, scene["ox"].id
    send = access(
        db, scene, ["task.write", "task.read", "stock.read", "strategy.manage"]
    )
    task = send(
        "IE-001",
        write=True,
        action="return_to_reserve",
        rule_id=rule.id,
        qty="3",
        reason="拣货区超水位",
    )["task"]["task_id"]
    query = dict(warehouse_id=wh, owner_id=ox, task_id=task)
    assert send("TASK-002", action="takeovers", **query)["rows"] == []
    who = db.scalar(
        select(InventoryIdentity.id).filter_by(product_id=scene["product"].id)
    )
    assert (
        send(
            "AUD-003",
            action="identity_history",
            warehouse_id=wh,
            owner_id=ox,
            identity_id=who,
        )["action"]
        == "identity_history"
    )
    result = send(
        "IE-001", write=True, action="cancel_put_back", task_id=task, reason="计划更改"
    )
    assert result["task"]["state"] == "cancelled"
    for enabled in (False, True):
        assert (
            send(
                "IE-001",
                write=True,
                action="set_rule_enabled",
                rule_id=rule.id,
                enabled=enabled,
            )["rule"]["enabled"]
            == enabled
        )
    assert _on_hand(db, shelf.id) == _on_hand(db, source.id) == 20


def test_stack_cancel_then_release(db, scene):
    from test_p00053_stacking import _stack_area, _hu_at, _weigh, D

    _weigh(db, scene, weight=D("1"))
    loc, stack = _stack_area(db, scene)
    lower, upper = (_hu_at(db, scene, loc) for _ in range(2))
    send = access(db, scene, ["hu.write", "task.write", "task.read", "stock.read"])

    def stack_op(action, **kw):
        return send("RES-010", write=True, action=action, **kw)

    def move(action, **kw):
        return send("RES-011", write=True, action=action, **kw)

    assert (
        D(
            stack_op("set_position", stack_id=stack.id, layer_no=2, weight_limit="200")[
                "position"
            ]["weight_limit"]
        )
        == 200
    )
    for i, h in enumerate((lower, upper), 1):
        stack_op("place", hu_code=h.code, location_id=loc.id, layer_no=i)
    place = move("plan", hu_code=lower.code)["plan"]["candidates"][0]
    task = move(
        "create_removal_task", hu_code=upper.code, to_location_id=place["location_id"]
    )["task"]
    assert (
        move("cancel_removal_task", task_id=task["task_id"], reason="取消搬离")["task"][
            "state"
        ]
        == "cancelled"
    )

    def check():
        return [
            r["occupied_by_hu_id"]
            for r in stack_op("positions", stack_id=stack.id)["positions"]
        ]

    assert check() == [lower.id, upper.id]
    stack_op("release", hu_code=upper.code)
    assert check() == [lower.id, None]


def test_refuse_before_receipt(db, scene):
    from test_p0007_reverse import _stocked, shipped, request, ok, step, READ, END

    client, user = http(db), operator(db, scene)
    _stocked(db, client, user, scene)
    source = shipped(db, client, user, scene)
    key = dict(
        order_id=ok(client, user, "CAP-RET-001", request(scene, *source))[
            "return_order_id"
        ]
    )
    cmd = step(client, user, key, "reject")
    assert not ok(client, user, END, cmd)["replayed"]
    assert ok(client, user, END, cmd)["replayed"]
    assert ok(client, user, READ, key)["state"] == "cancelled"


def test_refuse_message(db, link):
    from test_p0007_integration import publish, handle, send, ProductionOrder

    c, user, _, key, msg, _ = link
    publish(c, user, key, msg)
    send(link, msg)
    assert handle(link, msg, action="reject")["state"] == "rejected"
    assert send(link, msg)["duplicate"]
    assert not db.scalar(
        select(ProductionOrder.id).filter_by(warehouse_id=key["warehouse_id"])
    )


def test_cancel_relocation(db, scene):
    from test_p00054_ops import _shelf, _on_hand, _weigh, D
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    _weigh(db, scene, weight=D("1"), volume=D("1"))
    shelves = [_shelf(db, scene, storage_mode="random") for _ in range(2)]
    shelves[1].kind = "pickface"
    db.commit()
    send = access(db, scene, ["task.write", "task.read", "stock.read"])
    key = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)
    for loc, n in zip(shelves, (6, 4)):
        line = PostingLine(
            location_id=loc.id,
            product_id=scene["product"].id,
            qty_change=D(n),
            uom="EA",
            movement_type="receipt",
            owner_id=key["owner_id"],
        )
        post(
            db,
            command_ref=uniq("rcv"),
            payload_hash=compute_payload_hash([line]),
            lines=[line],
        )
        from dataclasses import replace

        for follow in (replace(line, movement_type="shipment", qty_change=-D(n)), line):
            post(
                db,
                command_ref=uniq("turn"),
                payload_hash=compute_payload_hash([follow]),
                lines=[follow],
            )
    db.commit()
    from datetime import date, timedelta
    from factoryflow.services import abc_service

    abc_service.compute(
        db,
        **key,
        period_start=date.today() - timedelta(days=7),
        period_end=date.today(),
    )
    db.commit()
    moves = send("RES-014", write=True, action="plan", **key)["moves"]
    move = next(m for m in moves if m.get("to_location_id"))
    task = send("RES-014", write=True, action="apply", moves=[move], **key)["tasks"][0]
    assert (
        send(
            "RES-014",
            write=True,
            action="cancel_task",
            task_id=task["task_id"],
            reason="停止优化",
        )["task"]["state"]
        == "cancelled"
    )
    db.expire_all()
    assert [_on_hand(db, s.id) for s in shelves] == [6, 4]


def test_transit_evidence(db, two_warehouses):
    from test_p00055_cross_warehouse import (
        client_and_headers,
        stock_in_warehouse,
        start_cross_warehouse,
        transit_bucket,
        on_hand,
        call,
    )

    wh = two_warehouses
    c, user, s = client_and_headers(db, wh)
    identity = stock_in_warehouse(db, wh, s, 10)
    _, tid = start_cross_warehouse(db, c, user, wh, identity, 10)

    def query(action, **kw):
        r = call(
            c,
            user,
            "CAP-INV-011",
            dict(
                action=action,
                warehouse_id=wh["source"].id,
                owner_id=wh["owner"].id,
                **kw,
            ),
        )
        assert r.status_code == 200, r.text
        return r.json()["result"]

    (row,) = query("list")["rows"]
    detail = query("detail", transit_id=row["transit_id"])["result"]
    assert detail["task"]["task_id"] == tid and detail["identity_id"] == identity
    res = query("diagnose")["result"]
    assert (
        res["open_transits"] == 1
        and res["stale_transits"] == 0
        and res["conclusion"] == "unknown"
    )
    assert on_hand(db, identity, transit_bucket(db, wh["source"].id).id) == 10


def test_false_observation(db, two_warehouses):
    from test_p00055_cross_warehouse import (
        client_and_headers,
        _stock_in,
        call,
        on_hand,
        StockBalance,
    )
    from factoryflow.domain.hu import HandlingUnit

    wh = two_warehouses
    c, user, s = client_and_headers(db, wh)
    key = wh["source"].id
    loc = wh["loc"][key]
    _stock_in(db, s | dict(bin=loc["bin"], dock=loc["dock"]), hu_type="pallet", qty=3)
    db.commit()
    item = db.scalars(select(HandlingUnit).filter_by(owner_id=wh["owner"].id)).one()
    identity = db.scalar(
        select(StockBalance.identity_id).filter_by(location_id=loc["bin"].id)
    )
    item.location_id = loc["bin2"].id
    db.commit()

    def act(action, **kw):
        r = call(c, user, "CAP-INV-012", dict(action=action, warehouse_id=key, **kw))
        assert r.status_code == 200, r.text
        return r.json()["result"]

    case = act("detect")["rows"][0]["id"]
    assert (
        act("verify", mismatch_id=case, note="复核扫码")["result"]["state"]
        == "verified"
    )
    item.location_id = loc["bin"].id
    db.commit()
    assert (
        act("reject", mismatch_id=case, note="误扫已核实")["result"]["state"]
        == "rejected"
    )
    assert on_hand(db, identity, loc["bin"].id) == 3


def test_equipment_and_master(db, scene):
    from decimal import Decimal
    from factoryflow.domain.masterdata import Zone
    from factoryflow.domain.hu import Carrier

    send = access(
        db,
        scene,
        [
            "masterdata.write",
            "masterdata.read",
            "carrier.write",
            "hu.write",
            "*.global",
        ],
    )
    zone = dict(
        entity="zone",
        id=send(
            "MD-012",
            write=True,
            action="create",
            entity="zone",
            warehouse_id=scene["wh"].id,
            code=uniq("zone"),
            name="退料区",
        )["id"],
    )
    for action in ("update", "disable", "enable"):
        send(
            "MD-012",
            write=True,
            action=action,
            **zone,
            **(dict(name="余料区") if action == "update" else {}),
        )
        db.expire_all()
        row = db.get(Zone, zone["id"])
        assert row.active == (action != "disable") and row.name == "余料区"
    box = dict(product_id=scene["product"].id, code=uniq("pack"))
    send("MD-009", write=True, action="create", qty_per="12", uom="EA", **box)
    for action in ("retire", "enable"):
        send("MD-009", write=True, action=action, **box)
    assert (
        Decimal(
            send("MD-009", write=True, action="convert", packages="3", **box)["amount"]
        )
        == 36
    )
    code = uniq("HU")
    send("HU-008", write=True, action="create", name="周转箱", code=code)
    for action, state in [("disable", "disabled"), ("enable", "active")]:
        assert (
            send("HU-008", write=True, action=action, code=code)["hu_type"]["status"]
            == state
        )
    tag = uniq("tag")
    send(
        "HU-009",
        write=True,
        action="register",
        carrier_code=tag,
        carrier_type="pallet",
        owner_id=scene["ox"].id,
    )
    send("HU-009", write=True, action="update", carrier_code=tag, model="1200")
    assert db.scalars(select(Carrier).filter_by(code=tag)).one().model == "1200"


def test_actual_repack(db, scene):
    from test_p0007_reverse import _stocked, open_box, StockBalance, InventoryIdentity

    c, user = http(db), operator(db, scene)
    loose = _stocked(db, c, user, scene, 7)
    _, one = open_box(db, scene, c, user)
    _, two = open_box(db, scene, c, user)
    loc = scene["bin"].id
    send = access(db, scene, ["hu.write", "stock.read"])

    def packed(hu):
        db.expire_all()
        return db.execute(
            select(StockBalance.identity_id, StockBalance.on_hand)
            .join(InventoryIdentity, StockBalance.identity_id == InventoryIdentity.id)
            .where(
                InventoryIdentity.hu_id == hu,
                StockBalance.location_id == loc,
                StockBalance.on_hand > 0,
            )
        ).one()

    def act(action, hu, identity, n, **kw):
        send(
            "WEB-016",
            write=True,
            action=action,
            hu_id=hu,
            identity_id=identity,
            qty=str(n),
            command_ref=uniq("pack"),
            **kw,
        )

    act("load", one.id, loose.id, 5, location_id=loc)
    act("repack", one.id, packed(one.id)[0], 3, to_hu_id=two.id)
    act("unload", two.id, packed(two.id)[0], 1)
    assert [packed(key)[1] for key in (one.id, two.id, None)] == [2, 2, 3]


def test_design_materials_and_withdraw(db, scene):
    from base64 import b64encode, b64decode
    from test_p00062_designer import _dxf_bytes
    from io import BytesIO
    from openpyxl import load_workbook

    loc = scene["bin"]
    area = dict(warehouse_id=scene["wh"].id)
    read = access(db, scene, ["designer.read"])
    write = access(db, scene, ["designer.write"])
    draft = write(
        "DSN-009",
        write=True,
        action="save",
        kind="floor_area",
        name="地堆",
        payload=dict(prefix="V1"),
        **area,
    )
    assert read("DSN-004", action="get", draft_id=draft["id"])["draft"][
        "payload"
    ] == dict(prefix="V1")
    result = write("DSN-009", write=True, action="discard", draft_id=draft["id"])
    assert result["draft"]["status"] == "discarded"
    parsed = read("DSN-006", content_base64=b64encode(_dxf_bytes()).decode(), **area)
    assert not read("DSN-004", action="list_backgrounds", **area)["backgrounds"]
    plan = write(
        "DSN-009",
        write=True,
        action="save_background",
        name="厂区",
        payload=parsed,
        **area,
    )
    (background,) = read("DSN-004", action="list_backgrounds", **area)["backgrounds"]
    assert background["id"] == plan["id"]
    for action in ("template", "export"):
        file = write("DSN-005", write=True, action=action, **area)
        book = load_workbook(BytesIO(b64decode(file["content_base64"])), read_only=True)
        rows = list(book.active.values)
        assert rows
        if action == "export":
            assert any(loc.code in row for row in rows)
        book.close()
    labels = read("DSN-008", codes=[loc.code], copies=2, **area)
    (label,) = labels["labels"]
    assert (
        label["copies"] == 2 and label["barcode"] == loc.code and "<svg" in label["svg"]
    )
    result = write(
        "DSN-009",
        write=True,
        action="withdraw",
        codes=[loc.code],
        reason="空位停用",
        mode="retire",
        **area,
    )
    db.refresh(loc)
    assert result["withdrawn"] == 1 and not loc.active
