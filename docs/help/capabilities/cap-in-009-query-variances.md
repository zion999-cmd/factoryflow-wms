# 差异查询（CAP-IN-009）

- **Capability ID**：CAP-IN-009
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

查询收货差异记录：类型（`over_receipt` / `short_receipt`）、数量、裁决状态、
裁决人以及授权凭证 id。

## 使用条件

- 可选按 `receipt_id` 过滤；不传则返回全部差异
- 调用方持有 `inbound.read`

## 操作步骤

1. 给出 `receipt_id`（可选）
2. 调用能力
3. 对 `state=open` 的差异执行裁决（CAP-IN-010 / CAP-IN-011）

## 操作结果

返回差异数组，每项含 `id / kind / qty / uom / state / reason_code /
approval_grant_id`。只读。

## 常见错误及原因

- `VALIDATION_ERROR`：`receipt_id` 不存在

## 权限要求

`inbound.read`

## 业务风险

low：只读

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-IN-009`。
