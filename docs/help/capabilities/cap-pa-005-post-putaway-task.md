# 上架过账（CAP-PA-005）

- **Capability ID**：CAP-PA-005
- **契约版本**：1.0.0
- **风险级别**：write（写入库存）

## 用途

把已确认的任务行真正落到库存上：**每行一对守恒流水**（源库位 `−q`、目标库位 `+q`），
整 HU 移动复用 `hu_service.move`（携带预占/冻结、更新 HU 位置），并关闭对应待上架需求。

## 使用条件

- 至少一行已 `confirmed`
- 过账前**在仓库锁内重新校验**容量/混放/身份（确认到过账之间库位可能已被占满）
- 调用方持有 `task.post`

## 操作步骤

1. 给出 `task_id`，可选 `command_ref`（缺省按 `putaway:{task_no}:{line_no}`）
2. 调用能力

## 操作结果

返回 `task_state=posted`（全部行过账后）与 `posted_lines`（数量、源/目标库位、HU、
是否整 HU 移动）。流水 `movement_type=putaway`；需求置 `done`；审计 `task.posted`。

幂等：按行使用过账命令 ref，重试不会二次移动。

## 常见错误及原因

- `TASK_STATE_INVALID`：没有任何已确认行，或任务已过账
- `PLACEMENT_VIOLATION`：过账前重校验失败（容量/混放/可达性/身份/库存不足）

## 权限要求

`task.post`

## 业务风险

high：写库存。守恒由数据库层保证（每行净额 0），失败整事务回滚。

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-PA-005`。
