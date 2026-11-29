# 查询 HU 内容（CAP-HU-007）

- **Capability ID**：CAP-HU-007
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

返回一个物流单元当前承载的库存，内容**由库存流水推导**（不存在独立内容表）。

## 使用条件

- HU 存在
- 调用方持有 `stock.read`

## 操作步骤

1. 提供 `hu_code`
2. 可选 `include_nested=true` 展开嵌套子 HU
3. 调用能力

## 操作结果

返回 `items`，每项含 `identity_id / product_id / lot_id / quality_status / qty / uom / first_at`；已清零的条目不会出现。

## 常见错误及原因

- `VALIDATION_ERROR`：HU 编码不存在

## 权限要求

`stock.read`

## 业务风险

low：只读

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-HU-007`。
