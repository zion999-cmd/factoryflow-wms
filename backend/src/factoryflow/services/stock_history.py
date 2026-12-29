"""§5.9、§6 数量历史。对账、归并、分页在同一 PostgreSQL 语句快照内完成。"""
from datetime import datetime, timezone

from sqlalchemy import func, select, text

from factoryflow.errors import ConflictError, ValidationError

# 不在所有者之外做“全局校准”。无可解析货主的旧流水不参与任何货主的汇总。
def _fact_ctes(ledger_filter, balance_filter):
    # 仅由下方两个固定查询模板调用，外部值一律使用绑定参数。
    return f"""
cutover AS (
    SELECT min(l.at) AS opened_at FROM posting_command pc JOIN stock_ledger l ON l.command_id=pc.id
    WHERE pc.command_ref='opening:' || CAST(:warehouse_id AS text) || ':' || CAST(:owner_id AS text)
      AND l.warehouse_id=:warehouse_id AND l.owner_id=:owner_id AND l.movement_type='opening'
), entries AS (
    SELECT l.id, l.at, l.product_id, l.uom, l.location_id, coalesce(l.identity_id,-1) AS identity_id, l.qty_change AS qty,
           l.command_id, l.movement_type, l.task_ref,
           (i.id IS NOT NULL AND l.command_id IS NOT NULL) AS proven
    FROM stock_ledger l
    JOIN location loc ON loc.id=l.location_id AND loc.warehouse_id=:warehouse_id
    LEFT JOIN inventory_identity i ON i.id=l.identity_id AND i.owner_id=:owner_id
        AND i.product_id=l.product_id AND i.uom=l.uom
    WHERE l.warehouse_id=:warehouse_id AND l.owner_id=:owner_id
        AND {ledger_filter}
), current_stock AS (
    SELECT b.product_id,b.uom,b.location_id,b.identity_id,b.on_hand
    FROM stock_balance b
    JOIN location loc ON loc.id=b.location_id AND loc.warehouse_id=:warehouse_id
    JOIN inventory_identity i ON i.id=b.identity_id AND i.owner_id=:owner_id
        AND i.product_id=b.product_id AND i.uom=b.uom
    WHERE b.warehouse_id=:warehouse_id
        AND {balance_filter}
), running AS (
    SELECT *, sum(qty) OVER (PARTITION BY product_id,uom,location_id,identity_id
                              ORDER BY at RANGE UNBOUNDED PRECEDING) AS running_qty
      FROM entries
), verified AS (
    SELECT product_id,uom,location_id,identity_id,
        coalesce(bool_and(proven) AND min(running_qty)>=0, false)
        AND sum(qty)=coalesce(on_hand,0) AS known
    FROM running FULL JOIN current_stock USING(product_id,uom,location_id,identity_id)
    GROUP BY product_id,uom,location_id,identity_id,on_hand
    HAVING count(id)>0 OR coalesce(on_hand,0)<>0
)
"""

_FACTS = "WITH " + _fact_ctes(
    "(CAST(:product_id AS integer) IS NULL OR l.product_id=:product_id)",
    "(CAST(:product_id AS integer) IS NULL OR b.product_id=:product_id)")
REQUESTED_FACTS = _fact_ctes("l.product_id IN (SELECT product FROM requested)",
                             "b.product_id IN (SELECT product FROM requested)")

