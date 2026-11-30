# 拣货确认与过账（CAP-OUT-004）

- **Capability ID**：CAP-OUT-004
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

记录现场拣货（不改库存），随后过账为 **BIN → STAGE 守恒移动**，并在**同一事务**建立 StagingBinding。

## 使用条件

- 任务类型为 pick；暂存目标必须是 staging 库位
- 允许短拣（按实拣记录），不允许超拣
- 调用方持有 `task.execute + task.post`

## 操作步骤

见契约 `input_schema`；调用能力后按返回值核对。

## 操作结果

- 守恒流水（`pick`，净额 0）、StagingBinding、预占切片 BIN→STAGE
- 审计 `task.line_confirmed` / `task.posted` / `reservation.relocate`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号/发运号重复
- `TASK_STATE_INVALID`：单据或任务状态不允许该操作
- `OUTBOUND_RULE_VIOLATION`：暂存库位可被承诺、发运超绑定、已发运仍要求取消等

## 权限要求

`task.execute + task.post`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/outbound_service.py`。
