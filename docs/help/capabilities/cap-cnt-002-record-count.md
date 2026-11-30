# 录入实盘结果（CAP-CNT-002）

- **Capability ID**：CAP-CNT-002
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

记录现场的实盘数量与账面快照，并据此生成差异。**不修改任何余额**。复盘是新的一轮（round 2），首次记录保留不删除。

## 使用条件

- 库位在本计划作用域内
- 计划未过账/关闭/取消
- 同一 `command_ref` 重放不重复计数
- 调用方持有 `count.execute`

## 操作步骤

见契约 `input_schema`；调用后按返回值核对。

## 操作结果

- `count_result` 与 `count_variance`（正差/负差/零差）
- 审计 `count.recorded`（含账面、实盘、差异、轮次）

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复，或库位已有有效盘点计划（S-19）
- `COUNT_RULE_VIOLATION`：作用域外盘点、未复核即审批、缺授权、仍有未过账调整
- `TASK_STATE_INVALID`：计划已结束

## 权限要求

`count.execute`

## 业务风险

medium

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/count_service.py`。
