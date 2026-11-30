# 开始位移（在途保护，CAP-TASK-011）

- **Capability ID**：CAP-TASK-011
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

开始搬运并**保护在途库存**，使同一批货不会被二次承诺。三种保护语义：

| `quantity_source` | 何时使用 | 对可用量的影响 |
|---|---|---|
| `FREE` | 搬的是自由库存 | `protected_free += qty` |
| `RESERVED` | 搬的是已预占库存 | 不增加保护（已由 `reserved` 扣过） |
| `IN_TRANSIT` | 跨仓调拨 | 库存**过账进入真实在途桶**，源库位归零，不施加保护 |

同一行若同时包含已预占与自由库存，会生成**两条**保护记录（各按自身语义计算），
避免重复扣减。

## 使用条件

- 任务为 `created` / `assigned` / 未开始的 `in_progress`
- 跨仓调拨：目标必须配置可用的 `in_transit` 库位（`Zone.kind=in_transit`）
- 调用方持有 `task.execute`

## 操作步骤

1. 给出 `task_id`，可选 `device`
2. 调用能力
3. 随后由 CAP-TASK-010（确认）与 CAP-MV-001（过账）完成

## 操作结果

返回 `transits`（每行带 `quantity_sources`）、`in_transit_location_id`。
跨仓调拨在此直接过账 `transfer_out`（守恒对：源 −q / 桶 +q）。
审计写 `task.started`。

## 常见错误及原因

- `TRANSIT_RULE_VIOLATION`：跨仓但无可用 `in_transit` 库位
- `TASK_STATE_INVALID`：任务已开始或已结束
- `VALIDATION_ERROR`：任务不存在

## 权限要求

`task.execute`

## 业务风险

high：`FREE` 保护会立刻压低可用量；错误归为 `RESERVED` 会导致重复承诺

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-TASK-011`。
