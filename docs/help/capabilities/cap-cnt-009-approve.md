# 审批通过调整（受控）（CAP-CNT-009）

- **Capability ID**：CAP-CNT-009
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

为已复核的差异生成**已批准的调整指令**。必须提供经服务端核验的 `ApprovalGrant`，请求体里的 `approved_by` 不算授权。审批不等于过账。

## 使用条件

- 差异已复核且差异量非 0
- 审批凭证覆盖该差异与差异量
- 调用方持有 `count.approve`

## 操作步骤

见契约 `input_schema`；调用后按返回值核对。

## 操作结果

- `count_adjustment`（approved）与 `approval_grant_id`
- 审计 `count.adjustment_approved`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复，或库位已有有效盘点计划（S-19）
- `COUNT_RULE_VIOLATION`：作用域外盘点、未复核即审批、缺授权、仍有未过账调整
- `TASK_STATE_INVALID`：计划已结束

## 权限要求

`count.approve`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/count_service.py`。
