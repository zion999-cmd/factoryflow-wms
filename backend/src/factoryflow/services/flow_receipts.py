"""收货份额的后续责任。沿用收货、检验、上架、越库与异常的原事务。"""

from sqlalchemy import select
from factoryflow.domain.flows import FlowRun, FlowRevision, FlowEvent
from factoryflow.domain.inbound import PutawayDemand
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import InventoryIdentity, Warehouse
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import authorize_putaway_demand_rows
from factoryflow.services import (
    flow_runtime as rt,
    flow_graph,
    flow_rules,
    document_review_service,
)
from factoryflow.services.locked_access import require_current


def _get(db, row):
    return db.scalar(
        select(FlowRun)
        .filter_by(demand_id=row.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _nodes(db, run):
    return {n["id"]: n for n in db.get(FlowRevision, run.revision_id).graph["nodes"]}


def _target(db, run):
    return _nodes(db, run)[run.path[run.position]].get("target")


def _step(db, run, actor, action, **detail):
    rt._event(db, run, actor, action, **detail)
    run.position += 1
    rt._advance(db, run, _nodes(db, run), actor)
    db.flush()


def bind(db, receipt, pieces, actor):
    rev = flow_rules.latest(db, "receipt", published=True)
    if not rev:
        return
    for row in pieces:
        identity = db.get(InventoryIdentity, row.identity_id)
        if (
            identity.owner_id != receipt.owner_id
            or row.warehouse_id != receipt.warehouse_id
        ):
            raise ConflictError("原收货与上架实物范围不一致。")
        facts = dict(
            rt.material(db, [(row.identity_id, row.qty)]),
            warehouse=db.get(Warehouse, row.warehouse_id).code,
            owner=db.get(Owner, receipt.owner_id).code,
            quality=identity.quality_status,
            identity=row.identity_id,
            receipt=receipt.id,
            received_by=actor,
        )
        path = flow_graph.route("receipt", rev.graph, facts)
        run = FlowRun(
            demand_id=row.id,
            revision_id=rev.id,
            warehouse_id=row.warehouse_id,
            owner_id=receipt.owner_id,
            facts=facts,
            path=path,
            position=0,
            version=1,
            state="pending",
        )
        nodes = {n["id"]: n for n in rev.graph["nodes"]}
        for key in path:
            if nodes[key]["kind"] == "manual":
                rt._schedule(db, run, rev, nodes, [key], set(), set())
        db.add(run)
        db.flush()
        rt._advance(db, run, nodes, actor)
        db.flush()


def split(db, row, other, actor):
    run = _get(db, row)
    if not run:
        return
    if (
        run.state not in ("pending", "waiting", "done")
        or _target(db, run) == "investigated"
    ):
        raise ConflictError("请先完成收货核实和相关异常处理。")
    rt._event(
        db,
        run,
        actor,
        "split",
        keep=str(row.qty),
        remaining=other.id,
        qty=str(other.qty),
    )
    # Original conditions and any signed steps apply to the received piece as a whole.
    child = FlowRun(
        demand_id=other.id,
        revision_id=run.revision_id,
        warehouse_id=run.warehouse_id,
        owner_id=run.owner_id,
        facts=dict(run.facts, origin=run.id, through=run.version),
        path=run.path,
        position=run.position,
        version=1,
        state=run.state,
        since=run.since,
    )
    db.add(child)
    db.flush()
    rt._event(
        db,
        child,
        actor,
        "inherited",
        parent=run.id,
        through=run.version,
        qty=str(other.qty),
    )
    db.flush()


def quality(db, row, actor, original, command):
    run = _get(db, row)
    if not run:
        return
    current = db.get(InventoryIdentity, row.identity_id).quality_status
    evidence = dict(
        previous=original,
        identity=row.identity_id,
        quality=current,
        command=command,
        qty=str(row.qty),
    )
    if current == "AVAILABLE" and run.state == "pending":
        raise ConflictError("请先由指定岗位核实收货份额，再办理放行。")
    if (
        current == "AVAILABLE"
        and run.state == "waiting"
        and _target(db, run) == "inspected"
    ):
        _step(db, run, actor, "released", **evidence)
    else:
        rt._event(db, run, actor, "quality", **evidence)
        db.flush()


def ready(db, row, run):
    return run.state == "done" or (
        run.state == "waiting"
        and _target(db, run) == "stored"
        and db.get(InventoryIdentity, row.identity_id).quality_status == "AVAILABLE"
    )


def check_work(db, demands):
    rows = {row.id: row for row in demands}
    for run in db.scalars(
        select(FlowRun)
        .where(FlowRun.demand_id.in_(rows))
        .order_by(FlowRun.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ):
        if not ready(db, rows[run.demand_id], run):
            raise ConflictError("请先完成收货流程规定的岗位核实、检验放行或异常处置。")


def stored(db, row, actor, line):
    run = _get(db, row)
    if not run or run.state == "done":
        return
    if not ready(db, row, run):
        raise ConflictError("收货后续作业未满足上架条件。")
    _step(
        db,
        run,
        actor,
        "stored",
        task_line=line.id,
        qty=str(row.qty),
        identity=row.identity_id,
    )


def routed(db, row, actor, allocation):
    run = _get(db, row)
    if not run or _target(db, run) != "stored":
        return
    if row.state == "done" and allocation.shipped_qty == row.qty:
        _step(
            db,
            run,
            actor,
            "shipped",
            allocation=allocation.id,
            qty=str(allocation.shipped_qty),
        )
        return
    if row.state == "done":
        run.state = "crossdocked"
    elif run.state == "crossdocked":
        run.state = "waiting"
    rt._event(
        db,
        run,
        actor,
        "crossdock",
        allocation=allocation.id,
        qty=str(allocation.picked_qty),
        state=row.state,
    )
    db.flush()


def _verified(db, scope, body):
    from factoryflow.services.query_service import _visible_demands

    row = db.scalar(
        _visible_demands(scope)
        .where(
            PutawayDemand.id == body["demand_id"],
            PutawayDemand.warehouse_id == body["warehouse_id"],
        )
        .with_for_update(of=PutawayDemand)
    )
    if (
        not row
        or db.get(InventoryIdentity, row.identity_id).owner_id != body["owner_id"]
    ):
        raise ScopeViolation("请核实收货范围。")
    authorize_putaway_demand_rows(db, scope, [row])
    run = _get(db, row)
    if (
        not run
        or run.owner_id != body["owner_id"]
        or run.warehouse_id != body["warehouse_id"]
        or row.state != "pending"
        or run.version != body["flow_version"]
    ):
        raise ConflictError("收货份额或流程已变化，请刷新。")
    return row, run


def handover(db, scope, ctx, body):
    wh, owner = body["warehouse_id"], body["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    document_review_service._lock(db, wh)
    require_current(db, ctx, {"inbound.read", "approval.decide"}, wh, owner)
    row, run = _verified(db, scope, body)
    actor = ctx.principal.principal_id
    key = run.path[run.position]
    node = _nodes(db, run)[key]
    if run.state != "pending" or node["kind"] != "manual":
        raise ConflictError("不在人工核实步骤。")
    if not body["note"].strip():
        raise ValidationError("请填写核实依据。")
    done = {
        e.detail["seat"]: e.actor
        for e in rt._history(db, run)
        if e.node == key and e.action == "agree"
    }
    if actor == run.facts["received_by"] or actor in done.values():
        raise PermissionDenied("须由独立岗位本人核实。")

    rev = db.get(FlowRevision, run.revision_id)
    excluded = rt._excluded(db, run)
    for i, person in done.items():
        if person not in rt._eligible(
            db, run, "receipt", node["seats"][i], excluded, alternate=True
        ):
            raise ConflictError("前序核实人资格变化，请恢复有效岗位后再核实。")
    matches = [
        i
        for i, seat in enumerate(node["seats"])
        if i not in done
        and actor
        in rt._eligible(
            db, run, "receipt", seat, excluded, alternate=rt.overdue(run, node)
        )
    ]
    if not matches:
        raise PermissionDenied("请由已配置岗位处理。")
    for i in matches:
        try:
            rt._schedule(
                db,
                run,
                rev,
                {key: node},
                [key],
                set(done.values()) | {actor},
                {(key, j) for j in set(done) | {i}},
            )
        except ConflictError:
            continue
        break
    else:
        raise ConflictError("剩余岗位无法独立核实，请先核实人员与范围。")
    if actor not in rt._eligible(db, run, "receipt", node["seats"][i], excluded):
        rt._event(db, run, actor, "takeover", seat=i, note=body["note"])
    rt._event(db, run, actor, "agree", seat=i, note=body["note"])
    if node["join"] == "any" or len(done) + 1 == len(node["seats"]):
        run.position += 1
        rt._advance(db, run, _nodes(db, run), actor)
    db.flush()
    return dict(
        action="handover",
        id=row.id,
        state=run.state,
        version=run.version,
        warehouse_id=wh,
        owner_id=owner,
    )


def report(db, scope, body, actor, case):
    row, run = _verified(db, scope, body)
    if (
        run.state != "waiting"
        or _target(db, run) != "investigated"
        or (row.location_id, row.identity_id, row.qty)
        != (case.location_id, case.identity_id, case.qty)
        or any(e.action == "incident" for e in rt._history(db, run))
    ):
        raise ConflictError("请核实待处理份额的实物、数量和原案。")
    rt._event(db, run, actor, "incident", case=case.id)
    db.flush()


def closed(db, case, actor, previous):
    from factoryflow.domain.incident import IncidentRepack

    run = db.scalar(
        select(FlowRun)
        .join(FlowEvent)
        .where(
            FlowRun.warehouse_id == case.warehouse_id,
            FlowRun.owner_id == case.owner_id,
            FlowRun.state == "waiting",
            FlowEvent.action == "incident",
            FlowEvent.detail["case"].as_integer() == case.id,
        )
        .with_for_update(of=FlowRun)
    )
    if not run:
        return
    row = db.get(PutawayDemand, run.demand_id)
    if (
        row.state != "pending"
        or row.qty != case.qty
        or row.identity_id != case.identity_id
        or _target(db, run) != "investigated"
    ):
        raise ConflictError("原收货份额发生变化，无法证明异常处置。")
    if previous == "disposed":
        row.state = "cancelled"
    elif previous == "repacked":
        row.identity_id = db.get(IncidentRepack, case.id).identity_id
        row.hu_id = db.get(InventoryIdentity, row.identity_id).hu_id
    _step(db, run, actor, "closed", case=case.id, result=previous)


def attach(db, rows):
    by_id = {r["id"]: r for r in rows}
    if not by_id:
        return
    for run in db.scalars(select(FlowRun).where(FlowRun.demand_id.in_(by_id))):
        row = by_id[run.demand_id]
        if (run.warehouse_id, run.owner_id) != (row["warehouse_id"], row["owner_id"]):
            raise ScopeViolation()
        row["flow"] = rt.progress(db, run)
        row["flow"]["ready"] = ready(db, db.get(PutawayDemand, run.demand_id), run)
