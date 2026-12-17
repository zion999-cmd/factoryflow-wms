"""仓储检验按单个质量转换范围登记，不产生额外库存。"""
import re
from decimal import Decimal, ROUND_CEILING

from factoryflow.errors import ValidationError


def _quantity(raw, *, whole, zero=False):
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,4})?", raw):
        raise ValidationError("检验数量及比例须为非负数，最多四位小数。")
    value = Decimal(raw)
    if (not zero and not value) or (whole and value % 1):
        raise ValidationError("请检查取样量及实检量，按件管理的物料须填写整数。")
    return value


def evidence(data, *, amount, whole, approve, reason):
    if data is None:
        return None
    if not data.get("report", "").strip() or not (reason or "").strip():
        raise ValidationError("请填写检验凭据和结论。")
    if not approve and data.get("defective") is None:
        raise ValidationError("请登记不合格量。")
    _quantity(str(amount), whole=whole)
    method = data.get("method")
    value = data.get("value")
    if method == "full":
        if value is not None:
            raise ValidationError("全检不需填写抽样参数。")
        planned = amount
    elif method == "fixed":
        planned = _quantity(value, whole=whole)
    elif method == "percent":
        rate = _quantity(value, whole=False)
        if rate > 100:
            raise ValidationError("抽检比例不能超过 100%。")
        planned = (amount * rate / 100).quantize(
            Decimal("1" if whole else "0.0001"), rounding=ROUND_CEILING)
    else:
        raise ValidationError("请选择全检、定量或比例抽检。")
    sampled = _quantity(data.get("sampled"), whole=whole)
    defective = _quantity(data.get("defective"), whole=whole, zero=True)
    if not planned <= sampled <= amount:
        raise ValidationError(f"实检量须至少为 {planned}，且不超过本次受检量 {amount}。")
    if defective > sampled:
        raise ValidationError("不合格量不能超过实检量。")
    if approve and defective:
        raise ValidationError("样品存在不合格品，请将本次受检范围判为不合格并维持隔离。")
    return {"method": method, "value": value, "planned": str(planned), "sampled": str(sampled),
            "defective": str(defective), "report": data["report"].strip()}
