"""共同库存计量约束。正负、零值和业务上限分别由各生命周期决定。"""
from decimal import Decimal

from factoryflow.domain.models import Product
from factoryflow.errors import ValidationError


def validate_stock_quantity(product: Product, value: Decimal, uom: str | None = None) -> None:
    if product is None or (uom is not None and product.uom != uom):
        raise ValidationError("请使用物料档案中的库存单位。")
    qty = Decimal(str(value))
    if not qty.is_finite() or qty.copy_abs() >= 10**16 or qty.as_tuple().exponent < -4:
        raise ValidationError("库存数量最多 16 位整数、4 位小数，请核对数量。")
    if (product.serial_controlled or not product.decimals_allowed) and qty != qty.to_integral_value():
        raise ValidationError("该物料按整件管理，请填写整数数量。")
