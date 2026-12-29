"""Capture the identity of actual inserts within a single authenticated transaction."""

from contextlib import contextmanager
from sqlalchemy import event, inspect, select
from factoryflow.domain.business_origin import BusinessOrigin
from factoryflow.identity import AppPrincipal, AppPrincipalRole, AppRole

SOURCES = frozenset(
    """
stock_ledger strategy_run quality_transition receipt_variance inbound_order receipt receipt_confirmation putaway_demand warehouse_task task_execution task_evidence
production_order production_event production_notice production_disposition outbound_order outbound_allocation staging_binding staging_pack_event shipment
stock_incident incident_action count_plan count_result count_variance count_adjustment integration_inbox integration_release
integration_outbox integration_check flow_revision flow_event
""".split()
)


@contextmanager
def capture(db, record, payload, context, capability_id):
    inserted = []

    def collect(session, ctx):
        inserted.extend(
            obj for obj in session.new if getattr(obj, "__tablename__", None) in SOURCES
        )

    event.listen(db, "after_flush", collect)
    try:
        yield
        db.flush()
    finally:
        event.remove(db, "after_flush", collect)
    # A nested SAVEPOINT may have been rolled back and the caller may still succeed.
    keys = {(obj.__tablename__, obj.id) for obj in inserted if inspect(obj).persistent}
    if not keys:
        return
    roles = list(
        db.scalars(
            select(AppRole.code)
            .select_from(AppPrincipal)
            .join(AppPrincipalRole, AppPrincipalRole.principal_id == AppPrincipal.id)
            .join(AppRole, AppRole.id == AppPrincipalRole.role_id)
            .where(
                AppPrincipal.code == context.principal.principal_id,
                AppRole.active.is_(True),
            )
            .order_by(AppRole.code)
        )
    )
    action = payload.get("action")
    for source, row_id in sorted(keys):
        db.add(
            BusinessOrigin(
                source=source,
                row_id=row_id,
                command_id=record.id if record is not None else None,
                capability_id=capability_id,
                actor=context.principal.principal_id,
                actor_type=context.principal.principal_type.value,
                delegated_by=getattr(context.delegation, "delegator_id", None),
                operation=action
                if isinstance(action, str) and len(action) <= 64
                else None,
                roles=roles,
            )
        )
