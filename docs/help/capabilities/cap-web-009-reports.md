# CAP-WEB-009 — 运营报表（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `stock.read`

## 用途

报表页的数据源：库存余额、库存流水、业务单据、任务、过账命令、审批记录与质量转换，在分页与聚合**之前**按权限过滤。

## 输入

| 字段 | 说明 |
|---|---|
| `kind` | `balance/ledger/documents/tasks/commands/approvals/quality` |
| `warehouse_id` / `owner_id` / `product_id` / `location_id` | 收窄 |
| `movement_type` / `date_from` / `date_to` | 流水类型与时间窗 |

## 输出

`{kind,total,rows,…}`；`balance` 复用库存查询结构，`documents` 同时返回入库与出库。

## 规则

- 所有报表都是权威表上的查询，不建第二套数据仓库。
- 命令报表的可见性由「触及我可读库存的命令」子查询决定，不能通过计数泄露他人命令。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
