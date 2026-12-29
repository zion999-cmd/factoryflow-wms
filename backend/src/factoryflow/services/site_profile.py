"""工厂实施选项，按仓库发布，不授予集成权限或改变实物事实。"""

import json

from sqlalchemy import select, func

from factoryflow.domain.masterdata import StrategyConfig, StrategyRun
from factoryflow.domain.models import Location
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.services.printing import _label

CODE = "onboarding.profile"
MODES = ("standalone", "integrated", "automation")
FORMATS = ("raw", "warehouse")
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["mode", "encoding", "expected_version", "reason"],
    "properties": {
        "mode": {"type": "string", "enum": list(MODES)},
        "encoding": {"type": "string", "enum": list(FORMATS)},
        "expected_version": {"type": "integer", "minimum": 0},
        "reason": {"type": "string", "minLength": 1, "maxLength": 255},
    },
}


def _row(db, wh):
    return db.execute(
        select(StrategyConfig)
        .filter_by(warehouse_id=wh, owner_id=None, code=CODE)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()


def current(db, wh):
    row = _row(db, wh)
    if not row:
        return dict(version=0, encoding="raw", mode=None, template=None)
    return dict(version=row.version, **row.params)


def timeline(db, wh, offset=0, limit=10):
    rows = db.scalars(
        select(StrategyRun)
        .filter_by(warehouse_id=wh, owner_id=None, code=CODE)
        .order_by(StrategyRun.id.desc())
        .offset(offset)
        .limit(limit + 1)
    ).all()
    return dict(
        rows=[
            dict(at=r.created_at.isoformat(), reason=r.params["reason"], **r.result)
            for r in rows[:limit]
        ],
        more=len(rows) > limit,
    )


def barcode(site, code, encoding):
    if encoding == "warehouse":
        value = _label(site, "location", code)
    elif encoding == "raw" and not code.startswith("FF1:"):
        value = code
    else:
        raise ValidationError("原始码与系统标签前缀冲突，请使用带仓库标识的标签。")
    if (
        not code.strip()
        or code != code.strip()
        or not value.isascii()
        or not value.isprintable()
        or len(value) > 180
    ):
        raise ValidationError(
            "库位码不适合当前标签格式，请核对长度、空格或选择带仓库标识的标签。"
        )
    return value


def assess(site, locations, encoding):
    names = {loc.code: loc.id for loc in locations}
    aliases = {loc.barcode: loc.id for loc in locations if loc.barcode}
    invalid, sample = [], None
    for loc in locations:
        try:
            value = barcode(site, loc.code, encoding)
        except ValidationError:
            invalid.append(loc.code)
            continue
        if names.get(value, loc.id) != loc.id or aliases.get(value, loc.id) != loc.id:
            invalid.append(loc.code)
        elif sample is None:
            sample = value
    return dict(
        total=len(locations), invalid=len(invalid), examples=invalid[:5], sample=sample
    )


def preview(db, wh, template, data):
    from factoryflow.services.onboarding_service import digest_of

    before = current(db, wh.id)
    if data.get("expected_version") != before["version"]:
        raise ConflictError("实施档案版本已变化，请重新检查。")
    reason = data.get("reason", "").strip()
    if (
        not reason
        or data.get("mode") not in MODES
        or data.get("encoding") not in FORMATS
    ):
        raise ValidationError("请明确选择运行模式、条码格式并填写理由。")
    after = dict(template=template, mode=data["mode"], encoding=data["encoding"])
    if all(before.get(k) == v for k, v in after.items()):
        raise ValidationError("实施档案无变更，请核实。")
    locations = db.scalars(
        select(Location)
        .filter_by(warehouse_id=wh.id, active=True)
        .order_by(Location.code)
    ).all()
    facts = [[r.id, r.code, r.barcode] for r in locations]
    return dict(
        before=before,
        after=after,
        reason=reason,
        scope_digest=digest_of(json.dumps([wh.id, wh.code, facts])),
        labels=assess(wh.code, locations, after["encoding"]),
    )


def publish(db, wh, impact, actor):
    row = _row(db, wh)
    if not row:
        row = StrategyConfig(code=CODE, warehouse_id=wh, owner_id=None, version=1)
        db.add(row)
    else:
        row.version += 1
        row.updated_at = func.now()
    row.params = impact["after"]
    result = dict(version=row.version, **row.params)
    db.add(
        StrategyRun(
            code=CODE,
            warehouse_id=wh,
            owner_id=None,
            actor=actor,
            params=impact,
            result=result,
            source="onboarding",
        )
    )
    db.flush()
    return result
