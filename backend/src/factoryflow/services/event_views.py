"""Static, scope-first PostgreSQL projections. No SQL fragment comes from a request."""


# id identifies the original row. Only genuine inserts inherit command attribution.
def fact(
    source,
    alias,
    title,
    when,
    joins,
    doc,
    group,
    *,
    actor="NULL",
    parent="NULL",
    task="NULL",
    identity="NULL",
    hu="NULL",
    info="'{}'::jsonb",
    suffix="",
    kind=None,
):
    key = kind or f"'{title}'"
    return f"""SELECT '{source}'::text AS source,{alias}.id AS row_id,
        '{source}{suffix}:'||{alias}.id AS event_key, ({parent})::text AS parent_key,
        ({group})::text AS chain, ({doc})::text AS document, ({key})::text AS title,
        {when} AS occurred_at, ({actor})::text AS actor, ({task})::text AS task,
        ({identity})::bigint AS identity_id, ({hu})::bigint AS hu_id,
        jsonb_strip_nulls({info}) AS detail, {str(not suffix).lower()} AS original
        FROM {joins}"""


STOCK = """moves AS NOT MATERIALIZED (
 SELECT l.*,c.command_ref,c.compensates_command_id,c.approval_ref,p.sku,s.code AS place,
 i.quality_status,sn.serial_no
 FROM stock_ledger l JOIN posting_command c ON c.id=l.command_id
 JOIN product p ON p.id=l.product_id
 JOIN location s ON s.id=l.location_id AND s.warehouse_id=:wh
 LEFT JOIN inventory_identity i ON i.id=l.identity_id AND i.owner_id=:own AND i.product_id=l.product_id
 LEFT JOIN serial sn ON sn.id=i.serial_id AND sn.product_id=l.product_id
 WHERE l.warehouse_id=:wh AND l.owner_id=:own
)"""


def movement(joins, doc, group, parent="NULL", task="NULL"):
    return fact(
        "stock_ledger",
        "m",
        "库存过账",
        "m.at",
        joins,
        doc,
        group,
        parent=parent,
        actor="m.actor",
        task=task,
        identity="m.identity_id",
        hu="m.hu_id",
        info="""jsonb_build_object('movement',m.movement_type,'ledger_id',m.id,'change',m.qty_change::text,
            'unit',m.uom,'sku',m.sku,'batch',m.batch,'serial',m.serial_no,'place',m.place,
            'quality',m.quality_status,'posting',m.command_ref)""",
    )


def stock():
    # Command compensation is a command-level edge. Never imply a row-to-row pairing.
    return [
        STOCK,
        """posts AS (
      SELECT DISTINCT command_id AS id,command_ref,compensates_command_id FROM moves
    )""",
    ], [
        fact(
            "posting_command",
            "p",
            "过账指令",
            "c.created_at",
            """posts p JOIN posting_command c ON c.id=p.id
             LEFT JOIN posts orig ON orig.id=p.compensates_command_id""",
            "p.command_ref",
            "'post:'||coalesce(orig.id,p.id)",
            parent="'posting_command:'||orig.id",
            kind="CASE WHEN orig.id IS NULL THEN '过账指令' ELSE '补偿指令' END",
        ),
        movement(
            "moves m LEFT JOIN posts orig ON orig.id=m.compensates_command_id",
            "m.command_ref",
            "'post:'||coalesce(orig.id,m.command_id)",
            "'posting_command:'||m.command_id",
        ),
    ]


