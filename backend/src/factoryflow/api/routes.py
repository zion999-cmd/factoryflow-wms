"""HTTP API surface.

RP-01 W2: the stock endpoint requires a verified principal and, until W3 delivers
row-level authorisation, **returns no business data** for any caller. An
authenticated principal is not an authorised scope.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.api.deps import get_context
from factoryflow.db import get_session
from factoryflow.domain.models import StockBalance
from factoryflow.security import AuthorizationContext
from fastapi import HTTPException

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/v1/stock/balances")
def list_stock_balances(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> list[dict]:
    """Closed until W3: no row-level authorisation exists yet.

    Both anonymous (401 from the dependency) and authenticated callers are refused
    here — a permission string is not a substitute for row-level authorisation.
    """
    from factoryflow.security import record_denial

    record_denial(
        db,
        context=context,
        action="stock.query_denied",
        entity="stock_balance",
        reason="row_level_authorization_pending_w3",
    )
    db.commit()
    raise HTTPException(status_code=404, detail="stock query not available")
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
