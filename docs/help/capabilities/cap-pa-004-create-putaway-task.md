# 创建上架任务（CAP-PA-004）

- **Capability ID**：CAP-PA-004
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把收货产生的**待上架需求**（`putaway_demand`）转成上架作业：每张收货单一个任务，
每条需求一行任务行，并为每行给出**建议库位**。此能力**不移动库存**。

## 使用条件

- 仓库存在
- 需求状态为 `pending`（未被其他任务占用的才可领取）
- 调用方持有 `task.write`

## 操作步骤

1. 给出 `warehouse_id`，可选 `demand_ids` 只取指定需求
2. 调用能力
3. 需求被置为 `claimed`；后续由 CAP-TASK-008/003/PA-002 推进

## 操作结果

返回任务列表（`task_id / task_no / state / lines`）。审计写入 `task.created`。

**建议库位规则**：目的库位必须在同仓库且为 `bulk/shelf/pickface`、可分配
（`location_is_allocatable`）、满足容量、满足混放策略、未处于停用堆叠；
按"空库位优先，再 pick_sequence，再 code"择优。建议只是建议——操作员可以另选。

## 常见错误及原因

- `VALIDATION_ERROR`：仓库不存在，或指定的需求不存在/已被领取

## 权限要求

`task.write`

## 业务风险

medium：建议库位不合适会影响拣选效率，但不会造成库存错误（过账前仍会重校验）

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-PA-004`。

## 作业台

进入上架作业，选择仓库和货主。可按收货单、物料、容器、批次或序列号检索。选择同页明细，逐条查看当前建议。若部分需求被抢先认领，刷新后重新选择。已认领的货物通常应先完成任务或取消并释放，再检验放行。待检页按实物部分放行后，可按质量、容器和批序在任务中核对。逐行登记实做数量、实际库位和现场证据。确认不会移动库存，核实后执行[过账](cap-pa-005-post-putaway-task.md)。
