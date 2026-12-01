"""HTTP API surface.

The stock endpoint requires a verified principal, the `stock.read` permission and
a data scope: rows outside the principal's warehouses/owners are filtered in SQL
(RP-01 W3).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.api.deps import get_context
from factoryflow.db import get_session
from factoryflow.domain.models import StockBalance
from factoryflow.security import AuthorizationContext

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/v1/stock/balances")
def list_stock_balances(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> list[dict]:
    """Balances for the caller's scope.

    The restriction is applied in SQL by `DataScope`, so unauthorised rows are
    never fetched. Anonymous callers are refused by the dependency (401).
    """
    from factoryflow.security.authorization import DataScope, require_action

    # Action permission first: identity + scope alone does not entitle this action.
    require_action(context, "stock.read")
    scope = DataScope.from_context(context)
    rows = db.execute(
        scope.apply(select(StockBalance), StockBalance).order_by(StockBalance.location_id)
    ).scalars()
    return [
        {
            "location_id": row.location_id,
            "warehouse_id": row.warehouse_id,
            "product_id": row.product_id,
            "on_hand": str(row.on_hand),
            "reserved": str(row.reserved),
            "held": str(row.held),
            "uom": row.uom,
        }
        for row in rows
    ]
    rows = db.execute(select(StockBalance)).scalars().all()
    return [
        {
            "location_id": b.location_id,
            "product_id": b.product_id,
            "batch": b.batch,
            "on_hand": float(b.on_hand),
            "reserved": float(b.reserved),
            "uom": b.uom,
        }
        for b in rows
    ]
