# 移库补偿（撤销已过账移动，CAP-MV-002）

- **Capability ID**：CAP-MV-002
- **契约版本**：1.0.0
- **风险级别**：**high_risk**

## 用途

已过账的移动**不能删改历史**。撤销只能通过**补偿**：把库存搬回去，
追加反向守恒流水，任务置 `abandoned` 并记录原因。

## 使用条件

- 任务为 `posted` 或 `partially_posted`
- 每行都有已确认到达的在途记录
- **必须**提供覆盖该任务的审批凭证（`ApprovalToken`），调用方不能自称已获授权
- 调用方持有 `task.compensate`

## 操作步骤

1. 取得外部审批
2. 给出 `task_id` 与 `reason`，并附 `approval`
3. 调用能力

## 操作结果

返回 `compensated_lines`；流水 `movement_type=transfer_compensate`
（每行反向守恒对）；审计 `move.compensate`。

一次移库 + 一次补偿 = **4 条流水、净额 0**，原始两行仍在。

## 常见错误及原因

- `TASK_STATE_INVALID`：任务未过账
- `TRANSIT_RULE_VIOLATION`：缺少已确认到达记录
- 审批相关错误：无凭证/凭证未覆盖该任务/已过期

## 权限要求

`task.compensate` + 有效审批凭证（必填绑定 `task_id`）

## 业务风险

high：写库存并推翻一次已完成的作业

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-MV-002`。

## 岗位操作

进入移库调拨，在移库任务中展开已过账的适用任务。选择移库补偿并填写原因，核对后申请独立审批。
审批范围覆盖整项任务及所有相关货主、仓库。返回同一任务可继续本人申请。批准后由申请人执行，
以补偿流水和任务状态核实结果。不可用补偿代替在途差异处理。
