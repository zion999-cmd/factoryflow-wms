"""Compare authorized reports with warehouse business commands and physical ledger."""

from base64 import b64decode
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
from io import BytesIO
from openpyxl import load_workbook
from test_p00051_capability_http_matrix import scene, call, operator, uniq
from test_p0007_receipt import start, accept, ok
from test_p0009_flow_rules import reviewer, post, read, retain
from factoryflow.services.report_sources import SOURCES

CAP = "CAP-RPT-023"


def args(s, name, columns, view="detail", **props):
    interval = (
        {}
        if name == "balance"
        else {
            "since": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "until": datetime.now(timezone.utc).isoformat(),
        }
    )
    return dict(
        warehouse_id=s["wh"].id,
        owner_id=s["ox"].id,
        action="query",
        design=dict(topic=name, columns=columns, view=view, **props),
        **interval,
    )


def test_catalog_and_all_datasets(db, scene):
    c, h, _, receipt = start(db, scene, multi=True)
    accept(c, h, receipt, 3)
    accept(c, h, receipt, 4, 2)
    index = ok(
        c,
        h,
        CAP,
        dict(action="catalog", warehouse_id=scene["wh"].id, owner_id=scene["ox"].id),
    )
    assert {x["topic"] for x in index["datasets"]} == set(SOURCES)
    for name, info in SOURCES.items():
        raw = ok(
            c, h, CAP, args(scene, name, [k for k in info["labels"] if k != "records"])
        )
        group = ok(
            c,
            h,
            CAP,
            args(
                scene, name, info["measures"], "summary", groups=info["dimensions"][:2]
            ),
        )
        assert (
            sum(int(r["records"]) for r in group["rows"])
            == raw["total"]
            == group["matched"]
        ), name
        if name in ("position", "sku"):
            assert sum(D(r["closing"]) for r in group["rows"]) == 7
            for r in group["rows"]:
                assert D(r["opening"]) + D(r["initial"]) + D(r["incoming"]) - D(
                    r["outgoing"]
                ) == D(r["closing"])
        if name == "receipt":
            assert sum(D(r["planned"]) for r in group["rows"]) == 7
            assert sum(D(r["actual"]) for r in group["rows"]) == 7
        if name == "inbound":
            assert sum(D(r["actual"]) for r in group["rows"]) == 7
            assert sum(D(r["planned"]) for r in group["rows"]) == 16
        if name == "balance":
            assert sum(D(r["on_hand"]) for r in group["rows"]) == 7


def test_drill_export_and_freshness(db, scene):
    c, h, _, receipt = start(db, scene, multi=True)
    accept(c, h, receipt, 2)
    data = args(
        scene,
        "inbound",
        ["planned", "actual", "percent"],
        "summary",
        groups=["sku"],
        aliases={"planned": "应到"},
    )
    result = ok(c, h, CAP, data)
    (row,) = result["rows"]
    assert D(row["percent"]) == D("12.5")
    params = dict(data, snapshot=result["snapshot"])
    drill = {k: row[k] for k in ("unit", "sku")}
    page = ok(c, h, CAP, dict(params, drill=drill, limit=1))
    assert page["total"] == 2 and len(page["rows"]) == 1
    for fmt in ("xlsx", "csv"):
        download = ok(c, h, CAP, dict(params, format=fmt))
        document = b64decode(download["file"])
        if fmt == "xlsx":
            cells = list(load_workbook(BytesIO(document)).active.values)
            assert cells[0] == ("物料", "应到", "已收", "比例（%）", "单位")
            assert cells[1][1:4] == (16, 2, 12.5)
        else:
            assert "物料,应到,已收" in document.decode("utf-8-sig")
    accept(c, h, receipt, 1, 2)
    assert call(c, h, CAP, dict(params, format="csv")).status_code == 409
    assert call(c, h, CAP, dict(params, drill=drill)).status_code == 409
    filtered = args(
        scene,
        "receipt",
        ["reference", "actual"],
        filters=[dict(field="actual", op="gte", value="2")],
    )
    assert ok(c, h, CAP, filtered)["total"] == 1
    for bad in [
        dict(columns=["id"]),
        dict(sort="sku;select 1"),
        dict(groups=["reference"]),
        dict(aliases={"actual": "=4"}),
    ]:
        assert (
            call(
                c, h, CAP, dict(filtered, design={**filtered["design"], **bad})
            ).status_code
            == 422
        )


def test_receipts_bound_to_source_grants(db, scene):
    c, h, _, receipt = start(db, scene)
    accept(c, h, receipt, 4)
    _, role, reader, _ = reviewer(db, scene, {"stock.read", "inbound.read"})
    ref = uniq("report")
    data = args(scene, "inbound", ["actual"])
    assert post(c, reader, CAP, data, ref).status_code == 200
    assert read(c, reader, ref).status_code == 200
    other = operator(db, scene, owner=scene["oy"].id)
    assert call(c, other, CAP, data).status_code == 404
    assert ok(c, other, CAP, dict(data, owner_id=scene["oy"].id))["total"] == 0
    retain(db, role, ["stock.read"])
    assert call(c, reader, CAP, data).status_code == 403
    assert read(c, reader, ref).status_code == 403
    assert post(c, reader, CAP, data, ref).status_code == 403
    assert ok(c, reader, CAP, args(scene, "balance", ["on_hand"]))["total"] > 0


def test_mixed_units_unknown_and_boolean_drill(db, scene):
    from sqlalchemy import select
    from factoryflow.domain.models import Product, StockBalance
    from factoryflow.services.report_design import execute
    from test_p00051_capability_http_matrix import http
    from test_p00051_http_outbound import _stocked

    c, h = http(db), operator(db, scene)
    item = _stocked(db, c, h, scene, 10)
    for uom, qty in (("EA", 6), ("KG", 2)):
        product = Product(
            sku=uniq("extra"), name="核实单位", owner_id=scene["ox"].id, uom=uom
        )
        db.add(product)
        db.commit()
        _stocked(db, c, h, dict(scene, product=product), qty)
    body = args(scene, "sku", ["closing", "records"], "summary")
    result = ok(c, h, CAP, body)
    assert {r["unit"]: D(r["closing"]) for r in result["rows"]} == {"EA": 16, "KG": 2}
    grouped = args(scene, "sku", ["closing"], "summary", groups=["known"])
    found = ok(c, h, CAP, grouped)
    selected = dict(known="True", unit="EA")
    assert (
        ok(c, h, CAP, dict(grouped, drill=selected, snapshot=found["snapshot"]))[
            "total"
        ]
        == 2
    )
    with db.begin_nested() as tx:
        row = db.scalar(
            select(StockBalance).where(
                StockBalance.identity_id == item.id, StockBalance.on_hand > 0
            )
        )
        row.on_hand -= 1
        db.flush()
        rows = execute(db, "probe", body)["rows"]
        (ea,) = [r for r in rows if r["unit"] == "EA"]
        assert ea["records"] == "2" and ea["closing"] is None
        tx.rollback()
    assert ok(c, h, CAP, body)["snapshot"] == result["snapshot"]