def inbound():
    ctes = [
        STOCK,
        """orders AS (
      SELECT * FROM inbound_order WHERE warehouse_id=:wh AND owner_id=:own
    )""",
        """receipts AS (
      SELECT r.*,o.order_no FROM receipt r JOIN orders o ON o.id=r.inbound_order_id
      WHERE r.warehouse_id=:wh AND r.owner_id=:own
    )""",
        """confirmations AS (
      SELECT c.*,l.product_id,l.uom,r.inbound_order_id,r.order_no,r.receipt_no,r.id AS receipt_id
      FROM receipt_confirmation c JOIN receipt_line l ON l.id=c.receipt_line_id
      JOIN receipts r ON r.id=l.receipt_id
    )""",
        """demands AS (
      SELECT d.*,r.order_no,r.inbound_order_id,r.receipt_no FROM putaway_demand d
      JOIN receipts r ON r.id=d.receipt_id
      JOIN inventory_identity i ON i.id=d.identity_id AND i.owner_id=:own
      WHERE d.warehouse_id=:wh
    )""",
        """work AS (
      SELECT t.id,t.task_no,t.created_at,t.state,t.assigned_to,min(d.order_no) AS order_no,
        min(d.inbound_order_id) AS inbound_order_id,
        CASE WHEN count(distinct d.id)=1 THEN min(d.id) END AS demand
      FROM warehouse_task t JOIN task_line l ON l.task_id=t.id
      LEFT JOIN demands d ON d.id=l.putaway_demand_id
      WHERE t.warehouse_id=:wh AND t.kind='putaway'
      GROUP BY t.id HAVING count(*)=count(d.id) AND count(distinct d.inbound_order_id)=1
    )""",
    ]
    group = "'purchase:'||"

    def event(table, alias, title, at, joins, parent, **values):
        return fact(
            table,
            alias,
            title,
            at,
            joins,
            alias + ".order_no",
            group + alias + ".inbound_order_id",
            parent=parent,
            **values,
        )

    rows = [
        fact(
            "inbound_order",
            "o",
            "入库单建立",
            "o.created_at",
            "orders o",
            "o.order_no",
            group + "o.id",
            actor="o.created_by",
            info="jsonb_build_object('current',o.state,'responsible',o.responsible)",
        ),
        event(
            "receipt",
            "r",
            "建立收货单",
            "r.created_at",
            "receipts r",
            "'inbound_order:'||r.inbound_order_id",
            info="jsonb_build_object('receipt',r.receipt_no,'current',r.state)",
        ),
        event(
            "receipt_confirmation",
            "c",
            "现场收货",
            "c.created_at",
            "confirmations c",
            "'receipt:'||c.receipt_id",
            actor="c.actor",
            info="jsonb_build_object('receipt',c.receipt_no,'actual',c.qty::text,'accepted',c.accepted_qty::text,'unit',c.uom)",
        ),
        movement(
            """moves m JOIN confirmations c ON c.command_ref=m.command_ref AND c.product_id=m.product_id
        AND m.qty_change>0 AND m.movement_type='receipt'""",
            "c.order_no",
            group + "c.inbound_order_id",
            "'receipt_confirmation:'||c.id",
        ),
        event(
            "putaway_demand",
            "d",
            "上架份额",
            "d.created_at",
            "demands d",
            "'receipt:'||d.receipt_id",
            identity="d.identity_id",
            hu="d.hu_id",
            info="jsonb_build_object('receipt',d.receipt_no,'current',d.state,'portion',d.qty::text,'unit',d.uom)",
        ),
        event(
            "warehouse_task",
            "t",
            "上架任务",
            "t.created_at",
            "work t",
            "'putaway_demand:'||t.demand",
            task="t.task_no",
            info="jsonb_build_object('current',t.state,'responsible',t.assigned_to)",
        ),
        fact(
            "task_execution",
            "e",
            "任务执行",
            "e.at",
            "work t JOIN task_line l ON l.task_id=t.id JOIN task_execution e ON e.task_line_id=l.id",
            "t.order_no",
            group + "t.inbound_order_id",
            actor="e.actor",
            task="t.task_no",
            identity="l.identity_id",
            hu="l.hu_id",
            parent="'warehouse_task:'||t.id",
            info="jsonb_build_object('step',e.kind,'actual',e.qty::text,'unit',l.uom)",
        ),
        fact(
            "task_evidence",
            "v",
            "现场凭证",
            "v.captured_at",
            """work t JOIN task_line l ON l.task_id=t.id JOIN task_execution e ON e.task_line_id=l.id
          JOIN task_evidence v ON v.execution_id=e.id""",
            "t.order_no",
            group + "t.inbound_order_id",
            actor="v.actor",
            task="t.task_no",
            parent="'task_execution:'||e.id",
            info="jsonb_build_object('evidence',v.value,'method',v.kind)",
        ),
        movement(
            """moves m JOIN work t ON m.movement_type='putaway' AND
             (t.task_no=m.task_ref OR (m.hu_id IS NOT NULL AND m.task_ref IS NULL AND
              m.command_ref='putaway:'||t.id||':hu:'||m.hu_id AND EXISTS
                (SELECT 1 FROM task_line l WHERE l.task_id=t.id AND l.hu_id=m.hu_id)))""",
            "t.order_no",
            group + "t.inbound_order_id",
            "'warehouse_task:'||t.id",
            "t.task_no",
        ),
        fact(
            "flow_event",
            "e",
            "收货分流",
            "e.created_at",
            """demands d JOIN flow_run f ON f.demand_id=d.id AND f.warehouse_id=:wh AND f.owner_id=:own
           JOIN flow_revision v ON v.id=f.revision_id JOIN flow_event e ON e.run_id=f.id
           LEFT JOIN flow_event prev ON prev.run_id=f.id AND prev.seq=e.seq-1""",
            "d.order_no",
            group + "d.inbound_order_id",
            actor="e.actor",
            identity="d.identity_id",
            hu="d.hu_id",
            parent="coalesce('flow_event:'||prev.id,'putaway_demand:'||d.id)",
            info="jsonb_build_object('step',e.action,'version',v.version,'node',e.node,'current',f.state)",
        ),
    ]
    ctes.extend(
        [
            """verified AS (
         SELECT a.id,a.occurred_at,d.inbound_order_id,d.order_no,d.id AS demand_id,a.actor_id,
            a.sanitized_metadata->>'command_id' AS command_id,a.sanitized_metadata->>'qty' AS amount
         FROM demands d JOIN audit_event a ON a.entity_type='putaway_demand'
           AND a.entity_id=d.id::text AND a.action='putaway.quality_changed' AND a.outcome='success'
        )""",
            """inspections AS (
         SELECT q.*,c.id AS posting_id, s.params->>'version' AS version
         FROM quality_transition q JOIN posting_command c ON c.command_ref=q.command_ref
         LEFT JOIN strategy_run s ON s.code='quality.applied' AND s.warehouse_id=:wh AND s.owner_id=:own
           AND s.result->>'transition'=q.id::text
         WHERE q.warehouse_id=:wh AND q.owner_id=:own
        )""",
            """matched AS (
         SELECT q.id,q.posting_id,min(v.inbound_order_id) AS inbound_order_id,
            min(v.order_no) AS order_no,
            CASE WHEN count(*)=1 THEN min(v.demand_id) END AS demand_id
         FROM verified v JOIN inspections q ON q.posting_id::text=v.command_id
         WHERE v.amount ~ '^[0-9]+([.][0-9]+)?$'
         GROUP BY q.id,q.posting_id,q.qty HAVING count(distinct v.inbound_order_id)=1
            AND sum(v.amount::numeric)=q.qty
        )""",
        ]
    )
    rows.extend(
        [
            fact(
                "quality_transition",
                "q",
                "质量转换",
                "q.created_at",
                "matched x JOIN inspections q ON x.id=q.id",
                "x.order_no",
                group + "x.inbound_order_id",
                parent="'putaway_demand:'||x.demand_id",
                actor="q.actor",
                identity="q.to_identity_id",
                info="""jsonb_build_object('previous',q.from_status,'quality',q.to_status,'reason',q.reason,
            'version',q.version,'actual',q.qty::text,'unit',q.uom)""",
            ),
            movement(
                """matched x JOIN moves m ON m.command_id=x.posting_id
                AND m.movement_type IN ('quality','quality_release')""",
                "x.order_no",
                group + "x.inbound_order_id",
                "'quality_transition:'||x.id",
            ),
            fact(
                "receipt_variance",
                "v",
                "收货差异",
                "v.created_at",
                "receipts r JOIN receipt_variance v ON v.receipt_id=r.id",
                "r.order_no",
                group + "r.inbound_order_id",
                parent="'receipt:'||r.id",
                info="jsonb_build_object('category',v.kind,'difference',v.qty::text,'unit',v.uom,'current',v.state)",
            ),
            fact(
                "receipt_variance",
                "v",
                "差异处理",
                "v.decided_at",
                "receipts r JOIN receipt_variance v ON v.receipt_id=r.id AND v.decided_at IS NOT NULL",
                "r.order_no",
                group + "r.inbound_order_id",
                parent="'receipt_variance:'||v.id",
                suffix="_decided",
                actor="v.decided_by",
                info="jsonb_build_object('reason',v.reason_code,'current',v.state)",
            ),
            movement(
                """receipts r JOIN receipt_variance v ON v.receipt_id=r.id AND v.decided_at IS NOT NULL
             JOIN moves m ON m.command_ref='variance-accept:'||v.id AND m.movement_type='receipt_over_accepted'
             AND m.qty_change=v.qty""",
                "r.order_no",
                group + "r.inbound_order_id",
                "'receipt_variance_decided:'||v.id",
            ),
        ]
    )
    return ctes, rows


