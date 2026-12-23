"""生成可分发的独立 2020-12 协议文件。"""
import json
from pathlib import Path

from .mapping import CONFIG, TEMPLATES
from .profiles import PROFILES, envelope
from .schema import ENVELOPE, SCHEMAS, VERSION


ROUTES = {
    "production": ("生产需求", "ERP 或 MES", "按工单托管责任区分供料与实际消耗。"),
    "supply": ("计划供应", "ERP", "同一在办入库需求的预计到货，实收由 WMS 确认。"),
    "device": ("设备观察", "WCS 或 RCS", "任务及容器位置观察不等于执行过账。"),
    "snapshot": ("库存快照", "对端申报，WMS 核对", "按物料、质量、批次和在途口径逐项对账。"),
}


def dictionary():
    return {
        "version": VERSION,
        "identity": ["source", "target", "warehouse", "owner", "type", "external_ref", "revision"],
        "fields": {
            "message_id": "来源分区内唯一投递标识，重发不变",
            "idempotency_key": "同一意图的重试键，不能复用于不同内容",
            "correlation_id": "请求与结果关联号", "causation_id": "直接原因消息号",
            "demand_links": "实施岗在生产路由发布时追加的关联，不接受报文自报归属。",
            "demand_id": "仓库与货主内统一生产需求号，authority 唯一主报，reference 仅参照。",
            "external_ref": "对象在来源系统的业务编码", "revision": "正整数，按同一对象递增",
            "line_ref": "当前凭据内唯一行号，保留前导零", "source_line": "引用原单行号",
            "source_ref": "以来源系统与单据类型限定原单编号", "reverses": "冲销所引用的原实绩",
            "occurred_at": "事件发生时刻，时间戳须有时区", "as_of": "快照截至时刻，含端点",
            "material": "货主内物料编码", "unit": "行数量单位，换算须由服务端验证",
            "planned_qty": "计划量", "required_qty": "需求量", "requested_qty": "申请量",
            "expected_qty": "车次预期量", "arrived_qty": "实到量", "accepted_qty": "实收量",
            "rejected_qty": "拒收量", "reserved_qty": "快照预占量", "confirmed_qty": "现场确认量",
            "issued_qty": "WMS 已出账量", "returned_qty": "已退回量", "consumed_qty": "实际消耗量",
            "shipped_qty": "发运过账量", "converted_qty": "质量转换量", "adjusted_qty": "调整绝对量",
            "affected_qty": "异常涉及量", "on_hand": "申报时点在库量", "declared_qty": "换算后的申报量",
            "actual_qty": "WMS 时点量，无法证明时为空",
        },
        "quantity": "十进制文本，整数最多 16 位、小数最多 4 位。行上数量同单位，不以浮点或默认值补齐。",
        "contracts": {**{key: dict(name=name, authority=authority, meaning=note, admission="gateway",
                                   actions=list(SCHEMAS[key]), feedback=key+".result.schema.json")
                         for key, (name, authority, note) in ROUTES.items()},
                      **{key: dict(name=profile.name, authority=profile.authority, meaning=profile.lifecycle,
                                   admission="validation", actions=[profile.action], schema=key+".schema.json")
                         for key, profile in PROFILES.items()}},
    }


def catalog():
    schemas = {"envelope": ENVELOPE, "mapping": CONFIG}
    schemas.update({kind+"."+action: schema for kind, actions in SCHEMAS.items()
                    for action, schema in actions.items()})
    schemas.update({key: envelope(key) for key in PROFILES})
    from .results import schema as result_schema
    schemas.update({kind+".result": result_schema(kind) for kind in SCHEMAS})
    return {key+".schema.json": {"$schema": "https://json-schema.org/draft/2020-12/schema",
                                "$id": f"urn:factoryflow:{VERSION}:{key}", **value}
            for key, value in schemas.items()} | {"templates.json": TEMPLATES, "dictionary.json": dictionary()}


def publish(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in catalog().items():
        (directory/name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    publish(Path("docs/contracts/integration")/VERSION)
