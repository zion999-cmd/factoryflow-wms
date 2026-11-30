# 查询退货与逆向单据（CAP-RET-006）

- **Capability ID**：CAP-RET-006
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

读取退货单（行/收货/差异）或逆向单据（审批、来源、行）。只读。

## 使用条件

- 单据存在
- 调用方持有 `return.read`

## 操作步骤

见契约 `input_schema`。

## 操作结果

- 单据视图，只读无副作用

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复
- `RETURN_RULE_VIOLATION`：超额退货、未审批即过账、无授权、库存不足

## 权限要求

`return.read`

## 业务风险

low

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/return_service.py`。
