# CAP-WEB-009 — 运营报表（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **基础权限：** `stock.read`。任务另需 `task.read`，业务单据同时需要 `inbound.read` 与 `outbound.read`。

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
- 过账命令须全部流水满足授权及仓、货主筛选。审批记录只展示授权范围内本人参与、可处理或管理员可见记录。
  跨仓任务审批还会核实实际任务两端。按一个仓筛选时不会展示只符合其中一端的跨仓审批。
- 单据汇总 rows 按创建时间倒序，再按类型、单据键排序，三类合并后分页。分组字段保留旧有独立分页。
- 组合筛选后可导出全部匹配行。实时列表导出遇到分页或行数不一致请刷新重试，不提供历史快照保证。
  要求核对时点时请使用[收发存](intelligence.md)。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
