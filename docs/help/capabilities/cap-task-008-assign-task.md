# 分配任务（CAP-TASK-008）

- **Capability ID**：CAP-TASK-008
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把作业交给**执行方**，并记录使用的设备。核心**不知道**执行方是人、叉车还是 AGV：
`assignee` 是自由文本，服务里没有任何按执行方分支的逻辑（D0004 / R01 §6.5）。

## 使用条件

- 任务存在且未 `posted` / `cancelled`
- `assignee` 非空
- 调用方持有 `task.write`

## 操作步骤

1. 给出 `task_id` 与 `assignee`，可选 `device`
2. 调用能力
3. 任务进入 `assigned`（或保持 `in_progress` 时只换人）

## 操作结果

返回 `task_id / state / assignee`。每条任务行写一条 `assign` 执行记录；
审计写入 `task.assigned`（含 assignee 与 device）。

## 常见错误及原因

- `TASK_STATE_INVALID`：任务已 `posted`/`closed`/`cancelled`
- `VALIDATION_ERROR`：任务不存在或 `assignee` 为空

## 权限要求

`task.write`

## 业务风险

low：只改归属，不动库存

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-TASK-008`。

## 按任务选择执行人

CAP-OPS-003（契约版本 1.0.0）要求 task.read 且具有 task.write 或 task.execute。
在任务中心展开任务，在分派或人工接管中按账号、姓名搜索。被分派人员需有效且能读取、执行整项任务，
拣货同时要求过账权。设备填写实际现场设备号，不能用它代替人员登录。
账号模式同时提交 account_id、执行人账号和 expected_assignee，未分派填 null。范围或账号变化后须重新选人。
仅旧设备等外部标识可沿用文字执行人，不能以标识取得任何权限。
