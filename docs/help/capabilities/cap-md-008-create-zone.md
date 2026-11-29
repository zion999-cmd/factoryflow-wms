# 创建库区（CAP-MD-008）

- **Capability ID**：CAP-MD-008
- **契约版本**：1.0.0
- **风险级别**：draft

## 用途

在仓库下创建库区。库区 `kind` 决定其库存能否被承诺给订单（`promisable` 默认值）。

## 使用条件

- 仓库存在
- 同一仓库内库区编码唯一
- 调用方持有 `masterdata.write`

## 操作步骤

1. 提供 `warehouse_id / code / name / kind`
2. 调用能力
3. 记录返回的 `zone_id` 与 `promisable`

## 操作结果

返回 `zone_id` 与按 `kind` 推导的 `promisable`（`packing/staging/in_transit/line_side/returns` 为 false）。

## 常见错误及原因

- `CONFLICT`：库区编码重复
- `VALIDATION_ERROR`：仓库不存在或 `kind` 不在枚举内

## 权限要求

`masterdata.write`

## 业务风险

medium：错误的 `kind` 会让库存不可承诺或误承诺

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-MD-008`。
