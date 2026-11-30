# 差异裁决（拒绝/关闭）（CAP-IN-010）

- **Capability ID**：CAP-IN-010
- **契约版本**：1.0.0
- **风险级别**：draft

## 用途

在不入库的前提下关闭差异：拒绝超收（超收数量保持"已到货未入库"事实），
或关闭短收。此能力**永远不会增加库存**。

## 使用条件

- 差异状态为 `open`
- 调用方持有 `inbound.decide`

## 操作步骤

1. 通过 CAP-IN-009 找到待裁决差异
2. 给出 `variance_id`，可选 `reason_code / note`
3. 调用能力

## 操作结果

差异状态变为 `rejected`，记录 `decided_by/decided_at`。审计写入
`variance.reject`（含 `reason_code`）。

## 常见错误及原因

- `INBOUND_STATE_INVALID`：差异已被裁决过
- `VALIDATION_ERROR`：差异不存在

## 权限要求

`inbound.decide`

## 业务风险

medium：拒绝超收意味着该批货必须退货或暂存；决定需与供应商沟通留痕

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-IN-010`。
