"""预警只管理责任和复核证据，所有库存变化由原业务入口完成。"""
from contextvars import ContextVar
from decimal import Decimal as D

# Bound by the verified ticket only, never by a request field.
_scheduled = ContextVar("scheduled_alert_scan", default=None)

from sqlalchemy import func, select

from factoryflow.approvals import digest_scope
from factoryflow.audit.service import record_audit
from factoryflow.domain.alerts import Alert, Event, Rule
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Warehouse
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import AppPrincipal as Person
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import DataScope
from factoryflow.services import production_service, risk_facts, task_roster
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

READ = ("alert.read",)
MANAGE = (*READ, "alert.configure")
SCAN = (*READ, "alert.scan")
HANDLE = (*READ, "alert.handle")
ACCESS = {"publish": MANAGE, "preview": MANAGE, "scan": SCAN, "assign": MANAGE,
          "handle": HANDLE, "verify": HANDLE}
AUDIT = "alert.recorded"


def required(data):
    kinds = {data["kind"], *data.get("topics", [])}
    return {*ACCESS.get(data["action"], READ), *(p for kind in kinds for p in risk_facts.CATALOG[kind][0])}


def _people(wh, owner, permissions):
    return task_roster._allowed({wh}, {owner}, permissions)


def _access(db, context, data):
    permit = _scheduled.get()
    if context and permit and permit[0] is context and data == permit[1] and data["action"] == "scan":
        from factoryflow.services.duty import gate
        from factoryflow.services.locked_access import require_current
        gate(context,4)
        rights = required(data) | {"schedule.run"}
        context.require_permissions(rights)
        require_current(db, context, rights, data["warehouse_id"], data["owner_id"])
        return context.principal.principal_id, None
    if not context or context.delegation or context.principal.principal_type.value != "user":
        raise PermissionDenied("预警仅限岗位人员本人。")
    wh, owner = data["warehouse_id"], data["owner_id"]
    scope = DataScope.from_context(context)
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    actor = context.principal.principal_id
    permissions = required(data)
    if not permissions <= set(context.permissions):
        raise PermissionDenied("请核实预警和来源业务授权。")
    person = db.scalar(_people(wh, owner, permissions).where(Person.code == actor))
    if person is None or not db.get(Warehouse, wh) or not db.get(Owner, owner):
        raise ScopeViolation("当前账号、仓库或货主无效。")
    return actor, person


def _target(db, data, key):
    q = _people(data["warehouse_id"], data["owner_id"], {*HANDLE, *risk_facts.CATALOG[data["kind"]][0]})
    code = db.execute(q.where(Person.id == key)).one_or_none()
    if not code:
        raise ConflictError("责任人失效或无处理权限，请另选同范围岗位人员。")
    return code.code


def _threshold(kind, value):
    unit = risk_facts.CATALOG[kind][2]
    if kind in risk_facts.PRODUCT:
        if value <= 0:
            raise ValidationError("库存上下限必须为正数。")
    elif value != int(value) or value > 87600 or (unit == "固定" and value) or (
            unit == "%" and not 0 < value <= 100):
        raise ValidationError("时间请输入 0 至 87600 的整数，比例为 1 至 100，固定条件填零。")
    return value.quantize(D("0.0001"))


def _event(db, rule, actor, action, evidence, note="", case=None):
    db.flush()
    db.add(Event(rule_id=rule.id, alert_id=case.id if case else None, action=action, actor=actor,
                 note=note, evidence=evidence))
    record_audit(db, action=AUDIT, actor_type="service" if _scheduled.get() else "user", actor_id=actor, entity_type="alert_rule",
                 entity_id=rule.id, metadata={"kind": rule.kind, "version": rule.version,
                 "warehouse_id": rule.warehouse_id, "owner_id": rule.owner_id, "operation": action,
                 "alert_id": case.id if case else None, "digest": digest_scope(evidence)})


def _record(db, rule):
    if not rule:
        return None
    return dict(enabled=rule.enabled, version=rule.version, threshold=str(rule.threshold),
                severity=rule.severity, recipient=rule.recipient, recipient_code=db.get(Person, rule.recipient).code)


