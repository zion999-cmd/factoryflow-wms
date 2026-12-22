# 分派盘点任务（CAP-CNT-014）

- **Capability ID**：CAP-CNT-014
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把盘点计划分派给一个**真实、在职、具备本计划仓库与全部货主数据范围**的用户账号。被分派人按账号主数据校验，不接受随意姓名；记录分派人（登录账号）与时间。重新分派会替换被分派人并清除原认领。分派后只有被分派人可以录入实盘。

## 使用条件

- 计划状态为盘点中
- 被分派人是有效的在职人员账号且数据范围覆盖本计划
- 调用方持有 `count.write` 且对整张计划授权

## 操作结果

- 计划的 `assigned_to`、`assigned_by`、`assigned_at` 更新
- 审计 `count.task_assigned`

## 常见错误及原因

- `VALIDATION_ERROR`：被分派人不存在/非在职用户/数据范围不足
- `COUNT_RULE_VIOLATION`：计划未在盘点中
- `SCOPE_VIOLATION`：计划不在调用方数据范围

## 权限要求

`count.write`

## 业务风险

medium

## 相关契约

`CAP-CNT-015`（认领）、`CAP-CNT-002`（录入）。
