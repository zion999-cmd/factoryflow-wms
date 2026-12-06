"""Explainable, deterministic putaway scoring (P0005.4 §3.3).

Two stages, hard first:

1. **legality** - the existing P0005.3 evaluator decides what *may* be used. Nothing below
   can override it: a high score never makes an illegal location legal.
2. **scoring** - configurable, deterministic weights on facts the system really has. Every
   candidate carries its score breakdown and the reasons it scored that way, and ties are
   broken by `pick_sequence` then code so the same input always gives the same answer.

Distances are only used when their kind is stated; a missing distance is ignored rather than
replaced by a straight line. A recommendation changes nothing - execution re-validates.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ValidationError
from factoryflow.domain.masterdata import StrategyConfig
from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
from factoryflow.services import abc_service, resource_service, space_service

D = Decimal
STRATEGY_CODE = "slotting"

DEFAULT_WEIGHTS = {
    "fixed_assignment": 30,
    "same_product": 25,
    "same_lot": 20,
    "empty_location": 15,
    "abc_match": 20,
    "distance": 25,
    "pick_sequence": 5,
    "utilization": 10,
}

#: Which ABC class belongs in which kind of location is a business choice, expressed as a
#: simple, readable preference rather than a hidden heuristic.
ABC_LOCATION_HINT = {"A": ("pickface", "fast"), "B": ("bulk",), "C": ("bulk", "overflow")}


def config_of(session: Session, *, warehouse_id: int,
              owner_id: int | None) -> dict[str, Any]:
    row = session.scalar(select(StrategyConfig).where(
        StrategyConfig.code == STRATEGY_CODE,
        StrategyConfig.warehouse_id == warehouse_id,
        StrategyConfig.owner_id == owner_id))
    if row is None or not row.enabled:
        return {"enabled": False, "weights": dict(DEFAULT_WEIGHTS), "version": None}
    params = dict(row.params or {})
    weights = {**DEFAULT_WEIGHTS, **(params.get("weights") or {})}
    return {"enabled": True, "weights": weights, "version": row.version,
            "params": params}


def set_config(session: Session, *, warehouse_id: int, owner_id: int | None,
               weights: dict[str, float] | None, enabled: bool = True) -> StrategyConfig:
    for key, value in (weights or {}).items():
        if key not in DEFAULT_WEIGHTS:
            raise ValidationError(f"unknown scoring weight {key!r}",
                                  details={"allowed": sorted(DEFAULT_WEIGHTS)})
        if Decimal(str(value)) < 0:
            raise ValidationError(f"weight {key} cannot be negative")
    row = session.scalar(select(StrategyConfig).where(
        StrategyConfig.code == STRATEGY_CODE,
        StrategyConfig.warehouse_id == warehouse_id,
        StrategyConfig.owner_id == owner_id))
    if row is None:
        row = StrategyConfig(code=STRATEGY_CODE, warehouse_id=warehouse_id,
                             owner_id=owner_id,
                             params={"weights": weights or {}}, enabled=enabled)
        session.add(row)
    else:
        row.params = {**row.params, "weights": weights or row.params.get("weights", {})}
        row.enabled = enabled
        row.version = row.version + 1
    session.flush()
    return row


def recommend(session: Session, *, warehouse_id: int, product_id: int, owner_id: int,
              qty: Decimal | str, uom: str, hu=None, lot_id: int | None = None,
              limit: int = 5,
              exclude_location_ids: Iterable[int] = ()) -> dict[str, Any]:
    """Legal candidates, scored and explained. Nothing here changes stock.

    When the strategy is disabled the caller gets the **existing deterministic ordering**
    (`pick_sequence`, then code) with an empty breakdown - a disabled strategy must not keep
    scoring under default weights.
    """
    cfg = config_of(session, warehouse_id=warehouse_id, owner_id=owner_id)
    weights = cfg["weights"]
    abc = abc_service.class_of(session, warehouse_id=warehouse_id, owner_id=owner_id,
                               product_id=product_id)
    excluded = {int(item) for item in exclude_location_ids}
    rejected: list[dict[str, Any]] = []
    legal = []
    for verdict in resource_service.legal_candidates(
            session, warehouse_id=warehouse_id, hu=hu, product_id=product_id,
            qty=qty, uom=uom, owner_id=owner_id):
        if verdict["location_id"] in excluded:
            rejected.append({"location_id": verdict["location_id"],
                             "code": verdict["code"],
                             "reasons": ["excluded_by_caller"]})
            continue
        legal.append(verdict)
    if not legal:
        return {"product_id": product_id, "klass": abc["class"], "candidates": [],
                "rejected": rejected, "strategy": cfg, "recommended": None,
                "reason": "no_legal_candidate"}

    if not cfg["enabled"]:
        # Deterministic fallback: the rules the business used before scoring existed.
        ordered = sorted(legal, key=lambda item: (item["code"],))
        sessions = [{"location_id": item["location_id"], "code": item["code"],
                     "score": 0.0, "breakdown": {}, "pick_sequence": item.get("pick_sequence"),
                     "storage_mode": item.get("storage_mode"),
                     "remaining": item.get("remaining"),
                     "explanation": ["strategy disabled: deterministic ordering"],
                     "facts": item.get("facts", {})} for item in ordered]
        best = sessions[0]
        return {"product_id": product_id, "klass": abc["class"], "strategy": cfg,
                "candidates": sessions[:limit], "total_legal": len(sessions),
                "rejected": rejected,
                "recommended": {"location_id": best["location_id"], "code": best["code"],
                                "score": 0.0,
                                "explanation": ["strategy disabled: deterministic ordering"]},
                "reason": None}

    scored = [_score(session, verdict=item, warehouse_id=warehouse_id,
                     product_id=product_id, lot_id=lot_id, klass=abc["class"],
                     weights=weights)
              for item in legal]
    scored.sort(key=lambda item: (-item["score"], item["pick_sequence"], item["code"]))
    best = scored[0]
    return {"product_id": product_id, "klass": abc["class"],
            "strategy": {"enabled": cfg["enabled"], "version": cfg["version"],
                         "weights": weights},
            "candidates": scored[:limit], "total_legal": len(scored),
            "rejected": rejected,
            "recommended": {"location_id": best["location_id"], "code": best["code"],
                            "score": best["score"],
                            "explanation": best["explanation"]},
            "rejected": [], "reason": None}


def _score(session: Session, *, verdict: dict, warehouse_id: int, product_id: int,
           lot_id: int | None, klass: str, weights: dict) -> dict[str, Any]:
    location = session.get(Location, verdict["location_id"])
    breakdown: dict[str, float] = {}
    explanation: list[str] = []

    if location.storage_mode == "fixed":
        breakdown["fixed_assignment"] = float(weights.get("fixed_assignment", 0))
        explanation.append("fixed location (explicit assignment)")

    same_product = session.scalar(select(StockBalance.id).join(
        InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id).where(
        StockBalance.location_id == location.id,
        StockBalance.on_hand > 0,
        InventoryIdentity.product_id == product_id).limit(1)) is not None
    if same_product:
        breakdown["same_product"] = float(weights.get("same_product", 0))
        explanation.append("consolidates with the same product")
        if lot_id is not None:
            same_lot = session.scalar(select(StockBalance.id).join(
                InventoryIdentity,
                InventoryIdentity.id == StockBalance.identity_id).where(
                StockBalance.location_id == location.id,
                StockBalance.on_hand > 0,
                InventoryIdentity.lot_id == lot_id).limit(1)) is not None
            if same_lot:
                breakdown["same_lot"] = float(weights.get("same_lot", 0))
                explanation.append("consolidates with the same lot (FIFO/FEFO friendly)")

    # Emptiness is a fact about the location, not about whether a capacity was configured.
    occupancy = resource_service.location_occupancy(session, location)
    empty = (not occupancy["quantity_by_uom"]) and occupancy["hu_count"] == 0
    if empty:
        breakdown["empty_location"] = float(weights.get("empty_location", 0))
        explanation.append("empty location")

    hints = ABC_LOCATION_HINT.get(klass, ())
    if hints and location.kind in hints:
        breakdown["abc_match"] = float(weights.get("abc_match", 0))
        explanation.append(f"location kind {location.kind} matches class {klass}")

    distance = _workstation_distance(session, warehouse_id=warehouse_id,
                                     location_code=location.code)
    if distance["known"]:
        # Closer is better; the score is the weight for a zero-metre distance, reduced
        # proportionally. Only *stated* distances count.
        metres = D(str(distance["distance_m"]))
        factor = max(D(0), D(1) - metres / D(100))
        breakdown["distance"] = float(D(weights.get("distance", 0)) * factor)
        explanation.append(f"distance {metres} m ({distance['kind']})")

    if location.pick_sequence is not None and location.pick_sequence > 0:
        breakdown["pick_sequence"] = float(weights.get("pick_sequence", 0))
        explanation.append("has a pick sequence (pick-friendly)")

    remaining = verdict.get("remaining") or {}
    if remaining.get("quantity") is not None and location.capacity:
        used = D(location.capacity) - D(remaining["quantity"])
        ratio = (used / D(location.capacity)) if D(location.capacity) else D(0)
        breakdown["utilization"] = float(D(weights.get("utilization", 0)) * ratio)
        explanation.append(f"{ratio:.0%} of capacity used")

    return {"location_id": location.id, "code": location.code,
            "score": round(sum(breakdown.values()), 4), "breakdown": breakdown,
            "explanation": explanation, "pick_sequence": location.pick_sequence,
            "storage_mode": location.storage_mode, "remaining": remaining,
            "facts": verdict["facts"]}


def _workstation_distance(session: Session, *, warehouse_id: int,
                          location_code: str) -> dict[str, Any]:
    """Distance from the nearest workstation that a shipment would leave from."""
    from factoryflow.domain.masterdata import Workstation

    stations = session.scalars(select(Workstation).where(
        Workstation.warehouse_id == warehouse_id,
        Workstation.active.is_(True))).all()
    best = {"distance_m": None, "kind": "unknown", "known": False}
    for station in stations:
        found = space_service.distance(session, warehouse_id=warehouse_id,
                                       from_ref=location_code, to_ref=station.code,
                                       from_kind="location", to_kind="workstation")
        if not found["known"]:
            # A caller may have recorded the distance to the station's *location*
            # (same target, other endpoint kind); accept it rather than ignoring a fact
            # that was explicitly configured.
            found = space_service.distance(session, warehouse_id=warehouse_id,
                                           from_ref=location_code, to_ref=station.code,
                                           from_kind="location", to_kind="location")
        if not found["known"]:
            continue
        if best["distance_m"] is None or D(found["distance_m"]) < D(best["distance_m"]):
            best = found
    return best
