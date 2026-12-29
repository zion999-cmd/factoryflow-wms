"""Bind conditional reads to their original inputs without storing request bodies."""

from factoryflow.security import PermissionDenied
from factoryflow.security.authorization import DataScope


def _proof(valid):
    if not valid:
        raise PermissionDenied("原命令授权依据不完整，请按当前权限重新核实。")


def _schedule(record, ctx, n, payload):
    from factoryflow.capabilities.schedules import receipt_actions
    from factoryflow.services import duty

    result = record.result
    _proof(isinstance(result, dict) and isinstance(result.get("data"), dict))
    action = result.get("action")
    if payload is not None:
        record.receipt_basis = {"kind": payload["kind"], "action": action}
    basis = record.receipt_basis
    data = result["data"]
    # Prior write handlers returned the original scope and kind in their own
    # receipt. Prior reads, especially empty polls, have no such guarantee.
    if basis is None and n in (2, 4, 5):
        basis = {"kind": data.get("kind"), "action": action}
    _proof(isinstance(basis, dict) and set(basis) == {"action", "kind"})
    kind = basis["kind"]
    _proof(isinstance(kind, str) and kind in duty.KINDS)
    _proof(isinstance(action, str) and action == basis["action"])
    _proof(action in receipt_actions(n) and (n != 5 or kind == "cycle"))
    wh, owner = record.warehouse_id, record.owner_id
    _proof(type(wh) is int and wh > 0 and type(owner) is int and owner > 0)
    required = duty.authorize(ctx, n, basis)
    scope = DataScope.from_context(ctx)
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    if n in (2, 4, 5) or action == "preview":
        _proof(
            (data.get("warehouse_id"), data.get("owner_id"), data.get("kind"))
            == (wh, owner, kind)
        )
    return required


