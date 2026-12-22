"""当前正余额的效期、占用和直接装载关系。跨页核对全范围摘要。"""
from sqlalchemy import text

from factoryflow.errors import ConflictError
from factoryflow.services.shelf_life import business_day

STATES = {
    "expired": "remaining < 0", "near": "remaining BETWEEN 0 AND :days",
    "undated": "remaining IS NULL", "held": "held > 0", "reserved": "reserved > 0",
    "transit": "transit", "packed": "hu IS NOT NULL", "loose": "loose",
    "blocked": "lot_blocked", "quarantine": "quality = 'QUARANTINE'",
}
FILTERS = ("product_id", "category", "quality", "zone", "location", "lot", "serial", "hu", "carrier")

TRANSIT = "coalesce(z.kind='in_transit' OR l.kind='in_transit',false)"

CURRENT = f"""
SELECT b.id, b.product_id, p.sku, p.name, p.category, b.uom, b.on_hand, b.held, b.reserved,
       i.quality_status AS quality, l.code AS location, z.code AS zone,
       {TRANSIT} AS transit,
       lot.code AS lot, lot.expiry_date AS expires, lot.expiry_date - CAST(:today AS date) AS remaining,
       lot.batch_blocked AS lot_blocked, s.serial_no AS serial, i.hu_id IS NULL AS loose,
       h.code AS hu, parent.code AS parent_hu, c.code AS carrier, c.carrier_status
FROM stock_balance b
JOIN inventory_identity i ON i.id=b.identity_id AND i.owner_id=:owner_id
    AND b.product_id=i.product_id AND b.uom=i.uom
JOIN product p ON p.id=b.product_id AND (p.owner_id IS NULL OR p.owner_id=:owner_id)
JOIN location l ON l.id=b.location_id AND l.warehouse_id=:warehouse_id
LEFT JOIN zone z ON z.id=l.zone_id AND z.warehouse_id=:warehouse_id
LEFT JOIN lot ON lot.id=i.lot_id AND lot.product_id=b.product_id
LEFT JOIN serial s ON s.id=i.serial_id AND s.product_id=b.product_id
LEFT JOIN handling_unit h ON h.id=i.hu_id AND h.owner_id=:owner_id AND h.warehouse_id=:warehouse_id
LEFT JOIN handling_unit parent ON parent.id=h.parent_hu_id AND parent.owner_id=:owner_id
    AND parent.warehouse_id=:warehouse_id
LEFT JOIN carrier c ON c.id=h.carrier_id AND c.current_hu_id=h.id
    AND (c.owner_id IS NULL OR c.owner_id=:owner_id)
WHERE b.warehouse_id=:warehouse_id AND b.on_hand>0
"""


def query(db, scope, data):
    scope.assert_warehouse(data["warehouse_id"])
    scope.assert_owner(data["owner_id"])
    day = business_day(db, data["warehouse_id"])
    filters = [f"{key}=:{key}" for key in FILTERS if key in data]
    filters.append(STATES[data["state"]] if "state" in data else "true")
    stmt = text(f"""
      WITH facts AS ({CURRENT}), visible AS (SELECT * FROM facts WHERE {' AND '.join(filters)}),
      stats AS (SELECT count(*) AS n, coalesce(sum(hashtextextended(CAST(to_jsonb(v) AS text),0)),0) AS signature
                FROM visible v)
      SELECT stats.*, page.* FROM stats LEFT JOIN
        (SELECT * FROM visible ORDER BY remaining, sku, id LIMIT :limit OFFSET :offset) page ON true
      ORDER BY remaining, sku, id
    """)
    records = db.execute(stmt, {"days": 30, "limit": 50, "offset": 0, **data, "today": day}).mappings().all()
    total = records[0]["n"]
    version = f'{day}.{total}.{records[0]["signature"]}'
    if data.get("snapshot", version) != version:
        raise ConflictError("库存或业务日期已变化，请刷新后核对。")
    rows = [{k: v if k == "product_id" or isinstance(v, bool) or v is None else str(v)
             for k, v in row.items() if k not in ("id", "n", "signature")} for row in records if row["id"]]
    return {"rows": rows, "total": total, "snapshot": version, "business_date": day.isoformat()}
