# 调整过账（CAP-CNT-010）

- **Capability ID**：CAP-CNT-010
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把已批准的调整通过**唯一过账引擎**落到库存：一条不可变流水（`count_adjustment`）。同一调整重放不重复调整。

## 使用条件

- 调整状态为 approved 且未过账
- 调用方持有 `count.post`

## 操作步骤

见契约 `input_schema`；调用后按返回值核对。

## 操作结果

- 流水一行（差异量）、差异状态 `closed`
- 审计 `count.adjustment_posted`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复，或库位已有有效盘点计划（S-19）
- `COUNT_RULE_VIOLATION`：作用域外盘点、未复核即审批、缺授权、仍有未过账调整
- `TASK_STATE_INVALID`：计划已结束

## 权限要求

`count.post`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/count_service.py`。