def production():
    ctes = [
        STOCK,
        """orders AS (
        SELECT * FROM production_order WHERE warehouse_id=:wh AND owner_id=:own
    )""",
        """steps AS (
        SELECT e.*,l.order_id,l.uom,l.product_id,t.task_no,o.order_no,o.custody
        FROM production_event e JOIN production_line l ON e.line_id=l.id JOIN orders o ON o.id=l.order_id
        JOIN warehouse_task t ON t.id=e.task_id AND t.warehouse_id=:wh
        WHERE e.warehouse_id=:wh AND e.owner_id=:own
    )""",
        """versions AS (
        SELECT e.id, min((a.sanitized_metadata->>'version')::bigint) AS version
        FROM steps e JOIN audit_event a ON a.entity_type='production_order' AND a.entity_id=e.order_id::text
        AND a.actor_id=e.actor AND a.action='production.'||e.action AND a.outcome='success'
        AND a.sanitized_metadata->>'task_no'=e.task_no AND a.sanitized_metadata->>'event_no'=e.event_no
        AND a.sanitized_metadata->>'order_no'=e.order_no
        WHERE a.sanitized_metadata->>'version' ~ '^[0-9]{1,10}$' GROUP BY e.id HAVING count(*)=1
    )""",
    ]
    group = "'production:'||o.id"
    return ctes, [
        fact(
            "production_order",
            "o",
            "生产工单",
            "o.created_at",
            "orders o",
            "o.order_no",
            group,
            actor="o.created_by",
            info="jsonb_build_object('current',o.state,'responsible',o.responsible,'custody',o.custody)",
        ),
        fact(
            "production_event",
            "e",
            "",
            "e.at",
            "steps e LEFT JOIN versions v ON v.id=e.id",
            "e.order_no",
            "'production:'||e.order_id",
            actor="e.actor",
            task="e.task_no",
            parent="'production_order:'||e.order_id",
            kind="""CASE e.action WHEN 'deliver' THEN '物料送达' WHEN 'prepare' THEN '备料'
        WHEN 'return' THEN '生产退料' WHEN 'handover' THEN '线边交接' WHEN 'consume' THEN '实际消耗'
        WHEN 'withdraw' THEN '撤销备料' ELSE '生产实绩' END""",
            info="""jsonb_build_object('step',e.action,'evidence',e.event_no,'actual',e.qty::text,'unit',e.uom,
          'issued',e.issued_qty::text,'custody',e.custody,'version',v.version)""",
        ),
        movement(
            """steps e JOIN versions v ON e.id=v.id JOIN moves m ON
        m.command_ref='production:'||e.order_id||':'||(v.version-1) AND m.product_id=e.product_id
        AND m.uom=e.uom AND abs(m.qty_change)=e.qty AND
        m.movement_type=CASE WHEN e.action='deliver' THEN 'production_supply' ELSE 'production_'||e.action END""",
            "e.order_no",
            "'production:'||e.order_id",
            "'production_event:'||e.id",
            "e.task_no",
        ),
        fact(
            "production_disposition",
            "d",
            "工单处置",
            "d.at",
            "orders o JOIN production_disposition d ON d.order_id=o.id",
            "o.order_no",
            group,
            parent="'production_order:'||o.id",
            actor="d.actor",
            info="jsonb_build_object('step',d.action,'reason',d.reason,'version',d.version)",
        ),
        fact(
            "production_notice",
            "n",
            "制造交接通知",
            "n.at",
            "orders o JOIN production_notice n ON n.order_id=o.id AND n.warehouse_id=:wh AND n.owner_id=:own",
            "o.order_no",
            group,
            parent="'production_order:'||o.id",
            actor="n.actor",
            info="jsonb_build_object('step',n.kind,'evidence',n.reference)",
        ),
    ]


