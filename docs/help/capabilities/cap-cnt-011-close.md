# 关闭或取消盘点计划（CAP-CNT-011）

- **Capability ID**：CAP-CNT-011
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

结束计划并释放其全部冻结。仍有已批准未过账的调整时拒绝；取消时同样释放冻结，绝不留无法追溯的冻结。

## 使用条件

- 无已批准未过账的调整
- 调用方持有 `count.write`

## 操作步骤

见契约 `input_schema`；调用后按返回值核对。

## 操作结果

- 作用域 `released`、冻结释放清单
- 审计 `count.plan_closed` / `count.plan_cancelled`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复，或库位已有有效盘点计划（S-19）
- `COUNT_RULE_VIOLATION`：作用域外盘点、未复核即审批、缺授权、仍有未过账调整
- `TASK_STATE_INVALID`：计划已结束

## 权限要求

`count.write`

## 业务风险

medium

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/count_service.py`。
