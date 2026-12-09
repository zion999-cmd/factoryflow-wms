# CAP-WEB-007 — 移库与调拨工作台（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `task.read`

## 用途

库内作业页的数据源：移库单与跨仓调拨单，含来源/目标仓、行明细、到达差异与相关任务。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` | 匹配来源或目标仓 |
| `kind` | `internal`（同仓移库）或 `cross_warehouse`（跨仓调拨） |
| `status` / `search` | 状态与单号 |

## 输出

`{total,rows}`；每行含 `from/to` 仓库、`lines`、`variances` 与 `tasks`。

## 规则

- 跨仓调拨是**一个事实两端可见**：受限调用方两侧仓库都需授权，否则不显示（不隐藏其中一端）。
- 只读；创建调拨与执行任务分别是 `CAP-WEB-015` 与 `CAP-MV-003`。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
