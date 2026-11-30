# 创建客户退货单（CAP-RET-001）

- **Capability ID**：CAP-RET-001
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

登记客户退货，**必须引用原发运行**；退货量不得超过该行实际发运量。只建单据，不入库。

## 使用条件

- 被引用的发运单已 `shipped`
- 退货量 ≤ 该发运行数量（含历史已退）
- 调用方持有 `return.write`

## 操作步骤

见契约 `input_schema`。

## 操作结果

- 退货单与行（含 `shipment_line_id`）
- 审计 `return.created`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复
- `RETURN_RULE_VIOLATION`：超额退货、未审批即过账、无授权、库存不足

## 权限要求

`return.write`

## 业务风险

medium

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/return_service.py`。