def outbound():
    ctes = [
        STOCK,
        """orders AS (
        SELECT * FROM outbound_order WHERE warehouse_id=:wh AND owner_id=:own
    )""",
        """alloc AS (
        SELECT a.*,l.order_id,l.product_id,o.order_no FROM outbound_allocation a
        JOIN outbound_line l ON l.id=a.order_line_id JOIN orders o ON o.id=l.order_id
    )""",
        """bindings AS (
        SELECT b.*,a.product_id,a.order_id,a.order_no FROM staging_binding b JOIN alloc a
        ON b.allocation_id=a.id AND b.outbound_line_id=a.order_line_id
    )""",
        """picks AS (
        SELECT pick_command_id AS command_id,min(allocation_id) AS allocation_id
        FROM bindings WHERE pick_command_id IS NOT NULL GROUP BY pick_command_id HAVING count(distinct allocation_id)=1
    )""",
        """packing AS (
        SELECT e.*,b.order_id,b.order_no,b.product_id,b.uom,u.code,u.hu_id FROM staging_pack_event e
        JOIN bindings b ON b.id=e.binding_id AND b.allocation_id=e.allocation_id
        JOIN packing_unit u ON u.id=e.packing_unit_id AND u.warehouse_id=:wh
    )""",
        """ships AS (
        SELECT s.*,o.order_no FROM shipment s JOIN orders o ON o.id=s.outbound_order_id
        WHERE s.warehouse_id=:wh
    )""",
    ]
    return ctes, [
        fact(
            "outbound_order",
            "o",
            "出库单建立",
            "o.created_at",
            "orders o",
            "o.order_no",
            "'sale:'||o.id",
            actor="o.created_by",
            info="jsonb_build_object('current',o.state,'responsible',o.responsible)",
        ),
        fact(
            "outbound_allocation",
            "a",
            "分配库存",
            "a.created_at",
            "alloc a",
            "a.order_no",
            "'sale:'||a.order_id",
            parent="'outbound_order:'||a.order_id",
            identity="a.identity_id",
            hu="a.hu_id",
            info="jsonb_build_object('current',a.state,'portion',a.qty::text,'unit',a.uom)",
        ),
        movement(
            """picks p JOIN alloc a ON a.id=p.allocation_id JOIN moves m ON m.command_id=p.command_id
        AND m.product_id=a.product_id AND m.movement_type='pick'""",
            "a.order_no",
            "'sale:'||a.order_id",
            "'outbound_allocation:'||a.id",
            "m.task_ref",
        ),
        fact(
            "staging_binding",
            "b",
            "集货份额",
            "b.created_at",
            "bindings b",
            "b.order_no",
            "'sale:'||b.order_id",
            parent="'outbound_allocation:'||b.allocation_id",
            info="jsonb_build_object('current',b.state,'portion',b.qty::text,'unit',b.uom)",
        ),
        fact(
            "staging_pack_event",
            "e",
            "包装操作",
            "e.at",
            "packing e",
            "e.order_no",
            "'sale:'||e.order_id",
            parent="'staging_binding:'||e.binding_id",
            actor="e.actor",
            identity="e.to_identity_id",
            hu="e.hu_id",
            info="jsonb_build_object('step',e.kind,'actual',e.qty::text,'unit',e.uom,'container',e.code)",
        ),
        movement(
            """packing e JOIN moves m ON m.command_id=e.command_id AND m.product_id=e.product_id
        AND m.identity_id IN (e.from_identity_id,e.to_identity_id)""",
            "e.order_no",
            "'sale:'||e.order_id",
            "'staging_pack_event:'||e.id",
        ),
        fact(
            "shipment",
            "s",
            "发运单建立",
            "s.created_at",
            "ships s",
            "s.order_no",
            "'sale:'||s.outbound_order_id",
            parent="'outbound_order:'||s.outbound_order_id",
            info="jsonb_build_object('number',s.shipment_no,'current',s.state)",
        ),
        fact(
            "shipment",
            "s",
            "实际发运",
            "s.shipped_at",
            "ships s WHERE s.shipped_at IS NOT NULL",
            "s.order_no",
            "'sale:'||s.outbound_order_id",
            parent="'shipment:'||s.id",
            suffix="_posted",
            info="jsonb_build_object('number',s.shipment_no)",
        ),
        movement(
            """ships s JOIN shipment_line l ON s.id=l.shipment_id AND s.shipped_at IS NOT NULL
        JOIN bindings b ON b.id=l.binding_id AND b.order_id=s.outbound_order_id
        JOIN moves m ON m.command_ref='ship:'||s.shipment_no||':'||l.line_no AND m.movement_type='shipment'
        AND m.identity_id=l.identity_id AND m.qty_change=-l.qty""",
            "s.order_no",
            "'sale:'||s.outbound_order_id",
            "'shipment_posted:'||s.id",
        ),
    ]


