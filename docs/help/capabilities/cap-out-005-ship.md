# 发运过账（CAP-OUT-005）

- **Capability ID**：CAP-OUT-005
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

发运已绑定库存：**只从 STAGE 扣减**，不超过绑定未发运余量，同时履约预占。重复指令不重复扣减。

## 使用条件

- 发运单为 draft
- 每行不超过绑定剩余量
- 调用方持有 `outbound.ship`

## 操作步骤

见契约 `input_schema`；调用能力后按返回值核对。

## 操作结果

- `shipment` 流水（−q@STAGE）、绑定 `shipped_qty` 增加、预占履约
- 审计 `shipment.shipped`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号/发运号重复
- `TASK_STATE_INVALID`：单据或任务状态不允许该操作
- `OUTBOUND_RULE_VIOLATION`：暂存库位可被承诺、发运超绑定、已发运仍要求取消等

## 权限要求

`outbound.ship`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/outbound_service.py`。

## 草稿调整与整箱发运

省略 action 或使用 ship 执行发运。实装行要求核对同一订单、每个原分配的预占、实际容器、封箱、发运关联和整箱各身份数量。不能只发箱内部分货物。发运后按原发运行追溯。

撤销未发草稿使用 cancel_draft，传 shipment_id 及非空 reason，记录操作人和原因。撤销解除发运关联，保留封箱、实物、暂存和预占。已发运的单据不能撤销。改配时可创建新草稿并重新绑定。

## 发运要求

直接发运保留既有流程。制单指定逐行复核装车后，所有批次均需[实际复核与装车](outbound-dispatch.md)，未装车不能过账。装车后撤销草稿前须先登记实际卸车。
