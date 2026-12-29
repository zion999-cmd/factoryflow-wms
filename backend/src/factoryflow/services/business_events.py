"""One bounded, repeatable, scope-first statement per timeline page."""

from datetime import datetime
from sqlalchemy import text
from factoryflow.errors import ValidationError
from factoryflow.services import event_views
from factoryflow.services.locked_access import require_current

TOPICS = {
    "strategy": ("策略与执行", event_views.strategy, ("task.read", "outbound.read")),
    "incident": ("异常处置", event_views.incidents, ("incident.read",)),
    "counting": ("盘点调整", event_views.counting, ("count.read",)),
    "approval": ("业务审批", event_views.approvals, ("approval.read",)),
    "production": (
        "生产供退料",
        event_views.production,
        ("production.read", "task.read", "inbound.read"),
    ),
    "outbound": ("拣货包装发运", event_views.outbound, ("outbound.read", "task.read")),
    "stock": ("库存与补偿", event_views.stock, ()),
    "inbound": ("入库上架", event_views.inbound, ("inbound.read", "task.read")),
}
BASE = {"stock.read"}
CHANNELS = {}


def _channels():
    from factoryflow.services import integration_gateway as gateway

    for kind, label in (
        ("production", "生产"),
        ("supply", "供应"),
        ("snapshot", "库存"),
        ("device", "设备"),
    ):
        for action, title in (("messages", "消息"), ("releases", "消息与发布")):
            topic = f"{action}_{kind}"
            data = dict(action=action, kind=kind)
            CHANNELS[topic] = data
            TOPICS[topic] = (
                label + title,
                event_views.integration,
                tuple(sorted(gateway.required(data))),
            )


_channels()


def authorize(db, ctx, topic, wh, own):
    needed = rights(topic)
    ctx.require_permissions(needed)
    require_current(db, ctx, needed, wh, own)
    if topic in CHANNELS:
        from factoryflow.services import integration_gateway

        integration_gateway._access(
            db, ctx, dict(CHANNELS[topic], warehouse_id=wh, owner_id=own)
        )
    return needed


def schema():
    key = {"type": "string", "minLength": 1, "maxLength": 128}
    ident = {"type": "integer", "minimum": 1, "maximum": 2147483647}
    return dict(
        type="object",
        required=["action", "warehouse_id", "owner_id", "topic"],
        additionalProperties=False,
        properties=dict(
            action={"type": "string", "const": "events"},
            warehouse_id=ident,
            owner_id=ident,
            topic={"type": "string", "enum": list(TOPICS)},
            term=key,
            document=key,
            actor=key,
            task=key,
            hu=key,
            identity_id=ident,
            ledger_id=ident,
            chain=key,
            event_key=key,
            parent_key=key,
            verify_set={"type": "boolean"},
            since=key,
            until=key,
            duty=key,
            limit={"type": "integer", "minimum": 1, "maximum": 200},
            offset={"type": "integer", "minimum": 0, "maximum": 2147483647},
        ),
    )


def rights(topic):
    return BASE.union(TOPICS[topic][2])


def interval(payload):
    limits = {}
    for name in ("since", "until"):
        if name not in payload:
            continue
        try:
            value = datetime.fromisoformat(payload[name].replace("Z", "+00:00"))
            if not value.tzinfo:
                raise ValueError
        except ValueError:
            raise ValidationError("请输入带时区的查询时间。") from None
        limits[name] = value
    if len(limits) == 2 and limits["since"] >= limits["until"]:
        raise ValidationError("结束时间应晚于开始时间。")
    return limits


