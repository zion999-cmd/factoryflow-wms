"""Release checks of alternate inputs within one gateway action."""

from base64 import b64decode, b64encode
from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy import select
import pytest
from factoryflow.domain.models import Product, StockLedger
import test_p00051_capability_http_matrix as matrix
from test_p00051_http_outbound import _stage
from test_p0007_foundation import _ensure_uom
from test_p0007_document_review import approver, configure, rule, ok, submit_payload
from test_p0007_production import create, submit
from test_p0008_action_receipts import access
from test_p0007_remaining import demand

scene = matrix.scene


def test_three_import_previews_only_confirm_writes(db, scene):
    _ensure_uom(db, "EA")
    owner = scene["ox"].id
    send = access(db, scene, ["masterdata.read", "masterdata.write"])
    template = send("CFG-008", dataset="product", template=True)
    book = load_workbook(BytesIO(b64decode(template["workbook"])))
    sku = matrix.uniq("PRE")
    row = {"编码": sku, "名称": "批次物料", "单位": "EA", "批次追踪": "是"}
    book.active.append([row.get(cell.value) for cell in book.active[1]])
    out = BytesIO()
    book.save(out)
    parsed = send(
        "CFG-008",
        dataset="product",
        owner_id=owner,
        workbook=b64encode(out.getvalue()).decode(),
    )
    direct = send("CFG-008", dataset="product", rows=parsed["input_rows"])
    assert parsed["summary"]["create"] == 1
    assert direct["digest"] == parsed["digest"]
    (item,) = parsed["input_rows"]
    assert (
        item["owner_id"] == owner
        and item["code"] == sku
        and item["batch_tracked"] == "是"
    )
    assert db.scalar(select(Product.id).filter_by(sku=sku)) is None
    db.rollback()
    confirmed = send(
        "CFG-009",
        dataset="product",
        write=True,
        rows=parsed["input_rows"],
        expected_digest=direct["digest"],
    )
    assert confirmed["created"] == 1
    record = db.scalars(select(Product).filter_by(sku=sku)).one()
    assert record.owner_id == owner and record.batch_tracked is True


@pytest.mark.parametrize(
    "kind,cap", [("outbound", "CAP-DOC-008"), ("production", "CAP-DOC-010")]
)
def test_personal_submission_matches_detail_and_excludes_peer(db, scene, kind, cap):
    client = matrix.http(db)
    author, other = [matrix.operator(db, scene) for _ in range(2)]
    _, role = approver(db, scene)
    configure(client, author, rule(scene, [role], kind))
    if kind == "production":
        key = ok(client, author, "CAP-PROD-002", create(scene))["id"]
        request = submit(client, author, key)
    else:
        key = demand(client, author, scene, _stage(db, scene), [3])
        request = ok(
            client,
            author,
            "CAP-DOC-003",
            submit_payload(client, author, key, outbound=True),
        )
    detail = ok(client, author, cap, {"document_id": key})
    listing = ok(client, author, cap, {"view": "mine", "limit": 1})
    assert listing["total"] == 1
    (row,) = listing["rows"]
    assert (
        row.pop("owner") == scene["ox"].code
        and row.pop("warehouse") == scene["wh"].code
    )
    (line,) = row.pop("lines")
    assert (line["product_id"], line["sku"]) == (
        scene["product"].id,
        scene["product"].sku,
    )
    assert [row] == detail["history"]
    assert row["id"] == request["id"] and row["document_id"] == key
    (event,) = row["history"]
    assert event["action"] == "submit" and event["actor"] == row["applicant"]
    assert ok(client, other, cap, {"view": "mine"}) == {"total": 0, "rows": []}
    assert (
        db.scalar(select(StockLedger.id).filter_by(product_id=scene["product"].id))
        is None
    )
