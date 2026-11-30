# 质检处置（隔离→可用/冻结）（CAP-RET-005）

- **Capability ID**：CAP-RET-005
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

以**守恒过账**完成身份转换：旧身份流水保留，`-q/+q` 成对生成新质量状态的身份。

## 使用条件

- 该身份在库位有足够数量
- 无有效预占或冻结
- 调用方持有 `return.quality`

## 操作步骤

见契约 `input_schema`。

## 操作结果

- 新旧身份 id 与目标质量状态
- 审计 `return.quality_released` / `return.quality_blocked`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复
- `RETURN_RULE_VIOLATION`：超额退货、未审批即过账、无授权、库存不足

## 权限要求

`return.quality`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/return_service.py`。