_SKU = """
, good AS (
    SELECT product_id,uom,bool_and(known) AS known FROM verified GROUP BY product_id,uom
), net AS (
    SELECT product_id,uom,at,coalesce(command_id,-id) AS ref,sum(qty) AS qty,
           bool_and(movement_type='opening') AS initial_load
    FROM entries WHERE at<:until GROUP BY product_id,uom,at,coalesce(command_id,-id)
), totals AS (
    SELECT product_id,uom,
       coalesce(sum(qty) FILTER (WHERE at<:since),0) AS opening,
       coalesce(sum(qty) FILTER (WHERE at>=:since AND initial_load),0) AS initial,
       coalesce(sum(qty) FILTER (WHERE at>=:since AND qty>0 AND NOT initial_load),0) AS incoming,
       coalesce(-sum(qty) FILTER (WHERE at>=:since AND qty<0),0) AS outgoing,
       sum(qty) AS closing
    FROM net GROUP BY product_id,uom
), layers AS (
    SELECT product_id,uom,at,initial_load,
      greatest(0,least(qty,closing + qty - sum(qty) OVER (
          PARTITION BY product_id,uom ORDER BY at DESC, ref DESC ROWS UNBOUNDED PRECEDING))) AS left_qty
    FROM net JOIN totals USING(product_id,uom) WHERE qty>0
), age AS (
    SELECT product_id,uom,
       bool_or(initial_load AND left_qty>0) AS uncertain_age,
       coalesce(sum(left_qty) FILTER (WHERE at>:until-interval '720 hours'),0) AS age_new,
       coalesce(sum(left_qty) FILTER (WHERE at<=:until-interval '720 hours'
                                        AND at>:until-interval '2160 hours'),0) AS age_middle,
       coalesce(sum(left_qty) FILTER (WHERE at<=:until-interval '2160 hours'),0) AS age_old
    FROM layers GROUP BY product_id,uom
), report AS (
    SELECT product_id,uom,known,
       CASE WHEN known AND (opened_at IS NULL OR opened_at<:since) THEN coalesce(opening,0) END AS opening,
       coalesce(initial,0) AS initial,
       coalesce(incoming,0) AS incoming, coalesce(outgoing,0) AS outgoing,
       CASE WHEN known THEN coalesce(closing,0) END AS closing,
       CASE WHEN known AND (opened_at IS NULL OR opened_at<:since) THEN round(2*outgoing/nullif(opening+closing,0),4) END AS turns,
       CASE WHEN known AND NOT coalesce(uncertain_age,false) THEN coalesce(age_new,0) END AS age_new,
       CASE WHEN known AND NOT coalesce(uncertain_age,false) THEN coalesce(age_middle,0) END AS age_middle,
       CASE WHEN known AND NOT coalesce(uncertain_age,false) THEN coalesce(age_old,0) END AS age_old
    FROM good LEFT JOIN totals USING(product_id,uom) LEFT JOIN age USING(product_id,uom) CROSS JOIN cutover
    WHERE closing IS NOT NULL OR NOT known
)
"""

_POSITION = """
, report AS (
    SELECT product_id,uom,location_id,identity_id,known,
        CASE WHEN known AND (opened_at IS NULL OR opened_at<:since) THEN coalesce(sum(qty) FILTER (WHERE at<:since),0) END AS opening,
        coalesce(sum(qty) FILTER (WHERE at>=:since AND movement_type='opening'),0) AS initial,
        coalesce(sum(qty) FILTER (WHERE at>=:since AND qty>0 AND movement_type<>'opening'),0) AS incoming,
        coalesce(-sum(qty) FILTER (WHERE at>=:since AND qty<0),0) AS outgoing,
        CASE WHEN known THEN sum(qty) END AS closing
    FROM verified v LEFT JOIN entries e USING(product_id,uom,location_id,identity_id)
    CROSS JOIN cutover
    WHERE at<:until OR at IS NULL
    GROUP BY product_id,uom,location_id,identity_id,known,opened_at
)
"""

_FLOW = """
, report AS (
    SELECT e.product_id,e.uom,e.location_id,e.identity_id,e.id,e.at,e.qty,e.movement_type,
           e.task_ref,pc.command_ref
    FROM entries e LEFT JOIN posting_command pc ON pc.id=e.command_id
    WHERE e.at>=:since AND e.at<:until
)
"""

_DIMENSIONS = """
LEFT JOIN location loc ON loc.id=r.location_id AND loc.warehouse_id=:warehouse_id
LEFT JOIN inventory_identity i ON i.id=r.identity_id AND i.owner_id=:owner_id
    AND i.product_id=r.product_id AND i.uom=r.uom
LEFT JOIN lot ON lot.id=i.lot_id AND lot.product_id=r.product_id
LEFT JOIN serial ON serial.id=i.serial_id AND serial.product_id=r.product_id
LEFT JOIN handling_unit h ON h.id=i.hu_id AND h.owner_id=:owner_id AND h.warehouse_id=:warehouse_id
"""

_CONSUME = """
WITH report AS (
    SELECT l.product_id,l.uom,date_trunc(:interval, e.at AT TIME ZONE 'UTC') AS period,
           sum(e.qty) AS consumed, count(*) AS events,
           coalesce(sum(e.qty) FILTER (WHERE o.custody='wms'),0) AS wms,
           coalesce(sum(e.qty) FILTER (WHERE o.custody='mes'),0) AS mes
    FROM production_event e JOIN production_line l ON l.id=e.line_id
    JOIN production_order o ON o.id=l.order_id
    WHERE e.owner_id=:owner_id AND e.warehouse_id=:warehouse_id
      AND o.owner_id=:owner_id AND o.warehouse_id=:warehouse_id
      AND (CAST(:product_id AS integer) IS NULL OR l.product_id=:product_id)
      AND e.action='consume' AND e.at>=:since AND e.at<:until
    GROUP BY l.product_id,l.uom,period
)
"""

