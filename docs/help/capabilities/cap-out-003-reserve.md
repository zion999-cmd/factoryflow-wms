# 预占已分配库存（CAP-OUT-003）

- **Capability ID**：CAP-OUT-003
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把计划变成**声明**：对已分配的余额键建立预占。可用量下降，库存不移动。

## 使用条件

- 分配的库存仍然可用（未被其他单据预占/冻结/在途保护）
- 调用方持有 `outbound.reserve`

## 操作步骤

见契约 `input_schema`；调用能力后按返回值核对。

## 操作结果

- 预占组列表与已预占数量
- 审计 `outbound.reserved`
- **无流水**

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号/发运号重复
- `TASK_STATE_INVALID`：单据或任务状态不允许该操作
- `OUTBOUND_RULE_VIOLATION`：暂存库位可被承诺、发运超绑定、已发运仍要求取消等

## 权限要求

`outbound.reserve`

## 业务风险

medium

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/outbound_service.py`。
