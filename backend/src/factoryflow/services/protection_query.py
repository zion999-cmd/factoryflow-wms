"""库存保护的范围、来源及剩余数量。查询不发起业务动作。"""
from sqlalchemy import func, or_, select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.incident import StockIncident
from factoryflow.domain.masterdata import Lot, Owner, Serial
from factoryflow.domain.models import InventoryIdentity as Identity, Location, Product, Warehouse
from factoryflow.domain.reservation import StockHold as Hold, StockHoldAllocation as Slice
from factoryflow.errors import ConflictError
from factoryflow.services import freeze_service


def records(session, scope, filters, permissions):
    stmt = (select(Hold, Identity, Location, Product.sku, Warehouse.code, Owner.code,
                   HandlingUnit.code, Lot.code, Serial.serial_no, StockIncident.id, StockIncident.reference)
            .select_from(Hold).join(Identity, Identity.id == Hold.identity_id)
            .join(Location, Location.id == Hold.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)
            .join(Owner, Owner.id == Identity.owner_id).join(Product, Product.id == Identity.product_id)
            .outerjoin(HandlingUnit, (HandlingUnit.id == Identity.hu_id) &
                       (HandlingUnit.owner_id == Identity.owner_id) & (HandlingUnit.warehouse_id == Location.warehouse_id))
            .outerjoin(Lot, (Lot.id == Identity.lot_id) & (Lot.product_id == Identity.product_id))
            .outerjoin(Serial, (Serial.id == Identity.serial_id) & (Serial.product_id == Identity.product_id))
            .outerjoin(StockIncident, (StockIncident.hold_id == Hold.id) &
                       (StockIncident.owner_id == Identity.owner_id) &
                       (StockIncident.warehouse_id == Location.warehouse_id))
            .where(*scope.predicates(Identity), *scope.predicates(Location)))
    for field, column in (("warehouse_id", Location.warehouse_id), ("owner_id", Identity.owner_id),
                          ("state", Hold.state), ("location_id", Location.id), ("product_id", Identity.product_id)):
        if field in filters:
            stmt = stmt.where(column == filters[field])
    text = filters.get("search", "").strip()
    if text:
        stmt = stmt.where(or_(*(attr.icontains(text, autoescape=True) for attr in (
            Product.sku, Location.code, HandlingUnit.code, Lot.code, Serial.serial_no, Hold.responsible))))
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    # 先分页，聚合仅触及每个已授权保护的切片。单条数量和状态来自同一语句快照。
    slices = select(func.coalesce(func.sum(Slice.qty), 0)).where(
        Slice.hold_id == Hold.id, Slice.location_id == Hold.location_id, Slice.identity_id == Hold.identity_id,
        Slice.uom == Hold.uom).correlate(Hold).scalar_subquery()
    linked = select(StockIncident.id).where(StockIncident.hold_id == Hold.id).correlate(Hold).exists()
    stmt = stmt.add_columns(slices, linked).order_by(Hold.id.desc()).limit(filters.get("limit", 25)).offset(
        filters.get("offset", 0))
    rows = []
    for hold, item, place, sku, warehouse, owner, hu, lot, serial, incident_id, ref, remaining, managed in session.execute(stmt):
        if remaining != hold.allocated_qty or remaining > hold.qty or (hold.state == "open") != (remaining > 0):
            raise ConflictError("冻结数量或状态与实际分配不一致，请先核查库存对账。")
        source = ("incident" if managed else "count" if hold.count_scope_id else
                  "manual" if freeze_service.is_manual(hold) else "controlled")
        row = {"hold_id": hold.id, "location_id": place.id, "identity_id": item.id,
               "warehouse": warehouse, "owner": owner, "location": place.code, "sku": sku,
               "serial": serial, "lot": lot, "hu": hu, "source": source, "state": hold.state,
               "qty": str(hold.qty), "remaining": format(remaining, ".4f"),
               "released": format(hold.qty - remaining, ".4f"), "uom": hold.uom,
               "responsible": hold.responsible, "created_at": hold.created_at.isoformat(),
               "released_at": hold.released_at.isoformat() if hold.released_at else None}
        if source == "manual":
            row["reason"] = hold.reason_code
        if incident_id and "incident.read" in permissions:
            row.update(incident_id=incident_id, reference=ref)
        rows.append(row)
    return {"rows": rows, "total": total}
