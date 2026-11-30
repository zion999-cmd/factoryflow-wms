# 查询入库单据（CAP-IN-005）

- **Capability ID**：CAP-IN-005
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

读取入库单或收货单的完整视图：行、HU 数量关联、差异记录、待上架需求。
用于现场核对"计划 / 实到 / 已入库"三个数量是否一致。

## 使用条件

- 提供 `receipt_id`、`inbound_order_id`、`warehouse_id` 三者之一
- 调用方持有 `inbound.read`

## 操作步骤

1. 按单据号或仓库定位
2. 调用能力
3. 核对返回的 `expected_qty / arrived_qty / accepted_qty / unstocked_qty`

## 操作结果

- `kind=receipt`：单据头 + 每行的三个数量、`hu_allocations`、`variances`、`putaway_demands`
- `kind=inbound_order`：需求行与 `received_qty`
- `kind=pending_putaway`：该仓库当前待上架需求（供 B 包任务引擎取用）

只读，不改变任何库存或单据状态。

## 常见错误及原因

- `VALIDATION_ERROR`：未给定位参数，或单据不存在

## 权限要求

`inbound.read`

## 业务风险

low：只读

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-IN-005`。
