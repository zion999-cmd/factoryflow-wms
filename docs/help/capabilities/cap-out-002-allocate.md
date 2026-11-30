# 分配出库需求（CAP-OUT-002）

- **Capability ID**：CAP-OUT-002
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

决定用哪些库存满足需求（业务分配），并记录缺口。**不改变任何余额与预占**——分配只是计划。

## 使用条件

- 单据未处于 shipped/closed/cancelled
- 同一命令可重放；已分配的行不会被再次分配
- 调用方持有 `outbound.allocate`

## 操作步骤

见契约 `input_schema`；调用能力后按返回值核对。

## 操作结果

- 业务分配行与缺口（`short`）
- 审计 `outbound.allocated`
- **无流水**

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号/发运号重复
- `TASK_STATE_INVALID`：单据或任务状态不允许该操作
- `OUTBOUND_RULE_VIOLATION`：暂存库位可被承诺、发运超绑定、已发运仍要求取消等

## 权限要求

`outbound.allocate`

## 业务风险

medium

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/outbound_service.py`。
