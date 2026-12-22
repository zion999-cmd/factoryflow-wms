"""§8.4 厂商中立的引用及业务事实。此目录不授予任何业务执行权限。"""
from dataclasses import dataclass

from .schema import CODE, ENVELOPE, LINE, NOTE, QTY, TIME, array, obj


@dataclass(frozen=True)
class Profile:
    name: str
    authority: str
    lifecycle: str
    action: str
    body: dict


def choice(*values):
    return {"enum": list(values)}


def master(name, system, meaning, **fields):
    return Profile(name, system, meaning, "describe",
                   obj({"name": NOTE, "active": {"type": "boolean"}, **fields}))


def intent(name, system, meaning, lines, **fields):
    return Profile(name, system, meaning, "plan",
                   obj({"state": choice("draft", "released", "cancelled", "closed"),
                        "lines": array(obj({**LINE, **lines})), **fields}))


def fact(name, system, meaning, lines, **fields):
    return Profile(name, system, meaning, "report",
                   obj({"source_ref": CODE, "source_system": CODE, "source_type": CODE,
                        "lines": array(obj({**LINE, "source_line": CODE, **lines})), **fields},
                       reverses=CODE))


ERP = "企业主数据或 ERP"
WMS = "WMS"
QUALITY = choice("AVAILABLE", "QUARANTINE", "BLOCKED", "SCRAPPED")
OPTION = {"oneOf": [CODE, {"type": "null"}]}
IDENTITY = dict(lot=OPTION, serial=OPTION, hu=OPTION, quality=QUALITY, position=CODE)
DATE = {"type": "string", "format": "date", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}
PROFILES = {
    "organization": master("组织", ERP, "工厂或货主。停用保留历史引用。", role=choice("plant", "owner")),
    "unit": master("计量单位", ERP, "仅声明维度，不推定任何换算比率。",
                   dimension=choice("count", "mass", "volume", "length", "area", "package")),
    "material": master("物料", ERP, "所属货主的 SKU 与基本单位，追溯控制随版发布。",
                       unit=CODE, lot_controlled={"type": "boolean"}, serial_controlled={"type": "boolean"}),
    "partner": master("业务伙伴", ERP, "按角色区分收发对象。", role=choice("supplier", "customer", "carrier")),
    "warehouse": master("仓库", WMS, "归属已知工厂，仓库编码与信封一致。", plant=CODE),
    "zone": master("库区", WMS, "在信封仓库内识别，功能编码由批准的仓库字典给出。", kind=CODE),
    "location": master("库位", WMS, "属于同仓库区。", zone=CODE, kind=CODE),
    "lot": Profile("批次", "主数据与实收追溯", "物料下的批次，未知效期留空。", "describe",
                   obj({"material": CODE, "manufactured": {"oneOf": [DATE, {"type": "null"}]},
                        "expires": {"oneOf": [DATE, {"type": "null"}]}, "blocked": {"type": "boolean"}})),
    "serial": Profile("序列", WMS, "物料下的序列与批次关系，非数量。", "describe",
                      obj({"material": CODE, "lot": OPTION, "present": {"type": "boolean"}})),
    "hu": Profile("物流处理单元", WMS, "直接容器与载具关系。空载、移动和离仓不产生物料数量。",
                  "describe", obj({"kind": CODE, "parent": OPTION, "carrier": OPTION, "position": OPTION})),
    "purchase": intent("采购供应", ERP, "采购计划，实际到货另据实收凭据。",
                       {"planned_qty": QTY}, supplier=CODE, expected_at=TIME),
    "sale": intent("销售需求", ERP, "原始销售需求不等于仓库承诺或已发数量。",
                   {"required_qty": QTY}, customer=CODE, required_at=TIME),
    "transfer": intent("调拨申请", "ERP 或 WMS", "发出、在途、接收按两端实绩核对。",
                       {"planned_qty": QTY, "from_position": CODE, "to_position": CODE},
                       destination_warehouse=CODE),
    "return": intent("退货申请", "ERP、MES 或 WMS", "客户关联原发运，退供关联原收货，退料关联原工单。",
                     {"requested_qty": QTY, "source_line": CODE}, source_system=CODE, source_ref=CODE,
                     source_type=choice("shipment", "receipt", "production"),
                     direction=choice("customer", "supplier", "production")),
    "allocation": fact("预占余额", WMS, "时点占用，不与库存余额相加。", {**IDENTITY, "reserved_qty": QTY},
                       as_of=TIME),
    "receipt": fact("实收凭证", WMS, "原单下本次接收与拒收，待处理为差额。", {
        **IDENTITY, "arrived_qty": QTY, "accepted_qty": QTY, "rejected_qty": QTY}),
    "shipment": fact("发运凭证", WMS, "原单下本次实际出库。", {**IDENTITY, "shipped_qty": QTY}),
    "consumption": fact("实际消耗", "按工单托管模式指定 WMS 或 MES", "工单行本次实际消耗。已交接不得二次扣账。",
                        {**IDENTITY, "consumed_qty": QTY}, custody=choice("wms", "mes")),
    "quality": fact("质量转换", WMS, "既有质量决定的实物转换量，quality 是转换后的质量。",
                    {**IDENTITY, "prior_quality": QUALITY, "converted_qty": QTY}, decision_ref=CODE),
    "adjustment": fact("调整过账", WMS, "审批后的本次库存增减，不以正负号隐含方向。",
                       {**IDENTITY, "direction": choice("gain", "loss"), "adjusted_qty": QTY},
                       decision_ref=CODE, reason=NOTE),
    "task": Profile("仓库任务", WMS, "任务实绩不推定完成库存过账。", "report",
                    obj({"source_ref": CODE, "source_system": CODE, "source_type": CODE, "kind": CODE,
                         "state": choice("created", "assigned", "in_progress", "paused", "confirmed", "partially_posted",
                                         "posted", "closed", "cancelled", "exception", "abandoned"),
                         "lines": array(obj({**LINE, "source_line": CODE, "planned_qty": QTY,
                                             "confirmed_qty": QTY, "hu": OPTION}))})),
    "incident": Profile("库存异常", WMS, "发现与处置分离，发现量不得作为核销数量。", "report",
                        obj({"category": CODE, "state": choice("open", "investigated", "restore", "scrap", "recovered", "repack", "repacked",
                            "posted", "disposed", "closed"), "lines": array(obj({
                                **LINE, **IDENTITY, "affected_qty": QTY}))}, decision_ref=CODE)),
}


def envelope(key):
    profile = PROFILES[key]
    common = {k: ENVELOPE["properties"][k] for k in ENVELOPE["required"]}
    return obj({**common, "target": CODE, "type": {"const": key}, "action": {"const": profile.action},
                "data": profile.body}, causation_id=CODE)
