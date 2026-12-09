# CAP-WEB-012 — 关闭已发运出库单

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `outbound.write`

## 用途

关闭一张已（部分）发运的出库单。

## 输入

| 字段 | 说明 |
|---|---|
| `order_id` | 出库单 |

## 输出

`{order_id,state}`。

## 规则

- 只有 `shipped/partially_shipped` 可关闭。
- 关闭不改变库存：库存已在发运过账时扣减。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