def authorize(db, record, ctx, contract, *, payload=None):
    """Same policy after successful execution and before disclosing any cached result."""
    key = record.capability_id
    from factoryflow.capabilities.business_reasons import USES

    classified = key in USES and isinstance(record.result, dict) and "business_reason" in record.result
    if payload is not None and key in USES:
        _proof(classified == ("business_reason" in payload))
    usage = (key == "CAP-CFG-001" and isinstance(record.result, dict)
             and record.result.get("action") == "my_uses")
    events = (key == "CAP-AUD-003" and isinstance(record.result, dict)
              and record.result.get("action") == "events")
    evidence_right = None
    if key == "CAP-DOC-004" and isinstance(record.result, dict) and record.result.get("action") == "handover":
        _proof(not ctx.delegation and ctx.principal.principal_type.value == "user")
        evidence_right = "inbound.read"
    if key == "CAP-RES-013":
        from factoryflow.services.strategy_evidence import EVENTS
        action = record.result.get("action") if isinstance(record.result, dict) else None
        if action in EVENTS:
            _proof(payload is None or action == payload.get("action"))
            evidence_right = EVENTS[action][1]
    binding = False
    if key in {"CAP-IN-006", "CAP-OUT-001", "CAP-CFG-007"}:
        field = "classification" if key == "CAP-CFG-007" else "partner"
        if payload is not None and field in payload:
            record.receipt_basis = {"reference": field}
        if record.receipt_basis is not None:
            _proof(record.receipt_basis == {"reference": field})
            binding = True
    shared_import = False
    if key in {"CAP-CFG-008", "CAP-CFG-009"}:
        from factoryflow.services.onboarding_service import SHARED_DATASETS, DATASETS

        _proof(isinstance(record.result, dict) and record.result.get("dataset") in DATASETS)
        dataset = record.result["dataset"]
        template = key == "CAP-CFG-008" and record.result.get("action") == "template"
        if payload is not None:
            _proof(dataset == payload.get("dataset") and template == bool(payload.get("template")))
        shared_import = not template and dataset in SHARED_DATASETS
    flow = (key in {"CAP-DOC-005", "CAP-DOC-006"} and isinstance(record.result,dict)
            and str(record.result.get("action","")).startswith("flow_"))
    policy = (key == "CAP-CFG-002" and isinstance(record.result, dict)
              and record.result.get("action") == "set_requirement")
    if policy:
        _proof(payload is None or payload.get("action") == "set_requirement")
    if flow:
        _proof(payload is None or record.result["action"] == payload.get("action"))
    if not (classified or usage or binding or shared_import or evidence_right or flow or policy or events) and not key.startswith("CAP-SCH-") and key not in {
        "CAP-RPT-023", "CAP-RPT-024", "CAP-RPT-025",
        "CAP-RPT-026", "CAP-RPT-027", "CAP-RPT-028",
        "CAP-OPEN-001",
        "CAP-OPEN-002",
        "CAP-KB-001",
        "CAP-AIM-004",
    }:
        return
    _proof(record.principal_type == ctx.principal.principal_type.value)
    required = set(contract.permissions)
    legacy_notice = set()
    if key in {"CAP-RPT-026","CAP-RPT-027","CAP-RPT-028"}:
        from factoryflow.services.statements import service
        required.update(service.recheck(db,record,ctx,payload))
    elif key in {"CAP-RPT-024","CAP-RPT-025"}:
        from factoryflow.services import report_library

        required.update(report_library.recheck(db,record,ctx,payload))
    elif key == "CAP-RPT-023":
        from factoryflow.services import report_design

        info = record.result
        _proof(isinstance(info, dict) and "topic" in info)
        topic = info["topic"]
        _proof((topic is None and "datasets" in info and "rows" not in info) or
               (isinstance(topic, str) and topic in report_design.SOURCES))
        _proof(type(record.warehouse_id) is int and type(record.owner_id) is int
               and record.warehouse_id == info.get("warehouse_id")
               and record.owner_id == info.get("owner_id"))
        if payload is not None:
            _proof(payload.get("design", {}).get("topic") == topic)
            record.receipt_basis = {"topic": topic}
        _proof(record.receipt_basis == {"topic": topic})
        required.update(report_design.authorize(db, ctx, topic, record.warehouse_id, record.owner_id))
    elif events:
        from factoryflow.services import business_events

        data = record.result.get("result")
        _proof(isinstance(data, dict) and isinstance(data.get("topic"), str)
               and data["topic"] in business_events.TOPICS)
        _proof(type(record.warehouse_id) is int and type(record.owner_id) is int
               and record.warehouse_id == data.get("warehouse_id")
               and record.owner_id == data.get("owner_id"))
        if payload is not None:
            _proof(payload["action"] == "events" and payload["topic"] == data["topic"])
            record.receipt_basis = {"topic": data["topic"]}
        _proof(record.receipt_basis == {"topic": data["topic"]})
        required.update(business_events.authorize(db, ctx, data["topic"],
                                                  record.warehouse_id, record.owner_id))
    elif flow or policy:
        if policy:
            required.add("masterdata.read")
        _proof(record.global_scope is True and ctx.global_scope and not ctx.delegation
               and ctx.principal.principal_type.value == "user")
        required.add("*.global")
    elif evidence_right:
        required.add(evidence_right)
        _proof(type(record.warehouse_id) is int and type(record.owner_id) is int)
        _proof(record.warehouse_id == record.result.get("warehouse_id")
               and record.owner_id == record.result.get("owner_id"))
    elif classified or binding:
        required.add("masterdata.read")
    elif shared_import:
        required.add("config.manage")
        _proof(record.global_scope is True and ctx.global_scope)
    elif usage:
        from factoryflow.capabilities.business_reasons import usage_rights

        group = record.result.get("group")
        _proof(group in {namespace for namespace, _, _ in USES.values()})
        required.update(usage_rights(group)[1])
    elif key.startswith("CAP-SCH-"):
        required.update(_schedule(record, ctx, int(key[-1]), payload))
    elif key in {"CAP-OPEN-001", "CAP-OPEN-002"}:
        from factoryflow.services import opening

        required.update(opening.receipt_rights(key, record.result))
        if payload is not None:
            expected = (
                opening.preview_rights(opening.has_orders(payload))
                if key == opening.PREVIEW
                else opening.rights(payload)
            )
            _proof(required == expected)
    elif key == "CAP-KB-001":
        from factoryflow.copilot import knowledge

        if payload is not None:
            record.receipt_basis = {"sources": record.result.sources}
        basis = record.receipt_basis
        _proof(isinstance(basis, dict) and isinstance(basis.get("sources"), list))
        _proof(all(isinstance(s, str) for s in basis["sources"]))
        required.update(knowledge.receipt_rights(ctx, basis["sources"]))
    elif key == "CAP-AIM-004":
        from factoryflow.copilot import publication

        notice = record.result
        _proof(isinstance(notice, dict) and type(notice.get("available")) is bool)
        if notice["available"]:
            _proof(type(notice.get("remote")) is bool)
        remote = notice.get("remote", False)
        if payload is not None:
            record.receipt_basis = {"remote": remote}
        # A successful legacy notice itself records the disclosure boundary.
        current = publication.notice_rights(ctx, remote)
        if record.receipt_basis is None:
            ctx.require_permissions(current)
            # Early 0076 stored only copilot.use. Include the proven disclosure
            # right in the post-wait check even when missing from the old list.
            legacy_notice = current
        else:
            _proof(record.receipt_basis == {"remote": remote})
            required.update(current)

    ctx.require_permissions(required)
    if payload is not None:
        record.required_permissions = sorted(required)
    else:
        _proof(
            isinstance(record.required_permissions, list)
            and all(isinstance(p, str) for p in record.required_permissions)
            and required <= set(record.required_permissions)
        )
        # A losing INSERT may have waited on the command key since authentication.
        # Check the live session and both ends of a delegation, using the same
        # permission and scope reader as business operations after lock waits.
        from factoryflow.services.locked_access import require_grants

        _proof(type(record.global_scope) is bool)
        _proof(
            isinstance(record.warehouse_ids, list)
            and isinstance(record.owner_ids, list)
        )
        _proof(all(type(v) is int for v in record.warehouse_ids + record.owner_ids))
        rights = set(record.required_permissions) | legacy_notice
        if record.global_scope:
            rights.add("*.global")
        require_grants(
            db,
            ctx,
            rights,
            set(record.warehouse_ids),
            set(record.owner_ids),
            restricted_service=key in {"CAP-SCH-003", "CAP-SCH-004"},
        )
