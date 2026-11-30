# 取消任务（CAP-TASK-009）

- **Capability ID**：CAP-TASK-009
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

在**过账之前**放弃作业：作废操作员的确认（记录作废前状态），并把待上架需求放回
`pending` 供他人重做。**从不移动库存**。

## 使用条件

- 任务状态属于 `created / assigned / in_progress / confirmed`
- 给出取消原因
- 调用方持有 `task.write`

## 操作步骤

1. 给出 `task_id` 与 `reason`，可选 `release_demand`（默认 true）
2. 调用能力

## 操作结果

任务进入 `cancelled`，记录 `cancelled_from_state` 与原因；每行写 `cancel` 执行记录；
需求回到 `pending`。审计 `task.cancelled`（含作废前状态）。

## 常见错误及原因

- `TASK_STATE_INVALID`：任务已 `posted`/`closed`（库存已动，必须反向移动而非取消）
- `VALIDATION_ERROR`：原因为空

## 权限要求

`task.write`

## 业务风险

medium：作废已确认的任务会丢掉该次现场声明的效力，因此必须留痕

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-TASK-009`。
