# 超收接受（授权）（CAP-IN-011）

- **Capability ID**：CAP-IN-011
- **契约版本**：1.0.0
- **风险级别**：**high_risk**

## 用途

经授权接受超收：把差异数量正式入库（产生流水 `movement_type=receipt_over_accepted`）
并保留授权凭证。属于高风险能力。

## 使用条件

- 差异为 `open` 且 `kind=over_receipt`
- **必须**提供由服务端核验的审批凭证（`ApprovalToken`）；调用方无法在请求体里
  自称已获授权
- 调用方持有 `inbound.decide.over_receipt`
- 未配置审批校验器时该能力不可调用

## 操作步骤

1. 通过外部审批系统取得覆盖该差异的授权
2. 给出 `variance_id` 与 `reason`，并附带 `approval` token
3. 调用能力

## 操作结果

超收数量入库，差异状态 `accepted`，记录 `approval_grant_id` 与 `decided_by`
（审批人）。审计写入 `variance.accept`。

## 常见错误及原因

- `RECEIPT_RULE_VIOLATION`：无授权凭证、凭证未覆盖该差异/数量、或已过期
- `INBOUND_STATE_INVALID`：差异已裁决

## 权限要求

`inbound.decide.over_receipt` + 有效审批凭证

## 业务风险

high：直接增加库存并可能造成付款差异；凭证必须能被事后核对

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-IN-011`。
