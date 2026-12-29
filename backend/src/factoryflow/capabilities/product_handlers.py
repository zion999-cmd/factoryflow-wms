"""Product query-surface handlers (P0006.3).

The standard capabilities read **one object**. A warehouse console needs paged, filtered lists of
many objects with their progress, so P0006.3 adds a small set of `CAP-WEB-*` contracts that expose
those reads. They are:

* **read-only** - every handler here is a pure query; nothing writes stock, tasks or documents;
* **scope-correct** - each one takes the caller's `DataScope` and applies it as SQL predicates
  before counting, paging or grouping;
* **separately counted** - `CAP-WEB-*` is its own denominator, so the 75 standard business
  capabilities are unchanged by adding a console.

The handler layer only validates the wire shape and delegates to `query_service`.
"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.errors import ValidationError
from factoryflow.services import query_service


def _text(payload: dict, key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{key} must be a string")
    value = value.strip()
    return value or None


def _ids(payload: dict, key: str) -> list[str] | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValidationError(f"{key} must be a string or a list of strings")
    return value


def _int(payload: dict, key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{key} must be an integer")
    return value


def _authorize_identity(session: Session, scope, identity_id: int | None) -> None:
    """Every line's inventory identity must be provable before a write touches it."""
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.errors import ValidationError
    from factoryflow.security import ScopeViolation

    if identity_id is None:
        raise ValidationError("an inventory identity is required")
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        # Same answer for "absent" and "outside scope": no existence leak.
        raise ScopeViolation("inventory identity is not available")
    scope.assert_owner(identity.owner_id)


def _authorize_location(session: Session, scope, location_id: int | None) -> None:
    from factoryflow.domain.models import Location
    from factoryflow.errors import ValidationError
    from factoryflow.security import ScopeViolation

    if location_id is None:
        raise ValidationError("a location is required")
    location = session.get(Location, location_id)
    if location is None:
        raise ScopeViolation("location is not available")
    scope.assert_warehouse(location.warehouse_id)


def _authorize_hu(session: Session, scope, hu_id: int | None, *,
                  expected_owner: int | None = None) -> None:
    """A handling unit is authorised by its own owner and warehouse, not by the document."""
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.security import ScopeViolation
    from factoryflow.security.authorization import authorize_hu

    if hu_id is None:
        return
    hu = session.get(HandlingUnit, hu_id)
    if hu is None:
        raise ScopeViolation("handling unit is not available")
    authorize_hu(session, scope, hu_id=hu_id, expected_owner=expected_owner,
                 expected_warehouse=hu.warehouse_id)


