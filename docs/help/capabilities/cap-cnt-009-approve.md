# 审批通过调整（CAP-CNT-009）

- **Capability ID**：CAP-CNT-009
- **契约版本**：1.1.0
- **风险级别**：high_risk

## 用途

为已复核的非零差异生成**已批准的调整单**。高风险：必须持有覆盖本差异与差异数量的已验证审批授权；**审批人须独立于实盘记录人与复核人**（职责分离）。审批通过不改变库存，过账是单独动作。

## 使用条件

- 差异状态 `reviewed` 且非零，其实盘记录仍为有效轮次
- 审批授权的审批人 ≠ 实盘记录人、≠ 复核人
- 调用方持有 `count.approve`

## 操作结果

- 新增 `count_adjustment`（`approved`），差异状态 `approved`
- 审计 `count.adjustment_approved`

## 常见错误及原因

- `COUNT_RULE_VIOLATION`：未复核、零差异、缺授权、授权不覆盖差异/数量/动作、审批人与记录人或复核人相同、实盘已被复盘替代

## 权限要求

`count.approve`（且需覆盖 `variance_id` 的独立审批授权）

## 业务风险

high

## 相关契约

`CAP-CNT-010`（过账）、`CAP-CNT-003`（复核）。
