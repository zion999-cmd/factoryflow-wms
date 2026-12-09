# CAP-WEB-013 — 下发入库单

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `inbound.write`

## 用途

把 `draft` 入库单下发（→ `open`），之后才允许登记到货。

## 输入

| 字段 | 说明 |
|---|---|
| `inbound_order_id` | 入库单 |

## 输出

`{inbound_order_id,state}`。

## 规则

- 只改状态，不产生库存。
- 未下发的单据拒绝登记到货（`create_receipt` 自身规则）。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
