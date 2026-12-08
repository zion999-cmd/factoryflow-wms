# CAP-DSN-001 — 仓库结构读取（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `designer.read`

## 用途

Warehouse Designer 的结构树与画布数据源：一个仓库的真实 `zone → aisle → rack → level →
location` 结构，外加一页带坐标、尺寸、物理属性与堆叠配置的库位。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` | 必填；必须在调用方授权作用域内 |
| `zone_id` / `aisle_id` / `rack_id` / `level_no` | 可选收窄（树的展开节点 / 当前层位） |
| `offset` / `limit` | 库位分页，`limit` 最大 2000 |

## 输出

`warehouse`、`layout`（当前启用布局版本）、`zones`（含边界的库区）、`aisles`、`racks`、
`levels`（当前筛选范围内真实存在的层位号）、`counts`（同一谓词下的计数）、`locations`（一页）。

## 规则

- **只读**，不写入、不缓存；刷新即重新读取。
- 计数与分页使用**同一** SQL 谓词：树不得展示调用方打不开的资源。
- 库位坐标、尺寸、容量、承重为 `null` 表示**未知**，不是 0。
- 层位是垂直属性：同一货架同一层的多个库位共享货架平面位置，不会被铺成地面库位。
