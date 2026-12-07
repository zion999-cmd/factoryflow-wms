# CAP-TASK-005 — 执行证据、接管与丢失处置

**契约版本：** 1.0.0
**副作用级别：** high_risk（`mark_lost` / `write_off_loss` / `recover`）
**权限：** `task.execute`、`task.read`

## 动作

| `action` | 说明 |
|---|---|
| `evidence` | 执行记录与现场证据（扫描/称重/照片/人工） |
| `takeovers` | 接管链（派工/开始/`manual_override`） |
| `mark_lost` | 疑似丢失：**不动库存**，只加保护并留痕（需审批） |
| `write_off_loss` | 已核实丢失：高风险审批后按权威过账扣减库存，释放保护 |
| `restore_loss` | 已核销后找回：经审批以真实过账重新入账，`compensates_command_id` 指向原损失命令 |

## 规则

- 超时只用于诊断与故障保护，不构成丢失或完成判据。
- 疑似丢失与已核实丢失必须区分：前者无库存变化，后者必须审批 + 过账。
- 已过账事实不得删除或状态回退。核销**前**找回（`CAP-TASK-004.recover`）只是解除保护、继续同一移动；
  核销**后**找回必须走 `restore_loss`：新过账 + 关联原损失命令 + 不超过未恢复数量 + 幂等。
- 审批主体包含 `loss_digest`：损失记录集合（记录、身份、位置、数量）变化后原审批失效。
- 每个任务/行的损失冻结使用独立 reason（`in_transit_lost:<task_no>:<line_no>`），
  不会因同身份其它任务的损失而被批量释放。
- 审批绑定任务与动作（`task_id`/`task_no`/`action`），换任务或换动作即失效。
