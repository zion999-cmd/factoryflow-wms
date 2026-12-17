"""批次准入仅影响正向操作，不隐式更改实物、质量或预占。"""
from datetime import date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select

from factoryflow.domain.masterdata import Lot, Site
from factoryflow.domain.models import InventoryIdentity, Warehouse
from factoryflow.errors import ConflictError, ValidationError

MESSAGES = {
    "lot_inactive": "批次已停用，请核对批次档案。",
    "lot_blocked": "批次已锁定，请联系质量人员。",
    "lot_future": "生产日期晚于仓库业务日，请核对批次。",
    "lot_expired": "批次已过期，请隔离并交质量人员处置。",
    "lot_unknown": "未登记有效期，不能满足剩余效期要求。",
    "lot_short": "剩余效期不足，请核对单据要求。",
}


def business_day(session, warehouse_id: int, promised_at=None) -> date:
    zone, instant = session.execute(
        select(Site.timezone, func.clock_timestamp()).select_from(Warehouse)
        .outerjoin(Site, Site.id == Warehouse.site_id).where(Warehouse.id == warehouse_id)
    ).one()
    try:
        point = max(instant, promised_at) if promised_at else instant
        return point.astimezone(ZoneInfo(zone or "Asia/Shanghai")).date()
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConflictError("请先核对仓库站点时区。") from exc


def minimum_for(product, value):
    if type(value) is not int or not 0 <= value <= 36500:
        raise ValidationError("最短剩余效期应为 0 至 36500 的整数天。")
    if value and not product.batch_tracked:
        raise ValidationError("请为启用批次追踪的物料指定剩余效期。")
    return value


def validate_dates(manufactured_on, expiry_date):
    if manufactured_on and expiry_date and manufactured_on > expiry_date:
        raise ValidationError("生产日期不能晚于有效期截止日。")


def reason(lot, day, minimum=0):
    if lot is not None:
        if not lot.active:
            return "lot_inactive"
        if lot.batch_blocked:
            return "lot_blocked"
        if lot.manufactured_on and lot.manufactured_on > day:
            return "lot_future"
        if lot.expiry_date:
            remaining = (lot.expiry_date - day).days
            if remaining < 0:
                return "lot_expired"
            return "lot_short" if remaining < minimum else None
    return "lot_unknown" if minimum else None


def for_identity(session, identity, warehouse_id, *, lock=False, minimum=0, promised_at=None, expected_code=None):
    if identity.lot_id is None:
        if expected_code:
            raise ConflictError("实物无批次，无法满足指定批次。")
        return "lot_unknown" if minimum else None
    stmt = select(Lot).where(Lot.id == identity.lot_id, Lot.product_id == identity.product_id)
    if lock:
        stmt = stmt.with_for_update(read=True)
    lot = session.scalar(stmt.execution_options(populate_existing=True))
    if lot is None:
        raise ConflictError("批次和物料不符，请核实库存身份。")
    if expected_code and lot.code != expected_code:
        raise ConflictError("实物批次与单据指定批次不符。")
    return reason(lot, business_day(session, warehouse_id, promised_at), minimum)


def require_identity(session, identity_id, warehouse_id, *, demand=None):
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ConflictError("无法确认库存身份。")
    problem = for_identity(
        session, identity, warehouse_id, lock=True,
        minimum=demand.min_remaining_days if demand else 0,
        expected_code=demand.lot_code if demand else None,
        promised_at=demand.order.promised_at if demand else None)
    if problem:
        raise ConflictError(MESSAGES[problem])


def require_receipt(session, warehouse_id, product_id, allocations, minimum=0):
    codes = {a.lot_code for a in allocations}
    if minimum and not all(codes):
        raise ConflictError(MESSAGES["lot_unknown"])
    for code in sorted(c for c in codes if c):
        # _split_arrivals 已调用 Posting Core.resolve_identity，沿用该唯一批次。
        lot = session.scalar(select(Lot).where(Lot.product_id == product_id, Lot.code == code)
                             .with_for_update(read=True).execution_options(populate_existing=True))
        if lot is None:
            raise ConflictError("未找到已解析的实物批次。")
        problem = reason(lot, business_day(session, warehouse_id), minimum)
        if problem:
            raise ConflictError(MESSAGES[problem])