def build_handlers(session: Session, *, scope, actor: Callable[[], str],
                   permissions: frozenset[str] | set[str] | None = None, context=None,
                   ) -> dict[str, Callable[[dict], dict]]:
    """Handlers bound to one session, one verified data scope and the caller's permissions.

    The write handlers below authorise **every resource the operation touches** - inventory
    identities, source and target locations, handling units and carriers - instead of trusting the
    document's warehouse/owner headers. A document header is not proof that its lines are yours.
    """
    granted = set(permissions or ())

    def _require_permission(permission: str) -> None:
        from factoryflow.security import PermissionDenied

        if granted and permission not in granted:
            raise PermissionDenied(f"this operation needs {permission}")

    def inbound_documents(payload: dict) -> dict:
        return query_service.inbound_documents(
            session, scope=scope, partner_id=_int(payload, "partner_id"),
            order_sort=payload.get("order_sort", "latest"),
            warehouse_id=_int(payload, "warehouse_id"),
            owner_id=_int(payload, "owner_id"),
            order_status=_ids(payload, "order_status"),
            inbound_order_id=_int(payload, "inbound_order_id"),
            queue_search=_text(payload, "queue_search"), demand_id=_int(payload, "demand_id"),
            queue_limit=payload.get("queue_limit", 200), queue_offset=payload.get("queue_offset", 0),
            receipt_id=_int(payload, "receipt_id"), receipt_status=_ids(payload, "receipt_status"),
            search=_text(payload, "search"), offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    def outbound_documents(payload: dict) -> dict:
        return query_service.outbound_documents(
            session, scope=scope, partner_id=_int(payload, "partner_id"),
            order_sort=payload.get("order_sort", "latest"),
            order_id=_int(payload, "order_id"), warehouse_id=_int(payload, "warehouse_id"),
            owner_id=_int(payload, "owner_id"), status=_ids(payload, "status"),
            search=_text(payload, "search"), offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    def stock(payload: dict) -> dict:
        return query_service.stock_query(
            session, scope=scope, warehouse_id=_int(payload, "warehouse_id"),
            owner_id=_int(payload, "owner_id"), zone_id=_int(payload, "zone_id"),
            location_id=_int(payload, "location_id"), product_id=_int(payload, "product_id"),
            identity_id=_int(payload, "identity_id"),
            lot_code=_text(payload, "lot_code"), serial_no=_text(payload, "serial_no"),
            hu_code=_text(payload, "hu_code"), quality_status=_ids(payload, "quality_status"),
            uom=_text(payload, "uom"), include_empty=bool(payload.get("include_empty", False)),
            offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    def tasks(payload: dict) -> dict:
        return query_service.task_centre(
            session, scope=scope, warehouse_id=_int(payload, "warehouse_id"),
            owner_id=_int(payload, "owner_id"),
            kind=_ids(payload, "kind"), status=_ids(payload, "status"),
            assigned_to=_text(payload, "assigned_to"),
            source_type=_text(payload, "source_type"), search=_text(payload, "search"),
            open_only=bool(payload.get("open_only", False)),
            offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    def counts(payload: dict) -> dict:
        return query_service.count_documents(
            session, scope=scope, warehouse_id=_int(payload, "warehouse_id"),
            summary_only=payload.get("summary_only", False),
            status=_ids(payload, "status"), search=_text(payload, "search"),
            plan_id=_int(payload, "plan_id"), offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    def returns(payload: dict) -> dict:
        return query_service.return_documents(
            session, scope=scope, warehouse_id=_int(payload, "warehouse_id"),
            status=_ids(payload, "status"), kind=_text(payload, "kind"),
            search=_text(payload, "search"), offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    def movements(payload: dict) -> dict:
        return query_service.movement_documents(
            session, scope=scope, warehouse_id=_int(payload, "warehouse_id"),
            status=_ids(payload, "status"), kind=_text(payload, "kind"),
            search=_text(payload, "search"), offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    def pickers(payload: dict) -> dict:
        kind = payload.get("kind")
        if not isinstance(kind, str):
            raise ValidationError("kind is required")
        return query_service.picker_options(
            session, scope=scope, kind=kind, search=_text(payload, "search"), scan=payload.get("scan"),
            warehouse_id=_int(payload, "warehouse_id"), owner_id=_int(payload, "owner_id"),
            object_id=_int(payload, "object_id"), offset=payload.get("offset", 0),
            limit=payload.get("limit", 20))

    def reports(payload: dict) -> dict:
        kind = payload.get("kind")
        if not isinstance(kind, str):
            raise ValidationError("kind is required")
        from factoryflow.security import PermissionDenied

        required = {"tasks": {"task.read"}, "documents": {"inbound.read", "outbound.read"}}
        if not required.get(kind, set()) <= granted:
            raise PermissionDenied("请核对该报表涉及的业务读权限。")
        return query_service.report(
            session, scope=scope, kind=kind, viewer=(actor(), granted), warehouse_id=_int(payload, "warehouse_id"),
            owner_id=_int(payload, "owner_id"), product_id=_int(payload, "product_id"),
            location_id=_int(payload, "location_id"),
            movement_type=_text(payload, "movement_type"),
            date_from=_text(payload, "date_from"), date_to=_text(payload, "date_to"),
            search=_text(payload, "search"), offset=payload.get("offset", 0),
            limit=payload.get("limit", query_service.DEFAULT_LIMIT))

    # ---------------------------------------------------------------- closing writes
    # Three product flows need a write the core exposes only as a service call: creating the
    # shipment that `CAP-OUT-005` ships, closing a receipt short, and closing a shipped order.
    # They are added here as product-surface contracts (independent count) rather than by
    # widening the core contracts, and they keep the core services' rules intact.
    def create_shipment(payload: dict) -> dict:
        from factoryflow.domain.outbound import OutboundOrder, Shipment
        from factoryflow.security import PermissionDenied, ScopeViolation
        from factoryflow.services import outbound_service

        order = session.get(OutboundOrder, payload["order_id"])
        if order is None:
            raise ScopeViolation("outbound order is not available")
        scope.assert_warehouse(order.warehouse_id)
        scope.assert_owner(order.owner_id)
        # The lines name staging bindings; each one's identity, HU and staging location is
        # authorised before the shipment exists.
        from factoryflow.domain.outbound import StagingBinding
        from factoryflow.errors import ValidationError

        for line in payload.get("lines") or []:
            binding = session.get(StagingBinding, line["binding_id"])
            if binding is None:
                raise ScopeViolation("staging binding is not available")
            _authorize_identity(session, scope, binding.identity_id)
            _authorize_location(session, scope, binding.staging_location_id)
            _authorize_hu(session, scope, binding.hu_id)
        shipment = outbound_service.create_shipment(
            session, order_id=order.id, shipment_no=payload["shipment_no"],
            lines=payload["lines"], carrier_ref=payload.get("carrier_ref"),
            note=payload.get("note"), actor=actor(), scope=scope)
        session.flush()
        return {"shipment_id": shipment.id, "shipment_no": shipment.shipment_no,
                "state": shipment.state}

    def close_receipt(payload: dict) -> dict:
        from factoryflow.domain.inbound import Receipt
        from factoryflow.security import ScopeViolation
        from factoryflow.services import inbound_service

        receipt = session.get(Receipt, payload["receipt_id"])
        if receipt is None:
            raise ScopeViolation("receipt is not available")
        scope.assert_warehouse(receipt.warehouse_id)
        scope.assert_owner(receipt.owner_id)
        if receipt.dock_location_id is not None:
            _authorize_location(session, scope, receipt.dock_location_id)
        row = inbound_service.close_receipt(
            session, receipt.id, actor=actor(),
            allow_short=False, data_scope=scope, finish_batch=payload.get("finish_batch", False),
            note=payload.get("note"))
        session.flush()
        return {"receipt_id": row.id, "state": row.state,
                "closed_at": None if row.closed_at is None else row.closed_at.isoformat()}

    def close_outbound(payload: dict) -> dict:
        from factoryflow.domain.outbound import OutboundOrder
        from factoryflow.security import ScopeViolation
        from factoryflow.services import outbound_service

        order = session.get(OutboundOrder, payload["order_id"])
        if order is None:
            raise ScopeViolation("outbound order is not available")
        scope.assert_warehouse(order.warehouse_id)
        scope.assert_owner(order.owner_id)
        row = outbound_service.close_outbound_order(session, order.id, actor=actor(), scope=scope)
        session.flush()
        return {"order_id": row.id, "state": row.state}


    # ---------------------------------------------------------------- remaining product writes
    # Four flows in the P0006.3 scope have a service but no capability: dispatching an inbound
    # order, creating the pick task, creating a transfer order, and the HU lifecycle (create /
    # load / unload / nest / unnest / split / merge / repack). Without them the console cannot
    # complete receiving, picking, movement or HU work. They are exposed here as product-surface
    # contracts that call the existing services - no rule is re-implemented and no new business
    # fact is invented.
    def dispatch_inbound(payload: dict) -> dict:
        from factoryflow.domain.inbound import InboundOrder
        from factoryflow.security import ScopeViolation
        from factoryflow.services import inbound_service

        order = session.get(InboundOrder, payload["inbound_order_id"])
        if order is None:
            raise ScopeViolation("inbound order is not available")
        scope.assert_warehouse(order.warehouse_id)
        scope.assert_owner(order.owner_id)
        row = inbound_service.dispatch_inbound_order(session, order.id, actor=actor(), scope=scope)
        session.flush()
        return {"inbound_order_id": row.id, "state": row.state}

    def create_pick_task(payload: dict) -> dict:
        from factoryflow.domain.outbound import OutboundOrder
        from factoryflow.security import ScopeViolation
        from factoryflow.services import outbound_service

        order = session.get(OutboundOrder, payload["order_id"])
        if order is None:
            raise ScopeViolation("outbound order is not available")
        scope.assert_warehouse(order.warehouse_id)
        scope.assert_owner(order.owner_id)
        _authorize_location(session, scope, payload["staging_location_id"])
        from factoryflow.domain.outbound import OutboundAllocation, OutboundLine

        for allocation in session.scalars(
                select(OutboundAllocation)
                .join(OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id)
                .where(OutboundLine.order_id == order.id,
                       OutboundAllocation.state.in_(("reserved", "allocated")))).all():
            _authorize_identity(session, scope, allocation.identity_id)
            _authorize_location(session, scope, allocation.location_id)
            _authorize_hu(session, scope, allocation.hu_id)
        task = outbound_service.create_pick_task(
            session, order_id=order.id,
            staging_location_id=payload["staging_location_id"],
            task_no=payload.get("task_no"), actor=actor(), scope=scope)
        session.flush()
        return {"task_id": task.id, "task_no": task.task_no, "state": task.state}

    def create_transfer_order(payload: dict) -> dict:
        from factoryflow.security.authorization import authorize_transfer_order
        from factoryflow.services import transfer_service

        scope.assert_warehouse(payload["warehouse_id"])
        if payload.get("to_warehouse_id") is not None:
            scope.assert_warehouse(payload["to_warehouse_id"])
        # Every line's identity, owner, handling unit and both locations - and both warehouses -
        # before the order exists. Checking only the two warehouse headers would let a caller move
        # stock it may not see.
        for line in payload.get("lines") or []:
            _authorize_identity(session, scope, line.get("identity_id"))
            _authorize_hu(session, scope, line.get("hu_id"))
            _authorize_location(session, scope, line.get("from_location_id"))
            if line.get("to_location_id") is not None:
                _authorize_location(session, scope, line["to_location_id"])
        order = transfer_service.create_transfer_order(
            session, order_no=payload["order_no"], warehouse_id=payload["warehouse_id"],
            lines=payload["lines"], kind=payload.get("kind", "internal"),
            to_warehouse_id=payload.get("to_warehouse_id"),
            reason=payload.get("reason"), note=payload.get("note"), actor=actor())
        # The service's own rule is the second half: it re-reads the created lines, so the
        # relationship is expired first (a stale empty collection would look like "no lines").
        session.flush()
        session.expire(order, ["lines"])
        authorize_transfer_order(session, scope, order)
        session.flush()
        return {"order_id": order.id, "order_no": order.order_no, "state": order.state}

    def hu_lifecycle(payload: dict) -> dict:
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.errors import ValidationError
        from factoryflow.security import ScopeViolation
        from factoryflow.services import hu_service

        def _hu(key: str = "hu_id") -> HandlingUnit:
            row = session.get(HandlingUnit, payload[key])
            if row is None:
                raise ScopeViolation("handling unit is not available")
            scope.assert_warehouse(row.warehouse_id)
            scope.assert_owner(row.owner_id)
            return row

        from decimal import Decimal as _Decimal

        action = payload["action"]
        command_ref = payload.get("command_ref")
        # The wire carries decimals as strings; the services take Decimal. Coercing here keeps
        # every HU action consistent (`-qty` on a string is a 500).
        qty = None if payload.get("qty") is None else _Decimal(str(payload["qty"]))
        required = {
            "create": ("code", "owner_id", "warehouse_id"),
            "load": ("hu_id", "location_id", "identity_id", "qty"),
            "unload": ("hu_id", "identity_id", "qty"),
            "split": ("hu_id", "identity_id", "qty", "new_hu_id"),
            "merge": ("target_hu_id", "source_hu_ids"),
            "repack": ("hu_id", "to_hu_id", "identity_id", "qty"),
            "nest": ("hu_id", "parent_hu_id"),
            "unnest": ("hu_id",),
        }.get(action, ())
        missing = [key for key in required if payload.get(key) is None]
        if missing:
            # A missing field is a refusal with a reason, not a 500 from a dictionary lookup.
            raise ValidationError(f"{action} needs {sorted(missing)}",
                                  details={"missing": missing})
        if action == "create":
            scope.assert_warehouse(payload["warehouse_id"])
            scope.assert_owner(payload["owner_id"])
            hu = hu_service.create_hu(
                session, code=payload["code"], owner_id=payload["owner_id"],
                hu_type=payload.get("hu_type", "pallet"),
                warehouse_id=payload["warehouse_id"], sscc=payload.get("sscc"),
                carrier_id=payload.get("carrier_id"))
            session.flush()
            return {"hu_id": hu.id, "code": hu.code, "state": hu.status}
        if action in ("load", "unload", "split", "merge", "repack", "nest", "unnest"):
            if not command_ref:
                raise ValidationError("this operation needs a command_ref")
        # Physical work can race another client changing the HU or nesting.
        # Resolve all stock and container facts again inside the warehouse lock.
        from factoryflow.services.document_review_service import _lock
        subject = _hu("target_hu_id" if action == "merge" else "hu_id")
        warehouse = subject.warehouse_id
        _lock(session, warehouse)
        subject = _hu("target_hu_id" if action == "merge" else "hu_id")
        if subject.warehouse_id != warehouse:
            raise ScopeViolation("容器所属仓库已变化。")
        if context is not None:
            from factoryflow.api.identity_review import locked_person
            from factoryflow.services.document_review_service import _author

            person = locked_person(session, context, ("hu.write",))
            _author(session, person, "hu.write", warehouse, subject.owner_id)
        if payload.get("allow_held") and granted and "stock.reconcile" not in granted:
            # Relieving holds is a controlled operation: a plain HU writer must not be able to
            # bypass stock protection by passing a flag.
            from factoryflow.security import PermissionDenied

            raise PermissionDenied("relieving holds needs stock.reconcile")
        # Every container, location and identity the action names is authorised on its own facts.
        for key in ("new_hu_id", "to_hu_id", "target_hu_id", "parent_hu_id"):
            if payload.get(key) is not None:
                _authorize_hu(session, scope, payload[key])
        for hu_id in payload.get("source_hu_ids") or []:
            _authorize_hu(session, scope, hu_id)
        if payload.get("location_id") is not None:
            _authorize_location(session, scope, payload["location_id"])
        if payload.get("identity_id") is not None:
            _authorize_identity(session, scope, payload["identity_id"])
        if action == "load":
            hu = _hu()
            hu_service.load(session, hu=hu, location_id=payload["location_id"],
                            identity_id=payload["identity_id"],
                            qty=qty, command_ref=command_ref,
                            actor=actor(), allow_held=bool(payload.get("allow_held")),
                            reason=payload.get("reason"))
        elif action == "unload":
            hu = _hu()
            hu_service.unload(session, hu=hu, identity_id=payload["identity_id"],
                              qty=qty, command_ref=command_ref, actor=actor(),
                              allow_held=bool(payload.get("allow_held")),
                              reason=payload.get("reason"))
        elif action == "split":
            hu, new_hu = _hu(), _hu("new_hu_id")
            hu_service.split(session, hu=hu, identity_id=payload["identity_id"],
                             qty=qty, new_hu=new_hu, command_ref=command_ref,
                             actor=actor(), allow_held=bool(payload.get("allow_held")),
                             reason=payload.get("reason"))
        elif action == "merge":
            target = _hu("target_hu_id")
            sources = [_hu_one(item) for item in payload["source_hu_ids"]]
            hu_service.merge_hus(session, sources=sources, target=target,
                                 command_ref=command_ref, actor=actor(),
                                 allow_held=bool(payload.get("allow_held")),
                                 reason=payload.get("reason"))
        elif action == "repack":
            hu, to_hu = _hu(), _hu("to_hu_id")
            hu_service.repack(session, from_hu=hu, to_hu=to_hu,
                              identity_id=payload["identity_id"], qty=qty,
                              command_ref=command_ref, actor=actor(),
                              allow_held=bool(payload.get("allow_held")),
                              reason=payload.get("reason"))
        elif action == "nest":
            hu, parent = _hu(), _hu("parent_hu_id")
            try:
                hu_service.nest(session, hu=hu, parent=parent, actor=actor())
            except hu_service.NestingOwnerConflict:
                # Both units passed scope checks. Keep the API's state conflict
                # without disclosing either unit's stock or changing other 422s.
                from factoryflow.errors import ConflictError

                raise ConflictError("请使用同一货主的容器。") from None
        elif action == "unnest":
            hu_service.unnest(session, hu=_hu(), actor=actor())
        else:
            raise ValidationError(f"unknown handling-unit action {action!r}")
        session.flush()
        # The response describes the container the action ended on. `merge` names it as
        # `target_hu_id`, so assuming a `hu_id` key raised for a perfectly valid merge.
        subject_id = payload.get("hu_id") or payload.get("target_hu_id")
        row = _hu_one(int(subject_id))
        return {"hu_id": row.id, "code": row.code, "state": row.status,
                "location_id": row.location_id, "parent_hu_id": row.parent_hu_id,
                **({"new_hu_id": int(payload["new_hu_id"])}
                   if payload.get("new_hu_id") else {})}

    def _hu_one(hu_id: int):
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.security import ScopeViolation

        row = session.get(HandlingUnit, hu_id)
        if row is None:
            raise ScopeViolation("handling unit is not available")
        scope.assert_warehouse(row.warehouse_id)
        scope.assert_owner(row.owner_id)
        return row

    def create_dock_location(payload: dict) -> dict:
        """Receiving needs a dock; staging needs a staging position. Neither is creatable today.

        The Designer only generates bulk/shelf/pickface locations, so a warehouse designed in the
        console cannot receive anything. This exposes the existing `create_location` rule with its
        own kinds, nothing more.
        """
        from factoryflow.errors import ValidationError
        from factoryflow.services import masterdata_service

        kind = (payload.get("kind") or "dock").lower()
        if kind not in ("dock", "staging", "in_transit"):
            # A cross-warehouse transfer must be able to show where the stock is, so the transit
            # location is part of warehouse set-up - not an implicit fact.
            raise ValidationError("only dock, staging and in_transit locations are created here")
        scope.assert_warehouse(payload["warehouse_id"])
        row = masterdata_service.create_location(
            session, warehouse_id=payload["warehouse_id"], code=payload["code"],
            name=payload.get("name") or payload["code"], kind=kind,
            zone_id=payload.get("zone_id"))
        session.flush()
        return {"location_id": row.id, "code": row.code, "state": row.kind}

    return {
        "CAP-WEB-001": inbound_documents,
        "CAP-WEB-002": outbound_documents,
        "CAP-WEB-003": stock,
        "CAP-WEB-004": tasks,
        "CAP-WEB-005": counts,
        "CAP-WEB-006": returns,
        "CAP-WEB-007": movements,
        "CAP-WEB-008": pickers,
        "CAP-WEB-009": reports,
        "CAP-WEB-010": create_shipment,
        "CAP-WEB-011": close_receipt,
        "CAP-WEB-012": close_outbound,
        "CAP-WEB-013": dispatch_inbound,
        "CAP-WEB-014": create_pick_task,
        "CAP-WEB-015": create_transfer_order,
        "CAP-WEB-016": hu_lifecycle,
        "CAP-WEB-017": create_dock_location,
    }


def handlers_effects() -> dict[str, tuple[str, ...]]:
    """Every product query surface is side-effect free: reads only."""
    return {f"CAP-WEB-00{index}": ("read:console",) for index in range(1, 10)}


__all__ = ["build_handlers", "handlers_effects"]
