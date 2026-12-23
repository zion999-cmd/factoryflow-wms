# CAP-WEB-005 — 盘点工作台（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `count.read`

## 用途

盘点页的数据源：分页列出盘点计划及其范围、实盘记录、差异与调整，并**按货主过滤数量**。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` / `plan_id` | 仓库与单张计划，明细按记录序号返回全部范围、项目、实盘与差异 |
| `summary_only` | 传 true 仅取汇总与未结差异数，展开时按计划重读 |
| `status` | 计划状态（`counting/closed/cancelled`） |
| `search` | 计划号 |

## 输出

`{total,rows}`；每行含 `scopes`、`results`、`variances`（含 `adjustments`）与计数。

## 规则

- 计划本身是仓库级对象；**数量**按授权货主过滤，受限账号看不到其他货主的账面与实盘。
- 实盘录入、差异复核、审批、过账是四个步骤，本契约只读。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
