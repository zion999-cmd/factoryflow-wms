"""Opt-in factory acceptance on a NEW synthetic, local site.py station only.
Never install this test or the simulated independent accounts in the product image.
"""

import json
import os
import secrets
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
import httpx2 as httpx


def scenario(root, client):
    def invoke(actor, path, body=None, expected=200):
        reply = client.request(
            "GET" if body is None else "POST",
            "/v1/" + path,
            json=body,
            headers=auth.get(actor, {}),
        )
        if reply.status_code != expected:
            detail = (
                reply.json().get("error", {})
                if path.startswith("capabilities/")
                else {}
            )
            raise ValueError(
                actor,
                path,
                reply.status_code,
                detail.get("code"),
                detail.get("message", "")[:120],
            )
        return reply.json()

    def login(actor):
        token = invoke(
            None,
            "auth/login",
            dict(code=actor, password=(root / actor).read_text().strip()),
        )["access_token"]
        auth[actor] = {"Authorization": "Bearer " + token}
        info = invoke(actor, "auth/me")
        assert info["principal_id"] == actor
        return info

    def authorize(target, path, data, operation):
        url = "admin/principals/" + target + "/" + path
        invoke("admin", url, data, 409)
        (r,) = [
            r
            for r in invoke("reviewer", "admin/access-reviews")["items"]
            if r["status"] == "requested"
        ]
        change = r["change"]
        assert change["target"] == target and change["action"] == operation
        if operation == "grant":
            assert change["role"] == data["role_code"]
        else:
            assert (
                change["warehouses"] == data["warehouse_ids"]
                and change["owners"] == data["owner_ids"]
            )
        invoke(
            "reviewer",
            "admin/access-reviews/" + r["id"] + "/decide",
            dict(approve=True, note="隔离演练岗位职责已逐项核对"),
        )
        invoke("admin", url, data)

    def person(actor, role, area=None, extra=()):
        pwd = secrets.token_urlsafe(21)
        with (root / actor).open("x") as f:
            print(pwd, file=f)
        invoke("admin", "admin/principals", dict(code=actor, password=pwd))
        if area:
            invoke("admin", "admin/principals/" + actor + "/scopes", area)
        if role == "auditor":
            invoke(
                "admin", "admin/principals/" + actor + "/roles", dict(role_code=role)
            )
        else:
            authorize(actor, "roles", dict(role_code=role), "grant")
        for add in extra:
            authorize(actor, "roles", dict(role_code=add), "grant")
        info = login(actor)
        if area:
            assert (
                not info["global_scope"]
                and info["warehouse_ids"] == area["warehouse_ids"]
                and info["owner_ids"] == area["owner_ids"]
            )
        print("独立人员", actor, role, flush=True)

    def business(actor, key, data, **kwargs):
        body = {"payload": data, **kwargs}
        return invoke(actor, "capabilities/CAP-" + key, body)["result"]

    auth = {}
    try:
        for actor in ["admin", "reviewer", "approver"]:
            me = login(actor)
            assert "opening.post" not in me["permissions"]
        assert not me["warehouses"] and not me["owners"]
        rights = [
            "*.global",
            "masterdata.read",
            "masterdata.write",
            "designer.read",
            "designer.write",
            "stock.read",
            "config.manage",
        ]
        invoke(
            "admin",
            "admin/roles",
            dict(code="site-implementation", name="验收工厂实施", permissions=rights),
        )
        person("installer", "site-implementation")

        def md(entity, code, name):
            row = business(
                "installer",
                "MD-012",
                dict(action="create", entity=entity, code=code, name=name),
                command_ref="ACCEPT-" + code,
            )
            return row.get(entity + "_id") or row["id"]

        owner = md("owner", "FACTORY", "制造工厂")
        wh = md("warehouse", "RAW", "原材料仓")
        ids = dict(warehouse_id=wh, owner_id=owner)
        product = business(
            "installer",
            "MD-013",
            dict(
                action="create",
                sku="MAT01",
                name="标准件",
                uom="EA",
                owner_id=owner,
                unit_net_weight_kg="0.5",
            ),
            command_ref="ACCEPT-PART",
        )["product"]
        assert product["id"]
        design = dict(
            kind="rack_grid",
            warehouse_id=wh,
            zone_code="RACK",
            aisles=1,
            racks_per_aisle=1,
            levels_per_rack=2,
            slots_per_level=4,
            start_x_m="0",
            start_y_m="0",
            aisle_width_m="3",
            rack_spacing_m="0.2",
            rack_length_m="2.4",
            rack_depth_m="1.2",
            level_height_m="1.8",
            capacity="100",
            capacity_uom="EA",
            max_weight="500",
            storage_mode="mixed",
        )
        digest = business("installer", "DSN-002", design)["plan_digest"]
        business(
            "installer",
            "DSN-003",
            dict(design, plan_digest=digest),
            command_ref="ACCEPT-PLAN",
        )
        for kind, name in [("dock", "原料收货"), ("staging", "原料暂存")]:
            business(
                "installer",
                "WEB-017",
                dict(warehouse_id=wh, code=kind.upper(), name=name, kind=kind),
                command_ref="ACCEPT-" + kind,
            )
        bins = business(
            "installer", "WEB-008", dict(kind="location", warehouse_id=wh, limit=20)
        )["rows"]
        shelves = sorted(r["code"] for r in bins if r["code"].startswith("RACK"))
        assert len(shelves) == 8 and len(bins) == 10
        area = dict(warehouse_ids=[wh], owner_ids=[owner])
        authorize("approver", "scopes", area, "scope")
        assert invoke("approver", "auth/me")["owner_ids"] == [owner]
        for user, role in [
            ("opening", "opening-operator"),
            ("reports", "auditor"),
            ("receiving", "inbound-clerk"),
            ("keeper", "movement-posting"),
            ("sales", "outbound-planner"),
            ("planner", "production-clerk"),
        ]:
            person(user, role, area)
        person("advisor", "auditor", area, extra=("model-user",))
        person("picker", "warehouse-operator", area)
        person("shipping", "shipping-clerk", area)
        person("quality", "quality-controller", area)
        person(
            "publisher", "platform-admin", extra=("model-manager", "knowledge-manager")
        )
        person("dispatcher", "outbound-planner", area, extra=("model-user",))
        row = dict(
            line="1",
            sku="MAT01",
            location=shelves[0],
            uom="EA",
            qty="80",
            held="0",
            reserved="0",
            hu="",
            lot="",
            expiry="",
            serial="",
            quality="AVAILABLE",
            quality_ref="QA01",
            reason="",
            responsible="",
            freeze_ref="",
            order_no="",
            order_line="",
        )
        payload = dict(
            **ids,
            warehouse="RAW",
            owner="FACTORY",
            source="模拟工厂截止清单",
            snapshot="BASE1",
            cutoff="2026-12-01T00:00:00+08:00",
            stop_proof="模拟停写1",
            restore_proof="模拟备份1",
            handover="模拟交接1",
            other_open=0,
            rows=[row],
            controls=[{k: row[k] for k in ("sku", "uom", "qty", "held", "reserved")}],
        )
        preview = business("opening", "OPEN-001", payload)
        plan = dict(payload, digest=preview["digest"])
        key = invoke(
            "opening", "approvals", dict(capability_id="CAP-OPEN-002", payload=plan)
        )["approval_id"]
        invoke(
            "approver",
            "approvals/" + key + "/decide",
            dict(approve=True, note="演练原料仓标准件独立控制数80"),
        )

        def check():
            return business("reports", "WEB-003", dict(**ids, limit=20))

        assert check()["total"] == 0
        for _ in range(2):
            business(
                "opening",
                "OPEN-002",
                dict(plan, observed="演练实盘核对80件"),
                approval_token=key,
                command_ref="ACCEPT-OPENING",
            )
        report = check()
        (item,) = report["rows"]
        assert (
            report["total"] == 1
            and item["product_id"] == product["id"]
            and Decimal(item["on_hand"]) == Decimal(item["allocatable"]) == 80
        )
        print("仓库、角色、独立审批及重放后在库与可用量核对通过", shelves[0])
    finally:
        for actor in auth:
            invoke(actor, "auth/logout", {})


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("验收需要断言")
    os.umask(0o077)
    folder = Path(sys.argv[1]).resolve()
    cfg = json.loads((folder / "station.json").read_text())
    prefix = cfg["prefix"]
    if "desktop_db_port" in cfg:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra"))
        import desktop_runtime as local

        (db,) = json.loads(
            subprocess.check_output(["docker", "inspect", prefix + "-postgres"])
        )
        assert db["Config"]["Labels"]["factoryflow.station"] == prefix
        local.check_database(db, cfg["desktop_db_port"])
        assert local.state(folder, cfg["port"]) == "running"
    else:
        web, db = json.loads(
            subprocess.check_output(
                ["docker", "inspect", prefix + "-web", prefix + "-postgres"]
            )
        )
        assert all(
            c["Config"]["Labels"]["factoryflow.station"] == prefix for c in (web, db)
        )
        assert web["Image"] == cfg["image"] and web["NetworkSettings"]["Ports"][
            "8000/tcp"
        ] == [{"HostIp": "127.0.0.1", "HostPort": str(cfg["port"])}]
    assert sys.argv[2] == "--synthetic-only" and not (folder / "installer").exists()
    with httpx.Client(
        base_url="http://127.0.0.1:" + str(cfg["port"]), trust_env=False, timeout=25
    ) as client:
        scenario(folder, client)
