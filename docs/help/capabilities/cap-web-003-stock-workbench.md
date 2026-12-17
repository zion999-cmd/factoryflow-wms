# CAP-WEB-003 — 库存查询工作台（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `stock.read`

## 用途

库存页的数据源：按仓库、库区、库位、货主、物料、批次、序列号、HU、质量状态与单位筛选真实库存余额，并给出**引擎自己的**可分配量。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` / `owner_id` / `zone_id` / `location_id` | 位置与归属筛选 |
| `product_id` / `lot_code` / `serial_no` / `hu_code` | 物料与身份筛选 |
| `quality_status` / `uom` | 质量状态与单位 |
| `include_empty` | 是否包含零库存行 |

## 输出

`{total,rows}`：每行含 `on_hand/reserved/held/protected_free/allocatable`、`allocatable_reason`、身份与位置信息；`range_on_hand_by_uom` 按已授权、已筛选的全范围分单位合计，不受页大小影响。仓内其他库位仅统计同仓同身份有正余额的其他位置。

批次详情包括供应商批次、生产日、有效期截止日、仓库业务日、剩余天数与批次限制。无日期显示未知，截止日当天剩余 0 天。质量和冻结可能同时阻止分配，不能按状态重复扣减。

## 规则

- 可分配量来自 `inventory_service.available`（与分配器同一实现），**不在本契约里重算**。
- 库存查询需要仓库 **和** 货主两个授权维度；缺一即拒绝（fail-closed）。
- 单位分别统计，不跨单位求和。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`

“本次连续入位”表示同库位同身份最近一次清空后的首笔入位时间。历史不足时显示未知，不能据此推断物料首次入厂时间。

待检队列可通过 `identity_id` 与 `location_id` 组合重读单个库存位置，仍按仓库、货主、质量及非零条件限定。原位置清零后不借用其他位置的余额。
