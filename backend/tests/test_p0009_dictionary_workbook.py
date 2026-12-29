"""配置工作簿必须覆盖完整筛选，且不可跨用途或绕过共享授权。"""
from base64 import b64decode, b64encode
from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy import select

from factoryflow.domain.definitions import DefinitionItem
from factoryflow.services import definition_service as definitions
from test_p00051_capability_http_matrix import scene, uniq, http  # noqa: F401
from test_p0008_receipt_access import account, accepted, refused, retain, post

PREVIEW, APPLY = "CAP-CFG-008", "CAP-CFG-009"
SHARED = {"masterdata.read", "masterdata.write", "*.global", "config.manage"}


def test_import_scope_version_and_receipts(db, scene):  # noqa: F811
    c = http(db)
    _, role, h = account(db, scene, SHARED)
    _, _, other = account(db, scene, SHARED - {"*.global"})
    dataset, code = "reason.freeze", uniq("H")
    template = accepted(c, h, PREVIEW, dict(dataset=dataset, template=True), uniq("blank"))
    book = load_workbook(BytesIO(b64decode(template["workbook"])))
    book.active.append([code, "复核包装", "否", "检查外包装和批号"])
    raw = BytesIO()
    book.save(raw)
    args = dict(dataset=dataset, workbook=b64encode(raw.getvalue()).decode())
    assert post(c, other, PREVIEW, args, uniq("local")).status_code == 403
    p, a = uniq("preview"), uniq("apply")
    preview = accepted(c, h, PREVIEW, args, p)
    assert preview["summary"]["create"] == 1
    body = dict(dataset=dataset, rows=preview["input_rows"], expected_digest=preview["digest"])
    assert post(c, h, APPLY, dict(body, dataset="reason.count"), uniq("wrong")).status_code == 409
    assert post(c, other, APPLY, body, uniq("limited")).status_code == 403
    assert accepted(c, h, APPLY, body, a)["created"] == 1
    assert not db.scalar(select(DefinitionItem).filter_by(group_code="reason.count", code=code))
    rows = [dict(code=code, name="更换外包装", update=True), dict(code=uniq("H"), name="待定")]
    proposal = accepted(c, h, PREVIEW, dict(dataset=dataset, rows=rows), uniq("edit"))
    definitions.set_active(db, group=dataset, code=code, active=False, expected_version=1, actor="other")
    db.commit()
    stale = dict(dataset=dataset, rows=rows, expected_digest=proposal["digest"])
    assert post(c, h, APPLY, stale, uniq("changed")).status_code == 409
    assert not db.scalar(select(DefinitionItem).filter_by(group_code=dataset, code=rows[1]["code"]))
    retain(db, role, SHARED - {"config.manage"})
    refused(c, h, PREVIEW, args, p)
    refused(c, h, APPLY, body, a)
    assert post(c, h, PREVIEW, args, uniq("lost")).status_code == 403


def test_definition_export_includes_all_filtered_rows_as_literal_text(db, scene):  # noqa: F811
    c = http(db)
    _, _, h = account(db, scene, {"masterdata.read"})
    group, prefix = "reason.count", uniq("Batch")
    batch = [dict(code=prefix+str(i), name="=1+1" if i == 0 else "复盘", description="检查")
             for i in range(208)]
    _, _, writer = account(db, scene, SHARED)
    payload = dict(dataset=group, rows=batch)
    plan = accepted(c, writer, PREVIEW, payload, uniq("p"))
    result = accepted(c, writer, APPLY, dict(payload, expected_digest=plan["digest"]), uniq("a"))
    assert result["created"] == 208
    definitions.set_active(db, group=group, code=batch[-1]["code"], active=False, expected_version=1, actor="admin")
    db.commit()
    query = dict(action="list_items", group=group, search=prefix, download=True, active=True)
    response = post(c, h, "CAP-CFG-001", query, None)
    assert response.status_code == 200, response.text
    data = response.json()["result"]
    book = load_workbook(BytesIO(b64decode(data["workbook"])))
    rows = list(book.active.iter_rows(min_row=2))
    assert len(rows) == data["total"] == 207
    assert {r[0].value for r in rows} == {r["code"] for r in batch[:-1]}
    literal, = [r[1] for r in rows if r[0].value == prefix+"0"]
    assert literal.data_type == "s" and literal.value == "=1+1"