def _impact(db, rule, actor, data, hits, threshold):
    count = db.scalar(select(func.count(Alert.id)).where(
        Alert.rule_id == rule.id, Alert.state != "resolved")) if rule else 0
    proposed = dict(recipient=data["recipient"], recipient_code=_target(db, data, data["recipient"]),
                    threshold=str(threshold), severity=data["severity"], enabled=data["enabled"])
    if count and (not data["enabled"] or rule.threshold != threshold):
        raise ConflictError("仍有未解除风险，不可更改阈值或停用。请先核清。")
    if data["version"] != (rule.version if rule else 0):
        raise ConflictError("规则版本已变化，请刷新。")
    summary = dict(current=_record(db, rule), proposed=proposed, active=count, matches=len(hits),
                   kind=data["kind"], warehouse_id=data["warehouse_id"], owner_id=data["owner_id"],
                   product_id=data.get("product_id"), actor=actor, observations=digest_scope(hits))
    return dict(summary, digest=digest_scope(summary))


def _publish(db, rule, actor, data, preview, threshold):
    if data["digest"] != preview["digest"]:
        raise ConflictError("影响、人员或规则已变化，请重新预览。")
    if rule is None:
        rule = Rule(warehouse_id=data["warehouse_id"], owner_id=data["owner_id"],
                    product_id=data.get("product_id"), kind=data["kind"], version=0)
        db.add(rule)
    rule.version += 1
    rule.threshold, rule.recipient = threshold, data["recipient"]
    rule.enabled, rule.severity = data["enabled"], data["severity"]
    _event(db, rule, actor, "publish", preview, data["note"].strip())
    return {"version": rule.version}


def _scan(db, rule, actor, hits, now, recipient):
    existing = {a.source: a for a in db.scalars(select(Alert).where(
        Alert.rule_id == rule.id, Alert.state != "resolved"))}
    created = 0
    for key, hit in hits.items():
        case = existing.get(key)
        if case:
            case.checked_at = now
            if hit == case.evidence:
                continue
            case.version += 1
            case.evidence = hit
            case.state = "open"
            _event(db, rule, actor, "changed", hit, case=case)
        else:
            case = Alert(rule_id=rule.id, source=key, evidence=hit, assignee=rule.recipient,
                         state="open", version=1, detected_at=now, checked_at=now)
            db.add(case)
            _event(db, rule, actor, "detect", dict(hit, recipient=recipient,
                   severity=rule.severity, threshold=str(rule.threshold), rule_version=rule.version), case=case)
            created += 1
    result = {"matches": len(hits), "created": created, "version": rule.version}
    _event(db, rule, actor, "scan", result)
    return result


def _act(db, rule, actor, person, case, data, now, hits):
    action = data["action"]
    if case.state == "resolved" or case.version != data["version"]:
        raise ConflictError("预警已解除或版本变化，请刷新。")
    evidence = {"prior": case.state, "version": case.version, "source": case.source}
    if action == "assign":
        evidence["recipient"] = _target(db, data, data["recipient"])
        case.assignee = data["recipient"]
        case.state = "open"
    elif action == "handle":
        if person != case.assignee:
            raise PermissionDenied("仅当前责任人能登记处理结果。")
        if case.state != "open":
            raise ConflictError("已登记，请复查来源业务。")
        case.state = "handled"
    elif action == "verify":
        if case.state != "handled" or case.source in hits:
            raise ConflictError("请先登记处理结果并核实风险已消除。")
        case.checked_at = case.resolved_at = now
        case.state = "resolved"
        evidence.update(rule_version=rule.version, threshold=str(rule.threshold), matched=False,
                        checked_at=now.isoformat(), observations=digest_scope(hits))
    else:
        raise ValidationError("未识别处理方式。")
    case.version += 1
    _event(db, rule, actor, action, evidence, data["note"].strip(), case)
    return {"state": case.state, "version": case.version}


def _page(db, stmt, data, render):
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.execute(stmt.limit(data.get("limit", 25)).offset(data.get("offset", 0)))
    return {"rows": [render(row) for row in rows], "total": total}


def _inbox(db, rule, data, person):
    if not rule:
        return {"rule": None, "rows": [], "total": 0}
    stmt = (select(Alert, Person.code).join(Person, Person.id == Alert.assignee)
            .where(Alert.rule_id == rule.id).order_by(Alert.detected_at, Alert.id))
    if data.get("alert_id"):
        stmt = stmt.where(Alert.id == data["alert_id"])
    if data.get("mine"):
        stmt = stmt.where(Alert.assignee == person)
    stmt = stmt.where(Alert.state == "resolved" if data.get("resolved") else Alert.state != "resolved")
    def render(row):
        a, code = row
        return dict(id=a.id, version=a.version, state=a.state, detected_at=a.detected_at.isoformat(),
                    checked_at=a.checked_at.isoformat(), mine=a.assignee == person, assignee=code,
                    resolved_at=a.resolved_at.isoformat() if a.resolved_at else None, **a.evidence)
    return dict(_page(db, stmt, data, render), rule=_record(db, rule))


