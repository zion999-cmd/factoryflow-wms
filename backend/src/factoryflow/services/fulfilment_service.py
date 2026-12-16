"""按出库订单行核实履约，数量来自当前有效预占、暂存和发运事实。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import String, func, or_, select, tuple_

from factoryflow.audit import record_audit
from factoryflow.domain.document_review import DocumentReview
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import InventoryIdentity, Location, Product, Warehouse
from factoryflow.domain.outbound import (
    OUTBOUND_TERMINAL, FulfilmentNote, OutboundAllocation as Allocation,
    OutboundLine as Line, OutboundOrder as Order, StagingBinding,
)
from factoryflow.domain.reservation import ACTIVE_GROUP_STATES, ReservationAllocation as Piece, ReservationGroup as Group
from factoryflow.security import ScopeViolation
from factoryflow.services.outbound_service import _lock_order

REASONS = ("customer", "material", "quality", "transport", "operations", "other", "resolved")
ZERO = Decimal(0)


def _time(value):
    return value.isoformat() if value else None


def _event(row):
    return dict(reason=row.reason, note=row.note, actor=row.actor,
                revision=row.revision, at=_time(row.created_at))


def follow_up(session, scope, actor, payload, *, actor_type):
    order = session.get(Order, payload["order_id"])
    if not order:
        raise ScopeViolation("订单不可见。")
    from factoryflow.services.document_review_service import _author
    from factoryflow.services.locks import acquire_admin_lock

    scope.assert_warehouse(order.warehouse_id)
    scope.assert_owner(order.owner_id)
    acquire_admin_lock(session)
    _lock_order(session, order, scope)
    _author(session, actor, "outbound.write", order.warehouse_id, order.owner_id)
    if order.state in OUTBOUND_TERMINAL or not any(line.qty > line.shipped_qty for line in order.lines):
        raise ConflictError("该订单已结束或没有未发数量。")
    previous = session.scalar(select(FulfilmentNote).where(
        FulfilmentNote.order_id == order.id).order_by(FulfilmentNote.revision.desc()).limit(1))
    version = previous.revision if previous else 0
    if version != payload["revision"]:
        raise ConflictError("已有人更新跟进记录，请刷新后复核。")
    if payload["reason"] == "resolved" and (not previous or previous.reason == "resolved"):
        raise ConflictError("没有待解除的原因。")
    note = payload["note"].strip()
    if not note or payload["reason"] not in REASONS:
        raise ValidationError("请选择原因并填写核实依据。")
    row = FulfilmentNote(order_id=order.id, revision=version + 1, reason=payload["reason"],
                         actor=actor, note=note)
    session.add(row)
    session.flush()
    record_audit(session, action="outbound.follow_up", entity_type="outbound_order", entity_id=order.id,
                 actor_id=actor, actor_type=actor_type, metadata={"order_no": order.order_no, **_event(row)})
    return dict(order_no=order.order_no, **_event(row))


def _lines(scope, payload, now):
    stmt = (select(Line, Order, Product.sku, Warehouse.code, Owner.code)
            .select_from(Line).join(Order, Order.id == Line.order_id)
            .join(Product, Product.id == Line.product_id).join(Warehouse, Warehouse.id == Order.warehouse_id)
            .join(Owner, Owner.id == Order.owner_id)
            .where(or_(Product.owner_id == Order.owner_id, Product.owner_id.is_(None))))
    if not scope.is_global:
        stmt = stmt.where(*scope.predicates(Order))
    if payload.get("warehouse_id"):
        scope.assert_warehouse(payload["warehouse_id"])
        stmt = stmt.where(Order.warehouse_id == payload["warehouse_id"])
    if payload.get("owner_id"):
        scope.assert_owner(payload["owner_id"])
        stmt = stmt.where(Order.owner_id == payload["owner_id"])
    if payload.get("order_id"):
        stmt = stmt.where(Order.id == payload["order_id"])
    if payload.get("product_id"):
        stmt = stmt.where(Line.product_id == payload["product_id"])
    if payload.get("search"):
        value = payload["search"]
        stmt = stmt.where(or_(Order.order_no.icontains(value, autoescape=True),
                              Product.sku.icontains(value, autoescape=True),
                              Order.customer_ref.icontains(value, autoescape=True)))
    bounds = {}
    for field in ("promised_from", "promised_before"):
        if field in payload:
            try:
                value = datetime.fromisoformat(payload[field])
            except ValueError as exc:
                raise ValidationError("请填写有效的承诺发运日期。") from exc
            if value.utcoffset() is None:
                raise ValidationError("请指定承诺时间的时区。")
            bounds[field] = value
    if len(bounds) == 2 and bounds["promised_from"] >= bounds["promised_before"]:
        raise ValidationError("结束时间必须晚于开始时间。")
    if "promised_from" in bounds:
        stmt = stmt.where(Order.promised_at >= bounds["promised_from"])
    if "promised_before" in bounds:
        stmt = stmt.where(Order.promised_at < bounds["promised_before"])
    if payload.get("status"):
        stmt = stmt.where(Order.state == payload["status"])
    if payload.get("priority"):
        stmt = stmt.where(Order.priority == payload["priority"])
    if payload.get("view", "open") != "all":
        stmt = stmt.where(Order.state.not_in(OUTBOUND_TERMINAL), Line.shipped_qty < Line.qty)
    if payload.get("view") == "late":
        stmt = stmt.where(Order.promised_at < now)
    if payload.get("view") == "unknown":
        stmt = stmt.where(Order.promised_at.is_(None))
    return stmt


def _claims():
    # 不从计划数反推预占。只计有原分配、归属和实物位置证据的活动切片。
    return (select(Allocation.order_line_id.label("line_id"), Group.created_at.label("started"),
                   (Piece.qty - Piece.fulfilled_qty).label("remaining"))
            .select_from(Allocation).join(Line, Line.id == Allocation.order_line_id)
            .join(Order, Order.id == Line.order_id).join(Group, Group.id == Allocation.reservation_group_id)
            .join(Piece, Piece.group_id == Group.id).join(Location, Location.id == Piece.location_id)
            .join(InventoryIdentity, InventoryIdentity.id == Piece.identity_id)
            .where(Group.source_type == "outbound_allocation", Group.source_id == Allocation.id.cast(String),
                   Group.state.in_(ACTIVE_GROUP_STATES), Piece.state == "open", Piece.qty > Piece.fulfilled_qty,
                   InventoryIdentity.owner_id == Order.owner_id, InventoryIdentity.product_id == Line.product_id,
                   Location.warehouse_id == Order.warehouse_id, InventoryIdentity.uom == Line.uom))


def _facts(scope, payload):
    """同一 SQL 快照提供总数、分页、实物占用、需求和处理轨迹，避免发运中途混读。"""
    from datetime import timedelta
    from sqlalchemy import true
    from sqlalchemy.dialects.postgresql import aggregate_order_by

    now = func.statement_timestamp()
    stmt = _lines(scope, payload, now)
    claims = _claims()
    if not scope.is_global:
        claims = claims.where(*scope.predicates(Order))
    if payload.get("held_hours") is not None:
        stmt = stmt.where(Line.id.in_(claims.where(
            Group.created_at <= now - timedelta(hours=payload["held_hours"])).with_only_columns(
                Allocation.order_line_id)))
    filtered = stmt.with_only_columns(Line.id.label("lid"), Order.id.label("oid"), Order.priority,
                                      Order.promised_at, Line.line_no).cte("filtered")
    total = select(func.count().label("total")).select_from(filtered).subquery()
    page = (select(filtered).order_by(filtered.c.priority.desc(), filtered.c.promised_at.asc().nullslast(),
                                     filtered.c.oid, filtered.c.line_no)
            .offset(payload.get("offset", 0)).limit(payload.get("limit", 25)).cte("page"))
    line_ids = select(page.c.lid)
    order_ids = select(page.c.oid)
    slices = claims.where(Line.id.in_(line_ids)).subquery()
    active = (select(slices.c.line_id, func.sum(slices.c.remaining).label("held"),
                     func.min(slices.c.started).label("since"))
              .group_by(slices.c.line_id).subquery())
    times = (select(Allocation.order_line_id.label("lid"), func.min(Group.created_at).label("first_at"),
                    func.max(Group.created_at).label("last_at"))
             .join(Group, Group.id == Allocation.reservation_group_id)
             .where(Allocation.order_line_id.in_(line_ids), Group.source_type == "outbound_allocation",
                    Group.source_id == Allocation.id.cast(String)).group_by(Allocation.order_line_id).subquery())
    packs = (select(StagingBinding.outbound_line_id.label("lid"),
                    func.sum(StagingBinding.qty - StagingBinding.shipped_qty).label("packed"))
             .where(StagingBinding.outbound_line_id.in_(line_ids), StagingBinding.packing_unit_id.is_not(None),
                    StagingBinding.state.in_(("bound", "partially_shipped")))
             .group_by(StagingBinding.outbound_line_id).subquery())
    review = (select(DocumentReview.id).where(
        DocumentReview.document_id == Order.id, DocumentReview.owner_id == Order.owner_id,
        DocumentReview.warehouse_id == Order.warehouse_id, DocumentReview.kind == "outbound",
        DocumentReview.state == "pending").correlate(Order).exists())
    note = FulfilmentNote
    event = func.jsonb_build_object("at", note.created_at, "reason", note.reason, "note", note.note,
                                    "actor", note.actor, "revision", note.revision)
    history = (select(note.order_id, func.jsonb_agg(aggregate_order_by(event, note.revision.desc())).label("events"))
               .where(note.order_id.in_(order_ids)).group_by(note.order_id).subquery())
    # 以本页业务键为边界。先按整张订单分组，避免同单多行被当成其他需求。
    keys = (Order.warehouse_id, Order.owner_id, Line.product_id, Line.uom)
    wanted = select(*keys).select_from(Line).join(Order, Order.id == Line.order_id).where(Line.id.in_(line_ids))
    query = (select(*keys, Order.id.label("oid"), func.sum(Line.qty - Line.allocated_qty).label("gap"))
             .select_from(Line).join(Order, Order.id == Line.order_id)
             .where(tuple_(*keys).in_(wanted), Order.state.not_in(OUTBOUND_TERMINAL),
                    Line.allocated_qty < Line.qty).group_by(*keys, Order.id))
    if not scope.is_global:
        query = query.where(*scope.predicates(Order))
    demand = query.cte("demand")
    other = (select(func.sum(demand.c.gap)).where(demand.c.oid != Order.id,
             demand.c.warehouse_id == Order.warehouse_id, demand.c.owner_id == Order.owner_id,
             demand.c.product_id == Line.product_id, demand.c.uom == Line.uom)
             .correlate(Order, Line).scalar_subquery())
    return (select(now, total.c.total, Line, Order, Product.sku, Warehouse.code, Owner.code,
                   active.c.held, active.c.since, times.c.first_at, times.c.last_at, packs.c.packed,
                   other, review, history.c.events)
            .select_from(total).outerjoin(page, true()).outerjoin(Line, Line.id == page.c.lid)
            .outerjoin(Order, Order.id == page.c.oid).outerjoin(Product, Product.id == Line.product_id)
            .outerjoin(Warehouse, Warehouse.id == Order.warehouse_id).outerjoin(Owner, Owner.id == Order.owner_id)
            .outerjoin(active, active.c.line_id == Line.id).outerjoin(times, times.c.lid == Line.id)
            .outerjoin(packs, packs.c.lid == Line.id).outerjoin(history, history.c.order_id == Order.id)
            .order_by(page.c.priority.desc(), page.c.promised_at.asc().nullslast(), page.c.oid, page.c.line_no)
            .execution_options(populate_existing=True))


def analyse(session, scope, payload):
    rows = []
    for (now, total, line, order, sku, warehouse, owner, held, start, first, last,
         packed, other, waiting, events) in session.execute(_facts(scope, payload)):
        if line is None:
            return {"as_of": _time(now), "total": total, "rows": []}
        held, packed, events = held or ZERO, packed or ZERO, events or []
        current = events[0] if events and events[0]["reason"] != "resolved" else None
        live = order.state not in OUTBOUND_TERMINAL and line.qty > line.shipped_qty
        anomaly = order.state in ("shipped", "closed") and line.shipped_qty + line.waived_qty < line.qty
        staged = line.picked_qty - line.shipped_qty if live or anomaly else ZERO
        missing = line.qty - line.allocated_qty if live else ZERO
        pending = line.allocated_qty - line.shipped_qty - held if live else ZERO
        if (missing < 0 or staged < 0 or pending < 0 or held < staged or packed > staged
                or (not live and not anomaly and held > 0)):
            raise ConflictError("预占、暂存和发运数量不一致，请核实出库单。")
        rows.append(dict(
            order_id=order.id, order_no=order.order_no, warehouse=warehouse, owner=owner, sku=sku,
            line_no=line.line_no, uom=line.uom, state=order.state, priority=order.priority,
            promised_at=_time(order.promised_at), overdue=(
                order.promised_at < now if live and order.promised_at else None),
            waived=str(line.waived_qty), qty=str(line.qty), shipped=str(line.shipped_qty), remaining=str(line.qty - line.shipped_qty if live else ZERO),
            unallocated=str(missing), awaiting_reservation=str(pending), reserved=str(held),
            unpicked=str(held - staged), staged=str(staged), packed=str(packed),
            first_reserved_at=_time(first), last_reserved_at=_time(last),
            held_since=_time(start), held_seconds=int((now - start).total_seconds()) if start else None,
            other_unallocated=str(other or ZERO), awaiting_approval=waiting,
            reason=current["reason"] if current and live else None, responsible=current["actor"] if current and live else None,
            revision=events[0]["revision"] if events else 0, history=events, live=live,
            # 仅评估当前未拣承诺与同域其他需求重叠的数量上限，不代表可释放或可替代。
            review_ceiling=str(min(held - staged, other or ZERO) if live else ZERO),
            incomplete_terminal=anomaly))
    return {"as_of": _time(now), "total": total, "rows": rows}
