# 认领盘点任务（CAP-CNT-015）

- **Capability ID**：CAP-CNT-015
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

盘点员认领盘点中尚未分派的计划，或确认已分派给本人的任务；**认领人始终是登录账号本人**。已分派给他人的任务不能被他人认领。重复认领保留首次认领时间。

## 使用条件

- 计划状态为盘点中
- 计划未分派或已分派给当前账号
- 调用方持有 `count.execute` 且对整张计划授权

## 操作结果

- 计划的 `assigned_to`（未分派时设为本人）、`assigned_at`、`claimed_at`
- 审计 `count.task_claimed`

## 常见错误及原因

- `CONFLICT`：任务已分派给他人
- `COUNT_RULE_VIOLATION`：计划未在盘点中
- `VALIDATION_ERROR`：当前账号不是有效在职人员或数据范围不足
- `SCOPE_VIOLATION`：计划不在调用方数据范围

## 权限要求

`count.execute`

## 业务风险

medium

## 相关契约

`CAP-CNT-014`（分派）、`CAP-CNT-012`（盲盘工作台）。
