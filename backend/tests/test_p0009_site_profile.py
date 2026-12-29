"""真实仓级实施发布与标签回读。"""

# ruff: noqa: F401, F811
from sqlalchemy import select
from factoryflow.domain.models import Location, StockLedger
from factoryflow.domain.masterdata import Zone
from factoryflow.services.printing import _label
from test_p00051_capability_http_matrix import http, operator, scene, call, uniq
from test_p0008_action_receipts import access
from test_p0008_receipt_access import post

RIGHTS = [
    "masterdata.read",
    "masterdata.write",
    "config.manage",
    "*.global",
    "stock.read",
    "designer.read",
]


def setup(wh, version=0, encoding="warehouse", areas=None):
    return dict(
        warehouse_id=wh,
        template_code="process-plant",
        area_codes=areas or [],
        profile=dict(
            expected_version=version,
            mode="integrated",
            encoding=encoding,
            reason="上线核对",
        ),
    )


def test_label_roundtrip_warehouse_and_legacy(db, scene):
    send = access(db, scene, RIGHTS)
    wh = scene["wh"]
    code = scene["bin"].code
    args = dict(warehouse_id=wh.id, codes=[code])
    assert send("DSN-008", **args)["labels"][0]["barcode"] == code
    request = setup(wh.id, areas=["RAW"])
    plan = send("CFG-005", action="preview", **request)
    assert plan["inputs"]["profile"]["labels"]["total"] == 3
    assert not db.scalar(select(Zone).filter_by(warehouse_id=wh.id, code="RAW"))
    result = send("CFG-006", write=True, expected_digest=plan["digest"], **request)
    assert result["profile"]["version"] == 1 and len(result["created"]) == 1
    row = send("DSN-008", **args)["labels"][0]
    assert row["profile_version"] == 1 and row["barcode"] == _label(
        wh.code, "location", code
    )
    for scan in (code, row["barcode"]):
        found = send("WEB-008", warehouse_id=wh.id, kind="location", scan=scan)
        assert [item["id"] for item in found["rows"]] == [scene["bin"].id]
    revert = setup(wh.id, 1, "raw")
    plan = send("CFG-005", action="preview", **revert)
    result = send("CFG-006", write=True, expected_digest=plan["digest"], **revert)
    assert result["created"] == [] and result["profile"]["version"] == 2
    assert send("DSN-008", **args)["labels"][0]["barcode"] == code
    checks = dict(action="check", warehouse_id=wh.id, limit=1)
    old = send("CFG-005", offset=1, **checks)
    assert (
        old["profile"]["encoding"] == "raw"
        and old["profile_history"]["rows"][0]["encoding"] == "warehouse"
    )
    assert not db.scalar(select(StockLedger.id).filter_by(warehouse_id=wh.id))


def test_exact_scan_rejects_ambiguous_wrong_warehouse_and_wrong_kind(db, scene):
    wh = scene["wh"]
    c, h = http(db), operator(db, scene, permissions=["stock.read", "designer.read"])
    key = scene["bin"].code
    db.add_all(
        [
            Location(warehouse_id=wh.id, code=f"A{i}" + key, name="相似")
            for i in range(105)
        ]
    )
    db.commit()

    def scan(value, kind="location", **extra):
        return call(
            c,
            h,
            "CAP-WEB-008",
            dict(warehouse_id=wh.id, kind=kind, scan=value, limit=1, **extra),
        )

    assert scan(key).json()["result"]["rows"][0]["id"] == scene["bin"].id
    assert (
        scan(scene["product"].sku, "product").json()["result"]["rows"][0]["id"]
        == scene["product"].id
    )
    for wrong in (
        _label("other", "location", key),
        _label(wh.code, "hu", key),
        "FF1:location::",
        "FF1:location:" + wh.code + ":%41",
    ):
        assert scan(wrong).status_code == 422
    assert scan(key, offset=1).status_code == 422
    scene["bin2"].barcode = key
    db.commit()
    assert scan(key).status_code == 422
    assert (
        call(c, h, "CAP-DSN-008", dict(warehouse_id=wh.id, codes=[key])).status_code
        == 422
    )
    assert (
        scan(_label(wh.code, "location", key)).json()["result"]["rows"][0]["id"]
        == scene["bin"].id
    )


def test_concurrent_profile_apply_checks_current_locations(db, scene, engine):
    from factoryflow.services.locks import acquire_scope_lock
    from test_p0007_putaway import after_wait

    wh = scene["wh"].id
    proposal = setup(wh, areas=["RAW"])
    send = access(db, scene, RIGHTS)
    plan = send("CFG-005", action="preview", **proposal)
    request = dict(proposal, expected_digest=plan["digest"])
    admin = operator(db, scene, permissions=RIGHTS)
    c = http(db)
    changed = dict(request, profile=dict(request["profile"], reason="变更理由"))
    assert post(c, admin, "CAP-CFG-006", changed, uniq("modified")).status_code == 409
    limited = operator(db, scene, permissions=["config.manage", "masterdata.write"])
    assert post(c, limited, "CAP-CFG-006", request, uniq("limited")).status_code == 403
    acquire_scope_lock(db, wh)
    db.add(Location(warehouse_id=wh, code="EXTRA", name="临时库位"))
    db.flush()
    after_wait(
        engine, db, lambda: post(c, admin, "CAP-CFG-006", request, uniq("stale"))
    )
    assert not db.scalar(select(Zone).filter_by(warehouse_id=wh, code="RAW"))
    assert send("CFG-005", action="check", warehouse_id=wh)["profile"]["version"] == 0


def test_unicode_raw_refused_then_encoded(db, scene):
    code = "中转/一"
    scene["bin"].code = code
    db.commit()
    wh = scene["wh"].id
    c, h = http(db), operator(db, scene, permissions=RIGHTS)
    send = access(db, scene, RIGHTS)
    assert (
        call(c, h, "CAP-DSN-008", dict(warehouse_id=wh, codes=[code])).status_code
        == 422
    )
    bad = setup(wh, encoding="raw")
    plan = send("CFG-005", action="preview", **bad)
    assert plan["inputs"]["profile"]["labels"]["examples"] == [code]
    assert (
        post(
            c, h, "CAP-CFG-006", dict(bad, expected_digest=plan["digest"]), uniq("bad")
        ).status_code
        == 409
    )
    spec = setup(wh)
    plan = send("CFG-005", action="preview", **spec)
    send("CFG-006", write=True, expected_digest=plan["digest"], **spec)
    label = send("DSN-008", warehouse_id=wh, codes=[code])["labels"][0]
    assert label["barcode"].isascii()
    decoded = send("WEB-008", warehouse_id=wh, kind="location", scan=label["barcode"])
    assert decoded["rows"][0]["code"] == code
