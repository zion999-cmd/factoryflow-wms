# 报废（受控）（CAP-RET-004）

- **Capability ID**：CAP-RET-004
- **契约版本**：1.0.0
- **风险级别**：high_risk

## 用途

报废申请与审批、过账分离；必须有有效 `ApprovalGrant`。审批被拒不得改动库存。

## 使用条件

- 库存存在于指定库位
- 审批凭证覆盖该报废单据
- 调用方持有 `return.scrap`

客户退回转不合格后从原单申请报废。系统保留 RT-SCRAP- 前缀用于原判定绑定。不得另建普通报废单提取该数量。

## 操作步骤

见契约 `input_schema`。

## 操作结果

- `scrap` 负向流水与 `reverse_document(posted)`
- 审计 `reverse.*`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号重复
- `RETURN_RULE_VIOLATION`：超额退货、未审批即过账、无授权、库存不足

## 权限要求

`return.scrap`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/return_service.py`。

## 库存异常原案

以 WMS-LOSS- 开头的单号保留给异常判定。责任人须同时拥有异常经办和冻结权限，通过[原案](incidents.md)提交本版本的单号、原因、实物明细和立即过账模式。退回重查后原审批失效。有效盘点范围内不得核销，失败保留冻结和审批。已过账后另行记录实物处置。
