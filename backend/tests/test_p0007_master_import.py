"""主数据批量导入的完整性与权限回归。"""
import pytest
from sqlalchemy import select
from factoryflow.domain.models import Product
from factoryflow.services import onboarding_service as onboard
from factoryflow.errors import ConflictError, ValidationError
from test_p0007_foundation import _scope, _ensure_uom, _owner
from test_p00051_capability_http_matrix import uniq


def test_material_import_real_boolean_and_invalid_unit(db):
    owner = _owner(db, "astra")
    _ensure_uom(db, "EA")
    args = dict(scope=_scope({"masterdata.write"}, owners={owner.id}), actor="tester", dataset="product")
    good = dict(code=uniq("SKU"), owner_id=owner.id, batch_tracked="false", uom="EA")
    bad = [dict(good, code=uniq("bad"), uom="UNKNOWN-X"),
           dict(good, code=uniq("bad"), serial_controlled=True, decimals_allowed=True)]
    before = onboard.preview_import(db, rows=[good, *bad], **args)
    assert before["summary"]["invalid"] == 2
    with pytest.raises(ValidationError):
        onboard.apply_import(db, rows=[good, *bad], expected_digest=before["digest"], **args)
    assert not db.scalar(select(Product).filter_by(sku=good["code"]))
    preview = onboard.preview_import(db, rows=[good], **args)
    onboard.apply_import(db, rows=[good], expected_digest=preview["digest"], **args)
    assert db.scalar(select(Product).filter_by(sku=good["code"])).batch_tracked is False


def test_category_import_stale_update_is_refused(db):
    from factoryflow.services import definition_service as definitions
    code = uniq("CAT")
    args = dict(scope=_scope({"masterdata.write", "config.manage"}, global_scope=True),
                actor="tester", dataset="category", rows=[dict(code=code, name="导入", update=True)])
    definitions.create_item(db, group="product.category", code=code, name="原名", actor="tester")
    preview = onboard.preview_import(db, **args)
    assert preview["summary"]["update"] == 1
    definitions.update_item(db, group="product.category", code=code, expected_version=1, name="新名", actor="other")
    with pytest.raises(ConflictError):
        onboard.apply_import(db, expected_digest=preview["digest"], **args)
    assert definitions.describe(db, group="product.category", code=code)["name"] == "新名"

def test_text_codes_cannot_reuse_another_preview(db):
    args = dict(scope=_scope({"masterdata.write", "config.manage"}, global_scope=True),
                actor="tester", dataset="category")
    first = onboard.preview_import(db, rows=[{"code": "00081173"}], **args)
    with pytest.raises(ConflictError):
        onboard.apply_import(db, rows=[{"code": "81173"}], expected_digest=first["digest"], **args)


def test_workbook_to_real_product_and_partner(db):
    from base64 import b64encode
    from io import BytesIO
    from openpyxl import Workbook
    from test_p0007_foundation import _handlers
    from factoryflow.domain.partner import Partner
    owner = _owner(db, "astra-xls")
    _ensure_uom(db, "EA")
    access = {"masterdata.write"}
    handlers = _handlers(db, _scope(access, owners={owner.id}), access)

    def preview(dataset, rows):
        sheet = Workbook()
        for r in rows:
            sheet.active.append(r)
        raw = BytesIO()
        sheet.save(raw)
        return handlers["CAP-CFG-008"](dict(dataset=dataset, owner_id=owner.id,
                                            workbook=b64encode(raw.getvalue()).decode()))

    for dataset, headers, row in [
        ("product", ["编码", "名称", "单位", "批次追踪"], ["00071", "检测元件", "EA", "否"]),
        ("partner", ["编码", "名称", "角色"], ["00072", "客户", "CUSTOMER"]),
    ]:
        result = preview(dataset, [headers, row])
        assert result["summary"]["create"] == 1
        applied = handlers["CAP-CFG-009"](dict(dataset=dataset, rows=result["input_rows"],
                                               expected_digest=result["digest"]))
        assert applied["created"] == 1
    assert db.scalar(select(Product).filter_by(sku="00071")).batch_tracked is False
    assert db.scalar(select(Partner).filter_by(code="00072")).name == "客户"
    for header, data in [(["编码"], [123]), (["编码", "名称"], ["XXX", "=1+1"]),
                         (["编码", "编码"], ["X", "Y"])]:
        with pytest.raises(ValidationError):
            preview("product", [header, data])
