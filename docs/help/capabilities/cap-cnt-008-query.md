# 查询盘点与证据（CAP-CNT-008）

- **Capability ID**：CAP-CNT-008
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

读取计划全貌：作用域、实盘记录（含轮次与证据）、差异、调整（含授权与审批人）。只读。

## 使用条件

- 计划存在
- 调用方持有 `count.read`

## 操作步骤

见契约 `input_schema`；调用后按返回值核对。

## 操作结果

- 计划视图，只读、无副作用

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复，或库位已有有效盘点计划（S-19）
- `COUNT_RULE_VIOLATION`：作用域外盘点、未复核即审批、缺授权、仍有未过账调整
- `TASK_STATE_INVALID`：计划已结束

## 权限要求

`count.read`

## 业务风险

low

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/count_service.py`。
