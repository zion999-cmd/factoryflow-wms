# CAP-WEB-010 — 从暂存创建发运单

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `outbound.ship`

## 用途

把出库单的暂存绑定汇总成一张**草稿发运单**；创建不发运、不移动库存。

## 输入

| 字段 | 说明 |
|---|---|
| `order_id` | 出库单（须在授权范围内） |
| `shipment_no` | 发运单号，唯一 |
| `lines[]` | `binding_id` + `qty`（来自暂存绑定） |
| `carrier_ref` / `note` | 可选 |

## 输出

`{shipment_id,shipment_no,state}`。

## 规则

- 只接受真实存在的暂存绑定，且绑定属于该出库单。
- 创建 ≠ 发运：只有 `CAP-OUT-005` 才扣减在手库存。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
