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
| `cancel_put_back` | 取消未执行的退料任务 |
| `list_rules` / `list_tasks` | 规则与任务查询（含停用规则与历史任务） |

## 规则

- **预占/冻结/在途不参与补货**：可用量 = 现有 − 预占 − 冻结，且必须由**单一自由余额**覆盖，
  不挪用其他出库任务的预占。
- **不重复补货**：评估扣除仍在有效状态的补货任务数量。
- **不超目标水位、不超目标库位剩余容量**：`suggested_qty` 取三者最小；配批量时向下取整批。
- 建议本身不改变库存；执行经既有守恒过账或整托移动。

## 复审补充规则

- `safety_stock` 是**来源库位必须保留**的库存，且计入触发线（`min_level + safety_stock`）。
- 触发同时考虑出库需求：目标库位存在预占且低于目标水位时也触发。
- 在途任务按（规则、物料、目标、单位）统计，其他货主/其他单位不会误抵扣。
- 目标容量在扣除已承诺数量后再判断，避免"补到超容量"。
- 任务目标就是规则目标，**不允许通过 `to_location_id` 覆盖**（否则可绕过规则与数据范围）。
- 执行前重新校验物理容量/重量/体积与堆叠可达性；整托走 `hu_service.move`，
  拆零走 `hu_service.split`（生成独立 HU），不再直接 loose 过账造成 HU 位置漂移。
