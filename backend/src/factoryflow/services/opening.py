"""按仓货主一次放行。源清单归档在原审批，来源行关联原始流水。"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal as D
import re

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from factoryflow.approvals import ApprovalRequest, digest_scope, grant_binds
from factoryflow.audit import record_audit
from factoryflow.domain.hu import HandlingUnit as HU
from factoryflow.domain.masterdata import Lot, Owner, Serial, Uom, Zone
from factoryflow.domain.models import (
    InventoryIdentity as Item,
    Location,
    Product,
    StockLedger,
    StockBalance,
    PostingCommand,
    Warehouse,
)
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.posting import (
    PostingLine,
    compute_payload_hash,
    post,
    resolve_identity,
)
from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import PermissionDenied
from factoryflow.services import (
    document_review_service as review,
    equipment_service,
    freeze_service,
    hu_service,
    inventory_service,
    outbound_service,
    packing_unit_service,
    resource_service,
    shelf_life,
    task_service as tasks,
)
from factoryflow.services.locks import acquire_config_lock, acquire_scope_lock

PREVIEW = "CAP-OPEN-001"
KEY = "CAP-OPEN-002"
TRACE = "CAP-OPEN-003"
READ = ("stock.read", "opening.post")
WRITE = READ
FIELDS = (
    "warehouse_id",
    "owner_id",
    "warehouse",
    "owner",
    "source",
    "snapshot",
    "cutoff",
    "stop_proof",
    "restore_proof",
    "handover",
    "other_open",
    "rows",
    "controls",
    "digest",
)
MEASURES = ("qty", "held", "reserved")


@dataclass
class Entry:
    row: dict
    product: Product
    location: Location
    hu: HU | None
    expiry: date | None
    item: Item | None = None


def subject(body):
    return {k: body[k] for k in FIELDS}


def require(ok, message):
    if not ok:
        raise ValidationError(message)


def reference(wh, owner):
    return f"opening:{wh}:{owner}"


def _scope(scope, data):
    wh, owner = data["warehouse_id"], data["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    return wh, owner


def _fresh(db, wh, owner):
    history = db.scalar(
        select(StockLedger.id)
        .outerjoin(Item, Item.id == StockLedger.identity_id)
        .where(
            StockLedger.warehouse_id == wh,
            (StockLedger.owner_id == owner)
            | (Item.owner_id == owner)
            | StockLedger.owner_id.is_(None),
        )
        .limit(1)
    )
    current = db.scalar(
        select(StockBalance.id)
        .outerjoin(Item, Item.id == StockBalance.identity_id)
        .where(
            StockBalance.warehouse_id == wh,
            (Item.owner_id == owner) | Item.owner_id.is_(None),
        )
        .limit(1)
    )
    if (
        history
        or current
        or db.scalar(
            select(PostingCommand.id).where(
                PostingCommand.command_ref == reference(wh, owner)
            )
        )
    ):
        raise ConflictError(
            "本范围已有库存事实或归属无法核清，请查阅期初回执及库存流水，禁止重新建账。"
        )


def _text(values):
    for value in values:
        if isinstance(value, str):
            require(
                value == value.strip() and value.isprintable(),
                "字段含首尾空白或控制字符，请按原始凭证核对。",
            )


def _numbers(row):
    for key in MEASURES:
        require(
            re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,4})?", row[key]),
            "请核对数量格式及精度。",
        )
    qty, held, reserved = [D(row[k]) for k in MEASURES]
    require(
        qty > 0 and held + reserved <= qty, "实存须大于零，冻结和预占合计不可超过实存。"
    )
    return qty, held, reserved


def _control(data):
    totals = {}
    for r in data["controls"]:
        _text(r.values())
        key = (r["sku"], r["uom"])
        require(key not in totals, "旧账控制数中同一物料和单位只能出现一次。")
        totals[key] = _numbers(r)
    observed = defaultdict(lambda: (D(0),) * 3)
    for r in data["rows"]:
        _text(r.values())
        key = (r["sku"], r["uom"])
        observed[key] = tuple(a + b for a, b in zip(observed[key], _numbers(r)))
    require(
        totals == observed,
        "旧账控制数与明细不一致，请逐物料核实单位、实存、冻结和占用。",
    )


def _container(db, wh, owner, code, place):
    hu = db.scalar(
        select(HU).where(HU.warehouse_id == wh, HU.owner_id == owner, HU.code == code)
    )
    require(
        hu
        and hu.location_id in (None, place.id)
        and hu.status == "empty"
        and not hu.parent_hu_id
        and not hu.carrier_id
        and not hu_service.descendants(db, hu)
        and not packing_unit_service.live_unit_state(db, hu),
        "请先核对本仓货主独立空容器，不得接管嵌套、装车或包装中的实物。",
    )
    hu_service.assert_content_changeable(db, hu)
    equipment_service.assert_hu_type_active(db, hu)
    return hu


def _prepare(db, wh, owner, rows):
    products = {
        p.sku: p
        for p in db.scalars(
            select(Product).where(
                Product.sku.in_({r["sku"] for r in rows}),
                Product.active,
                (Product.owner_id == owner) | Product.owner_id.is_(None),
            )
        )
    }
    units = {u.code: u for u in db.scalars(select(Uom).where(Uom.active))}
    places = {
        loc.code: loc
        for loc in db.scalars(
            select(Location).where(
                Location.warehouse_id == wh,
                Location.active,
                Location.code.in_({r["location"] for r in rows}),
                Location.kind.in_(tasks.STORAGE_KINDS),
            )
        )
    }
    day = shelf_life.business_day(db, wh)
    entries = []
    seen = set()
    lots = {}
    containers = {}
    stamps = []
    arrivals = defaultdict(list)
    for i, r in enumerate(rows, 1):
        prefix = f"第 {i} 行，"

        def unique(key):
            require(key not in seen, prefix + "来源行、库存身份或序列重复。")
            seen.add(key)

        unique(("line", r["line"]))
        unique(
            (
                "item",
                *(r[k] for k in ("location", "sku", "lot", "serial", "hu", "quality")),
            )
        )
        p = products.get(r["sku"])
        loc = places.get(r["location"])
        unit = units.get(r["uom"])
        require(
            p and loc and unit and unit.code == p.uom,
            prefix + "请核实物料、基本单位及本仓在用存储库位。",
        )
        zone = db.get(Zone, loc.zone_id) if loc.zone_id else None
        require(
            not loc.zone_id or (zone and zone.active and zone.warehouse_id == wh),
            prefix + "库区不可用。",
        )
        require(
            not resource_service.stack_of(db, location_id=loc.id),
            prefix + "堆叠层位须先核清，不能按普通库位导入。",
        )
        qty, held, reserved = _numbers(r)
        for value in (qty, held, reserved):
            if value:
                validate_stock_quantity(p, value, p.uom)
                require(
                    unit.decimals_allowed or value == value.to_integral_value(),
                    prefix + "基本单位不允许小数。",
                )
        require(
            bool(held)
            == bool(r["reason"])
            == bool(r["responsible"])
            == bool(r["freeze_ref"]),
            prefix + "人工冻结须同时提供数量、原因、责任人和凭证。",
        )
        require(
            bool(reserved) == bool(r["order_no"]) == bool(r["order_line"])
            and (
                not reserved
                or (
                    r["quality"] == "AVAILABLE"
                    and re.fullmatch("[1-9][0-9]{0,8}", r["order_line"])
                )
            ),
            prefix + "请核对销售预占行及可用质量。",
        )
        require(
            bool(r["serial"]) == p.serial_controlled and (not r["serial"] or qty == 1),
            prefix + "序列控制物料须一件一号。",
        )
        if r["serial"]:
            unique(("serial", p.id, r["serial"]))
            serial = db.scalar(
                select(Serial).where(
                    Serial.product_id == p.id, Serial.serial_no == r["serial"]
                )
            )
            require(
                not serial
                or (
                    serial.active
                    and not db.scalar(
                        select(StockBalance.id)
                        .join(Item, Item.id == StockBalance.identity_id)
                        .where(
                            Item.owner_id == owner,
                            Item.serial_id == serial.id,
                            StockBalance.on_hand > 0,
                        )
                        .limit(1)
                    )
                ),
                prefix + "序列不可用。",
            )
        require(
            (not p.batch_tracked or r["lot"]) and (not r["expiry"] or r["lot"]),
            prefix + "请核实物料批次与效期。",
        )
        try:
            expiry = date.fromisoformat(r["expiry"]) if r["expiry"] else None
        except ValueError as exc:
            raise ValidationError(prefix + "有效期请填年-月-日。") from exc
        lot = None
        if r["lot"]:
            key = (p.id, r["lot"])
            require(
                lots.setdefault(key, expiry) == expiry,
                prefix + "同物料批次存在多个效期。",
            )
            lot = db.scalar(
                select(Lot).where(Lot.product_id == p.id, Lot.code == r["lot"])
            )
            require(
                not lot or (lot.active and lot.expiry_date == expiry),
                prefix + "批次停用或旧账效期与现有档案不符。",
            )
            require(
                r["quality"] != "AVAILABLE"
                or (not shelf_life.reason(lot, day) and (not expiry or expiry >= day)),
                prefix + "失效或受限批次不能作为可用库存。",
            )
        hu = None
        if r["hu"]:
            if r["hu"] not in containers:
                containers[r["hu"]] = (_container(db, wh, owner, r["hu"], loc), loc.id)
            hu, place = containers[r["hu"]]
            require(place == loc.id, prefix + "同一容器不能在不同库位。")
        else:
            resource_service.assert_location_accepts(
                db, location=loc, product_id=p.id, owner_id=owner, qty=qty, uom=p.uom
            )
        arrivals[loc].append(r)
        stamps.append(
            (
                p.id,
                p.version,
                loc.id,
                loc.version,
                zone.version if zone else None,
                lot.id if lot else None,
                hu.id if hu else None,
                (
                    hu.hu_type_code,
                    equipment_service.hu_type_of(db, hu).version,
                    hu.location_id,
                )
                if hu
                else None,
            )
        )
        entries.append(Entry(r, p, loc, hu, expiry))
    for loc, group in arrivals.items():
        allowed, why = tasks._capacity_allows(
            db, location=loc, qty=sum(D(r["qty"]) for r in group)
        )
        require(allowed, why)
        require(
            loc.mixing not in ("single_sku", "single_batch")
            or len({r["sku"] for r in group}) == 1,
            "不允许混放物料。",
        )
        require(
            loc.mixing != "single_batch" or len({r["lot"] for r in group}) == 1,
            "不允许混放批次。",
        )
    return entries, stamps


def _orders(db, wh, owner, entries):
    groups = defaultdict(list)
    for e in entries:
        if e.row["order_no"]:
            groups[e.row["order_no"]].append(e)
    result = {}
    versions = []
    for code, group in sorted(groups.items()):
        order = db.scalar(
            select(OutboundOrder).where(
                OutboundOrder.warehouse_id == wh,
                OutboundOrder.owner_id == owner,
                OutboundOrder.order_no == code,
                OutboundOrder.state == "open",
            )
        )
        require(order, "请先在本仓本货主准备对应的未分配出库单。")
        lines = {str(line.line_no): line for line in order.lines}
        amounts = defaultdict(D)
        for e in group:
            r = e.row
            line = lines.get(r["order_line"])
            require(
                line
                and line.product_id == e.product.id
                and line.uom == r["uom"]
                and not (
                    line.allocated_qty
                    or line.picked_qty
                    or line.shipped_qty
                    or line.waived_qty
                )
                and (not line.lot_code or line.lot_code == r["lot"]),
                "旧账预占与需求行不匹配。",
            )
            amounts[line.id] += D(r["reserved"])
        require(
            amounts == {line.id: line.qty for line in lines.values()},
            "预占承接必须覆盖未执行需求全单。",
        )
        versions.append((order.id, review._snapshot("outbound", order)))
        result[order.id] = (lines, group)
    return result, versions


def _resolve(db, scope, body):
    wh, owner = _scope(scope, body)
    _text(body.values())
    warehouse = db.get(Warehouse, wh)
    party = db.get(Owner, owner)
    require(
        warehouse
        and warehouse.active
        and warehouse.code == body["warehouse"]
        and party
        and party.active
        and party.code == body["owner"],
        "请重新核实仓库和货主编码。",
    )
    require(body["other_open"] == 0, "未核清的在途、现场任务及其他责任须先处理。")
    try:
        cutoff = datetime.fromisoformat(body["cutoff"])
    except ValueError as exc:
        raise ValidationError("请提供带时区的截止时点。") from exc
    require(
        cutoff.tzinfo and cutoff <= db.scalar(select(func.clock_timestamp())),
        "截止时点须含时区且不能在未来。",
    )
    _fresh(db, wh, owner)
    _control(body)
    entries, versions = _prepare(db, wh, owner, body["rows"])
    orders, documents = _orders(db, wh, owner, entries)
    digest = digest_scope(
        {
            "source": {k: body[k] for k in FIELDS if k != "digest"},
            "mapping": versions,
            "orders": documents,
        }
    )
    return entries, orders, digest


def preview_rights(has_orders):
    return set(READ) | ({"outbound.read"} if has_orders else set())


def has_orders(body):
    return any(row["order_no"] for row in body["rows"])


def preview(db, scope, context, body):
    context.require_permissions(preview_rights(has_orders(body)))
    entries, _, digest = _resolve(db, scope, body)
    return dict(count=len(entries), controls=body["controls"], digest=digest)


def verify(db, scope, body):
    entries, orders, digest = _resolve(db, scope, body)
    if digest != body["digest"]:
        raise ConflictError("期初清单、映射或在办单据已变化，请重新预演与审批。")
    return entries, orders


def write_rights(orders, held):
    required = set(WRITE)
    if orders:
        required.update(("outbound.read", "outbound.allocate", "outbound.reserve"))
    if held:
        required.add("count.write")
    return required


def rights(body):
    return write_rights(has_orders(body), any(r["freeze_ref"] for r in body["rows"]))


def receipt_rights(key, result):
    # _control verified all totals against non-negative lines. Each positive
    # reserve/hold had to carry an order/freeze reference respectively.
    controls = result.get("controls") if isinstance(result, dict) else None
    if not isinstance(controls, list) or not controls or not all(
        isinstance(r, dict) and all(isinstance(r.get(k), str) for k in MEASURES)
        for r in controls
    ):
        raise PermissionDenied("原期初回执缺少控制数。")
    try:
        amounts = [_numbers(r) for r in controls]
    except ValidationError as exc:
        raise PermissionDenied("原期初控制数无法核实。") from exc
    orders = any(reserved for _, _, reserved in amounts)
    if key == PREVIEW:
        return preview_rights(orders)
    return write_rights(orders, any(held for _, held, _ in amounts))


def _stage(db, entries, owner, actor, observed):
    lines = []
    containers = defaultdict(list)
    locations = defaultdict(list)
    for e in entries:
        r = e.row
        if r["lot"]:
            db.execute(
                insert(Lot)
                .values(product_id=e.product.id, code=r["lot"], expiry_date=e.expiry)
                .on_conflict_do_nothing()
            )
            lot = db.scalar(
                select(Lot)
                .where(Lot.product_id == e.product.id, Lot.code == r["lot"])
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            require(lot.active and lot.expiry_date == e.expiry, "期初批次与档案不符。")
        e.item = resolve_identity(
            db,
            owner_id=owner,
            product_id=e.product.id,
            uom=e.product.uom,
            lot_code=r["lot"] or None,
            serial_no=r["serial"] or None,
            quality_status=r["quality"],
            hu_id=e.hu.id if e.hu else None,
        )
        require(
            not inventory_service.scope_gate(
                db, location_id=e.location.id, identity_id=e.item.id
            ).blocked,
            "位置或实物已有范围冻结，请先核清。",
        )
        if e.hu:
            containers[e.hu].append(e.item.id)
        locations[e.location].append(e.item)
        lines.append(
            PostingLine(
                location_id=e.location.id,
                identity_id=e.item.id,
                product_id=e.product.id,
                owner_id=owner,
                qty_change=D(r["qty"]),
                uom=e.product.uom,
                movement_type="opening",
                note=observed,
                task_ref=r["line"],
                actor=actor,
            )
        )
    for hu, items in containers.items():
        equipment_service.assert_mixing_allowed(db, hu=hu, identity_ids=items)
    for place, items in locations.items():
        require(
            tasks._mixing_allows(db, location=place, identities=items),
            "与库位现有实物混放冲突。",
        )
    return lines


def _protect(db, entries, actor):
    checked = set()
    for e in entries:
        r = e.row
        if e.hu:
            if e.hu.id not in checked:
                # Posting Core 持锁刷新 HU 并按真实余额同步位置，之后再记录装载状态。
                require(e.hu.location_id == e.location.id, "实物容器与截止库位不同。")
                e.hu.status = "loading"
                db.flush()
                equipment_service.check_loaded_hu(db, e.hu)
                checked.add(e.hu.id)
        else:
            tasks._validate_physical(
                db,
                location=e.location,
                hu_id=None,
                identity=e.item,
                qty=D(0),
                uom=e.item.uom,
            )
        if D(r["held"]):
            freeze_service.create_freeze(
                db,
                identity_id=e.item.id,
                location_id=e.location.id,
                qty=D(r["held"]),
                reason_code=r["reason"],
                responsible=r["responsible"],
                actor=actor,
            )


def _carry(db, scope, actor, orders):
    for order_id, (lines, group) in orders.items():
        planned = defaultdict(D)
        pins = []
        for e in group:
            line = lines[e.row["order_line"]]
            planned[(line.id, e.location.id, e.item.id)] += D(e.row["reserved"])
            if e.row["serial"]:
                pins.append((line.line_no, e.row["serial"]))
        result = outbound_service.allocate_order(
            db,
            order_id=order_id,
            scope=scope,
            actor=actor,
            command_ref=f"opening-allocate:{order_id}",
            serial_pins=pins,
        )
        actual = defaultdict(D)
        for a in result["allocations"]:
            actual[(a["order_line_id"], a["location_id"], a["identity_id"])] += D(
                a["qty"]
            )
        if result["replayed"] or planned != actual:
            raise ConflictError(
                "原订单分配与旧账预占的库位、库存身份或数量不符，整批回滚。"
            )
        outbound_service.reserve_order(
            db,
            order_id=order_id,
            scope=scope,
            actor=actor,
            command_ref=f"opening-reserve:{order_id}",
        )


def _reconcile(db, entries, cmd):
    db.flush()
    ledger = {
        entry.task_ref: (
            entry.location_id,
            entry.identity_id,
            entry.qty_change,
            entry.uom,
        )
        for entry in db.scalars(
            select(StockLedger).where(StockLedger.command_id == cmd)
        )
    }
    for e in entries:
        facts = inventory_service.available(
            db, location_id=e.location.id, identity_id=e.item.id
        )
        qty, held, reserved = _numbers(e.row)
        if ledger.get(e.row["line"]) != (e.location.id, e.item.id, qty, e.item.uom) or (
            facts.on_hand,
            facts.held,
            facts.allocated_held,
            facts.reserved,
        ) != (qty, held, held, reserved):
            raise ConflictError("截止结存、冻结、预占或流水对账不符，整批回滚。")


def execute(db, scope, context, body):
    from factoryflow.api.identity_review import locked_person

    wh, owner = _scope(scope, body)
    actor = locked_person(db, context, WRITE)
    grant = body.get("_approval_grant")
    if not grant_binds(grant, KEY, subject(body)) or grant.approver == actor:
        raise PermissionDenied("期初须另一位有权人员独立审批。")
    observed = body.get("observed", "").strip()
    require(observed, "请核实最终停写与增量复核凭据。")
    acquire_config_lock(db)
    acquire_scope_lock(db, wh)
    db.expire_all()
    for right in sorted(rights(body)):
        review._author(db, actor, right, wh, owner)
    rows = body["rows"]
    tasks._lock_target_locations(
        db,
        db.scalars(
            select(Location.id).where(
                Location.warehouse_id == wh,
                Location.code.in_({r["location"] for r in rows}),
            )
        ),
    )
    db.execute(
        select(HU.id)
        .where(
            HU.warehouse_id == wh,
            HU.owner_id == owner,
            HU.code.in_({r["hu"] for r in rows if r["hu"]}),
        )
        .order_by(HU.id)
        .with_for_update()
    ).all()
    entries, orders = verify(db, scope, body)
    lines = _stage(db, entries, owner, actor, observed)
    posted = post(
        db,
        command_ref=reference(wh, owner),
        payload_hash=compute_payload_hash(lines),
        lines=lines,
        approval_ref=grant.grant_id,
    )
    if posted.replayed:
        raise ConflictError("已有相同范围过账，请核实原始回执。")
    _protect(db, entries, actor)
    _carry(db, scope, actor, orders)
    _reconcile(db, entries, posted.command_id)
    result = dict(
        posting_id=posted.command_id,
        digest=body["digest"],
        count=len(rows),
        controls=body["controls"],
        status="posted",
    )
    record_audit(
        db,
        action="opening.posted",
        entity_type="posting_command",
        entity_id=posted.command_id,
        actor_id=actor,
        metadata=dict(
            warehouse_id=wh,
            owner_id=owner,
            approval=grant.grant_id,
            source=body["source"],
            snapshot=body["snapshot"],
            cutoff=body["cutoff"],
            observed=observed,
            digest=body["digest"],
            count=len(rows),
        ),
    )
    return result


def trace(db, scope, data):
    wh, owner = _scope(scope, data)
    cmd = db.scalar(
        select(PostingCommand).where(PostingCommand.command_ref == reference(wh, owner))
    )
    if not cmd:
        return {"posted": False}
    approval = db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.approval_id == cmd.approval_ref,
            ApprovalRequest.capability_id == KEY,
            ApprovalRequest.status == "consumed",
            ApprovalRequest.warehouse_id == wh,
            ApprovalRequest.owner_id == owner,
        )
    )
    if not approval:
        raise ConflictError("未能核实原始期初审批，请检查历史凭证。")
    rows = db.scalars(
        select(StockLedger)
        .where(
            StockLedger.command_id == cmd.id,
            StockLedger.warehouse_id == wh,
            StockLedger.owner_id == owner,
            StockLedger.movement_type == "opening",
        )
        .order_by(StockLedger.id)
    ).all()
    source = approval.scope
    if len(rows) != len(source["rows"]):
        raise ConflictError("无法核对完整期初流水。")
    return {
        "posted": True,
        "receipt": dict(
            **source,
            posting_id=cmd.id,
            approved_by=approval.decided_by,
            operator=rows[0].actor,
            posted_at=rows[0].at.isoformat(),
            observed=rows[0].note,
            ledger=[
                dict(
                    line=r.task_ref,
                    ledger_id=r.id,
                    identity_id=r.identity_id,
                    qty=str(r.qty_change),
                    uom=r.uom,
                )
                for r in rows
            ],
        ),
    }
