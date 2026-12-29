"""原业务申请上的流程参与记录。只在原决定事务中推进或拒绝，不单独签发批准。"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext

from sqlalchemy import select
from factoryflow.audit.security import audit_business
from factoryflow.domain.counting import CountResult, CountVariance
from factoryflow.domain.flows import FlowRevision, FlowRun, FlowEvent
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import InventoryIdentity, Product, Warehouse
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import principal_permissions, principal_scopes
from factoryflow.security import PermissionDenied
from factoryflow.services import flow_graph as graph, flow_rules
from factoryflow.services.document_review_service import ensure_distinct


def _single(values):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else None


def material(db, lines):
    # A mixed-unit or mixed-category batch has no single quantity or category.
    ids = {identity for identity, _ in lines}
    products = {
        item.id: (item.uom, product)
        for item, product in db.execute(
            select(InventoryIdentity, Product)
            .join_from(
                InventoryIdentity, Product, Product.id == InventoryIdentity.product_id
            )
            .where(InventoryIdentity.id.in_(ids))
        )
    }
    if set(products) != ids or not ids:
        raise ConflictError("无法核实流程所需的库存身份。")
    unit = _single(uom for uom, _ in products.values())
    category = _single(p.category for _, p in products.values())
    with localcontext() as ctx:
        ctx.prec = 50
        total = sum(qty for _, qty in lines)
        weights = [(products[key][1].unit_net_weight_kg, qty) for key, qty in lines]
        kg = (
            sum(w * q for w, q in weights)
            if all(w is not None for w, _ in weights)
            else None
        )
    return dict(
        unit=unit,
        qty=format(total, "f") if unit else None,
        category=category,
        weight_kg=format(kg, "f") if kg is not None else None,
    )


def _subject(db, row, topic):
    if topic == "access":
        return dict(change=row.scope["change"]["action"])
    facts = dict(
        warehouse=db.get(Warehouse, row.warehouse_id).code
        if row.warehouse_id
        else None,
        owner=db.get(Owner, row.owner_id).code if row.owner_id else None,
    )
    if topic == "adjust":
        v = db.get(CountVariance, row.scope["variance_id"])
        if not v or str(v.delta) != row.scope.get("delta"):
            raise ConflictError("盘点差异已改变，请重新核实。")
        facts.update(
            material(db, [(v.identity_id, abs(v.delta))]),
            variance="gain" if v.delta > 0 else "loss",
            state=v.state,
        )
    elif topic == "strategy":
        facts.update(risk="high", policy=row.scope["action"])
    elif topic == "scrap":
        items = (row.subject_facts or {}).get("lines", [])
        facts.update(
            material(
                db, [(item["identity_id"], Decimal(item["qty"])) for item in items]
            ),
            risk="high",
        )
    else:
        facts.update(risk="high")
    return facts


def _excluded(db, row):
    if isinstance(row, FlowRun):
        return {row.facts["received_by"]}
    excluded = {row.requested_by, row.requester_delegator, row.approved_for}
    if row.capability_id == "IAM-REVIEW":
        for person in row.scope["people"]:
            excluded.update((person["code"], person["delegator"]))
    elif row.capability_id == "CAP-CNT-009":
        v = db.get(CountVariance, row.scope["variance_id"])
        excluded.update(
            (v.reviewed_by, db.get(CountResult, v.count_result_id).counted_by)
        )
    return excluded


def overdue(run, n):
    return datetime.now(timezone.utc) >= run.since + timedelta(minutes=n["minutes"])


def _eligible(db, row, topic, seat, excluded, *, alternate=False):
    stmt = flow_rules.people(topic, seat["role_id"])
    if "person_id" in seat:
        from factoryflow.identity import AppPrincipal

        people = {seat["person_id"]}
        if alternate and seat.get("backup_id"):
            people.add(seat["backup_id"])
        stmt = stmt.where(AppPrincipal.id.in_(people))
    for person in db.scalars(stmt):
        if person.code in excluded:
            continue
        if topic != "access" and "*.global" not in principal_permissions(db, person):
            wh, owners = principal_scopes(db, person)
            warehouses = (
                {row.warehouse_id}
                if isinstance(row, FlowRun)
                else set(row.warehouse_ids or [])
            )
            required_owners = (
                {row.owner_id} if isinstance(row, FlowRun) else set(row.owner_ids or [])
            )
            if not (warehouses <= wh and required_owners <= owners):
                continue
        yield person.code


def _schedule(db, row, rev, nodes, path, used, done):
    choices = []
    blocked = _excluded(db, row) | used
    for key in path:
        n = nodes[key]
        if n["kind"] not in ("manual", "approval"):
            continue
        duties = [
            set(_eligible(db, row, rev.topic, s, blocked, alternate=True))
            for i, s in enumerate(n["seats"])
            if (key, i) not in done
        ]
        if n["join"] == "any":
            if len(duties) == len(n["seats"]):
                choices.append(set().union(*duties))
        else:
            choices.extend(duties)
    ensure_distinct(choices)


def _event(db, run, actor, action, **detail):
    key = run.path[run.position]
    run.version += 1
    db.add(
        FlowEvent(
            run_id=run.id,
            seq=run.version,
            node=key,
            actor=actor,
            action=action,
            detail=detail,
        )
    )
    audit_business(
        db,
        action="flow." + action,
        entity="flow_run",
        entity_id=str(run.id),
        actor=actor,
        metadata=dict(seq=run.version, node=key, revision=run.revision_id),
    )


def _advance(db, run, nodes, actor):
    run.since = datetime.now(timezone.utc)
    while True:
        n = nodes[run.path[run.position]]
        if n["kind"] in {"approval", "manual", "wait", "end"}:
            run.state = {
                "end": "done",
                "approval": "pending",
                "manual": "pending",
                "wait": "waiting",
            }.get(n["kind"], "action")
            _event(db, run, actor, "arrived", title=n["title"])
            return
        action = n["kind"]
        if run.demand_id is not None and action in {"execute", "suggest"}:
            # A job request alone is never proof of the field action.
            action = "requested"
        _event(db, run, actor, action, title=n["title"])
        run.position += 1


def bind(db, row):
    topic = graph.BY_CAP.get(row.capability_id)
    if not topic or topic == "receipt":
        return
    rev = flow_rules.latest(db, topic, published=True)
    if topic == "strategy" and (not rev or rev.version != row.scope.get("rule_version")):
        raise ConflictError("仓储策略审批流程已变化，请重新预览。")
    if not rev:
        return
    facts = _subject(db, row, topic)
    path = graph.route(topic, rev.graph, facts)
    nodes = {n["id"]: n for n in rev.graph["nodes"]}
    _schedule(db, row, rev, nodes, path, set(), set())
    run = FlowRun(
        revision_id=rev.id,
        approval_id=row.id,
        warehouse_id=row.warehouse_id,
        owner_id=row.owner_id,
        facts=dict(facts, subject=row.scope_digest),
        path=path,
        position=0,
        version=1,
        state="pending",
    )
    db.add(run)
    db.flush()
    _advance(db, run, nodes, row.requested_by)
    db.flush()


def _get(db, row, lock=False):
    if row.capability_id not in graph.BY_CAP:
        return None
    q = select(FlowRun).where(FlowRun.approval_id == row.id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return db.scalar(q)


def _history(db, run):
    return db.scalars(
        select(FlowEvent).filter_by(run_id=run.id).order_by(FlowEvent.seq)
    ).all()


def _check_votes(db, row, rev, nodes, history, excluded):
    for event in history:
        s = nodes[event.node]["seats"][event.detail["seat"]]
        if event.actor not in _eligible(
            db, row, rev.topic, s, excluded, alternate=True
        ):
            raise ConflictError("前序人员已不再具备资格，请撤销并按当前岗位重新申请。")


def participate(
    db, row, actor, approve, note, *, version=None, send_back=False, seat_index=None
):
    run = _get(db, row, lock=True)
    if not run:
        if version is not None or send_back or seat_index is not None:
            raise ConflictError("当前申请未绑定此流程。")
        return True
    if (
        run.version != version
        or run.state != "pending"
        or run.facts["subject"] != row.scope_digest
    ):
        raise ConflictError("请重新读取当前步骤与版本。")
    if not note or not note.strip() or len(note) > 200 or (send_back and approve):
        raise ValidationError("请明确处理意见及结果，意见限 200 字。")
    rev = db.get(FlowRevision, run.revision_id)
    nodes = {n["id"]: n for n in rev.graph["nodes"]}
    key = run.path[run.position]
    n = nodes[key]
    history = [e for e in _history(db, run) if e.action == "agree"]
    used = {e.actor for e in history}
    done = {(e.node, e.detail["seat"]) for e in history}
    excluded = _excluded(db, row)
    if actor in used | excluded:
        raise PermissionDenied("请由独立的其他人员处理。")
    matches = [
        i
        for i, s in enumerate(n["seats"])
        if (key, i) not in done
        and (seat_index is None or i == seat_index)
        and actor
        in _eligible(db, row, rev.topic, s, excluded, alternate=overdue(run, n))
    ]
    if not matches:
        raise PermissionDenied("当前节点不能由此人处理，请核对岗位、范围或指定人员。")

    def takeover(index):
        if actor not in _eligible(db, row, rev.topic, n["seats"][index], excluded):
            _event(db, run, actor, "takeover", seat=index, note=note)

    if not approve:
        takeover(matches[0])
        run.state = "returned" if send_back else "rejected"
        _event(db, run, actor, run.state, note=note, seat=matches[0])
        return True
    _check_votes(db, row, rev, nodes, history, excluded)
    for i in matches:
        try:
            _schedule(db, row, rev, nodes, run.path, used | {actor}, done | {(key, i)})
        except ConflictError:
            continue
        break
    else:
        raise ConflictError("剩余岗位无法独立处理，请调整人员或由其他合格人员先处理。")
    takeover(i)
    _event(db, run, actor, "agree", seat=i, note=note)
    if n["join"] == "any" or len([k for k, _ in done if k == key]) + 1 == len(
        n["seats"]
    ):
        run.position += 1
        _advance(db, run, nodes, actor)
    db.flush()
    return run.state == "waiting"


def finish(db, row, actor, *, revoked=False):
    run = _get(db, row, lock=True)
    if not run:
        return
    if revoked:
        run.state = "revoked"
        _event(db, run, actor, "revoked")
    else:
        if run.state != "waiting" or run.facts["subject"] != row.scope_digest:
            raise ConflictError("流程未完成规定签核。")
        rev = db.get(FlowRevision, run.revision_id)
        _check_votes(
            db,
            row,
            rev,
            {n["id"]: n for n in rev.graph["nodes"]},
            [e for e in _history(db, run) if e.action == "agree"],
            _excluded(db, row),
        )
        _event(db, run, actor, "consumed")
        run.position += 1
        _advance(db, run, {n["id"]: n for n in rev.graph["nodes"]}, actor)
        if run.state != "done":
            raise ConflictError("流程没有正确结束。")
    db.flush()


def describe(db, row):
    run = _get(db, row)
    if not run:
        return None
    return progress(
        db,
        run,
        row.status in ("requested", "approved")
        and row.expires_at is not None
        and row.expires_at <= datetime.now(timezone.utc),
    )


def summaries(db, rows):
    if not rows:
        return
    sources = {row.id: info for row, info in rows}
    pages = db.execute(
        select(FlowRun, FlowRevision)
        .join(FlowRevision)
        .where(FlowRun.approval_id.in_(sources))
    ).all()
    if not pages:
        return
    events = {r.id: [] for r, _ in pages}
    for e in db.scalars(
        select(FlowEvent).where(FlowEvent.run_id.in_(events)).order_by(FlowEvent.seq)
    ):
        events[e.run_id].append(e)
    for run, rev in pages:
        info = sources[run.approval_id]
        detail = progress(
            db, run, info["status"] == "expired", history=events[run.id], rev=rev
        )
        info["flow_step"] = {
            k: detail[k] for k in ("title", "overdue", "state", "pending", "revision")
        }


def progress(db, run, expired=False, *, history=None, rev=None):
    rev = rev or db.get(FlowRevision, run.revision_id)
    nodes = {n["id"]: n for n in rev.graph["nodes"]}
    key = run.path[run.position]
    n = nodes[key]
    if history is None:
        history = _history(db, run)
    done = {e.detail["seat"] for e in history if e.node == key and e.action == "agree"}
    labels = rev.basis["labels"]
    due = (
        run.since + timedelta(minutes=n["minutes"])
        if n.get("minutes") and run.state == "pending"
        else None
    )
    now = datetime.now(timezone.utc)

    return dict(
        target=n.get("target") if n["kind"] == "wait" else None,
        version=run.version,
        revision=rev.version,
        title=n["title"],
        kind=n["kind"],
        state="expired" if expired else run.state,
        join=n.get("join"),
        due_at=due.isoformat() if due else None,
        overdue=bool(due and now >= due and not expired),
        pending=[
            dict(
                index=i,
                backup=labels["person:" + str(s["backup_id"])]["name"]
                if s.get("backup_id")
                else None,
                role=labels["role:" + str(s["role_id"])]["name"],
                person=labels["person:" + str(s["person_id"])]["name"]
                if s.get("person_id")
                else None,
            )
            for i, s in enumerate(n.get("seats", []))
            if i not in done and run.state == "pending" and not expired
        ],
        history=[
            dict(
                title=nodes[e.node]["title"],
                actor=e.actor,
                action=e.action,
                at=e.created_at.isoformat(),
                note=e.detail.get("note"),
            )
            for e in history
        ],
    )
