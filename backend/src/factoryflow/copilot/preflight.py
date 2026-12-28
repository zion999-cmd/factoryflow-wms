"""Read only the caller's visible business keys. No synthetic receipts or reservations."""

from sqlalchemy import select
from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.masterdata import LocationType, Owner, Site, Uom, Zone
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.security.authorization import DataScope
from .provider import ProviderError

ENTITIES = {
    "location": (Location, "库位"),
    "zone": (Zone, "库区"),
    "warehouse": (Warehouse, "仓库"),
    "owner": (Owner, "货主"),
    "site": (Site, "站点"),
    "uom": (Uom, "计量单位"),
    "location_type": (LocationType, "库位类型"),
}
ORDERS = {
    "CAP-IN-006": (InboundOrder, "入库单", "inbound.read"),
    "CAP-OUT-001": (OutboundOrder, "出库单", "outbound.read"),
}


def check(db, ctx, items):
    seen = set()
    verified = 0
    for item in items:
        key, p = item["key"], item["payload"]
        parent = None
        read = True
        if key in ORDERS:
            model, label, right = ORDERS[key]
            read = right in ctx.permissions
            field = "order_no"
        elif key == "CAP-MD-012" and p.get("action") == "create":
            model, label = ENTITIES[p["entity"]]
            field = "code"
            if model in (Location, Zone):
                parent = p.get("warehouse_id")
                if not parent:
                    raise ProviderError("请先明确新库位或库区所属仓库。")
        elif key == "CAP-MD-013" and p.get("action") == "create":
            model, label, field = Product, "物料", "sku"
        else:
            continue
        code = p.get(field)
        if not isinstance(code, str) or not code.strip():
            raise ProviderError("请补全" + label + "的业务编号。")
        marker = (
            model,
            parent["from_step"] if isinstance(parent, dict) else parent,
            isinstance(parent, dict),
            code,
        )
        if marker in seen:
            raise ProviderError("计划内" + label + "编号重复，请核对后重新提出。")
        seen.add(marker)
        if not read or isinstance(parent, dict):
            continue
        stmt = select(model.id).where(getattr(model, field) == code)
        if parent is not None:
            stmt = stmt.where(model.warehouse_id == parent)
        # Shared vocabularies follow the same list visibility as MD-012.
        if model not in (Uom, LocationType, Site):
            scope = DataScope.from_context(ctx)
            stmt = scope.apply(stmt, model)
        if db.scalar(stmt.limit(1)) is not None:
            raise ProviderError(label + "编号已存在，请核对原记录，不要重复创建。")
        verified += 1
    return verified


def review(db, ctx, job):
    items = job.page.get("plan") or ([job.pending] if job.pending else [])
    n = check(db, ctx, items)
    if n:
        job.record(
            "checked",
            f"已在授权范围核对 {n} 个新建编号。尚未占用编号，以正式提交为准。",
        )
