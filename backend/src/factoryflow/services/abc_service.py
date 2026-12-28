"""ABC classification from real history (P0005.4 §3.2).

Classification is a *reading* of what actually happened: shipped quantities or pick
frequency, over a stated period, with the thresholds recorded next to the result. Nothing
here invents sales value, cost or historical stock - the system does not have those facts.
A product with no history is `UNCLASSIFIED`, not "C" by accident, and a manual class is kept
separate from the computed one so a reader can always tell which is which.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import AbcClass
from factoryflow.domain.models import InventoryIdentity, StockLedger, Product
from factoryflow.domain.task import TaskLine, WarehouseTask

BASES = ("shipped_qty", "pick_frequency")
CLASSES = ("A", "B", "C", "UNCLASSIFIED")
DEFAULT_PARAMS = {"a_threshold": 0.80, "b_threshold": 0.95}


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def compute(session: Session, *, warehouse_id: int, owner_id: int,
            period_start, period_end, basis: str = "shipped_qty",
            params: dict | None = None,
            replace: bool = True) -> list[dict[str, Any]]:
    """Recompute the classes for one scope and period from the ledger and pick history."""
    if basis not in BASES:
        raise ValidationError(f"unknown ABC basis {basis!r}",
                              details={"allowed": list(BASES)})
    start, end = _as_date(period_start), _as_date(period_end)
    if start > end:
        raise ValidationError("the period starts after it ends")
    settings = {**DEFAULT_PARAMS, **(params or {})}
    a_threshold = Decimal(str(settings["a_threshold"]))
    b_threshold = Decimal(str(settings["b_threshold"]))
    if not (0 < a_threshold < b_threshold <= 1):
        raise ValidationError("thresholds must satisfy 0 < A < B <= 1")

    metrics = (_shipped_qty(session, warehouse_id=warehouse_id, owner_id=owner_id,
                            start=start, end=end)
               if basis == "shipped_qty" else
               _pick_frequency(session, warehouse_id=warehouse_id, owner_id=owner_id,
                               start=start, end=end))
    existing_by_product = {}
    if replace:
        existing = session.scalars(select(AbcClass).where(
            AbcClass.warehouse_id == warehouse_id, AbcClass.owner_id == owner_id,
            AbcClass.period_start == start, AbcClass.period_end == end,
            AbcClass.basis == basis)).all()
        existing_by_product = {row.product_id: row for row in existing}
        for row in existing:
            if row.product_id not in metrics:
                if row.manual_class is not None:
                    raise ConflictError("原人工分级的历史依据已变化，请先核实。")
                session.delete(row)

    total = sum(metrics.values(), Decimal(0))
    results: list[dict[str, Any]] = []
    cumulative = Decimal(0)
    for product_id, value in sorted(metrics.items(), key=lambda item: (-item[1],
                                                                       item[0])):
        share = (value / total) if total else Decimal(0)
        # The class of an item is decided by where it *starts* in the cumulative curve:
        # a lone mover is A (it begins at zero), not C because its share reaches 1.0.
        before = cumulative
        cumulative += share
        if before < a_threshold:
            klass = "A"
        elif before < b_threshold:
            klass = "B"
        else:
            klass = "C"
        row = existing_by_product.get(product_id) or AbcClass(
            warehouse_id=warehouse_id, owner_id=owner_id, product_id=product_id,
            period_start=start, period_end=end, basis=basis)
        row.params, row.metric_value, row.auto_class = settings, value, klass
        row.share = share.quantize(Decimal("0.000001"))
        row.cumulative_share = cumulative.quantize(Decimal("0.000001"))
        session.add(row)
        session.flush()
        results.append(_view(row))
    session.flush()
    return results


def _shipped_qty(session: Session, *, warehouse_id: int, owner_id: int,
                 start: date, end: date) -> dict[int, Decimal]:
    rows = session.execute(
        select(InventoryIdentity.product_id, func.sum(-StockLedger.qty_change))
        .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
        .where(StockLedger.movement_type == "shipment",
               StockLedger.warehouse_id == warehouse_id,
               StockLedger.owner_id == owner_id,
               StockLedger.qty_change < 0,
               func.date(StockLedger.at) >= start,
               func.date(StockLedger.at) <= end)
        .group_by(InventoryIdentity.product_id)
    ).all()
    return {product_id: Decimal(qty or 0) for product_id, qty in rows}


def _pick_frequency(session: Session, *, warehouse_id: int, owner_id: int,
                    start: date, end: date) -> dict[int, Decimal]:
    rows = session.execute(
        select(TaskLine.product_id, func.count(TaskLine.id))
        .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
        .join(InventoryIdentity, InventoryIdentity.id == TaskLine.identity_id)
        .where(
            WarehouseTask.kind == "pick", WarehouseTask.warehouse_id == warehouse_id,
            InventoryIdentity.owner_id == owner_id,
            TaskLine.state == "posted", TaskLine.confirmed_at.is_not(None),
            func.date(TaskLine.confirmed_at) >= start,
            func.date(TaskLine.confirmed_at) <= end,
        ).group_by(TaskLine.product_id)
    ).all()
    return {product_id: Decimal(count) for product_id, count in rows}


def set_manual_class(session: Session, *, abc_id: int, manual_class: str | None,
                     actor: str = "system") -> dict[str, Any]:
    if manual_class is not None and manual_class not in CLASSES:
        raise ValidationError(f"unknown ABC class {manual_class!r}")
    row = session.get(AbcClass, abc_id)
    if row is None:
        raise ValidationError(f"unknown ABC class row {abc_id}")
    row.manual_class = manual_class
    session.flush()
    return _view(row)


def list_classes(session: Session, *, warehouse_id: int, owner_id: int | None = None,
                 basis: str | None = None) -> list[dict[str, Any]]:
    stmt = select(AbcClass).where(AbcClass.warehouse_id == warehouse_id)
    if owner_id is not None:
        stmt = stmt.where(AbcClass.owner_id == owner_id)
    if basis is not None:
        stmt = stmt.where(AbcClass.basis == basis)
    rows = session.scalars(stmt.order_by(AbcClass.cumulative_share,
                                        AbcClass.product_id)).all()
    skus = dict(session.execute(select(Product.id, Product.sku).where(
        Product.id.in_({row.product_id for row in rows}))).all())
    return [{**_view(row), "sku": skus[row.product_id]} for row in rows]


def class_of(session: Session, *, warehouse_id: int, owner_id: int,
             product_id: int) -> dict[str, Any]:
    """The effective class (manual wins) and the reasoning behind it."""
    row = session.scalar(select(AbcClass).where(
        AbcClass.warehouse_id == warehouse_id, AbcClass.owner_id == owner_id,
        AbcClass.product_id == product_id).order_by(AbcClass.period_end.desc()))
    if row is None:
        return {"product_id": product_id, "class": "UNCLASSIFIED", "source": "no_history",
                "auto_class": None, "manual_class": None, "basis": None,
                "period": None, "params": None}
    return {"product_id": product_id,
            "class": row.manual_class or row.auto_class,
            "source": "manual" if row.manual_class else "auto",
            "auto_class": row.auto_class, "manual_class": row.manual_class,
            "basis": row.basis,
            "period": [row.period_start.isoformat(), row.period_end.isoformat()],
            "params": row.params,
            "metric_value": str(row.metric_value),
            "share": str(row.share), "cumulative_share": str(row.cumulative_share)}


def _view(row: AbcClass) -> dict[str, Any]:
    return {"id": row.id, "product_id": row.product_id, "owner_id": row.owner_id,
            "basis": row.basis, "auto_class": row.auto_class,
            "manual_class": row.manual_class,
            "effective_class": row.manual_class or row.auto_class,
            "metric_value": str(row.metric_value), "share": str(row.share),
            "cumulative_share": str(row.cumulative_share),
            "period": [row.period_start.isoformat(), row.period_end.isoformat()],
            "params": row.params}
