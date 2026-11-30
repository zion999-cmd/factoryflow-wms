# 确认任务行（CAP-TASK-010）

- **Capability ID**：CAP-TASK-010
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

记录**现场事实**：实际使用的目标库位、数量与证据。**不移动库存**——
`confirmed` 与 `posted` 是两个状态（CAP-TASK-010 的核心约定）。

## 使用条件

- 任务处于 `created/assigned/in_progress`，该行仍为 `pending`
- 目的库位通过容量、混放、可达性、身份一致性校验
- 若行指定了 HU：HU 当前位置必须等于任务行的来源库位，且该身份属于该 HU
- 调用方持有 `task.execute`

## 操作步骤

1. 给出 `task_id / line_no`，可选 `to_location_id`（缺省用建议库位）、`qty`、`device`
2. 可附 `evidence`（`scan/weight/photo/manual` + 值）
3. 调用能力

## 操作结果

返回 `line_state=confirmed`、`confirmed_qty`、`to_location_id`、`suggested_location_id`、
`matched_suggestion`、`posted=false`。写入一条 `confirm` 执行记录与证据行；
审计 `task.line_confirmed`（含是否采纳建议库位）。

**此时库存未变**：DOCK 仍有货，目的库位仍为空。

## 常见错误及原因

- `TASK_STATE_INVALID`：任务或行已确认/已过账/已取消
- `PLACEMENT_VIOLATION`：容量不足、混放违规、库位不可分配、堆叠不可达、
  身份与 HU 不一致、HU 位置与任务来源不符、来源库存不足
- `VALIDATION_ERROR`：数量超出任务量或 ≤ 0

## 权限要求

`task.execute`

## 业务风险

high：确认是过账的前提。确认错了必须取消（未过账）或反向移动（已过账），
不允许直接改历史。

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-TASK-010`。
