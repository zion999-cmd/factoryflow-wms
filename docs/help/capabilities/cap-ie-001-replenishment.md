# CAP-IE-001 — 标准补货与退料

**契约版本：** 1.0.0
**副作用级别：** write（`write:task`；`evaluate` 只读）
**权限：** `task.write`

## 动作

| `action` | 说明 |
|---|---|
| `create_rule` | 目标库位的水位规则（`min_level` / `target_level` / 安全库存 / 批量 / 来源库位） |
| `set_rule_enabled` | 启用或停用规则 |
| `evaluate` | 计算缺口与合法补货量（**只读**，不改库存、不建任务） |
| `create_task` | 登记补货任务（`kind=replenish`），库存不动 |
| `confirm_task` | 执行：整托走 `hu_service.move`，拆零走守恒过账 |
| `cancel_task` | 取消任务，库存不变 |
| `return_to_reserve` | 超量物料退回储备库位（`kind=relocation`） |

## 规则

- **预占/冻结/在途不参与补货**：可用量 = 现有 − 预占 − 冻结，且必须由**单一自由余额**覆盖，
  不挪用其他出库任务的预占。
- **不重复补货**：评估扣除仍在有效状态的补货任务数量。
- **不超目标水位、不超目标库位剩余容量**：`suggested_qty` 取三者最小；配批量时向下取整批。
- 建议本身不改变库存；执行经既有守恒过账或整托移动。
