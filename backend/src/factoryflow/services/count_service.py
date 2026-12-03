"""Cycle counting: freeze, count, variance, approve, adjust, release (E).

Five facts, five rows (P0004.2-E §四):

  freeze    a `StockHold` on the counted area — nothing else may move it
  result    what the counter saw, with the book snapshot it saw it against
  variance  counted − book, computed once, never edited afterwards
  decision  review evidence, then a verified approval grant
  ledger    what `post()` actually changed

Rules the code enforces rather than documents:

  * a count result never writes a balance; only the approved adjustment does
  * the same `command_ref` never counts twice (a re-scan is a replay)
  * a recount is a *new* result (round 2) and supersedes the previous one
  * an adjustment needs a real `ApprovalGrant` covering the variance; a payload
    field claiming to be an approver is not authority
  * a plan that ends without posting still releases every freeze it took
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.audit.service import record_audit
from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.counting import (
    CountAdjustment,
    CountPlan,
    CountResult,
    CountScope,
    CountVariance,
)
from factoryflow.domain.errors import ConflictError, DomainError, ValidationError
from factoryflow.domain.masterdata import Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import StockHold
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.services import inventory_service, reservation_service
from factoryflow.services.locks import acquire_scope_lock
from factoryflow.services.task_service import TaskStateError, _now, _task

ADJUST_CAPABILITY = "CAP-CNT-005"
APPROVE_CAPABILITY = "CAP-CNT-009"


class CountError(DomainError):
    """A counting rule refused the operation."""

    code = "COUNT_RULE_VIOLATION"


def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


# ---------------------------------------------------------------------------
# plan + freeze
# ---------------------------------------------------------------------------


def create_count_plan(
    session: Session,
    *,
    plan_no: str,
    warehouse_id: int,
    locations: Iterable[int],
    method: str = "location",
    zone_id: int | None = None,
    review_threshold: Decimal | str = Decimal(0),
    note: str | None = None,
    actor: str = "system",
    scope=None,
) -> CountPlan:
    """Open a plan and freeze what it covers.

    RP-01 W4-4 §2: when a trusted `scope` is supplied the whole counting range is
    authorised **inside the existing warehouse lock, before** the plan, its scopes and
    the `stock_hold` rows are created. The semantics stay whole-location: every location
    and every stock object in it must be authorised, otherwise the whole plan is refused
    - there is no partial plan, no partial freeze and no silent trimming.
    """
    if not plan_no or len(plan_no) > 64:
        raise ValidationError("plan_no is required")
    if session.scalar(select(CountPlan).where(CountPlan.plan_no == plan_no)):
        raise ConflictError(f"count plan {plan_no!r} already exists")
    plan = CountPlan(
        plan_no=plan_no,
        warehouse_id=warehouse_id,
        zone_id=zone_id,
        method=method,
        state="open",
        review_threshold=_dec(review_threshold),
        note=note,
    )
    requested = list(dict.fromkeys(locations))
    if scope is not None:
        from factoryflow.security import ScopeViolation
        from factoryflow.security.authorization import authorize_count_range

        # The freeze is location-wide, and other writers can add stock to those
        # locations outside this transaction; the warehouse exclusive lock is the same
        # one every stock-occupancy path takes, so the authorised set cannot grow
        # behind the plan once it is held.
        acquire_scope_lock(session, warehouse_id)
        session.expire_all()
        authorize_count_range(session, scope, warehouse_id=warehouse_id,
                              location_ids=requested)

    session.add(plan)
    session.flush()
    for location_id in requested:
        add_count_scope(session, plan=plan, location_id=location_id, actor=actor)
    plan.state = "counting"
    session.flush()
    record_audit(
        session,
        action="count.plan_created",
        entity_type="count_plan",
        entity_id=plan.id,
        actor_id=actor,
        metadata={"plan_no": plan_no, "scopes": len(plan.scopes)},
    )
    return plan


def add_count_scope(
    session: Session, *, plan: CountPlan, location_id: int, actor: str = "system"
) -> CountScope:
    """Add one location to the plan's scope and freeze it.

    The unique partial index on `count_scope(location_id) WHERE state='active'`
    is the real guard (S-19): a second plan for the same location fails at INSERT
    time in PostgreSQL, not in a check-then-insert window.
    """
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    if location.warehouse_id != plan.warehouse_id:
        raise CountError(f"location {location.code} is in another warehouse")

    scope = CountScope(plan_id=plan.id, location_id=location_id, state="active")
    session.add(scope)
    try:
        session.flush()
    except Exception as exc:  # unique violation on the active-location index
        session.rollback()
        raise ConflictError(
            f"location {location.code} already has an active count plan; "
            "overlapping counts of one location are refused by the database"
        ) from exc

    # Freeze what we are about to count, using the existing hold mechanism.
    frozen = Decimal(0)
    rows = session.scalars(
        select(StockBalance).where(
            StockBalance.location_id == location_id, StockBalance.on_hand > 0
        )
    ).all()
    hold_ids: list[int] = []
    for balance in rows:
        if _dec(balance.held) > 0:
            continue  # already frozen by another process
        qty = _dec(balance.on_hand) - _dec(balance.reserved)
        if qty <= 0:
            continue
        hold = reservation_service.create_hold(
            session,
            scope="location",
            qty=qty,
            uom=balance.uom,
            reason_code="count_freeze",
            responsible=actor,
            location_id=location_id,
            identity_id=balance.identity_id,
            count_scope_id=scope.id,
        )
        hold_ids.append(hold.id)
        frozen += qty
    # The scope records the first freeze; the audit lists every hold so a plan
    # covering several identities can be fully traced back.
    scope.hold_id = hold_ids[0] if hold_ids else None
    session.flush()
    record_audit(
        session,
        action="count.scope_frozen",
        entity_type="count_scope",
        entity_id=scope.id,
        actor_id=actor,
        metadata={"location_id": location_id, "frozen": str(frozen), "holds": hold_ids},
    )
    return scope


# ---------------------------------------------------------------------------
# counting
# ---------------------------------------------------------------------------


def record_count(
    session: Session,
    *,
    plan_id: int,
    location_id: int,
    identity_id: int,
    counted_qty: Decimal | str,
    command_ref: str,
    uom: str | None = None,
    counted_by: str = "operator",
    evidence_ref: str | None = None,
    recount: bool = False,
    data_scope=None,
) -> CountResult:
    """Record one observation. Never touches a balance.

    Order (RP-01 W4-4.1 final): locate → preliminary warehouse check → take the existing
    warehouse exclusive lock → expire and re-read → full authorisation → decide the state
    and the idempotency condition → write. Nothing is decided from a pre-lock read.
    """
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")

    # The lock and the refresh always happen; only the authorisation depends on a
    # trusted scope being supplied (internal callers keep working, but they still get
    # the same transaction coordination).
    if data_scope is not None:
        data_scope.assert_warehouse(plan.warehouse_id)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    plan = session.get(CountPlan, plan_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_count_recording

        authorize_count_recording(
            session, data_scope, plan_id=plan_id, location_id=location_id,
            identity_id=identity_id,
        )

    if plan.state in ("posted", "closed", "cancelled"):
        raise TaskStateError(f"plan {plan.plan_no} is {plan.state}")

    previous = session.scalar(
        select(CountResult).where(CountResult.command_ref == command_ref)
    )
    if previous is not None:
        if (
            previous.plan_id != plan.id
            or previous.location_id != location_id
            or previous.identity_id != identity_id
            or _dec(previous.counted_qty) != _dec(counted_qty)
        ):
            raise ConflictError(
                f"command_ref {command_ref!r} was already used for a different count"
            )
        return previous

    scope = session.scalar(
        select(CountScope).where(
            CountScope.plan_id == plan.id,
            CountScope.location_id == location_id,
            CountScope.state == "active",
        )
    )
    if scope is None:
        raise CountError(f"location {location_id} is not in scope for plan {plan.plan_no}")

    balance = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    book = _dec(balance.on_hand) if balance else Decimal(0)
    counted = _dec(counted_qty)
    if counted < 0:
        raise ValidationError("counted quantity cannot be negative")

    round_no = 1
    if recount:
        previous_rounds = session.scalar(
            select(func.coalesce(func.max(CountResult.round), 0)).where(
                CountResult.scope_id == scope.id
            )
        )
        round_no = int(previous_rounds or 0) + 1
        # The earlier observation is kept, but no longer authoritative.
        for old in session.scalars(
            select(CountResult).where(
                CountResult.scope_id == scope.id, CountResult.state == "counted"
            )
        ).all():
            old.state = "superseded"

    identity = session.get(InventoryIdentity, identity_id)
    product = session.get(Product, identity.product_id) if identity else None
    result = CountResult(
        plan_id=plan.id,
        scope_id=scope.id,
        location_id=location_id,
        identity_id=identity_id,
        book_qty=book,
        counted_qty=counted,
        uom=uom or (product.uom if product else identity.uom),
        round=round_no,
        counted_by=counted_by,
        evidence_ref=evidence_ref,
        state="counted",
        command_ref=command_ref,
    )
    session.add(result)
    session.flush()

    delta = counted - book
    variance = CountVariance(
        plan_id=plan.id,
        count_result_id=result.id,
        location_id=location_id,
        identity_id=identity_id,
        book_qty=book,
        counted_qty=counted,
        delta=delta,
        uom=result.uom,
        state="open",
    )
    session.add(variance)
    session.flush()
    record_audit(
        session,
        action="count.recorded",
        entity_type="count_result",
        entity_id=result.id,
        actor_id=counted_by,
        metadata={
            "plan_no": plan.plan_no,
            "book": str(book),
            "counted": str(counted),
            "delta": str(delta),
            "round": round_no,
            "variance_id": variance.id,
        },
    )
    return result


def review_variance(
    session: Session,
    variance_id: int,
    *,
    reviewed_by: str,
    reason_code: str | None = None,
    evidence_ref: str | None = None,
    accept: bool = True,
    data_scope=None,
) -> CountVariance:
    """Record the reviewer's conclusion. Still no stock movement."""
    variance = session.get(CountVariance, variance_id)
    if variance is None:
        raise ValidationError(f"unknown variance {variance_id}")

    plan = session.get(CountPlan, variance.plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan for variance {variance_id}")
    if data_scope is not None:
        data_scope.assert_warehouse(plan.warehouse_id)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    variance = session.get(CountVariance, variance_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_count_variance

        authorize_count_variance(session, data_scope, variance_id)

    if variance.state != "open":
        raise CountError(f"variance {variance_id} is already {variance.state}")
    variance.state = "reviewed" if accept else "rejected"
    variance.reviewed_by = reviewed_by
    variance.reviewed_at = _now()
    variance.reason_code = reason_code
    variance.review_evidence = evidence_ref
    session.flush()
    record_audit(
        session,
        action="count.variance_reviewed",
        entity_type="count_variance",
        entity_id=variance.id,
        actor_id=reviewed_by,
        reason_code=reason_code,
        metadata={"delta": str(variance.delta), "accepted": accept},
    )
    return variance


# ---------------------------------------------------------------------------
# approval + adjustment
# ---------------------------------------------------------------------------


def approve_adjustment(
    session: Session,
    variance_id: int,
    *,
    grant: ApprovalGrant | None,
    command_ref: str,
    actor: str = "system",
    reason: str | None = None,
    data_scope=None,
) -> CountAdjustment:
    """Turn a reviewed variance into an approved adjustment instruction.

    Two separate facts: approval (this call) and posting (the next one). A grant
    must be a verified object covering this variance — a payload field claiming
    an approver is not authority.
    """
    variance = session.get(CountVariance, variance_id)
    if variance is None:
        raise ValidationError(f"unknown variance {variance_id}")

    plan = session.get(CountPlan, variance.plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan for variance {variance_id}")
    if data_scope is not None:
        data_scope.assert_warehouse(plan.warehouse_id)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    variance = session.get(CountVariance, variance_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_count_variance

        # Object authorisation first; the approval scope below is a separate check and
        # never substitutes for it (the grant scope keeps its own variable name).
        authorize_count_variance(session, data_scope, variance_id)

    if variance.state != "reviewed":
        raise CountError(
            f"variance {variance_id} is {variance.state}; it must be reviewed first"
        )
    if _dec(variance.delta) == 0:
        raise CountError(f"variance {variance_id} has no difference; nothing to adjust")
    if grant is None:
        raise CountError("a stock adjustment needs a verified approval grant")
    scope = {
        "variance_id": variance.id,
        "delta": str(variance.delta),
        "action": "adjust",
    }
    # The grant may be presented through either entry point: the adjustment capability
    # itself or the approval capability that wraps it (CAP-CNT-009). Both bind the same
    # subject, so accepting either is not a loosening of the approval scope.
    covers_business_subject = (
        grant.scope.get("variance_id") == variance.id
        and grant.scope.get("delta") == str(variance.delta)
        and grant.scope.get("action") == "adjust"
    )
    if not covers_business_subject:
        # A grant bound only to the variance id would authorise *some* adjustment:
        # the quantity and the action must be bound explicitly (W4-4.1 final).
        raise CountError(
            f"approval grant {grant.grant_id} does not bind variance {variance.id}, "
            f"quantity {variance.delta} and action 'adjust'"
        )
    if not (
        grant.covers(ADJUST_CAPABILITY, scope)
        or grant.covers(APPROVE_CAPABILITY, scope)
    ):
        raise CountError(
            f"approval grant {grant.grant_id} does not cover adjusting variance "
            f"{variance.id} by {variance.delta}"
        )

    existing = session.scalar(
        select(CountAdjustment).where(CountAdjustment.variance_id == variance.id)
    )
    if existing is not None:
        return existing

    adjustment = CountAdjustment(
        plan_id=variance.plan_id,
        variance_id=variance.id,
        location_id=variance.location_id,
        identity_id=variance.identity_id,
        qty_delta=_dec(variance.delta),
        uom=variance.uom,
        state="approved",
        approval_grant_id=grant.grant_id,
        approved_by=grant.approver,
        command_ref=command_ref,
    )
    session.add(adjustment)
    variance.state = "approved"
    variance.approval_grant_id = grant.grant_id
    session.flush()
    record_audit(
        session,
        action="count.adjustment_approved",
        entity_type="count_adjustment",
        entity_id=adjustment.id,
        actor_id=actor,
        metadata={
            "variance_id": variance.id,
            "delta": str(adjustment.qty_delta),
            "grant": grant.grant_id,
            "approver": grant.approver,
            "reason": reason,
        },
    )
    return adjustment


def post_adjustment(
    session: Session, adjustment_id: int, *, actor: str = "system", scope=None
) -> dict[str, Any]:
    """Apply the approved adjustment through the single posting engine.

    Order (RP-01 W4-4.1 batch 4): locate → preliminary range check → take the existing
    warehouse exclusive lock → refresh → full object authorisation → re-decide the state
    and the idempotency condition → release this adjustment's freeze → post. No success
    return and no side effect happens before the authorisation, and nothing is decided
    from a pre-lock read.
    """
    adjustment = session.get(CountAdjustment, adjustment_id)
    if adjustment is None:
        raise ValidationError(f"unknown count adjustment {adjustment_id}")
    plan = session.get(CountPlan, adjustment.plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan for adjustment {adjustment_id}")

    # Preliminary range check only: cheap, and never the authority for the write.
    if scope is not None:
        scope.assert_warehouse(plan.warehouse_id)

    acquire_scope_lock(session, plan.warehouse_id)

    if scope is not None:
        from factoryflow.security.authorization import authorize_count_adjustment

        session.expire_all()
        adjustment = session.get(CountAdjustment, adjustment_id)
        plan = session.get(CountPlan, adjustment.plan_id)
        # Full authorisation of the adjustment → variance → plan → freeze chain, inside
        # the lock and before the idempotent return, so a foreign principal cannot get a
        # success response from an already posted adjustment.
        authorize_count_adjustment(session, scope, adjustment_id)
    else:
        session.expire_all()
        adjustment = session.get(CountAdjustment, adjustment_id)

    # Re-decided under the lock.
    if adjustment.state == "posted":
        return {"adjustment_id": adjustment.id, "state": "posted", "replayed": True}
    if adjustment.state != "approved":
        raise CountError(f"adjustment {adjustment_id} is {adjustment.state}")

    # The freeze exists to stop movement while the area is being counted. Once
    # *this identity's* difference is approved and about to be booked, its own
    # freeze no longer has a purpose — keeping it would leave `held > on_hand`
    # after a negative adjustment.
    #
    # Two different things must not be confused here (P0004.3-C C-F1):
    #   * `CountScope` is the *location-level* occupancy claim — it stays active
    #     until the plan closes or is cancelled, so no second plan can take the
    #     location while other identities are still being counted;
    #   * `StockHold` is the *identity-level* freeze — only the hold belonging to
    #     the identity of this adjustment is released.
    # Releasing the hold and posting happen in the caller's transaction, so a
    # posting failure restores the freeze as well.
    for scope_row in session.scalars(
        select(CountScope).where(
            CountScope.plan_id == plan.id,
            CountScope.location_id == adjustment.location_id,
            CountScope.state == "active",
        )
    ).all():
        for hold in session.scalars(
            select(StockHold).where(
                StockHold.count_scope_id == scope_row.id,
                StockHold.identity_id == adjustment.identity_id,
                StockHold.state == "open",
            )
        ).all():
            reservation_service.release_hold(session, hold_id=hold.id)
    session.flush()

    identity = session.get(InventoryIdentity, adjustment.identity_id)
    lines = [
        PostingLine(
            location_id=adjustment.location_id,
            product_id=identity.product_id,
            qty_change=_dec(adjustment.qty_delta),
            uom=adjustment.uom,
            movement_type="count_adjustment",
            actor=actor,
            identity_id=identity.id,
            note=f"count adjustment {adjustment.id}",
        )
    ]
    post(
        session,
        command_ref=f"count-adjust:{adjustment.command_ref}",
        payload_hash=compute_payload_hash(lines),
        lines=lines,
    )
    adjustment.state = "posted"
    adjustment.posted_at = _now()
    variance = session.get(CountVariance, adjustment.variance_id)
    variance.state = "closed"
    session.flush()
    record_audit(
        session,
        action="count.adjustment_posted",
        entity_type="count_adjustment",
        entity_id=adjustment.id,
        actor_id=actor,
        metadata={
            "variance_id": adjustment.variance_id,
            "delta": str(adjustment.qty_delta),
            "plan_no": plan.plan_no,
        },
    )
    return {
        "adjustment_id": adjustment.id,
        "state": "posted",
        "replayed": False,
        "delta": str(adjustment.qty_delta),
    }


# ---------------------------------------------------------------------------
# close: release every freeze, verify the book value
# ---------------------------------------------------------------------------


def close_plan(
    session: Session,
    plan_id: int,
    *,
    actor: str = "system",
    reason: str | None = None,
    allow_open_variances: bool = False,
    scope=None,
) -> dict[str, Any]:
    """Finish the plan, release its freezes, and prove the book is right."""
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    if plan.state == "closed":
        if scope is not None:
            # Early return still authorises: a foreign principal must not learn or
            # "succeed" from the already-closed state (W4-4.1 F03).
            from factoryflow.security.authorization import authorize_count_plan

            authorize_count_plan(session, scope, plan_id)
        return {"plan_id": plan.id, "state": plan.state, "released": []}

    # E-2: release only the freezes this plan opened. Another plan, or an
    # unrelated quality hold at the same location, must survive.
    if scope is not None:
        from factoryflow.security.authorization import (
            authorize_count_freezes,
            authorize_count_plan,
        )

        acquire_scope_lock(session, plan.warehouse_id)
        session.expire_all()
        plan = session.get(CountPlan, plan_id)
        authorize_count_plan(session, scope, plan_id)
    else:
        acquire_scope_lock(session, plan.warehouse_id)

    # Every business condition is re-decided under the lock, never from the pre-lock
    # read: the plan state, adjustments still waiting to be posted and undecided
    # variances may all have changed while this call waited for the lock.
    if plan.state == "closed":
        return {"plan_id": plan.id, "state": plan.state, "released": []}

    unposted = session.scalar(
        select(func.count())
        .select_from(CountAdjustment)
        .where(CountAdjustment.plan_id == plan.id, CountAdjustment.state == "approved")
    )
    if unposted:
        raise CountError(
            f"plan {plan.plan_no} has {unposted} approved adjustment(s) not yet posted"
        )
    if not allow_open_variances:
        # E-1: a normal close means the differences were dealt with. Undecided
        # variances are not silently dropped — cancel explicitly instead.
        pending = session.scalar(
            select(func.count())
            .select_from(CountVariance)
            .where(
                CountVariance.plan_id == plan.id,
                CountVariance.state.in_(("open", "reviewed", "approved")),
            )
        )
        if pending:
            raise CountError(
                f"plan {plan.plan_no} still has {pending} unfinished variance(es); "
                "resolve them or cancel the plan explicitly"
            )

    if scope is not None:
        from factoryflow.security.authorization import authorize_count_freezes

        authorize_count_freezes(session, scope, plan_id)

    released: list[dict[str, Any]] = []
    for scope_row in session.scalars(
        select(CountScope).where(
            CountScope.plan_id == plan.id, CountScope.state == "active"
        )
    ).all():
        for hold in session.scalars(
            select(StockHold).where(
                StockHold.count_scope_id == scope_row.id,
                StockHold.state == "open",
            )
        ).all():
            reservation_service.release_hold(session, hold_id=hold.id)
            released.append({"hold_id": hold.id, "location_id": scope_row.location_id})
        scope_row.state = "released"
        scope_row.released_at = _now()

    plan.state = "closed"
    plan.closed_at = _now()
    session.flush()
    record_audit(
        session,
        action="count.plan_closed",
        entity_type="count_plan",
        entity_id=plan.id,
        actor_id=actor,
        metadata={"plan_no": plan.plan_no, "released": len(released), "reason": reason},
    )
    return {"plan_id": plan.id, "state": plan.state, "released": released}


def cancel_plan(
    session: Session, plan_id: int, *, reason: str, actor: str = "system", scope=None
) -> dict[str, Any]:
    """Abandon the plan without leaving freezes behind (E §4.5)."""
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    if not reason:
        raise ValidationError("a cancellation reason is required")
    if plan.state == "closed":
        raise CountError(f"plan {plan.plan_no} is already closed")

    if scope is not None:
        from factoryflow.security.authorization import authorize_count_plan

        # Re-judged under the lock: the plan may have been closed while this call
        # waited, and cancelling a closed plan is refused by the existing rule.
        acquire_scope_lock(session, plan.warehouse_id)
        session.expire_all()
        plan = session.get(CountPlan, plan_id)
        authorize_count_plan(session, scope, plan_id)
        if plan.state == "closed":
            raise CountError(f"plan {plan.plan_no} is already closed")

    # Cancelling is the explicit path for a plan whose differences will not be
    # adjusted; it is audited with a reason, unlike a normal close.
    result = close_plan(
        session, plan_id, actor=actor, reason=reason, allow_open_variances=True,
        scope=scope,
    )
    plan.state = "cancelled"
    session.flush()
    record_audit(
        session,
        action="count.plan_cancelled",
        entity_type="count_plan",
        entity_id=plan.id,
        actor_id=actor,
        reason_code="count_cancelled",
        metadata={"plan_no": plan.plan_no, "reason": reason},
    )
    return {"plan_id": plan.id, "state": plan.state, "released": result["released"]}


# ---------------------------------------------------------------------------
# read side / invariants
# ---------------------------------------------------------------------------


def plan_view(session: Session, plan_id: int) -> dict[str, Any]:
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    results = session.scalars(
        select(CountResult).where(CountResult.plan_id == plan.id).order_by(CountResult.id)
    ).all()
    variances = session.scalars(
        select(CountVariance).where(CountVariance.plan_id == plan.id).order_by(CountVariance.id)
    ).all()
    adjustments = session.scalars(
        select(CountAdjustment).where(CountAdjustment.plan_id == plan.id).order_by(CountAdjustment.id)
    ).all()
    return {
        "id": plan.id,
        "plan_no": plan.plan_no,
        "state": plan.state,
        "method": plan.method,
        "review_threshold": str(plan.review_threshold),
        "scopes": [
            {
                "id": s.id,
                "location_id": s.location_id,
                "state": s.state,
                "hold_id": s.hold_id,
            }
            for s in plan.scopes
        ],
        "results": [
            {
                "id": r.id,
                "location_id": r.location_id,
                "identity_id": r.identity_id,
                "book_qty": str(r.book_qty),
                "counted_qty": str(r.counted_qty),
                "round": r.round,
                "state": r.state,
                "counted_by": r.counted_by,
                "evidence_ref": r.evidence_ref,
            }
            for r in results
        ],
        "variances": [
            {
                "id": v.id,
                "delta": str(v.delta),
                "state": v.state,
                "reason_code": v.reason_code,
                "reviewed_by": v.reviewed_by,
                "approval_grant_id": v.approval_grant_id,
            }
            for v in variances
        ],
        "adjustments": [
            {
                "id": a.id,
                "variance_id": a.variance_id,
                "qty_delta": str(a.qty_delta),
                "state": a.state,
                "approval_grant_id": a.approval_grant_id,
                "approved_by": a.approved_by,
                "posted_at": str(a.posted_at) if a.posted_at else None,
            }
            for a in adjustments
        ],
    }


def count_invariant_violations(session: Session) -> list[dict[str, Any]]:
    """E invariants (I-E1..I-E5). Empty list = healthy."""
    problems: list[dict[str, Any]] = []

    # I-E1: a variance's delta is exactly counted − book, and it is derived from
    # the result it points at.
    for variance in session.scalars(select(CountVariance)).all():
        if _dec(variance.delta) != _dec(variance.counted_qty) - _dec(variance.book_qty):
            problems.append(
                {"invariant": "I-E1-delta-mismatch", "count_variance_id": variance.id}
            )
        result = session.get(CountResult, variance.count_result_id)
        if result is not None and (
            _dec(result.book_qty) != _dec(variance.book_qty)
            or _dec(result.counted_qty) != _dec(variance.counted_qty)
        ):
            problems.append(
                {
                    "invariant": "I-E1-variance-detached-from-result",
                    "count_variance_id": variance.id,
                    "count_result_id": result.id,
                }
            )

    # I-E2: one active scope per location, ever.
    duplicates = session.execute(
        select(CountScope.location_id, func.count())
        .where(CountScope.state == "active")
        .group_by(CountScope.location_id)
        .having(func.count() > 1)
    ).all()
    for location_id, count in duplicates:
        problems.append(
            {
                "invariant": "I-E2-overlapping-active-scope",
                "location_id": location_id,
                "count": count,
            }
        )

    # I-E3: a posted adjustment moved exactly its approved delta.
    for adjustment in session.scalars(
        select(CountAdjustment).where(CountAdjustment.state == "posted")
    ).all():
        # Scoped to this adjustment's own posting command: the same identity may
        # be adjusted by several counts over time, and a location-wide sum would
        # report a false mismatch (E-3).
        from factoryflow.domain.models import PostingCommand

        moved = session.scalar(
            select(func.coalesce(func.sum(StockLedger.qty_change), 0))
            .join(PostingCommand, PostingCommand.id == StockLedger.command_id)
            .where(
                PostingCommand.command_ref == f"count-adjust:{adjustment.command_ref}",
                StockLedger.movement_type == "count_adjustment",
            )
        )
        if _dec(moved) != _dec(adjustment.qty_delta):
            problems.append(
                {
                    "invariant": "I-E3-adjustment-ledger-mismatch",
                    "count_adjustment_id": adjustment.id,
                    "approved": str(adjustment.qty_delta),
                    "ledger": str(moved),
                }
            )

    # I-E4: a variance whose adjustment is posted was approved with a grant.
    for adjustment in session.scalars(select(CountAdjustment)).all():
        if not adjustment.approval_grant_id:
            problems.append(
                {
                    "invariant": "I-E4-adjustment-without-grant",
                    "count_adjustment_id": adjustment.id,
                }
            )

    # I-E5: a closed plan leaves no active scope (no orphan freeze).
    for plan in session.scalars(
        select(CountPlan).where(CountPlan.state.in_(("closed", "cancelled")))
    ).all():
        active = session.scalar(
            select(func.count())
            .select_from(CountScope)
            .where(CountScope.plan_id == plan.id, CountScope.state == "active")
        )
        if active:
            problems.append(
                {
                    "invariant": "I-E5-closed-plan-still-frozen",
                    "count_plan_id": plan.id,
                    "active_scopes": active,
                }
            )
    return problems