def incidents():
    ctes = [
        STOCK,
        """cases AS (
       SELECT * FROM stock_incident WHERE warehouse_id=:wh AND owner_id=:own
    )""",
        """steps AS (
       SELECT e.*,c.reference,c.identity_id,c.document_id FROM cases c JOIN incident_action e ON e.incident_id=c.id
    )""",
    ]
    return ctes, [
        fact(
            "stock_incident",
            "c",
            "异常登记",
            "c.created_at",
            "cases c",
            "c.reference",
            "'incident:'||c.id",
            identity="c.identity_id",
            actor="c.reporter",
            info="jsonb_build_object('current',c.state,'responsible',c.responsible,'category',c.category,'portion',c.qty::text,'unit',c.uom)",
        ),
        fact(
            "incident_action",
            "e",
            "",
            "e.at",
            """steps e LEFT JOIN steps prev ON prev.incident_id=e.incident_id AND prev.version=e.version-1
        LEFT JOIN incident_repack r ON r.incident_id=e.incident_id AND e.action='package'""",
            "e.reference",
            "'incident:'||e.incident_id",
            actor="e.actor",
            identity="e.identity_id",
            parent="coalesce('incident_action:'||prev.id,'stock_incident:'||e.incident_id)",
            kind="""CASE e.action WHEN 'investigate' THEN '调查' WHEN 'repack' THEN '独立判定换装'
          WHEN 'package' THEN '实际换装' WHEN 'close' THEN '异常结案' WHEN 'post' THEN '核销'
          WHEN 'scrap' THEN '判定报废' WHEN 'dispose' THEN '实物处置' ELSE '异常办理' END""",
            info="""jsonb_build_object('step',e.action,'version',e.version,'evidence',e.evidence,
          'reason',e.note,'number',e.scrap_no,'container',r.container)""",
        ),
        movement(
            """steps e JOIN incident_repack r ON e.incident_id=r.incident_id AND e.action='package'
        JOIN moves m ON m.command_id=r.command_id AND m.identity_id IN (r.identity_id,e.identity_id)""",
            "e.reference",
            "'incident:'||e.incident_id",
            "'incident_action:'||e.id",
        ),
        movement(
            """steps e JOIN reverse_document d ON d.id=e.document_id AND d.warehouse_id=:wh
        AND e.action='post' AND d.doc_no=e.scrap_no AND d.kind='scrap'
        JOIN reverse_line l ON l.document_id=d.id AND l.identity_id=e.identity_id
        JOIN moves m ON m.command_ref='reverse:'||d.doc_no||':'||l.line_no
          AND m.identity_id=l.identity_id AND m.qty_change=-l.qty""",
            "e.reference",
            "'incident:'||e.incident_id",
            "'incident_action:'||e.id",
        ),
    ]


