# 到货登记（CAP-IN-007）

- **Capability ID**：CAP-IN-007
- **契约版本**：1.0.0
- **风险级别**：draft

## 用途

为入库单开立收货单，并登记"车已到收货月台"这一**现场事实**。此能力不过账任何库存。

## 使用条件

- 入库单已 `dispatch`（`draft` 不得收货）
- 收货库位属于同一仓库，且类型为 `dock` / `staging`
- `receipt_no` 未被使用
- 调用方持有 `inbound.receive`

## 操作步骤

1. 给出 `receipt_no / inbound_order_id / dock_location_id`
2. 调用能力
3. 收货单进入 `arrived`，按需开始逐行确认收货

## 操作结果

返回 `receipt_id`、`receipt_no`、`state=arrived`、行数（按入库单行复制
`expected_qty`）。审计写入 `receipt.created` / `receipt.arrived`。

## 常见错误及原因

- `CONFLICT`：`receipt_no` 重复
- `INBOUND_STATE_INVALID`：入库单仍为 `draft`，或已 `closed/cancelled`
- `RECEIPT_RULE_VIOLATION`：库位不是收货库位（例如直接给存储货架）
- `VALIDATION_ERROR`：库位不存在或跨仓库

## 权限要求

`inbound.receive`

## 业务风险

medium：收货库位选错会导致库存落在错误的物理位置（仍需上架任务纠正）

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-IN-007`。
