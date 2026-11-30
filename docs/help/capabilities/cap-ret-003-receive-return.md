# 退货物入库（默认隔离）（CAP-RET-003）

- **Capability ID**：CAP-RET-003
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把退回实物入到指定库位，**质量状态为 QUARANTINE**——退回来的货不等于可卖。同 `receipt_no` 重放不重复入库。

## 使用条件

- 退货行仍有未收数量
- 库位属于该单仓库
- 调用方持有 `return.receive`

## 操作步骤

见契约 `input_schema`。

## 操作结果

- `return_receipt` + 入库流水（QUARANTINE 身份）
- 审计 `return.received`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复
- `RETURN_RULE_VIOLATION`：超额退货、未审批即过账、无授权、库存不足

## 权限要求

`return.receive`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/return_service.py`。
