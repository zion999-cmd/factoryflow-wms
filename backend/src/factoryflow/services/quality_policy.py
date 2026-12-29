"""Warehouse-level policy publication. No inventory or approval action can be performed here."""

from hashlib import sha256
import json

from sqlalchemy import select

from factoryflow.audit.security import audit_business
from factoryflow.domain.masterdata import StrategyConfig, StrategyRun
from factoryflow.domain.models import Warehouse, StockLedger
from factoryflow.domain.inbound import InboundOrder
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import PermissionDenied
from factoryflow.services import quality_service as quality
from factoryflow.services.locked_access import require_grants
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

VERSION = "quality.version"
USE = "quality.applied"
ACTIONS = ("get_rules", "preview_rule", "set_rule")


def _state(rules):
    return dict(
        version=rules["version"] or 0,
        transitions={s: sorted(v) for s, v in rules["transitions"].items()},
        approval_required=sorted(rules["approval_required"]),
    )


def _preview(warehouse, current, data):
    original = _state(current)
    version = original["version"]
    legacy = data["action"] == "set_rule" and not any(
        key in data for key in ("expected_version", "impact_digest", "change_reason")
    )
    if (legacy and version) or (not legacy and version != data.get("expected_version")):
        raise ConflictError("仓库质量规则版本已变化或缺少版本，请重新读取并核对。")
    changes = data.get("transitions")
    if not changes:
        raise ValidationError("请明确选择需要设置的转换方向。")
    target = dict(original["transitions"])
    for source, choices in changes.items():
        if (
            source not in quality.TRANSITIONS
            or len(choices) != len(set(choices))
            or not set(choices) <= set(quality.TRANSITIONS[source])
        ):
            raise ValidationError("只能从内置质量转换方向中选择且不能重复。")
        target[source] = sorted(choices)
    reason = (data.get("change_reason") or "").strip()
    if not reason and not legacy:
        raise ValidationError("请填写质量规则的变更理由。")
    differences = [
        dict(
            source=s,
            target=t,
            enabled=t in target[s],
            approval=(s, t) in quality.APPROVAL_REQUIRED,
        )
        for s, targets in quality.TRANSITIONS.items()
        for t in targets
        if (t in original["transitions"][s]) != (t in target[s])
    ]
    if not differences and not legacy:
        raise ValidationError("本次选择与已生效规则相同。")
    impact = dict(
        warehouse_id=warehouse,
        before=original,
        transitions=target,
        differences=differences,
        reason=reason or None,
    )
    impact["digest"] = sha256(
        json.dumps(impact, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if (
        data["action"] == "set_rule"
        and not legacy
        and impact["digest"] != data.get("impact_digest")
    ):
        raise ConflictError("预览依据与目标不一致，请重新预览。")
    return impact


def handle(db, ctx, data):
    wh, action = data["warehouse_id"], data["action"]
    if ctx is None:
        raise PermissionDenied("请使用已授权账号。")
    if action != "get_rules":
        if ctx.delegation or ctx.principal.principal_type.value != "user":
            raise PermissionDenied("质量规则只能由本人维护。")
        acquire_admin_lock(db)
        acquire_scope_lock(db, wh)
        db.flush()
        db.expire_all()
        require_grants(db, ctx, {"return.quality"}, {wh}, set())
        warehouse = db.get(Warehouse, wh)
        if not warehouse or not warehouse.active:
            raise ConflictError("当前仓库不可用。")
    if not db.get(Warehouse, wh):
        raise ConflictError("请重新选择仓库。")
    current = quality.rules_of(db, warehouse_id=wh)
    result = dict(
        action=action, warehouse_id=wh, rows=[], allowed=quality.TRANSITIONS, **current
    )
    if action == "get_rules":
        stmt = select(StrategyRun).filter_by(
            warehouse_id=wh, owner_id=None, code=VERSION
        )
        rows = db.scalars(
            stmt.order_by(StrategyRun.id.desc())
            .offset(data.get("offset", 0))
            .limit(data.get("limit", 10) + 1)
        ).all()
        result["more"] = len(rows) > data.get("limit", 10)
        result["rows"] = [
            dict(
                at=r.created_at.isoformat(),
                reason=r.params["reason"],
                differences=r.params["differences"],
                **r.result,
            )
            for r in rows[: data.get("limit", 10)]
        ]
        return result
    impact = _preview(wh, current, data)
    if action == "preview_rule":
        return dict(result, impact=impact)
    if not impact["reason"] and (
        db.scalar(select(StockLedger.id).filter_by(warehouse_id=wh).limit(1))
        or db.scalar(select(InboundOrder.id).filter_by(warehouse_id=wh).limit(1))
    ):
        raise ConflictError("仓库已有业务，请先按当前版本预览规则影响。")
    actor = ctx.principal.principal_id
    updated = quality.set_rules(db, warehouse_id=wh, transitions=impact["transitions"])
    row_id = db.scalar(
        select(StrategyConfig.id).filter_by(
            warehouse_id=wh, owner_id=None, code=quality.RULE_CODE
        )
    )
    db.add(
        StrategyRun(
            warehouse_id=wh,
            owner_id=None,
            code=VERSION,
            actor=actor,
            source="policy",
            params=impact,
            result=_state(updated),
        )
    )
    audit_business(
        db,
        action="quality.rules_set",
        entity="strategy_config",
        entity_id=str(row_id),
        actor=actor,
        metadata={
            "warehouse_id": wh,
            "version": updated["version"],
            "reason": impact["reason"],
            "digest": impact["digest"],
        },
    )
    return dict(result, **updated)


def record_use(db, transition, rules):
    db.add(
        StrategyRun(
            code=USE,
            source="policy",
            actor=transition.actor,
            warehouse_id=transition.warehouse_id,
            owner_id=transition.owner_id,
            params=_state(rules),
            result={"transition": transition.id},
        )
    )
