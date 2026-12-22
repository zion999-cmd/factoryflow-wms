"""当前物料档案。复用受控的现有需求、供应及作业事实，不构造情景订单。"""
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import func, select

from factoryflow.approvals import digest_scope
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.errors import ConflictError
from factoryflow.security.authorization import DataScope
from factoryflow.services import material_coverage, production_service, supply_projection
from factoryflow.services.locks import acquire_scope_lock
from factoryflow.services.overview_service import OPEN_TASK_STATES


def _tasks(db, scope, wh, owner, product):
    t, l, i = WarehouseTask, TaskLine, InventoryIdentity
    stmt = (select(t.task_no, t.kind, t.state, t.created_at, l.line_no, l.qty, l.confirmed_qty, l.posted_qty)
            .join(l, l.task_id == t.id).join(i, i.id == l.identity_id)
            .where(*scope.predicates(t), t.warehouse_id == wh, t.state.in_(OPEN_TASK_STATES),
                   i.owner_id == owner, l.product_id == product.id, i.product_id == product.id,
                   i.uom == product.uom, l.uom == product.uom))
    for row in db.execute(stmt):
        yield dict(kind="task", number=row.task_no, task_kind=row.kind, state=row.state,
                   at=row.created_at, line=row.line_no, planned=row.qty,
                   confirmed=row.confirmed_qty, posted=row.posted_qty)


def profile(db, scope, data):
    wh, owner = data["warehouse_id"], data["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    acquire_scope_lock(db, wh)
    db.expire_all()
    product = production_service.product_for(db, owner, data["product_id"])
    now = db.scalar(select(func.clock_timestamp()))
    sources = []
    # 对既有需求只计算当前有效期，不追加增量或写入占用。
    line = SimpleNamespace(product_id=product.id, qty=Decimal(0), uom=product.uom)
    fact = material_coverage._analyse(db, scope, wh, owner, line, now, None, now, sources)
    summary = {key: fact[key] for key in ("sku", "uom", "available", "sales", "production",
                                          "prior_gap", "remaining", "delayed")}
    summary.update(name=product.name, category=product.category,
                   **supply_projection._stock(db, wh, owner, line),
                   **supply_projection._history(db, wh, owner, line, now, Decimal(fact["remaining"])))
    # 查询跨仓单据时保留两端权限，单货主档案按所选货主验证全部行。
    if scope.is_global:
        from factoryflow.domain.models import Warehouse
        warehouses = frozenset(db.scalars(select(Warehouse.id)))
    else:
        warehouses = scope.warehouse_ids
    selected = DataScope(warehouses, frozenset({owner}))
    sources.extend(supply_projection._transfers(db, selected, wh, owner, line))
    sources.extend(_tasks(db, selected, wh, owner, product))
    rows = [supply_projection._source(row) for row in sources]
    rows.sort(key=lambda x: (x["at"] or "", x["kind"], x["number"], x["line"], x.get("notice", "")))
    snapshot = digest_scope(dict(summary=summary, rows=rows, product=product.id, owner=owner, warehouse=wh))
    if data.get("snapshot", snapshot) != snapshot:
        raise ConflictError("物料档案已变化，请刷新后重查。")
    search = data.get("search", "").strip().casefold()
    if search:
        rows = [row for row in rows if search in row["number"].casefold()
                or search in row.get("notice", "").casefold()]
    offset = data.get("offset", 0)
    return dict(summary=summary, rows=rows[offset:offset + data.get("limit", 50)], total=len(rows),
                snapshot=snapshot, as_of=now.isoformat())
