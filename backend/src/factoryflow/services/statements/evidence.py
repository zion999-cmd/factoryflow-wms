"""One PostgreSQL snapshot per statement. No joins on names or amounts."""

from sqlalchemy import text
from factoryflow.services.report_design import check

ORDERS = """
SELECT o.id AS order_id,o.order_no AS doc,l.id AS item,l.line_no AS line,l.product_id,
       p.sku,l.uom,o.created_at AS at,o.state,l.{demand} AS qty
FROM {kind}_order o JOIN {kind}_line l ON l.order_id=o.id
JOIN product p ON p.id=l.product_id AND (p.owner_id=:owner OR p.owner_id IS NULL)
WHERE o.warehouse_id=:wh AND o.owner_id=:owner AND o.partner_id=:partner
  AND o.created_at<:stop AND o.state<>'draft'
"""
CUSTOMER = """
, shipped AS (
  SELECT b.outbound_line_id AS item,s.shipment_no AS ref,l.id AS dispatched,l.qty,
         l.uom,l.identity_id,'ship:'||s.shipment_no||':'||l.line_no AS code
  FROM shipment_line l JOIN shipment s ON s.id=l.shipment_id AND s.warehouse_id=:wh
  JOIN staging_binding b ON b.id=l.binding_id
  JOIN orders o ON o.item=b.outbound_line_id AND o.order_id=s.outbound_order_id AND l.uom=o.uom
  WHERE s.state='shipped' AND l.state='shipped'
), events AS (
  SELECT s.item,s.ref,s.code,'delivery' AS event,s.qty AS expected,NULL::integer AS ledger FROM shipped s
  UNION ALL
  SELECT s.item,r.order_no,NULL,'return',e.qty,e.ledger_id
  FROM return_order r JOIN return_line l ON l.order_id=r.id
  JOIN shipped s ON s.dispatched=l.shipment_line_id
  JOIN reverse_step e ON e.order_id=r.id AND e.line_no=l.line_no AND e.action='receive'
  WHERE r.warehouse_id=:wh AND r.owner_id=:owner
)
"""
SUPPLIER = """
, accepted AS (
  SELECT o.item,r.id AS receipt,r.receipt_no AS ref,l.id AS receipt_line
  FROM receipt r JOIN receipt_line l ON l.receipt_id=r.id
  JOIN orders o ON o.item=l.inbound_line_id AND o.order_id=r.inbound_order_id
    AND l.product_id=o.product_id AND l.uom=o.uom
  WHERE r.warehouse_id=:wh AND r.owner_id=:owner
), origin AS (
  SELECT a.receipt,u.identity_id,MIN(a.item) AS item,COUNT(DISTINCT a.item) AS candidates
  FROM accepted a JOIN receipt_hu_allocation u ON u.receipt_line_id=a.receipt_line
  GROUP BY a.receipt,u.identity_id
), sent AS (
  SELECT m.item,m.candidates,d.doc_no AS ref,d.id AS doc_id,l.line_no,l.qty,l.state
  FROM reverse_document d JOIN reverse_line l ON l.document_id=d.id
  JOIN origin m ON m.receipt=d.receipt_id AND m.identity_id=l.identity_id
  WHERE d.kind='supplier_return' AND d.warehouse_id=:wh
), events AS (
  SELECT a.item,a.ref,c.command_ref AS code,'delivery' AS event,c.accepted_qty AS expected,NULL::integer AS ledger
  FROM accepted a JOIN receipt_confirmation c ON c.receipt_line_id=a.receipt_line WHERE c.accepted_qty>0
  UNION ALL
  SELECT a.item,a.ref,'variance-accept:'||v.id,'delivery',v.qty,NULL
  FROM accepted a JOIN receipt_variance v ON v.receipt_line_id=a.receipt_line
  JOIN posting_command pc ON pc.command_ref='variance-accept:'||v.id
  UNION ALL
  SELECT s.item,s.ref,NULL,CASE WHEN s.candidates=1 THEN 'return' ELSE 'ambiguous' END,e.qty,e.ledger_id
  FROM sent s JOIN reverse_step e ON e.document_id=s.doc_id AND e.line_no=s.line_no AND e.action='ship'
  UNION ALL
  SELECT s.item,s.ref,'reverse:'||s.ref||':'||s.line_no,
    CASE WHEN s.candidates=1 THEN 'return' ELSE 'ambiguous' END,s.qty,NULL
  FROM sent s WHERE s.state='posted' AND NOT EXISTS (
     SELECT 1 FROM reverse_step e WHERE e.document_id=s.doc_id AND e.line_no=s.line_no AND e.action='ship')
)
"""
# Validate sign and completeness by command. A receipt can span multiple HUs.
FACTS = """
, resolved AS (
  SELECT e.*,o.product_id,o.uom,coalesce(pc.id,d.command_id) AS command_id
  FROM events e JOIN orders o ON o.item=e.item
  LEFT JOIN posting_command pc ON pc.command_ref=e.code
  LEFT JOIN stock_ledger d ON d.id=e.ledger AND d.owner_id=:owner AND d.warehouse_id=:wh
), posted AS (
  SELECT r.item,r.ref,r.event,r.command_id,r.expected,r.product_id,r.uom,pc.command_ref,
    max(l.at) AS at,
    sum(l.qty_change)*(:direction)*CASE WHEN r.event='delivery' THEN 1 ELSE -1 END AS qty
  FROM resolved r
  LEFT JOIN posting_command pc ON pc.id=r.command_id
  LEFT JOIN stock_ledger l ON l.command_id=r.command_id AND l.product_id=r.product_id AND l.uom=r.uom
    AND l.warehouse_id=:wh AND l.owner_id=:owner AND (r.ledger IS NULL OR r.ledger=l.id)
    AND ((r.event='delivery' AND l.movement_type IN ('receipt','receipt_over_accepted','shipment'))
      OR (r.event<>'delivery' AND l.movement_type IN ('supplier_return','return_receipt')))
  GROUP BY r.item,r.ref,r.event,r.command_id,r.expected,r.product_id,r.uom,pc.command_ref
), stream AS (
  SELECT item,'order' AS event,doc AS ref,at,qty,NULL::text AS proof FROM orders
  UNION ALL
  SELECT item,CASE WHEN event='ambiguous' OR qty IS DISTINCT FROM expected THEN 'unproven' ELSE event END,
         ref,at,qty,command_ref FROM posted WHERE at IS NULL OR at<:stop
  UNION ALL
  SELECT p.item,CASE WHEN p.event='delivery' THEN 'reverse_delivery' ELSE 'reverse_return' END,
    p.ref,MAX(l.at),sum(l.qty_change)*(:direction)*CASE WHEN p.event='delivery' THEN -1 ELSE 1 END,c.command_ref
  FROM posted p JOIN posting_command c ON c.compensates_command_id=p.command_id
  JOIN stock_ledger l ON l.command_id=c.id AND l.product_id=p.product_id AND l.uom=p.uom
       AND l.warehouse_id=:wh AND l.owner_id=:owner AND l.at<:stop
  WHERE p.event<>'ambiguous' AND p.at<:stop
  GROUP BY p.item,p.ref,p.event,c.command_ref
)
SELECT o.doc,o.line,o.sku,o.uom,o.state,s.event,s.ref,s.at,s.qty,s.proof
FROM orders o JOIN stream s ON s.item=o.item
ORDER BY o.doc,o.line,s.at,s.event,s.ref,s.proof LIMIT 10001
"""


def facts(db, template, stop):
    buyer = template.side == "customer"
    orders = ORDERS.format(
        kind="outbound" if buyer else "inbound",
        demand="qty" if buyer else "expected_qty",
    )
    sql = "WITH orders AS (" + orders + ")" + (CUSTOMER if buyer else SUPPLIER) + FACTS
    rows = (
        db.execute(
            text(sql),
            dict(
                wh=template.warehouse_id,
                owner=template.owner_id,
                partner=template.partner_id,
                direction=-1 if buyer else 1,
                stop=stop,
            ),
        )
        .mappings()
        .all()
    )
    check(len(rows) <= 10000, "内部事实超过一万条，请缩小截止范围。")
    result = []
    for row in rows:
        data = dict(row)
        if data["event"] == "unproven":
            # Never assign a multi-line return to the first line.
            data.update(line=None, sku=None, qty=None)
        result.append(
            {
                **data,
                "at": data["at"].isoformat() if data["at"] else None,
                "qty": str(data["qty"]) if data["qty"] is not None else None,
            }
        )
    return result
