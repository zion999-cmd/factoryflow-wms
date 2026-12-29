"""企业质量规则只约束后续合法方向，原审批与实际过账独立核实。"""

from test_p00051_capability_http_matrix import scene, http, operator, uniq  # noqa: F401
from test_p0008_receipt_access import accepted, post

KEY = "CAP-IE-003"
RIGHTS = ["return.quality"]


def test_legacy_cannot_overwrite_quality_rules(db, scene):  # noqa: F811
    c, h = http(db), operator(db, scene, permissions=RIGHTS)
    cmd = dict(warehouse_id=scene["wh"].id, action="set_rule")
    first = dict(cmd, transitions={"AVAILABLE": ["QUARANTINE"]})
    assert accepted(c, h, KEY, first, uniq("first"))["version"] == 1
    second = dict(cmd, transitions={"AVAILABLE": ["BLOCKED"]})
    response = post(c, h, KEY, second, uniq("second"))
    assert response.status_code == 409
    current = accepted(c, h, KEY, dict(cmd, action="get_rules"), uniq("read"))
    assert current["version"] == 1 and current["transitions"]["AVAILABLE"] == [
        "QUARANTINE"
    ]


def preview(c, h, wh, version=0):
    spec = dict(
        warehouse_id=wh,
        expected_version=version,
        change_reason="先送检",
        transitions={"AVAILABLE": ["QUARANTINE"]},
    )
    offer = accepted(c, h, KEY, dict(spec, action="preview_rule"), uniq("preview"))
    assert offer["impact"]["differences"] == [
        {"source": "AVAILABLE", "target": "BLOCKED", "enabled": False, "approval": True}
    ]
    return dict(spec, action="set_rule", impact_digest=offer["impact"]["digest"])


def test_preview_locked_publication_history_and_effective_rules(db, scene):  # noqa: F811
    from sqlalchemy import select
    from factoryflow.domain.masterdata import StrategyConfig
    from factoryflow.domain.models import StockLedger
    from test_p00055_freeze_quality import _stocked

    item, loc = _stocked(db, scene)
    wh = scene["wh"].id
    c, h = http(db), operator(db, scene, permissions=RIGHTS)
    read = dict(warehouse_id=wh, action="get_rules")

    def ledger():
        return list(
            db.scalars(
                select(StockLedger.id)
                .where(StockLedger.identity_id == item.id)
                .order_by(StockLedger.id)
            )
        )

    before = ledger()
    legacy = dict(
        warehouse_id=wh, action="set_rule", transitions={"AVAILABLE": ["QUARANTINE"]}
    )
    assert post(c, h, KEY, legacy, uniq("no_preview")).status_code == 409
    command = preview(c, h, wh)
    assert not db.scalar(
        select(StrategyConfig).filter_by(code="quality_rules", warehouse_id=wh)
    )
    assert (
        post(c, h, KEY, dict(command, change_reason="重写"), uniq("reason")).status_code
        == 409
    )
    assert (
        post(
            c,
            h,
            KEY,
            dict(command, transitions={"QUARANTINE": ["AVAILABLE"]}),
            uniq("changed"),
        ).status_code
        == 409
    )
    ref = uniq("set")
    first = accepted(c, h, KEY, command, ref)
    assert (
        first["version"] == 1 and ["AVAILABLE", "BLOCKED"] in first["approval_required"]
    )
    assert post(c, h, KEY, command, uniq("stale")).status_code == 409
    assert ledger() == before
    q = dict(
        action="convert",
        identity_id=item.id,
        location_id=loc,
        qty="2",
        to_status="QUARANTINE",
        command_ref=uniq("hold"),
        reason="入库复验",
    )
    accepted(c, h, KEY, q, uniq("convert"))
    history = accepted(
        c,
        h,
        KEY,
        dict(read, action="history", owner_id=scene["ox"].id),
        uniq("history"),
    )
    assert history["rows"][0]["policy_version"] == 1
    restore = dict(
        read,
        action="preview_rule",
        expected_version=1,
        change_reason="恢复原流程",
        transitions={"AVAILABLE": ["BLOCKED", "QUARANTINE"]},
    )
    next_impact = accepted(c, h, KEY, restore, uniq("restore"))["impact"]
    second = accepted(
        c,
        h,
        KEY,
        dict(restore, action="set_rule", impact_digest=next_impact["digest"]),
        uniq("apply"),
    )
    assert second["version"] == 2
    assert accepted(c, h, KEY, command, ref) == first
    versions = accepted(c, h, KEY, dict(read, limit=1), uniq("recent"))
    assert versions["more"] and versions["rows"][0]["version"] == 2
    old = accepted(c, h, KEY, dict(read, offset=1, limit=1), uniq("older"))
    assert not old["more"] and old["rows"][0]["reason"] == "先送检"
    prior = accepted(
        c, h, KEY, dict(read, action="history", owner_id=scene["ox"].id), uniq("after")
    )
    assert prior["rows"][0]["policy_version"] == 1
    accepted(c, h, KEY, dict(q, command_ref=uniq("hold2")), uniq("convert2"))
    spec = dict(read, action="history", owner_id=scene["ox"].id, limit=1)
    current = accepted(c, h, KEY, spec, uniq("page1"))
    earlier = accepted(c, h, KEY, dict(spec, offset=1), uniq("page2"))
    assert current["more"] and not earlier["more"]
    assert current["rows"][0]["policy_version"] == 2
    assert earlier["rows"] == prior["rows"]


def test_preview_rechecked_after_other_publication(db, scene, engine):  # noqa: F811
    from test_p0007_putaway import after_wait
    from factoryflow.services import quality_service

    wh = scene["wh"].id
    c, h = http(db), operator(db, scene, permissions=RIGHTS)
    command = preview(c, h, wh)
    quality_service.set_rules(
        db, warehouse_id=wh, transitions={"BLOCKED": ["QUARANTINE"]}
    )
    after_wait(engine, db, lambda: post(c, h, KEY, command, uniq("late")))
    current = accepted(
        c, h, KEY, dict(action="get_rules", warehouse_id=wh), uniq("current")
    )
    assert current["version"] == 1 and current["transitions"]["BLOCKED"] == [
        "QUARANTINE"
    ]
    assert current["rows"] == []
