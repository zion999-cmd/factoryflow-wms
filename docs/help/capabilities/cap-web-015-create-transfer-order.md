# CAP-WEB-015 — 创建移库/调拨单

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `task.write`

## 用途

创建库内移库（保持货权）或跨仓调拨（指定目标仓，发出后进入在途）。

## 输入

| 字段 | 说明 |
|---|---|
| `order_no` / `warehouse_id` | 单号与来源仓 |
| `kind` | `internal` / `cross_warehouse` |
| `to_warehouse_id` | 跨仓时的目标仓 |
| `lines[]` | 身份、数量、单位、来源与目标库位 |

## 输出

`{order_id,order_no,state}`。

## 规则

- 跨仓必须指定不同仓库；同仓移库不得带目标仓。
- 创建只建单据：执行仍走任务与守恒移库过账。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
