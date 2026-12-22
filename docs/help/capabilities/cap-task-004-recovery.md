# 任务暂停/恢复/异常/人工接管（CAP-TASK-004）

- **Capability ID**：CAP-TASK-004
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

处理中断的作业。四个动作都**不移动库存、不判定到达**：

| `action` | 效果 |
|---|---|
| `pause` | 任务 `paused`；在途记录保持 `PENDING`（保护不释放） |
| `resume` | `paused`/`exception` → `in_progress` |
| `exception` | 任务 `exception`，记录 `reason_code`（如 `device_fault`、`location_blocked`） |
| `takeover` | 换执行人，记录 `from_actor → to_actor`、原因与证据 |

## 使用条件

- 任务未 `posted`/`closed`/`cancelled`/`abandoned`
- `takeover` 必须改变执行人
- 调用方持有 `task.execute`

## 操作步骤

1. 给出 `task_id` 与 `action`
2. 按动作提供 `reason` / `reason_code` / `from_actor` / `to_actor`
3. 调用能力

## 操作结果

返回 `task_id / state / assigned_to`。每次动作写一条 `task_execution`
（接管写入 `manual_override from → to`），审计 `task.paused` / `task.resumed` /
`task.exception` / `task.manual_override`。

## 常见错误及原因

- `TASK_STATE_INVALID`：任务已结束或不处于可暂停状态
- `VALIDATION_ERROR`：缺少原因，或 `takeover` 两端相同

## 权限要求

`task.execute`

## 业务风险

medium：中断期间必须**保持**保护，否则库存会被重复承诺

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-TASK-004`。

人工接管先核对当前执行人，使用[执行人检索](cap-task-008-assign-task.md)选择接班人并填写原因。
接管不会确认现场实绩或执行库存过账。当前执行人发生变化时，请刷新后重新交接。
