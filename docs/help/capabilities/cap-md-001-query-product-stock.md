# 查询物料库存（CAP-MD-001）

- **Capability ID**：CAP-MD-001
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

返回某物料按库位与库存身份拆分的现存/预占/冻结数量。只读，不改变任何库存。

## 使用条件

- 物料已存在
- 调用方持有 `stock.read`

## 操作步骤

1. 提供 `product_id`（可选 `owner_id` 过滤货主）
2. 调用能力
3. 按下表解读返回的 `rows`

## 操作结果

返回 `rows` 数组，每行含 `location_id / identity_id / owner_id / lot_id / quality_status / hu_id / on_hand / reserved / held / uom`。

## 常见错误及原因

- `VALIDATION_ERROR`：`product_id` 缺失或类型错误

## 权限要求

`stock.read`

## 业务风险

low：只读，无副作用

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-MD-001`。
