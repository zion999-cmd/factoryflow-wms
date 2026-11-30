# 移库过账（CAP-MV-001）

- **Capability ID**：CAP-MV-001
- **契约版本**：1.0.0
- **风险级别**：write（写入库存）

## 用途

把已确认的移库行落到库存：**每行一对守恒流水**，预占随库存一起移动，
在途保护记录转为 `CONFIRMED_ARRIVAL`。

## 使用条件

- 至少一行 `confirmed`，且每行仍有 `PENDING` 在途记录
- 目标库位仍满足容量/混放/可分配规则（过账前在锁内重校验）
- 调用方持有 `task.post`

## 操作步骤

1. 给出 `task_id`
2. 调用能力

## 操作结果

返回 `task_state`（`posted` 或 **`partially_posted`**）与 `posted_lines`
（含 `quantity_sources`）。流水 `movement_type=transfer`；
预占迁移写审计 `reservation.relocate`；审计 `transfer.post`。

**部分完成是真实状态**：只有已确认的行会过账，未确认行保持原状，
库存差额与任务状态一致。

## 常见错误及原因

- `TASK_STATE_INVALID`：无已确认行，或任务已关闭/取消
- `TRANSIT_RULE_VIOLATION`：某行丢失在途记录
- `PLACEMENT_VIOLATION`：目标容量/混放/可分配校验失败

## 权限要求

`task.post`

## 业务风险

high：写库存。守恒由每行净额 0 保证；失败整事务回滚

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-MV-001`。
