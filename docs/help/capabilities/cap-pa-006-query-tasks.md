# 查询任务与上架状态（CAP-PA-006）

- **Capability ID**：CAP-PA-006
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

读取单个任务的全貌（行、建议/实际库位、确认/过账数量、执行记录、证据），
或列出某仓库的未结任务。只读。

## 使用条件

- 提供 `task_id` 或 `warehouse_id` 之一
- 调用方持有 `task.read`

## 操作步骤

1. 给出定位参数
2. 调用能力
3. 核对 `suggested_location_id` 与 `actual_to_location_id` 的差异、
   `confirmed_at` 与 `posted_at` 的先后

## 操作结果

- `kind=task`：任务头 + 行 + `executions` + `evidence`
- `kind=open_tasks`：未结任务列表（`created/assigned/in_progress/confirmed`）

## 常见错误及原因

- `VALIDATION_ERROR`：未给定位参数，或任务不存在

## 权限要求

`task.read`

## 业务风险

low：只读

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-PA-006`。
