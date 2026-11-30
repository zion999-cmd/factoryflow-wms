# 创建移库任务（CAP-MV-003）

- **Capability ID**：CAP-MV-003
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把移库单（`TransferOrder`）转成仓储作业：一个任务，每条移库行一行任务行。
**不移动库存，也不建立在途保护**——那是 CAP-TASK-011 的职责。

## 使用条件

- 移库单存在且未 `completed`/`cancelled`，且至少有一行 `open`
- 调用方持有 `task.write`

## 操作步骤

1. 给出 `order_id`（可选 `task_no`）
2. 调用能力
3. 移库行置 `in_progress`，随后由 CAP-TASK-011 开始位移

## 操作结果

返回 `task_id / task_no / state / lines`。审计写入 `task.created`。

## 常见错误及原因

- `TASK_STATE_INVALID`：移库单已结束或无 open 行
- `VALIDATION_ERROR`：移库单不存在

## 权限要求

`task.write`

## 业务风险

low：只产生作业，不产生库存事实

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-MV-003`。
