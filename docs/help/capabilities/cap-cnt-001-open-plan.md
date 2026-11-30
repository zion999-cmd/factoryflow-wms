# 开立盘点计划（并冻结）（CAP-CNT-001）

- **Capability ID**：CAP-CNT-001
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

为指定库位开立盘点计划，并用现有 `StockHold` **冻结**盘点范围。同一库位只能有一个有效盘点占用（由 PostgreSQL 部分唯一索引保证）。

## 使用条件

- 库位属于该仓库
- 目标库位没有其他有效盘点计划
- 调用方持有 `count.write`

## 操作步骤

见契约 `input_schema`；调用后按返回值核对。

## 操作结果

- 计划与其作用域、冻结数量、审计 `count.plan_created` / `count.scope_frozen`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复，或库位已有有效盘点计划（S-19）
- `COUNT_RULE_VIOLATION`：作用域外盘点、未复核即审批、缺授权、仍有未过账调整
- `TASK_STATE_INVALID`：计划已结束

## 权限要求

`count.write`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/count_service.py`。
