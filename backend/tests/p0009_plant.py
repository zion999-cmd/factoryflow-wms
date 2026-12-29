"""Run only under local_factories.py. One continuous warehouse per recovery exercise."""

from decimal import Decimal
import os
from pathlib import Path
import json

from sqlalchemy import create_engine, text, select
from sqlalchemy.orm import Session
from factoryflow.domain.models import Warehouse, Product, Location
from factoryflow.domain.masterdata import Owner
from factoryflow.identity.permissions import ROLE_TEMPLATES
from factoryflow.services.inventory_service import invariant_violations
from test_p00051_capability_http_matrix import scene, http, call, operator, uniq
from test_p0007_document_review import ok
from test_p0007_counting_closure import _staff
from test_p0008_action_receipts import access
import test_p0008_opening as opening
from test_p0009_site_profile import setup as profile, RIGHTS
from test_p0009_flow_rules import Designer, reviewer
from test_p0009_flow_runtime import plan_for, request, vote, detail
from test_p0009_events import args as events
from test_p0009_report_design import args as design
from test_p0009_report_library import new, write, request as report
import test_p0009_statements as statements
import test_p0009_management as assistant
import p0008_plant as oil
import p0008_discrete as assembly
import p0008_distribution as distribution

SITES = {
    "process": ("process-plant", ["RAW", "FEED"], oil.start_process),
    "discrete": ("discrete-plant", ["PICK", "LINE_SIDE"], assembly.start_discrete),
    "distribution": (
        "mixed-warehouse",
        ["RETURNS", "PACK"],
        distribution.start_distribution,
    ),
}


def approval(db, s, c, h, data):
    d = Designer(db, s, "opening")
    first, next_user = [reviewer(db, s) for _ in range(2)]
    approved = d.publish(plan_for("opening", first[3]))
    plan = dict(data, digest=opening.ok(call(c, h, opening.PREVIEW, data))["digest"])
    key = request(c, h, opening.KEY, plan)
    current = detail(c, first[2], key)["flow"]
    assert current["revision"] == approved["version"]
    d.publish(plan_for("opening", next_user[3]))
    assert vote(c, next_user[2], key, current["version"]).status_code == 403
    assert vote(c, first[2], key, current["version"]).json()["status"] == "approved"
    return plan, key


def settings(db, s, plant, version):
    name, areas, _ = SITES[plant]
    send = access(db, s, RIGHTS)
    opts = dict(
        profile(s["wh"].id, version=version, areas=areas if not version else []),
        template_code=name,
    )
    opts["profile"]["mode"] = "integrated" if not version else "standalone"
    preview = send("CFG-005", action="preview", **opts)
    assert not preview["conflicts"]
    result = send("CFG-006", write=True, expected_digest=preview["digest"], **opts)
    assert result["profile"]["version"] == version + 1
    action = (
        {"action": "update", "expected_version": 1} if version else {"action": "create"}
    )
    definition = send(
        "CFG-002",
        write=True,
        group="product.category",
        code="RAW",
        name="原材料" if not version else "采购原材料",
        **action,
    )
    assert definition["item"]["version"] == version + 1


def check(db, s):
    wh, owner = s["wh"].id, s["ox"].id
    assert not invariant_violations(db, warehouse_id=wh)
    c = http(db)
    rights = next(
        role.permissions for role in ROLE_TEMPLATES if role.code == "report-designer"
    )
    staff, _ = _staff(db, s, "analyst", rights)
    template = write(c, staff, new(s))
    file = write(
        c,
        staff,
        report(s, "generate", revision_id=template["revision_id"], format="csv"),
    )
    assert file["run_id"]
    h = operator(db, s)
    entries = ok(c, h, "CAP-AUD-003", events(s, "stock", limit=100))
    assert entries["rows"] and any(
        row["source"] == "stock_ledger" for row in entries["rows"]
    )
    expected = dict(
        db.execute(
            text("""
       select b.uom,sum(b.on_hand) from stock_balance b join inventory_identity i on i.id=b.identity_id
       where b.warehouse_id=:wh and i.owner_id=:owner and b.on_hand>0 group by b.uom
    """),
            dict(wh=wh, owner=owner),
        ).all()
    )
    assert expected
    for topic, measure in [("sku", "closing"), ("balance", "on_hand")]:
        query = design(s, topic, [measure], "summary", groups=["sku"])
        data = ok(c, h, "CAP-RPT-023", dict(query, limit=200))
        assert data["total"] == len(data["rows"])
        actual = {}
        for row in data["rows"]:
            unit = row["unit"]
            actual[unit] = actual.get(unit, Decimal(0)) + Decimal(row[measure])
        assert {u: q for u, q in actual.items() if q} == expected, (expected, actual)
    print(
        "对账",
        wh,
        owner,
        expected,
        "事件",
        len(entries["rows"]),
        "报表",
        file["run_id"],
        flush=True,
    )


def test_first_shift(db, scene):
    plant = os.environ["FFWMS_TEST_PLANT"]
    oil.database()
    settings(db, scene, plant, 0)
    SITES[plant][2](db, scene, approval)
    check(db, scene)
    keys = {
        k: v.id
        for k, v in scene.items()
        if k in ("wh", "ox", "oy", "bin", "bin2", "dock", "product")
    }
    Path(os.environ["FFWMS_HANDOVER"]).write_text(json.dumps(keys))


def next_shift():
    engine = create_engine(oil.database())
    with Session(engine) as db:
        plant = os.environ["FFWMS_TEST_PLANT"]
        ids = json.loads(Path(os.environ["FFWMS_HANDOVER"]).read_text())
        classes = dict(wh=Warehouse, ox=Owner, oy=Owner, product=Product)
        s = {k: db.get(classes.get(k, Location), key) for k, key in ids.items()}
        settings(db, s, plant, 1)
        if plant == "process":
            oil.resume_process()
        elif plant == "discrete":
            assembly.resume(db)
        else:
            distribution.resume(db)
        db.expire_all()
        check(db, s)
        # Add a separate purchased item at the original dock after the shift handoff.
        c = http(db)
        h = operator(db, s)
        sku = uniq("BOUGHT")
        ok(
            c,
            h,
            "CAP-MD-013",
            dict(
                action="create", sku=sku, name="外购件", owner_id=s["ox"].id, uom="EA"
            ),
        )
        s["product"] = db.scalars(select(Product).filter_by(sku=sku)).one()
        c, reader, scope, rule, _, _ = statements.setup(db, s)
        batch = statements.upload(
            c,
            reader,
            scope,
            rule,
            statements.line("2", "到货", 7) + statements.line("1", "order", 10),
        )
        assert batch["counts"] == {"matched": 1}
        before = statements.stock(db, scope)
        job = assistant.evidence(
            c,
            h,
            s,
            "解释当前对账批次的收货差异",
            kind="supplier_statement",
            object_id=f"{scope['partner_id']}-{batch['batch_id']}",
        )
        assert job["data"]["rows"][0]["status"] == "matched"
        assert statements.stock(db, scope) == before
        check(db, s)
        print("接班完成", plant, "在库流水", len(before), flush=True)
    engine.dispose()


if __name__ == "__main__":
    next_shift()
