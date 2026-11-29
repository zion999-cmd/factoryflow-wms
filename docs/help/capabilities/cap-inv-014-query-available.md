# 查询可用量（CAP-INV-014）

- **Capability ID**：CAP-INV-014
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

按 F08 规则计算某 (库位, 库存身份) 的可分配量：先过质量门槛与区域门槛，再做减法；负值视为数据错误并抛异常。

## 使用条件

- 该 (库位, 身份) 存在余额行；否则返回 0 且 `reason=no_balance`
- 调用方持有 `stock.read`

## 操作步骤

1. 提供 `location_id` 与 `identity_id`
2. 可选提供 `protected_free`（在途保护量）
3. 调用能力

## 操作结果

返回 `on_hand / reserved / held / protected_free / allocatable`，以及门槛原因（`quality_gate` / `zone_gate`）。

## 常见错误及原因

- `DATA_INTEGRITY_ERROR`：`raw_available < 0`（数据自相矛盾），需对账而非重试
- `VALIDATION_ERROR`：必填字段缺失

## 权限要求

`stock.read`

## 业务风险

low：只读；但异常提示可能存在数据缺陷

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-INV-014`。
