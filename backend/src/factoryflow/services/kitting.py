"""按可证明的整批组合转换。审批保存关系，库存只由 Posting Core 记账。"""

from collections import Counter, defaultdict
from decimal import Decimal as D
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from factoryflow.approvals import ApprovalRequest, digest_scope, grant_binds
from factoryflow.audit import record_audit
from factoryflow.domain.masterdata import Lot, Owner
from factoryflow.domain.models import (
    InventoryIdentity as Item,
    Location,
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.posting import (
    PostingLine,
    compute_payload_hash,
    post,
    resolve_identity,
)
from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.domain.task import TaskLine
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation, PermissionDenied
from factoryflow.services import (
    inventory_service as inventory,
    shelf_life,
    task_service as tasks,
)
from factoryflow.services.document_review_service import _lock, _author

KEY = "CAP-KIT-002"
READ = ("stock.read",)
WRITE = ("stock.read", "kit.execute")
FIELDS = ("action", "warehouse_id", "owner_id", "kit", "components", "basis")


def subject(body):
    return {k: body[k] for k in FIELDS}


def check(ok, message):
    if not ok:
        raise ConflictError(message)


def _place(db, wh, row):
    loc = db.get(Location, row["location_id"])
    if not loc or loc.warehouse_id != wh:
        raise ScopeViolation("无法核实库位。")
    check(
        loc.active and loc.kind in tasks.STORAGE_KINDS and loc.code == row["location"],
        "请选择当前仓可用存储库位，重新核对库位码。",
    )
    return loc


def _product(db, owner, key, row):
    p = db.get(Product, key)
    if not p or p.owner_id not in (owner, None):
        raise ScopeViolation("物料不属于当前货主。")
    check(
        p.active
        and p.sku == row["sku"]
        and p.uom == row["uom"]
        and p.version == row["version"],
        "物料、版本或单位已变更。",
    )
    check(not p.serial_controlled, "序列实物不能按普通批量转换。")
    qty = D(row["qty"])
    check(qty > 0, "请填写正数。")
    validate_stock_quantity(p, qty, p.uom)
    return p


def _free(db, place, item, qty):
    free = inventory.available(db, location_id=place.id, identity_id=item.id)
    check(free.allocatable >= qty, "请核对来源的可用量、占用、冻结与质量。")


def _fresh_plan(db, request):
    # The signed run stays unchanged. A later request binds the current master versions.
    plan = request.subject_facts
    check(
        plan == request.scope and digest_scope(plan) == request.scope_digest,
        "原组合审批证据不一致。",
    )
    kit = plan["kit"]
    return dict(
        plan,
        kit=dict(kit, version=db.get(Product, kit["product_id"]).version),
        components=[
            dict(
                r,
                version=db.get(
                    Product, db.get(Item, r["identity_id"]).product_id
                ).version,
            )
            for r in plan["components"]
        ],
    )


def _origin(db, wh, owner, kit, parts):
    ref = kit.get("source")
    stmt = _history(wh, owner).where(PostingCommand.id == ref)
    pair = db.execute(stmt).one_or_none()
    if not pair:
        raise ScopeViolation("请选取本仓本货主的原组套记录。")
    request, cmd = pair
    original = _fresh_plan(db, request)
    check(
        original["action"] == "assemble"
        and original["kit"] == {k: v for k, v in kit.items() if k != "source"},
        "套件与组套来源不符。",
    )
    check(
        [dict(r, loss="0") for r in original["components"]]
        == [dict(r, loss="0") for r in parts],
        "组件或批量与原组套记录不符。",
    )
    check(
        not db.scalar(
            select(PostingCommand.id).where(
                PostingCommand.command_ref == f"kit-return:{cmd.id}"
            )
        ),
        "该批已经拆回。",
    )
    return cmd


def _history(wh, owner):
    return (
        select(ApprovalRequest, PostingCommand)
        .join(
            PostingCommand, PostingCommand.approval_ref == ApprovalRequest.approval_id
        )
        .where(
            ApprovalRequest.warehouse_id == wh,
            ApprovalRequest.owner_id == owner,
            ApprovalRequest.status == "consumed",
            ApprovalRequest.capability_id == KEY,
        )
    )


def _rows(db, cmd):
    return db.scalars(
        select(StockLedger)
        .where(StockLedger.command_id == cmd.id)
        .order_by(StockLedger.id)
    ).all()


def _kit_item(db, wh, owner, kit, parts, cmd):
    entries = _rows(db, cmd)
    up = [r for r in entries if r.qty_change > 0]
    check(
        len(up) == 1
        and up[0].movement_type == "kit_assemble"
        and up[0].batch == kit["lot"]
        and up[0].product_id == kit["product_id"]
        and up[0].location_id == kit["location_id"]
        and up[0].qty_change == D(kit["qty"])
        and Counter(
            (r.location_id, r.identity_id, -r.qty_change)
            for r in entries
            if r.qty_change < 0
        )
        == Counter((r["location_id"], r["identity_id"], D(r["qty"])) for r in parts),
        "原始组合与流水不一致。",
    )
    # No credit from a different source may be substituted for the original batch.
    extra = (
        select(StockLedger.command_id)
        .where(
            StockLedger.product_id == kit["product_id"],
            StockLedger.batch == kit["lot"],
            StockLedger.command_id.is_distinct_from(cmd.id),
        )
        .group_by(StockLedger.command_id)
        .having(func.sum(StockLedger.qty_change) > 0)
    )
    check(not db.execute(extra).first(), "批次来源已不唯一，请核对历史。")
    original = db.get(Item, up[0].identity_id)
    item = db.scalar(
        select(Item).where(
            Item.owner_id == owner,
            Item.lot_id == original.lot_id,
            Item.product_id == kit["product_id"],
            Item.quality_status == "AVAILABLE",
            Item.hu_id.is_(None),
            Item.serial_id.is_(None),
        )
    )
    check(item is not None, "请先按质量和容器流程核实套件。")
    shelf_life.require_identity(db, item.id, wh)
    return item


def inspect(db, scope, body):
    wh, owner = body["warehouse_id"], body["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    check(body["basis"].strip(), "请提供业务依据。")
    for cls, key in ((Warehouse, wh), (Owner, owner)):
        obj = db.get(cls, key)
        check(obj and obj.active, "仓库或货主不可用。")
    kit, parts = body["kit"], body["components"]
    build = body["action"] == "assemble"
    target = _place(db, wh, kit)
    product = _product(db, owner, kit["product_id"], kit)
    check(kit["lot"].strip() and kit["lot"] == kit["lot"].strip(), "请核对成套批号。")
    check(
        len(set((r["identity_id"], r["location_id"]) for r in parts)) == len(parts),
        "同一库位的同一身份请合并填报。",
    )
    inputs = []
    expiry = []
    for r in parts:
        loc = _place(db, wh, r)
        check(loc.id != target.id, "组件与套件须分位存放。")
        item = db.get(Item, r["identity_id"])
        if (
            not item
            or item.owner_id != owner
            or (
                build
                and not db.scalar(
                    select(StockBalance.id).where(
                        StockBalance.identity_id == item.id,
                        StockBalance.location_id == loc.id,
                    )
                )
            )
        ):
            raise ScopeViolation("请核实组件来源。")
        p = _product(db, owner, item.product_id, r)
        check(
            item.product_id != product.id
            and not item.hu_id
            and not item.serial_id
            and item.uom == p.uom
            and item.quality_status == "AVAILABLE",
            "仅支持与套件不同的可用散件，请先核实容器与质量。",
        )
        check(
            (inventory.identity_labels(db, item)["lot"] or "") == r["lot"]
            and (not p.batch_tracked or item.lot_id),
            "请核对组件批号。",
        )
        shelf_life.require_identity(db, item.id, wh)
        if item.lot_id and (date := db.get(Lot, item.lot_id).expiry_date):
            expiry.append(date)
        qty, loss = D(r["qty"]), D(r["loss"])
        if loss:
            validate_stock_quantity(p, loss, p.uom)
        check(
            loss <= qty and (body["action"] == "disassemble" or not loss),
            "仅拆套允许经审批的未回收差额。",
        )
        if build:
            _free(db, loc, item, qty)
        inputs.append((loc, item, qty - loss))
    check(
        len({i.product_id for _, i, _ in inputs}) >= 2 and any(q for _, _, q in inputs),
        "至少两种组件，整批灭失请走报废。",
    )
    cmd = None
    output = None
    if build:
        check(
            "source" not in kit
            and not db.scalar(
                select(Lot.id).where(
                    Lot.product_id == product.id, Lot.code == kit["lot"]
                )
            ),
            "成套批号已使用或来源不符。",
        )
    else:
        cmd = _origin(db, wh, owner, kit, parts)
        output = _kit_item(db, wh, owner, kit, parts, cmd)
        _free(db, target, output, D(kit["qty"]))
    return target, product, inputs, min(expiry, default=None), cmd, output


def _admit(db, source, arriving):
    for loc, rows in arriving.items():
        tasks._validate_location_rules(
            db,
            line=TaskLine(from_location_id=source.id),
            identity=rows[0][0],
            target=loc,
            qty=sum(q for _, q in rows),
            identities=[item for item, _ in rows],
        )
        for item, qty in rows:
            check(
                not inventory.scope_gate(
                    db, location_id=loc.id, identity_id=item.id
                ).blocked,
                "目标位置或批次冻结。",
            )
            tasks._validate_physical(
                db, location=loc, hu_id=None, identity=item, qty=qty, uom=item.uom
            )


def execute(db, scope, context, body):
    from factoryflow.api.identity_review import locked_person

    actor = locked_person(db, context, WRITE)
    grant = body.get("_approval_grant")
    if not grant_binds(grant, KEY, subject(body)) or grant.approver == actor:
        raise PermissionDenied("需独立审批本次完整组合。")
    if not body.get("observed", "").strip():
        raise ValidationError("请核实实物并填写执行凭据。")
    wh, owner = body["warehouse_id"], body["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    _lock(db, wh)
    for right in WRITE:
        _author(db, actor, right, wh, owner)
    kit = body["kit"]
    for row in [kit, *body["components"]]:
        _place(db, wh, row)
    tasks._lock_target_locations(
        db, [r["location_id"] for r in [kit, *body["components"]]]
    )
    target, product, inputs, expiry, original, output = inspect(db, scope, body)
    build = original is None
    if build:
        lot_id = db.scalar(
            insert(Lot)
            .values(product_id=product.id, code=kit["lot"], expiry_date=expiry)
            .on_conflict_do_nothing()
            .returning(Lot.id)
        )
        check(lot_id, "请核实批次，不能重复组套。")
        output = resolve_identity(
            db,
            product_id=product.id,
            owner_id=owner,
            uom=product.uom,
            lot_code=kit["lot"],
            serial_no=None,
            hu_id=None,
            quality_status="QUARANTINE" if product.inspection_required else "AVAILABLE",
        )
        ref = f"kit-batch:{lot_id}"
    else:
        ref = f"kit-return:{original.id}"
    sign = 1 if build else -1
    arriving = defaultdict(list)
    lines = []
    for loc, item, qty in [
        (target, output, sign * D(kit["qty"])),
        *((l, i, -sign * q) for l, i, q in inputs if q),
    ]:
        if qty > 0:
            arriving[loc].append((item, qty))
        lines.append(
            PostingLine(
                location_id=loc.id,
                identity_id=item.id,
                qty_change=qty,
                uom=item.uom,
                product_id=item.product_id,
                owner_id=owner,
                actor=actor,
                movement_type="kit_" + body["action"],
                note=body["observed"],
            )
        )
    _admit(db, inputs[0][0] if build else target, arriving)
    posting = post(
        db,
        command_ref=ref,
        payload_hash=compute_payload_hash(lines),
        lines=lines,
        approval_ref=grant.grant_id,
        compensates_ref=original.command_ref if body["action"] == "reverse" else None,
    )
    for loc, rows in arriving.items():
        if len(rows) > 1:
            for item, _ in rows:
                tasks._validate_physical(
                    db, location=loc, hu_id=None, identity=item, qty=D(0), uom=item.uom
                )
    result = dict(
        action=body["action"],
        sku=product.sku,
        lot=kit["lot"],
        posting_id=posting.command_id,
        qty=kit["qty"],
        status=output.quality_status,
    )
    record_audit(
        db,
        action="kit.posted",
        entity_type="posting_command",
        entity_id=posting.command_id,
        actor_id=actor,
        metadata={
            **result,
            "source": kit.get("source"),
            "approval": grant.grant_id,
            "observed": body["observed"],
            "basis": body["basis"],
            "digest": digest_scope(subject(body)),
        },
    )
    return result


def history(db, scope, body):
    wh, owner = body["warehouse_id"], body["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    stmt = _history(wh, owner)
    if body.get("lot"):
        stmt = stmt.where(
            PostingCommand.id.in_(
                select(StockLedger.command_id).where(
                    StockLedger.warehouse_id == wh, StockLedger.batch == body["lot"]
                )
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = []
    for req, cmd in db.execute(
        stmt.order_by(PostingCommand.id.desc())
        .offset(body.get("offset", 0))
        .limit(body.get("limit", 25))
    ):
        movements = _rows(db, cmd)
        check(
            movements
            and all(
                r.warehouse_id == wh and db.get(Item, r.identity_id).owner_id == owner
                for r in movements
            ),
            "请核对转换流水。",
        )
        closed = db.scalar(
            select(PostingCommand.id).where(
                PostingCommand.command_ref == f"kit-return:{cmd.id}"
            )
        )
        rows.append(
            dict(
                posting_id=cmd.id,
                plan=req.subject_facts,
                current=_fresh_plan(db, req)
                if not closed and req.subject_facts["action"] == "assemble"
                else None,
                operator=req.consumed_by,
                reviewer=req.decided_by,
                at=cmd.created_at.isoformat(),
                observed=movements[0].note,
                returned=bool(closed),
                entries=[
                    dict(
                        identity_id=r.identity_id,
                        qty=str(r.qty_change),
                        sku=db.get(Product, r.product_id).sku,
                        lot=r.batch,
                        uom=r.uom,
                        location=db.get(Location, r.location_id).code,
                    )
                    for r in movements
                ],
            )
        )
    return dict(rows=rows, total=total)
