"""Install a small, labelled example through the normal WMS APIs on a fresh local DEV."""

import json
import os
import secrets
import sys
from uuid import uuid4

from sqlalchemy import select, text
from local_env import BACK, STATE, config, check, instance, target, backup, run

SEATS = {
    "demo-setup": ("实施配置", ["demo-site"]),
    "demo-sign": ("独立签核", ["independent-approver"]),
    "demo-open": ("期初经办", ["opening-operator"]),
    "demo-lead": (
        "仓储主管",
        ["warehouse-supervisor", "report-designer", "model-user"],
    ),
    "demo-floor": ("收货作业", ["inbound-clerk", "warehouse-operator"]),
}
KEYS = STATE / "experience.json"
DONE = STATE / "experience-installed"


def show():
    check(sys.stdout.isatty(), "只在本人终端显示")
    if KEYS.exists():
        for k, v in json.loads(KEYS.read_text()).items():
            if k in SEATS:
                print(k, SEATS[k][0], v)


def establish(client, db, creds):
    from factoryflow.identity import AppPrincipal, AppRole, role_permissions
    from factoryflow.identity.permissions import TEMPLATE_BY_CODE
    from factoryflow.services.flow_graph import template
    from factoryflow.services.inventory_service import invariant_violations

    headers = {}

    def result(r):
        if r.status_code not in (200, 201):
            raise SystemExit(
                f"{r.request.url.path} {r.status_code} {r.headers.get('X-Error-Code', '')}"
            )
        return r.json()

    def send(who, path, body=None):
        method = client.get if body is None else client.post
        opts = {} if body is None else {"json": body}
        return method("/v1/" + path, headers=headers[who], **opts)

    def login(code):
        r = client.post("/v1/auth/login", json={"code": code, "password": creds[code]})
        headers[code] = {"authorization": "Bearer " + result(r)["access_token"]}

    def api(who, cap, data, grant=None):
        body = dict(payload=data, command_ref="demo-" + uuid4().hex)
        if grant:
            body["approval_token"] = grant
        return result(send("demo-" + who, "capabilities/CAP-" + cap, body))["result"]

    def admin(path, body):
        return result(send("admin", "admin/" + path, body))

    def add_role(code, name, perms):
        admin("roles", dict(code=code, name=name, permissions=sorted(perms)))

    def assign(code, wh=None, owner=None):
        name, roles = SEATS[code]
        admin(
            "principals",
            dict(
                code=code,
                display_name="体验·" + name,
                kind="user",
                password=creds[code],
            ),
        )
        path = "principals/" + code + "/"
        if wh:
            admin(path + "scopes", dict(warehouse_ids=[wh], owner_ids=[owner]))
        for role in roles:
            body = dict(role_code=role)
            r = send("admin", "admin/" + path + "roles", body)
            if r.status_code == 409:
                review = "admin/access-reviews"
                pending = [
                    x
                    for x in result(send("admin", review))["items"]
                    if x["status"] == "requested" and x["change"].get("target") == code
                ]
                check(len(pending) == 1, "没有唯一匹配的岗位复核")
                entry = pending[0]
                check(
                    entry["change"].get("role") == role
                    and entry["change"]["action"] == "grant",
                    "岗位不符",
                )
                result(
                    send(
                        "reviewer",
                        review + "/" + entry["id"] + "/decide",
                        dict(approve=True, note="仅本机体验站合成岗位"),
                    )
                )
                admin(path + "roles", body)
            else:
                result(r)
        login(code)
        print("岗位", code, flush=True)

    login("admin")
    login("reviewer")
    for role in sorted({r for _, ls in SEATS.values() for r in ls if r != "demo-site"}):
        row = db.scalar(select(AppRole).filter_by(code=role))
        tmpl = TEMPLATE_BY_CODE[role]
        if row is None:
            add_role(role, tmpl.name, tmpl.permissions)
        else:
            check(
                row.active and set(role_permissions(db, row)) == set(tmpl.permissions),
                "已有岗位偏离标准 " + role,
            )
    add_role(
        "demo-site",
        "体验·企业配置",
        [
            "*.global",
            "masterdata.read",
            "masterdata.write",
            "config.manage",
            "stock.read",
            "designer.read",
            "designer.write",
        ],
    )
    assign("demo-setup")

    def entity(kind, code, name):
        data = api(
            "setup", "MD-012", dict(entity=kind, code=code, name=name, action="create")
        )
        return data.get(kind + "_id") or data["id"]

    owner = entity("owner", "SAMPLE", "体验·精工材料")
    wh = entity("warehouse", "DEMO", "体验·制造一仓")
    scope = dict(warehouse_id=wh, owner_id=owner)
    for seat in SEATS:
        if seat != "demo-setup":
            assign(seat, wh, owner)
    setup = dict(
        warehouse_id=wh,
        template_code="process-plant",
        area_codes=["RAW", "FEED"],
        profile=dict(
            expected_version=0,
            mode="standalone",
            encoding="warehouse",
            reason="模拟制造仓",
        ),
    )
    preview = api("setup", "CFG-005", dict(setup, action="preview"))
    check(not preview["conflicts"], "模板冲突")
    api("setup", "CFG-006", dict(setup, expected_digest=preview["digest"]))
    for kind, code, name in [
        ("dock", "RECV", "收货月台"),
        ("staging", "STAGE", "备料暂存"),
    ]:
        api("setup", "WEB-017", dict(warehouse_id=wh, kind=kind, code=code, name=name))
    design = dict(
        kind="rack_grid",
        warehouse_id=wh,
        zone_code="STORE",
        aisles=1,
        racks_per_aisle=1,
        levels_per_rack=1,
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
    api(
        "setup",
        "DSN-003",
        dict(design, plan_digest=api("setup", "DSN-002", design)["plan_digest"]),
    )
    bins = sorted(
        r["code"]
        for r in api(
            "setup", "WEB-008", dict(kind="location", warehouse_id=wh, limit=50)
        )["rows"]
        if r["code"].startswith("STORE")
    )
    check(len(bins) == 4, "货架未生成")
    rows = []
    for i, (sku, name, qty) in enumerate(
        [("AD-01", "添加剂样品", "24"), ("CN-01", "包装件", "48")]
    ):
        api(
            "setup",
            "MD-013",
            dict(
                action="create",
                owner_id=owner,
                sku=sku,
                name=name,
                uom="EA",
                unit_net_weight_kg="0.5",
            ),
        )
        rows.append(
            dict(
                line=str(i + 1),
                sku=sku,
                location=bins[i],
                uom="EA",
                qty=qty,
                held="0",
                reserved="0",
                hu="",
                lot="",
                expiry="",
                serial="",
                quality="AVAILABLE",
                quality_ref="模拟检验",
                reason="",
                responsible="",
                freeze_ref="",
                order_no="",
                order_line="",
            )
        )
    topic = "opening"
    graph = template(topic)
    graph["nodes"][1]["seats"] = [
        dict(
            person_id=db.scalar(select(AppPrincipal.id).filter_by(code="demo-sign")),
            role_id=db.scalar(
                select(AppRole.id).filter_by(code="independent-approver")
            ),
        )
    ]

    def current():
        return api("setup", "DOC-005", dict(action="flow_read", topic=topic))["version"]

    reason = "模拟建账签核"
    api(
        "setup",
        "DOC-006",
        dict(
            action="flow_save",
            topic=topic,
            version=current(),
            graph=graph,
            reason=reason,
        ),
    )
    basis = dict(topic=topic, reason=reason, version=current())
    digest = api("setup", "DOC-005", dict(basis, action="flow_preview", retire=False))[
        "digest"
    ]
    api("setup", "DOC-006", dict(basis, action="flow_publish", digest=digest))
    plan = dict(
        scope,
        warehouse="DEMO",
        owner="SAMPLE",
        cutoff="2025-12-01T10:30:00+08:00",
        source="模拟旧账",
        snapshot="SIM-01",
        stop_proof="模拟停写",
        restore_proof="模拟恢复",
        handover="模拟交接",
        other_open=0,
        rows=rows,
        controls=[
            {k: r[k] for k in ("sku", "uom", "qty", "held", "reserved")} for r in rows
        ],
    )
    plan["digest"] = api("open", "OPEN-001", plan)["digest"]
    grant = result(
        send("demo-open", "approvals", dict(capability_id="CAP-OPEN-002", payload=plan))
    )["approval_id"]
    path = "approvals/" + grant
    flow = result(send("demo-sign", path))["flow"]
    result(
        send(
            "demo-sign",
            path + "/decide",
            dict(approve=True, flow_version=flow["version"], note="模拟期初核对"),
        )
    )
    api("open", "OPEN-002", dict(plan, observed="模拟现场已核"), grant)
    check(result(send("demo-open", path))["status"] == "consumed", "期初未完成")
    report = dict(
        scope,
        topic="balance",
        action="save",
        title="制造一仓库存",
        version=0,
        shared=False,
        archived=False,
        days=30,
        design=dict(
            topic="balance", view="summary", groups=["sku"], columns=["on_hand"]
        ),
    )
    rev = api("lead", "RPT-025", report)["data"]["revision_id"]
    api(
        "lead",
        "RPT-025",
        dict(scope, topic="balance", action="generate", revision_id=rev, format="csv"),
    )
    check(
        not invariant_violations(db, warehouse_id=wh)
        and db.scalar(
            text("select sum(on_hand) from stock_balance where warehouse_id=:w"),
            dict(w=wh),
        )
        == 72,
        "库存不符",
    )
    print("体验仓 DEMO，签核完成，72 EA，报表已生成")


def exercise(url, creds):
    from sqlalchemy.orm import Session
    from fastapi.testclient import TestClient
    from factoryflow.main import create_app
    from factoryflow.identity import AppPrincipal

    from factoryflow.db import get_engine
    from sqlalchemy.engine import make_url

    engine = get_engine()
    check(engine.url == make_url(url), "本机应用与目标库身份不一致")
    try:
        with Session(engine) as db, TestClient(create_app()) as client:
            check(
                db.scalar(text("select version_num from alembic_version")) == "0083"
                and set(db.scalars(select(AppPrincipal.code)))
                == {"admin", "reviewer", "approver"}
                and not db.scalar(
                    text(
                        "select exists(select from warehouse) or exists(select from stock_balance) or exists(select from flow_revision)"
                    )
                ),
                "只允许在尚未启用的本机空环境演示",
            )
            establish(client, db, creds)
    finally:
        engine.dispose()


def start(cfg, rehearse):
    from contextlib import nullcontext
    from local_profile import scratch

    if not rehearse and DONE.exists():
        print("已初始化，不重放体验业务")
        return
    with scratch(cfg) if rehearse else nullcontext(target(cfg, False)) as url:
        env = {
            k: v for k, v in os.environ.items() if not k.startswith(("PG", "FFWMS_"))
        }
        env.update(
            FFWMS_DATABASE_URL=url,
            FFWMS_LOCAL_INSTANCE=cfg["instance"],
            FFWMS_AUTH="database",
            PYTHONPATH=str(BACK / "src"),
        )
        pw = {code: secrets.token_urlsafe(20) for code in SEATS}
        if rehearse:
            run(["make", "migrate"], env)
            initial = {
                code: secrets.token_urlsafe(20)
                for code in ("admin", "approver", "reviewer")
            }
            run(
                [
                    sys.executable,
                    "tools/wms-ops/system_init.py",
                    "--operator",
                    "demo-rehearsal",
                ],
                dict(
                    env,
                    FFWMS_BOOTSTRAP_PASSWORD=initial["admin"],
                    FFWMS_BOOTSTRAP_APPROVER_PASSWORD=initial["approver"],
                    FFWMS_BOOTSTRAP_REVIEWER_PASSWORD=initial["reviewer"],
                ),
            )
        else:
            check(not KEYS.exists(), "曾尝试初始化，请先核查状态，不重复写入")
            backup()
            with KEYS.open("x") as handle:
                json.dump(pw, handle)
            initial = {k: cfg[k] for k in ("admin", "approver", "reviewer")}
        os.environ.clear()
        os.environ.update(env)
        exercise(url, {**initial, **pw})
        if not rehearse:
            DONE.touch()


if __name__ == "__main__":
    os.umask(0o077)
    check(sys.argv[1:] == ["--rehearse"], "仅可演练")
    cfg = config(False)
    instance(cfg)
    start(cfg, True)
