# CAP-DSN-007 — 运营占用视图（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `designer.read`

## 用途

设计模式与运营模式共用同一空间模型；本契约提供**运营模式**的真实占用：每个库位的库存数量、
预占/冻结、HU、质量状态、堆叠层占用与容量使用率。

## 输入

`warehouse_id`（必填）、`zone_id`（可选）、`owner_id`（可选，必须在授权范围内）、
`offset`/`limit`（分页，最大 2000）。

## 输出

`rows`（每库位：`on_hand_by_uom`、`reserved_by_uom`、`held_by_uom`、`hu_codes`、`quality`、
`occupied`、`capacity_usage_pct`、`capacity_known`、`stack_layers_occupied`/`stack_max_layers`、
`active`）、`total`、`occupied`、`free`。

## 规则

- **只读**，全部来自既有库存/HU/冻结事实，前端不重算库存或可用量。
- **作用域**：受限主体必须同时拥有仓库与货主授权；不得通过颜色、占用计数或下钻间接看到他人库存。
- **未知即未知**：未声明容量的库位 `capacity_usage_pct=null`、`capacity_known=false`，
  不会显示为 0% 或 100%；未称重的重量同样为 `null`。
- 占用颜色与统计只反映授权范围内的库存事实；库位自身的存在性由结构读取决定。