def counting(wh, own):
    # Reuse all hold, location, foreign stock and recovery checks. Only the two
    # already verified integer IDs enter the dialect renderer, never filter strings.
    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql
    from factoryflow.domain.counting import CountPlan
    from factoryflow.security.authorization import DataScope

    scope = DataScope(frozenset({int(wh)}), frozenset({int(own)}))
    plans = (
        select(CountPlan)
        .where(*scope.predicates(CountPlan))
        .compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    ctes = [STOCK, f"plans AS ({plans})"]
    group = "'count:'||p.id"
    return ctes, [
        fact(
            "count_plan",
            "p",
            "盘点计划",
            "p.created_at",
            "plans p",
            "p.plan_no",
            group,
            info="jsonb_build_object('current',p.state,'responsible',p.assigned_to,'method',p.method)",
        ),
        fact(
            "count_result",
            "r",
            "实盘记录",
            "r.created_at",
            "plans p JOIN count_result r ON r.plan_id=p.id",
            "p.plan_no",
            group,
            actor="r.counted_by",
            identity="r.identity_id",
            parent="'count_plan:'||p.id",
            info="""jsonb_build_object('actual',r.counted_qty::text,'book',r.book_qty::text,'unit',r.uom,
          'evidence',r.evidence_ref,'round',r.round,'current',r.state)""",
        ),
        fact(
            "count_variance",
            "v",
            "盘点差异",
            "v.created_at",
            "plans p JOIN count_variance v ON v.plan_id=p.id",
            "p.plan_no",
            group,
            identity="v.identity_id",
            parent="'count_result:'||v.count_result_id",
            info="jsonb_build_object('difference',v.delta::text,'unit',v.uom,'current',v.state)",
        ),
        fact(
            "count_variance",
            "v",
            "复核差异",
            "v.reviewed_at",
            "plans p JOIN count_variance v ON v.plan_id=p.id AND v.reviewed_at IS NOT NULL",
            "p.plan_no",
            group,
            actor="v.reviewed_by",
            identity="v.identity_id",
            parent="'count_variance:'||v.id",
            suffix="_reviewed",
            info="jsonb_build_object('reason',v.reason_code,'evidence',v.review_evidence)",
        ),
        fact(
            "count_adjustment",
            "a",
            "批准调整",
            "a.created_at",
            """plans p JOIN count_adjustment a ON a.plan_id=p.id JOIN count_variance v
         ON v.id=a.variance_id AND v.plan_id=p.id AND v.approval_grant_id=a.approval_grant_id""",
            "p.plan_no",
            group,
            actor="a.approved_by",
            identity="a.identity_id",
            parent="""CASE WHEN v.reviewed_at IS NOT NULL THEN 'count_variance_reviewed:'||v.id
                 ELSE 'count_variance:'||v.id END""",
            info="jsonb_build_object('current',a.state,'difference',a.qty_delta::text,'unit',a.uom)",
        ),
        movement(
            """plans p JOIN count_adjustment a ON a.plan_id=p.id AND a.posted_at IS NOT NULL
        JOIN moves m ON m.command_ref='count-adjust:'||a.command_ref AND m.movement_type='count_adjustment'
        AND m.location_id=a.location_id AND m.identity_id=a.identity_id AND m.qty_change=a.qty_delta""",
            "p.plan_no",
            group,
            "'count_adjustment:'||a.id",
        ),
        fact(
            "count_plan",
            "p",
            "",
            "p.closed_at",
            "plans p WHERE p.closed_at IS NOT NULL",
            "p.plan_no",
            group,
            parent="'count_plan:'||p.id",
            suffix="_closed",
            kind="CASE WHEN p.state='cancelled' THEN '取消盘点' ELSE '关闭盘点' END",
        ),
    ]


def integration():
    ctes = [
        """routes AS (
      SELECT r.*,p.code AS peer FROM integration_route r JOIN app_principal p ON p.id=r.peer_id
      WHERE r.warehouse_id=:wh AND r.owner_id=:own AND r.kind=:kind
    )""",
        """inputs AS (
      SELECT i.*,r.peer,r.kind,v.id AS release_id,d.demand_id,d.role,
      CASE WHEN d.id IS NULL THEN 'route:'||r.id||':'||i.external_ref
        ELSE 'demand:'||d.demand_id END AS chain
      FROM routes r JOIN integration_inbox i ON i.route_id=r.id
      LEFT JOIN integration_release v ON v.route_id=r.id AND v.version=i.mapping_version
      LEFT JOIN integration_demand_link d ON d.warehouse_id=:wh AND d.owner_id=:own AND d.route_id=r.id
        AND d.external_ref=i.external_ref AND d.mapping_version<=i.mapping_version AND r.kind='production'
    )""",
    ]
    return ctes, [
        fact(
            "integration_release",
            "v",
            "映射版本",
            "v.published_at",
            "routes r JOIN integration_release v ON v.route_id=r.id AND :versions",
            "r.peer",
            "'route:'||r.id",
            actor="v.actor",
            info="jsonb_build_object('version',v.version,'enabled',v.enabled,'digest',v.digest,'reason',v.note)",
        ),
        fact(
            "integration_inbox",
            "i",
            "收到外部消息",
            "i.received_at",
            "inputs i",
            "i.external_ref",
            "i.chain",
            actor="i.peer",
            parent="CASE WHEN :versions THEN 'integration_release:'||i.release_id END",
            info="""jsonb_build_object('step',i.envelope->>'action','message',i.message_id,'version',i.mapping_version,
            'revision',i.revision,'current',i.state,'demand',i.demand_id,'authority',i.role,'attempts',i.attempts,
            'number',i.result->>'number','category',i.kind)""",
        ),
        fact(
            "integration_outbox",
            "o",
            "业务处理反馈",
            "o.created_at",
            "inputs i JOIN integration_outbox o ON o.request_id=i.id",
            "i.external_ref",
            "i.chain",
            parent="'integration_inbox:'||i.id",
            info="""jsonb_build_object('message',o.payload->>'message_id','revision',i.revision,
           'result',o.payload->'data'->>'state','reason',o.payload->'data'->>'reason','version',o.version,
           'demand',i.demand_id,'attempts',o.attempts,'delivered',o.delivered_at,'confirmed',o.confirmed_at)""",
        ),
        fact(
            "integration_check",
            "k",
            "业务对账",
            "k.checked_at",
            """inputs i JOIN integration_outbox o ON o.request_id=i.id JOIN integration_check k ON k.event_id=o.id""",
            "i.external_ref",
            "i.chain",
            actor="k.actor",
            parent="'integration_outbox:'||o.id",
            info="jsonb_build_object('message',o.payload->>'message_id','result',k.state)",
        ),
    ]


def approvals():
    ctes = [
        """requests AS (
        SELECT a.*,coalesce(CASE WHEN a.capability_id='CAP-RES-015'
           THEN coalesce(a.scope->'impact'->'after'->>'sku','上架评分') END,
           a.subject_facts->>'order_no',a.subject_facts->>'plan_no',
           a.subject_facts->>'doc_no',a.subject_facts->>'reference','审批事项') AS subject
        FROM approval_request a WHERE a.warehouse_ids::jsonb=jsonb_build_array(CAST(:wh AS integer))
        AND a.owner_ids::jsonb=jsonb_build_array(CAST(:own AS integer))
    )"""
    ]
    group = "'approval:'||a.id"
    return ctes, [
        fact(
            "approval_request",
            "a",
            "提交审批",
            "a.requested_at",
            "requests a",
            "a.subject",
            group,
            actor="a.requested_by",
            info="jsonb_build_object('current',a.status,'digest',a.scope_digest,'delegate',a.requester_delegator,'subject',a.capability_id)",
        ),
        fact(
            "approval_request",
            "a",
            "审批决定",
            "a.decided_at",
            "requests a WHERE a.decided_at IS NOT NULL",
            "a.subject",
            group,
            suffix="_decision",
            actor="a.decided_by",
            parent="'approval_request:'||a.id",
            info="jsonb_build_object('reason',a.decision_note,'current',a.status)",
        ),
        fact(
            "approval_request",
            "a",
            "使用批准凭证",
            "a.consumed_at",
            "requests a WHERE a.consumed_at IS NOT NULL",
            "a.subject",
            group,
            suffix="_consumed",
            actor="a.consumed_by",
            parent="'approval_request_decision:'||a.id",
        ),
        fact(
            "approval_request",
            "a",
            "撤销审批",
            "a.revoked_at",
            "requests a WHERE a.revoked_at IS NOT NULL",
            "a.subject",
            group,
            suffix="_revoked",
            parent="'approval_request:'||a.id",
        ),
        fact(
            "strategy_run", "r", "仓储策略正式发布", "r.created_at",
            """requests a JOIN strategy_run r ON r.warehouse_id=:wh AND r.owner_id=:own
            AND r.source='policy' AND r.code IN ('route.version','slotting.version')
            AND r.params->>'approval'=a.approval_id AND r.params->>'impact_digest'=a.scope->>'impact_digest'
            WHERE a.capability_id='CAP-RES-015' AND a.status='consumed'""",
            "a.subject", group, actor="r.actor", parent="'approval_request_consumed:'||a.id",
            info="jsonb_build_object('version',r.result->'version','enabled',r.result->'enabled','digest',r.params->>'impact_digest')",
        ),
        fact(
            "flow_event",
            "e",
            "流程办理",
            "e.created_at",
            """requests a JOIN flow_run f ON f.approval_id=a.id JOIN flow_revision v ON v.id=f.revision_id
          JOIN flow_event e ON e.run_id=f.id LEFT JOIN flow_event prev ON prev.run_id=f.id AND prev.seq=e.seq-1""",
            "a.subject",
            group,
            actor="e.actor",
            parent="coalesce('flow_event:'||prev.id,'approval_request:'||a.id)",
            info="jsonb_build_object('step',e.action,'version',v.version,'node',e.node,'current',f.state,'digest',v.digest,'published',v.created_at)",
        ),
    ]


def strategy():
    ctes = [
        """rules AS (
       SELECT r.*,p.sku FROM strategy_run r LEFT JOIN product p ON p.id::text=r.params->>'product'
       WHERE r.warehouse_id=:wh AND r.owner_id=:own AND r.source='policy'
         AND r.code IN ('route.version','slotting.version','route.used','slotting.used')
    )"""
    ]
    return ctes, [
        fact(
            "strategy_run",
            "r",
            "",
            "r.created_at",
            "rules r WHERE r.code IN ('route.version','slotting.version')",
            "coalesce(r.sku,'上架评分')",
            "'policy:'||r.id",
            actor="r.actor",
            kind="CASE WHEN r.code='route.version' THEN '物料路由发布' ELSE '评分版本发布' END",
            info="jsonb_build_object('sku',r.sku,'version',r.result->'version','enabled',r.result->'enabled')",
        ),
        fact(
            "strategy_run",
            "r",
            "策略实际采用",
            "r.created_at",
            """rules r LEFT JOIN rules route ON route.code='route.version' AND route.sku=r.sku
          AND route.result->>'version'=r.params->'route'->>'version'
          LEFT JOIN rules score ON score.code='slotting.version'
          AND score.result->>'version'=r.params->'scoring'->>'version'
          WHERE (r.code='route.used' AND EXISTS (
             SELECT 1 FROM outbound_order o JOIN outbound_line l ON l.order_id=o.id
             WHERE o.id::text=r.result->>'order' AND o.warehouse_id=:wh AND o.owner_id=:own
             AND o.order_no=r.result->>'number' AND l.line_no::text=r.result->>'line'
             AND l.product_id::text=r.params->>'product'))
           OR (r.code='slotting.used' AND EXISTS (
             SELECT 1 FROM warehouse_task t JOIN task_line l ON l.task_id=t.id
             JOIN inventory_identity i ON i.id=l.identity_id AND i.owner_id=:own
             WHERE t.id::text=r.result->>'task' AND t.task_no=r.result->>'number' AND t.kind='putaway'
             AND l.line_no::text=r.result->>'line' AND l.product_id::text=r.params->>'product'
             AND t.warehouse_id=:wh))""",
            "r.result->>'number'",
            "'policy:'||coalesce(route.id,score.id,r.id)",
            actor="r.actor",
            task="CASE WHEN r.code='slotting.used' THEN r.result->>'number' END",
            parent="'strategy_run:'||coalesce(route.id,score.id)",
            info="""jsonb_build_object('sku',r.sku,'route',r.params->'route'->'version',
             'score',r.params->'scoring'->'version','score_parent','strategy_run:'||score.id,
             'zone',r.params->'route'->'zone','place',r.result->>'location')""",
        ),
    ]
