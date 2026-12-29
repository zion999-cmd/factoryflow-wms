# CAP-WEB-001 — 入库单据工作台（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `inbound.read`

## 用途

入库页的数据源：分页列出**授权范围内**的入库单与收货单，并带上真实的进度数字（需求/到货/已收，按计量单位分别统计）与待上架需求队列。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` / `owner_id` | 可选收窄，必须在授权范围内 |
| `order_status` | 入库单状态（`draft/open/partially_received/received/closed/cancelled`） |
| `receipt_status` | 收货单状态（`expected/arrived/receiving/variance_pending/received/closed/cancelled`） |
| `search` | 单号或供应商参考的模糊匹配 |
| `offset` / `limit` | 分页，`limit` 最大 200 |

## 输出

`orders{total,rows}`、`receipts{total,rows}`、`demand_queue{total,rows}`；每行带 `*_by_uom` 分组数量与行明细。

## 规则

- **只读**：不写单据、不写库存。
- 单据与收货单是**两个不同的状态机**，因此用两个独立过滤字段；一个共享的 `status` 会在其中一张表上静默匹配不到任何行。
- 权限是 **SQL 谓词**：`total` 也只统计调用方可见的行，不能用页面行数倒推。
- 数量按计量单位分组，从不跨单位相加。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`

## 待上架队列

`queue_search` 搜索收货单、物料、载具、批次和序列号。`queue_offset` 从零起，`queue_limit` 上限 200，独立于订单分页。以 `demand_id` 重读待作需求及建议库位。计数、分页与建议均受仓库和货主限制。收货行的 `putaway` 分待作、认领及实际已入位，历史过账与需求无法对平时返回空值。质量状态与上架进度交叉，不重复求和。

## 按供应商查单

可通过 `partner_id` 限定原单明确关联的供应商，当前数据范围和其他筛选同时生效。单据的 `partner` 显示制单时的名称、代码、角色、版本和当时分类。未绑定时为空，不能用外部参考推断关联。
