"""业务事实和反馈原子提交。已执行的修订不能被重放或丢弃。"""
from uuid import uuid4

from sqlalchemy import func, select

from factoryflow.domain.integration import Inbox, Outbox
from factoryflow.errors import ConflictError, DomainError, ValidationError
from factoryflow.services import integration_business as business


def _emit(db, item):
    origin = item.envelope
    event = uuid4().hex
    feedback = (item.result or {}).get("feedback")
    payload = dict(schema_version=origin["schema_version"], source="FactoryFlow", target=origin["source"],
        warehouse=origin["warehouse"], owner=origin["owner"], message_id=event, idempotency_key=event,
        occurred_at=item.handled_at.isoformat(), correlation_id=origin["correlation_id"],
        causation_id=item.message_id, type=origin["type"], action="result", external_ref=item.external_ref,
        revision=item.revision, data=dict(sequence=item.version, state=item.state, reason=item.reason,
                                         feedback=feedback))
    from factoryflow.adapters.standard import results
    results.validate(results.schema(origin["type"]), payload, "事件")
    db.add(Outbox(request_id=item.id, version=item.version, payload=payload))


def _process(db, ctx, route, item, history):
    if route.kind == "production":
        from factoryflow.services.integration_demand import refusal

        reason = refusal(db, route, item)
        if reason:
            item.state = "rejected" if reason == "DEMAND_REFERENCE" else "waiting"
            item.reason = reason
            return
    previous = db.scalar(history.where(Inbox.revision == item.revision - 1))
    if item.revision > 1 and not previous:
        item.state, item.reason = "waiting", "MISSING_REVISION"
        return
    try:
        with db.begin_nested():
            result = business.invoke(db, ctx, route, item, previous.result if previous else None)
    except (ValidationError, ConflictError, DomainError) as error:
        item.state, item.reason = "failed", error.code
        return
    item.result = result
    item.state = "disputed" if result["feedback"]["state"] == "disputed" else "executed"
    item.reason = None


def apply(db, ctx, data, route, item):
    if item.version != data["version"]:
        raise ConflictError("消息已处理，请核实最新状态。")
    action = data["action"]
    history = select(Inbox).where(Inbox.route_id == route.id, Inbox.external_ref == item.external_ref,
                                  Inbox.state.in_(("executed", "disputed", "resolved")))
    if action == "verify":
        from factoryflow.domain.integration import Check
        from factoryflow.adapters.standard.results import differences
        event = db.scalar(select(Outbox).where(Outbox.request_id == item.id,
            Outbox.payload["message_id"].astext == data["event"], Outbox.comparison == "review"))
        if not event:
            raise ConflictError("请先取得原业务事件的更正回执。")
        latest = db.scalar(select(Check).filter_by(event_id=event.id).order_by(Check.id.desc()))
        if not latest or differences(route.kind, event.payload["data"]["feedback"], latest.evidence["observed"]):
            raise ConflictError("业务对账仍不一致。")
        event.comparison = "verified"
        db.add(Check(event_id=event.id, state="verified", actor=ctx.principal.principal_id,
                     evidence={"note": data["note"].strip()}))
        item.version += 1
        return dict(message_id=item.message_id, version=item.version, state=item.state)
    if action in ("process", "reject"):
        if item.state not in ("received", "waiting", "failed"):
            raise ConflictError("只能执行或拒绝未生效的消息。")
        if action == "reject":
            item.state, item.reason = "rejected", "REJECTED"
        else:
            item.attempts += 1
            _process(db, ctx, route, item, history)
    elif action == "refresh":
        if (item.state != "executed" or route.kind not in ("production", "supply") or
                db.scalar(history.where(Inbox.revision > item.revision))):
            raise ConflictError("只允许同步最新生效单据。")
        actual = business.progress(db, route, item.result)
        if actual == item.result["feedback"]:
            return dict(message_id=item.message_id, state=item.state, version=item.version)
        item.result = dict(item.result, feedback=actual)
    elif action == "resolve":
        if item.state != "disputed" or route.kind != "snapshot":
            raise ConflictError("请选择未核清的差异。")
        lines = item.envelope["data"]["lines"]
        current = business.compare(db, route, item.envelope["data"])
        if current["state"] != "matched":
            # Corrected external statement must cover exactly the disputed cut and dimensions.
            newer = db.scalar(history.where(Inbox.revision > item.revision).order_by(Inbox.revision.desc()))
            def dims(items):
                return {(r["line_ref"], r["material"], r["lot"], r["quality"], r["bucket"]) for r in items}
            if (not newer or newer.state != "executed" or
                    dims(newer.envelope["data"]["lines"]) != dims(lines) or
                    current["as_of"] != newer.envelope["data"]["as_of"]):
                raise ConflictError("差异仍存在，请调查并提供同一时点及维度的更正快照。")
            current = business.compare(db, route, newer.envelope["data"])
            if current["state"] != "matched":
                raise ConflictError("更正后仍存在差异。")
            current["correction"] = newer.message_id
        item.result = {"feedback": current}
        item.state = "resolved"
    else:
        raise ValidationError("不支持的消息动作。")
    item.version += 1
    item.handled_at = db.scalar(select(func.clock_timestamp()))
    _emit(db, item)
    return dict(message_id=item.message_id, version=item.version, state=item.state)
