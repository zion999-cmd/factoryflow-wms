"""Bounded, declarative business templates. Only the generic plan executor performs effects."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .provider import ProviderError


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


Code = Annotated[str, Field(pattern=r"^[\w-]{1,24}$")]
Id = Annotated[int, Field(gt=0)]


class Factory(Fields):
    owner: Code
    uom: Code
    warehouses: list[Code] = Field(min_length=1, max_length=6)
    zones: list[Code] = Field(min_length=1, max_length=8)
    products: list[Code] = Field(min_length=1, max_length=30)


class Documents(Fields):
    warehouse_id: Id
    owner_id: Id
    product_id: Id
    uom: Code
    purchase: Code
    sales: Code
    incoming: Id
    outgoing: Id
    staging_location_id: Id


class Pick(Fields):
    order_id: Id
    staging_location_id: Id
    assignee: Code


class Review(Fields):
    warehouse_id: Id
    owner_id: Id
    order_id: Id


class Step(Fields):
    key: str = Field(pattern=r"^CAP-[A-Z]+-\d{3}$")
    payload: dict
    # Physical work is never a callable step. Wait for a verifiable read instead.
    wait_for: Literal["posted_task", "shipped_order"] | None = None


class Batch(Fields):
    steps: list[Step] = Field(min_length=1, max_length=80)


TEMPLATES = {
    "build_factory": (
        Factory,
        "搭建制造工厂。按给定编码创建一个货主、单位、多仓，每仓各库区与货位、收货口和暂存位，以及各个物料。",
    ),
    "create_documents": (
        Documents,
        "同一物料的采购入库与销售出库计划，入库下达，出库不自动预占。",
    ),
    "assign_pick": (
        Pick,
        "针对已预占的订单生成拣货任务、分派给指定人员、等待实际过账。",
    ),
    "check_order_stock": (Review, "依次查询出库单和库存并保存两份回执。"),
    "propose_steps": (
        Batch,
        "按顺序提交多个数字操作，key 是已发现的能力，payload 为相应参数。",
    ),
}


def reference(number, path):
    return {"from_step": number, "path": path}


def expand(name, args):
    try:
        obj = TEMPLATES[name][0].model_validate(args)
    except (KeyError, ValidationError):
        raise ProviderError("计划字段或数量不完整，请按所选任务补充资料。") from None
    steps = []

    def add(key, **payload):
        steps.append(dict(key="CAP-" + key, payload=payload))
        return reference(len(steps), "id")

    if isinstance(obj, Batch):
        return [step.model_dump(exclude_none=True) for step in obj.steps]
    if isinstance(obj, Factory):

        def create(entity, code, **args):
            return add(
                "MD-012", action="create", entity=entity, code=code, name=code, **args
            )

        owner = create("owner", obj.owner)
        create("uom", obj.uom)
        for code in obj.warehouses:
            wh = create("warehouse", code)
            for zone in obj.zones:
                z = create("zone", zone, warehouse_id=wh)
                create(
                    "location",
                    code + "-" + zone,
                    warehouse_id=wh,
                    zone_id=z,
                    kind="bulk",
                    allocatable=True,
                )
            for kind in ("dock", "staging"):
                add(
                    "WEB-017",
                    warehouse_id=wh,
                    kind=kind,
                    code=code + "-" + kind,
                    name=code + "-" + kind,
                )
        for sku in obj.products:
            add(
                "MD-013",
                action="create",
                sku=sku,
                name=sku,
                uom=obj.uom,
                owner_id=owner,
            )
    if isinstance(obj, Documents):
        scope = dict(warehouse_id=obj.warehouse_id, owner_id=obj.owner_id)
        add(
            "IN-006",
            order_no=obj.purchase,
            dispatch=True,
            **scope,
            lines=[
                dict(
                    product_id=obj.product_id,
                    expected_qty=str(obj.incoming),
                    uom=obj.uom,
                )
            ],
        )
        add(
            "OUT-001",
            order_no=obj.sales,
            staging_location_id=obj.staging_location_id,
            dispatch_mode="checked",
            **scope,
            lines=[dict(product_id=obj.product_id, qty=str(obj.outgoing))],
        )
    if isinstance(obj, Pick):
        add(
            "WEB-014",
            order_id=obj.order_id,
            staging_location_id=obj.staging_location_id,
        )
        task = reference(1, "task_id")
        add("TASK-008", task_id=task, assignee=obj.assignee)
        add("PA-006", task_id=task)
        steps[-1]["wait_for"] = "posted_task"
    if isinstance(obj, Review):
        add(
            "WEB-002",
            order_id=obj.order_id,
            warehouse_id=obj.warehouse_id,
            owner_id=obj.owner_id,
        )
        add("WEB-003", warehouse_id=obj.warehouse_id, owner_id=obj.owner_id)
    return steps
