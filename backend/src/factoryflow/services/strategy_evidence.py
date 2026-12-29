"""按实际版本留存路由及评分发布和真实使用依据。历史无依据则不补录。"""

from sqlalchemy import select, func, and_

from factoryflow.domain.masterdata import StrategyRun
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.outbound import OutboundOrder, OutboundLine
from factoryflow.domain.task import WarehouseTask, TaskLine
from factoryflow.services.locked_access import require_current

EVENTS = {
    "route_history": ("route.version", None),
    "score_history": ("slotting.version", None),
    "putaway_references": ("slotting.used", "task.read"),
    "allocation_references": ("route.used", "outbound.read"),
}


def record(db, action, ids, actor, before, after, *, product_id=None):
    db.add(
        StrategyRun(
            code=EVENTS[action][0],
            **ids,
            actor=actor,
            source="policy",
            params={"product": product_id, **before},
            result=after,
        )
    )


def read(db, ctx, scope, data, ids):
    key = data["action"]
    code, right = EVENTS[key]
    if right:
        ctx.require_permissions({right})
        require_current(
            db, ctx, {"stock.read", right}, ids["warehouse_id"], ids["owner_id"]
        )
    run = StrategyRun
    stmt = select(run.created_at, run.params, run.result).filter_by(code=code, **ids)
    if data.get("product_id"):
        stmt = stmt.where(run.params["product"].as_integer() == data["product_id"])
    if key == "putaway_references":
        stmt = (
            stmt.join(
                WarehouseTask,
                and_(
                    WarehouseTask.id == run.result["task"].as_integer(),
                    WarehouseTask.kind == "putaway",
                    WarehouseTask.warehouse_id == run.warehouse_id,
                ),
            )
            .join(
                TaskLine,
                and_(
                    TaskLine.task_id == WarehouseTask.id,
                    TaskLine.line_no == run.result["line"].as_integer(),
                    TaskLine.product_id == run.params["product"].as_integer(),
                ),
            )
            .join(
                InventoryIdentity,
                and_(
                    InventoryIdentity.id == TaskLine.identity_id,
                    InventoryIdentity.owner_id == run.owner_id,
                ),
            )
            .add_columns(WarehouseTask.state.label("state"))
        )
    elif key == "allocation_references":
        stmt = (
            stmt.join(
                OutboundOrder,
                and_(
                    OutboundOrder.id == run.result["order"].as_integer(),
                    OutboundOrder.warehouse_id == run.warehouse_id,
                    OutboundOrder.owner_id == run.owner_id,
                ),
            )
            .join(
                OutboundLine,
                and_(
                    OutboundLine.order_id == OutboundOrder.id,
                    OutboundLine.line_no == run.result["line"].as_integer(),
                    OutboundLine.product_id == run.params["product"].as_integer(),
                ),
            )
            .add_columns(OutboundOrder.state.label("state"))
        )
    if right and not scope.is_global:
        source = WarehouseTask if key == "putaway_references" else OutboundOrder
        stmt = stmt.where(*scope.predicates(source))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = []
    for row in db.execute(
        stmt.order_by(run.id.desc())
        .offset(data.get("offset", 0))
        .limit(data.get("limit", 10))
    ).mappings():
        rows.append(
            {
                "at": row.created_at.isoformat(),
                "basis": row.params,
                "result": row.result,
                "state": row.get("state"),
            }
        )
    return dict(action=key, **ids, rows=rows, total=total)