def execute(db, context, data):
    wh, owner, kind, action = (data[k] for k in ("warehouse_id", "owner_id", "kind", "action"))
    product = data.get("product_id")
    if action in ACCESS:
        acquire_admin_lock(db)
    if action in ACCESS or action == "live":
        acquire_scope_lock(db, wh)
        db.expire_all()
    actor, person = _access(db, context, data)
    if action == "queue":
        stmt = (select(Alert, Rule, Person.code).join(Rule, Rule.id == Alert.rule_id)
                .join(Person, Person.id == Alert.assignee).where(Rule.kind.in_([kind, *data.get("topics", [])]), Rule.warehouse_id == wh,
                    Rule.owner_id == owner, Alert.state != "resolved")
                .order_by((Rule.severity == "high").desc(), Alert.detected_at, Alert.id))
        if data.get("mine"):
            stmt = stmt.where(Alert.assignee == person)
        return _page(db, stmt, data, lambda r: dict(id=r.Alert.id, kind=r.Rule.kind, product_id=r.Rule.product_id,
            version=r.Alert.version, assignee=r.code, state=r.Alert.state, severity=r.Rule.severity,
            mine=r.Alert.assignee == person, detected_at=r.Alert.detected_at.isoformat(),
            checked_at=r.Alert.checked_at.isoformat(), **r.Alert.evidence))
    if action == "people":
        q = _people(wh, owner, {*HANDLE, *risk_facts.CATALOG[kind][0]})
        if term := data.get("search", "").strip():
            q = q.where(Person.code.icontains(term, autoescape=True)
                        | Person.display_name.icontains(term, autoescape=True))
        return _page(db, q.order_by(Person.code), data, lambda r: dict(id=r.id, code=r.code, name=r.display_name))
    if (kind in risk_facts.PRODUCT) != bool(product):
        raise ValidationError("数量规则必须限定单物料，其他规则按仓库和货主生效。")
    if product:
        production_service.product_for(db, owner, product, active=False)
    rule = db.scalar(select(Rule).where(Rule.warehouse_id == wh, Rule.owner_id == owner,
                                       Rule.kind == kind, Rule.product_id == product))
    if action == "inbox":
        return dict(_inbox(db, rule, data, person), owner_code=db.get(Owner, owner).code,
                    sku=production_service.product_for(db, owner, product, active=False).sku if product else None)
    if "note" in data and not data["note"].strip():
        raise ValidationError("请输入处理依据。")
    now = db.scalar(select(func.clock_timestamp()))
    if action in ("preview", "publish", "live"):
        threshold = _threshold(kind, D(data["threshold"]))
        hits = {r["source"]: r for r in risk_facts.evaluate(db, wh, owner, kind, threshold, product, now)}
        if action == "live":
            start = data.get("offset", 0)
            return dict(total=len(hits), rows=[hits[k] for k in sorted(hits)][start:start + data.get("limit", 25)],
                        as_of=now.isoformat())
        preview = _impact(db, rule, actor, data, hits, threshold)
        if action == "preview":
            return preview
        return _publish(db, rule, actor, data, preview, threshold)
    if not rule:
        raise ScopeViolation("请先选择已发布规则。")
    if action == "scan":
        if not rule.enabled or rule.version != data["version"]:
            raise ConflictError("规则已停用或版本变化。")
        recipient = _target(db, data, rule.recipient)
        hits = {r["source"]: r for r in risk_facts.evaluate(db, wh, owner, kind, rule.threshold, product, now)}
        return _scan(db, rule, actor, hits, now, recipient)
    case = db.scalar(select(Alert).where(Alert.rule_id == rule.id, Alert.id == data["alert_id"]))
    if not case:
        raise ScopeViolation("未找到本范围内的预警。")
    if action == "history":
        stmt = select(Event).where(Event.alert_id == case.id).order_by(Event.id)
        return _page(db, stmt, data, lambda r: dict(action=r.Event.action, at=r.Event.at.isoformat(),
                     actor=r.Event.actor, note=r.Event.note, evidence=r.Event.evidence))
    hits = None
    if action == "verify":
        risk_facts.confirm_visibility(db, rule, case)
        hits = {r["source"]: r for r in risk_facts.evaluate(db, wh, owner, kind, rule.threshold, product, now)}
    return _act(db, rule, actor, person, case, data, now, hits)
