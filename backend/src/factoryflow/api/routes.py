"""HTTP API surface (minimal baseline: health + read-only stock query)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.db import get_session
from factoryflow.domain.models import StockBalance

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/v1/stock/balances")
def list_stock_balances(db: Session = Depends(get_session)) -> list[dict]:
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