VIEWS = {
    "sku": (_FACTS + _SKU, "sku, product_id, uom"),
    "position": (_FACTS + _POSITION, "sku, product_id, uom, location_id, identity_id"),
    "flow": (_FACTS + _FLOW, "at DESC, id DESC"),
    "consume": (_CONSUME, "period, sku, product_id, uom"),
}


def instant(value):
    try:
        date = datetime.fromisoformat(value)
        if date.tzinfo is not None and date.utcoffset() is not None:
            return date.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    raise ValidationError("请输入含时区的有效日期时间。")


def authorized_source(kind):
    base, order = VIEWS[kind]
    dimensions = kind in ("position", "flow")
    fields = ",loc.code AS location, lot.code AS lot, serial.serial_no AS serial, h.code AS hu" if dimensions else ""
    joins = _DIMENSIONS if dimensions else ""
    # ABC ranks use the entire authorised unit cohort, even when drilling into one SKU.
    comparison = ""
    population = "authorised"
    if kind == "sku":
        comparison = """
        , activity AS (
          SELECT *,sum(outgoing) OVER (PARTITION BY uom) AS total_out,
            bool_and(known) OVER (PARTITION BY uom) AS reconciled,
            coalesce(sum(outgoing) OVER (PARTITION BY uom ORDER BY outgoing DESC
                      GROUPS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),0) AS higher
          FROM authorised
        ), ranked AS (
          SELECT *, CASE WHEN reconciled AND outgoing>0 THEN
            CASE WHEN higher < total_out*0.80 THEN 'A'
                 WHEN higher < total_out*0.95 THEN 'B' ELSE 'C' END END AS activity_class,
            CASE WHEN known AND opening>0 AND closing>0 AND outgoing=0 THEN 'inactive'
                 WHEN known AND outgoing>0 THEN 'moving' END AS activity_state
          FROM activity
        )"""
        population = "ranked"
    return base + f"""
        , authorised AS (
          SELECT r.*,p.sku,p.name,p.category {fields}
          FROM report r JOIN product p ON p.id=r.product_id
          {joins}
          WHERE (p.owner_id=:owner_id OR p.owner_id IS NULL)
        ) {comparison} SELECT * FROM {population}""", order


def query(db, scope, data):
    scope.assert_warehouse(data["warehouse_id"])
    scope.assert_owner(data["owner_id"])
    kind = data.get("view", "consume")
    start = instant(data["since"])
    now = db.scalar(select(func.clock_timestamp()))
    stop = instant(data["until"]) if data.get("until") else now
    if not start < stop <= now:
        raise ValidationError("起点必须早于截止点，截止点不能在未来。")
    source, order = authorized_source(kind)
    # Rows are ordered by a complete stable key. Snapshot signature checks the
    # entire filtered result before allowing another page into an export.
    stmt = text(f"""WITH all_rows AS ({source}), visible AS (
          SELECT * FROM all_rows WHERE CAST(:selected AS integer) IS NULL OR product_id=:selected
        ), stats AS (
          SELECT count(*) AS n, coalesce(sum(hashtextextended(CAST(to_jsonb(v) AS text),0)),0) AS signature
          FROM visible v
        )
        SELECT stats.n,stats.signature,slice.* FROM stats LEFT JOIN
          (SELECT * FROM visible ORDER BY {order} LIMIT :limit OFFSET :offset) slice ON true
        ORDER BY {order}
    """)
    params = {"since": start, "until": stop, "selected": data.get("product_id"),
              "product_id": None if kind == "sku" else data.get("product_id"),
              "interval": data.get("interval", "day"), "owner_id": data["owner_id"],
              "warehouse_id": data["warehouse_id"], "offset": data.get("offset", 0),
              "limit": data.get("limit", 50)}
    records = db.execute(stmt, params).mappings().all()
    total = records[0]["n"]
    version = f'{total}.{records[0]["signature"]}'
    if data.get("snapshot", version) != version:
        raise ConflictError("期间明细已发生变化，请重新查询后导出。")
    rows = []
    for rec in records:
        if rec["product_id"] is None:
            continue
        row = {k: str(v) if v is not None else None for k, v in rec.items()
               if k not in ("n", "signature", "id", "location_id", "identity_id", "total_out", "higher", "reconciled")}
        row["product_id"] = rec["product_id"]
        if rec.get("at"):
            row["at"] = rec["at"].astimezone(timezone.utc).isoformat()
        if rec.get("period"):
            row["period"] = rec["period"].date().isoformat()
        if "known" in rec:
            row["known"] = bool(rec["known"])
        rows.append(row)
    return {"rows": rows, "total": total, "snapshot": version,
            "since": start.isoformat(), "until": stop.isoformat(), "view": kind}
