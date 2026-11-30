# 查询出库单与暂存绑定（CAP-OUT-009）

- **Capability ID**：CAP-OUT-009
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

读取出库单全貌：行、业务分配、暂存绑定（含已发运与剩余）、发运单。只读。

## 使用条件

- 单据存在
- 调用方持有 `outbound.read`

## 操作步骤

见契约 `input_schema`；调用能力后按返回值核对。

## 操作结果

- 单据视图（行/分配/绑定/发运），只读、无副作用

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号/发运号重复
- `TASK_STATE_INVALID`：单据或任务状态不允许该操作
- `OUTBOUND_RULE_VIOLATION`：暂存库位可被承诺、发运超绑定、已发运仍要求取消等

## 权限要求

`outbound.read`

## 业务风险

low

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/outbound_service.py`。
