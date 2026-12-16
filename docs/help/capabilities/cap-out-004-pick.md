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

从任务中心选择未确认的拣货行，按物料和来源位置核实数量。序列受控时只扫描该行实际序列号。少于计划时可选择短拣原因并记录说明。未核实时原因显示未知，不推断丢失或自动调整库存。确认只记录现场事实，过账后再看暂存。多行任务可先过账已确认行，再继续未处理行。只有完成全部行才显示全部过账。

出库拣货不得使用通用行确认和上架过账。若原单已结束或任务暂停，先核实任务与原单，不重复确认。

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
