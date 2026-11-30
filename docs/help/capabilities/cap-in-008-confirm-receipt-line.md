# 收货确认（CAP-IN-008）

- **Capability ID**：CAP-IN-008
- **契约版本**：1.0.0
- **风险级别**：write（写入库存）

## 用途

登记一次**实际到货**，并只把"落在需求余量内"的部分入账。超出部分不静默入库，
而是生成独立差异记录 `ReceiptVariance(over_receipt)` 等待裁决。

## 使用条件

- 收货单状态为 `arrived` / `receiving` / `variance_pending`
- 收货单已指定收货库位
- 批次管理物料必须给出批次；行上已有批次时到货批次必须一致
- HU 必须同仓库、同货主、未 `retired`
- `hu_allocations` 的数量合计必须等于本次应入库数量
- 调用方持有 `inbound.receive`

## 操作步骤

1. 给出 `receipt_id / line_no / qty / command_ref`
2. 若本批货分散在多个托盘，给出 `hu_allocations`（`hu_id` 为空表示散货）
3. 调用能力

## 操作结果

返回 `arrived_qty`（累计实到）、`accepted_qty`（累计已入库）、`accepted_now`、
`over_qty`、`variance_id`、`replayed`。同一 `command_ref` 重放返回原结果且不再过账。

副作用：库存流水（`movement_type=receipt`）、余额、HU 关联明细
（`receipt_hu_allocation`）、待上架需求（`putaway_demand`）、审计
`receipt.confirmed`（超出时另有 `receipt.variance_raised`）。

**不**代表已上架：货物仍停留在收货库位。

## 常见错误及原因

- `INBOUND_STATE_INVALID`：单据已 `closed`，或行已关闭
- `RECEIPT_RULE_VIOLATION`：无收货库位 / 批次缺失 / 批次不符 / HU 不兼容 /
  数量分配合计不符
- `UOM_MISMATCH`：行 UOM 与物料 UOM 不一致
- `CONFLICT`：同一 `command_ref` 已用于另一收货行

## 权限要求

`inbound.receive`

## 业务风险

high：写库存。**到货数量与接受入库数量必须分开记录**，任何"用调整数量吞掉差异"
的做法都会破坏超收/短收的可追溯性。

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-IN-008`。