def read(db, ctx, data):
    wh, own, topic = data["warehouse_id"], data["owner_id"], data["topic"]
    needed = authorize(db, ctx, topic, wh, own)
    limit, offset = data.get("limit", 50), data.get("offset", 0)
    params = dict(
        wh=wh,
        own=own,
        verify=data.get("verify_set", False),
        viewer=ctx.principal.principal_id,
        delegation=getattr(ctx.delegation, "delegation_id", None),
        limit=limit,
        offset=offset,
        **interval(data),
    )
    if topic in CHANNELS:
        params.update(
            kind=CHANNELS[topic]["kind"],
            versions=CHANNELS[topic]["action"] == "releases",
        )
    conditions = ["true"]
    for name in (
        "event_key",
        "chain",
        "parent_key",
        "document",
        "task",
        "identity_id",
        "actor",
        "hu",
        "duty",
    ):
        if name in data:
            conditions.append(f"{name}=:{name}")
            params[name] = data[name]
    if "ledger_id" in data:
        conditions.append("source='stock_ledger' AND row_id=:ledger_id")
        params["ledger_id"] = data["ledger_id"]
    for key, op in (("since", ">="), ("until", "<")):
        if key in params:
            conditions.append(f"occurred_at{op}:{key}")
    if "term" in data:
        conditions.append("""strpos(lower(concat_ws(' ',document,title,task,actor,hu,detail->>'receipt',
             detail->>'sku',detail->>'serial',detail->>'batch',detail->>'posting',detail->>'message',
             detail->>'demand',detail->>'number',detail->>'external',detail->>'container')),lower(:term))>0""")
        params["term"] = data["term"].strip()
    build = TOPICS[topic][1]
    ctes, rows = build(wh, own) if topic == "counting" else build()
    ctes.append("facts AS (" + " UNION ALL ".join(rows) + ")")
    # Link metadata only after selecting the authorized facts. A command locator belongs
    # solely to the issuer under the same delegation. Raw reads re-enter GET /commands.
    ctes.append("""visible AS (
        SELECT f.source,f.row_id,f.event_key,f.parent_key,f.chain,f.document,f.title,f.occurred_at,
          coalesce(f.actor,b.actor) AS actor, f.task,f.identity_id,h.code AS hu,f.detail,
          b.actor AS executor,b.actor_type,b.delegated_by,b.capability_id,b.operation,b.recorded_at,
          CASE WHEN b.actor=:viewer THEN b.roles END AS my_roles,
          CASE WHEN c.principal_id=:viewer AND c.delegation_id IS NOT DISTINCT FROM CAST(:delegation AS integer)
            AND c.status='succeeded' AND c.capability_id=b.capability_id THEN c.command_ref END AS command_ref,
          CASE WHEN f.source='stock_ledger' OR f.source='posting_command' THEN '库存过账'
               WHEN f.source LIKE 'task_%' OR f.source IN ('warehouse_task','putaway_demand') THEN '现场作业'
               WHEN f.source LIKE 'receipt%' OR f.source='inbound_order' THEN '入库经办'
               WHEN f.source IN ('flow_event','approval_request') THEN '流程办理'
               WHEN f.source='strategy_run' THEN '策略配置'
               WHEN f.source='quality_transition' THEN '质量判定'
               WHEN f.source LIKE 'integration_%' THEN '集成运营'
               WHEN f.source LIKE 'production_%' THEN '生产物流'
               WHEN f.source LIKE 'count_%' THEN '盘点管理'
               WHEN f.source IN ('incident_action','stock_incident') THEN '异常处置'
               WHEN f.source LIKE 'staging_%' OR f.source IN ('outbound_order','outbound_allocation','shipment') THEN '出库经办'
               ELSE '其他' END AS duty
        FROM facts f LEFT JOIN handling_unit h ON h.id=f.hu_id AND h.owner_id=:own AND h.warehouse_id=:wh
        LEFT JOIN business_origin b ON f.original AND b.source=f.source AND b.row_id=f.row_id
        LEFT JOIN api_command c ON c.id=b.command_id)""")
    ctes.append(
        "filtered AS (SELECT * FROM visible WHERE " + " AND ".join(conditions) + ")"
    )
    sql = (
        "WITH "
        + ", ".join(ctes)
        + """
      SELECT (SELECT count(*) FROM filtered) AS total,
        CASE WHEN :verify THEN (SELECT sum(hashtextextended(to_jsonb(f)::text,0))::text FROM filtered f) END AS signature,
        (SELECT jsonb_agg(to_jsonb(page)-'row_id' ORDER BY occurred_at DESC,event_key DESC)
          FROM (SELECT * FROM filtered ORDER BY occurred_at DESC,event_key DESC LIMIT :limit OFFSET :offset) page) AS items"""
    )
    total, signature, items = db.execute(text(sql), params).one()
    require_current(db, ctx, needed, wh, own)
    return dict(
        action="events",
        rows=items or [],
        result=dict(
            total=total,
            signature=signature,
            limit=limit,
            offset=offset,
            has_more=offset + len(items or []) < total,
            topic=topic,
            warehouse_id=wh,
            owner_id=own,
        ),
    )
