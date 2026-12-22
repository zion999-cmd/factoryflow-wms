# 供应商退货（受控）（CAP-RET-002）

- **Capability ID**：CAP-RET-002
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

把库存退回供应商，**必须引用原始收货**并提供经核验的审批凭证；过账产生新的负向流水，绝不删除历史。

Web 按原收货实绩选择退供来源。分步交接时同时指定 staged 和 post 为真，审批只覆盖本单列明的物料和数量。
执行批准后建立待交接退供单，随后在单内预占、拣货、确认实际交付和反馈。仅批准凭证不得转为发运指令。
旧的一次性交接仅在已实际交付并获得对应批准时使用。详见[现场操作](reverse-execution.md)。

## 使用条件

- 库存确实存在于指定库位
- 审批凭证覆盖该单据
- 调用方持有 `return.supplier`

## 操作步骤

见契约 `input_schema`。

## 操作结果

- `reverse_document(posted)` 与 `supplier_return` 负向流水
- 审计 `reverse.created`/`approved`/`posted`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复
- `RETURN_RULE_VIOLATION`：超额退货、未审批即过账、无授权、库存不足

## 权限要求

`return.supplier`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/return_service.py`。
