"""把实施工作簿转换为原主数据导入契约的行，解析本身不写库。"""
from base64 import b64decode, b64encode
from io import BytesIO
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook

from factoryflow.errors import ValidationError
from factoryflow.services.definition_service import DICTIONARIES
from factoryflow.services.designer_service import EXCEL_MAX_BYTES, EXCEL_MAX_UNCOMPRESSED_BYTES

COMMON = {"编码": "code", "名称": "name", "更新已有": "update"}
FIELDS = {
    "product": {"单位": "uom", "分类": "category", "批次追踪": "batch_tracked",
                "序列追踪": "serial_controlled", "允许小数": "decimals_allowed",
                "单位净重千克": "unit_net_weight_kg", "单位体积升": "unit_volume_l"},
    "partner": {"角色": "roles"},
    "uom": {"允许小数": "decimals_allowed"},
    **{key: {"说明": "description"} for key in DICTIONARIES},
}
MAX_BYTES = min(EXCEL_MAX_BYTES, 1024 * 1024)


def template(dataset):
    book = Workbook()
    sheet = book.active
    sheet.append(list(COMMON | FIELDS[dataset]))
    sheet.freeze_panes = "A2"
    for cell in sheet[1]:
        column = sheet.column_dimensions[cell.column_letter]
        column.width = 22
        column.number_format = "@"
    raw = BytesIO()
    book.save(raw)
    return b64encode(raw.getvalue()).decode("ascii")


def parse(dataset, encoded, owner):
    try:
        data = b64decode(encoded, validate=True)
        if len(data) > MAX_BYTES:
            raise ValidationError("主数据文件不能超过 1 MiB。")
        with ZipFile(BytesIO(data)) as archive:
            if sum(info.file_size for info in archive.infolist()) > min(EXCEL_MAX_UNCOMPRESSED_BYTES, 8 << 20):
                raise ValidationError("工作簿展开后超过 8 MiB。")
        book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.sheetnames) != 1 or len(book.worksheets) != 1:
                raise ValidationError("请使用仅含一张工作表的导入模板。")
            return _rows(book.worksheets[0], dataset, owner)
        finally:
            book.close()
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("无法读取工作簿，请使用下载的 Excel 模板。") from exc


def _rows(sheet, dataset, owner):
    fields = COMMON | FIELDS[dataset]
    sheet.reset_dimensions()
    header, rows = [], []
    for number, cells in enumerate(sheet.iter_rows(), 1):
        if number > 501 or len(cells) > len(fields):
            raise ValidationError("工作簿最多 500 行数据且不能超出模板列数。")
        if any(cell.data_type in ("f", "e") for cell in cells):
            raise ValidationError(f"工作表第 {number} 行含公式或错误值，请粘贴为值。")
        if number == 1:
            header = [fields.get(cell.value) for cell in cells]
            if None in header or len(set(header)) != len(header) or "code" not in header:
                raise ValidationError("列名重复、未知或缺少编码，请核对模板。")
            continue
        if len(cells) > len(header):
            raise ValidationError(f"工作表第 {number} 行存在未命名列。")
        row = {key: cell.value for key, cell in zip(header, cells) if cell.value is not None}
        if not row:
            continue
        for key in ("code", "category", "uom"):
            if key in row and not isinstance(row[key], str):
                raise ValidationError(f"工作表第 {number} 行的编码、分类及单位须按文本填写，以保留前导零。")
        if any(type(v) not in (int, float, str, bool) for v in row.values()):
            raise ValidationError(f"工作表第 {number} 行含不支持的数据类型。")
        if dataset in ("product", "partner"):
            if not owner:
                raise ValidationError("请先选择货主。")
            if dataset == "product":
                row["owner_id"] = owner
            else:
                row["linked_owner_ids"] = [owner]
        rows.append(row)
    return rows


def dictionary_file(rows):
    """Operational inventory of settings. Keep leading zeros and formula-like labels as text."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "标准定义"
    sheet.freeze_panes = "A2"
    sheet.append(["编码", "名称", "说明", "状态", "版本", "排序", "来源"])
    for i, width in enumerate([27, 35, 60, 12, 12, 12, 18], start=1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    total = 0
    for total, row in enumerate(rows, 1):
        if total >= 1048576:
            raise ValidationError("超过工作表容量，请缩小查询范围分开导出。")
        values = [row["code"], row["name"], row["description"], "启用" if row["active"] else "停用",
                  row["version"], row["sort_order"], "企业维护" if row["editable"] else "系统固定"]
        for column, value in enumerate(values, 1):
            if isinstance(value, str) and ILLEGAL_CHARACTERS_RE.search(value):
                raise ValidationError(f"第 {total} 项含工作表无法表示的控制字符，请核实定义。")
            cell = sheet.cell(total+1, column, value)
            if isinstance(value, str):
                cell.data_type = "s"
                cell.number_format = "@"
    sheet.auto_filter.ref = sheet.dimensions
    raw = BytesIO()
    book.save(raw)
    return {"workbook": b64encode(raw.getvalue()).decode("ascii"), "total": total}
