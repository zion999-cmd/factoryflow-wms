# 差异复核（CAP-CNT-003）

- **Capability ID**：CAP-CNT-003
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

记录复核人的结论、原因与证据。接受后可调整；拒绝则关闭差异。**不移动库存**。

## 使用条件

- 差异状态为 open
- 调用方持有 `count.review`

## 操作步骤

见契约 `input_schema`；调用后按返回值核对。

## 操作结果

- 差异状态 `reviewed` / `rejected`，含复核人、时间、证据
- 审计 `count.variance_reviewed`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复，或库位已有有效盘点计划（S-19）
- `COUNT_RULE_VIOLATION`：作用域外盘点、未复核即审批、缺授权、仍有未过账调整
- `TASK_STATE_INVALID`：计划已结束

## 权限要求

`count.review`

## 业务风险

medium

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/count_service.py`。
