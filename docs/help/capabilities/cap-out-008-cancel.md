# 取消出库单（CAP-OUT-008）

- **Capability ID**：CAP-OUT-008
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

放弃出库单：未拣货→释放预占；已拣未发运→STAGE→BIN **回源过账**；已发运→拒绝（属 F 包逆向业务）。

## 使用条件

- 尚无任何已发运数量
- 调用方持有 `outbound.cancel`

## 操作步骤

见契约 `input_schema`；调用能力后按返回值核对。

## 操作结果

- 释放的预占组；回源绑定与 `pick_reverse` 流水
- 审计 `outbound.cancelled`

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号/发运号重复
- `TASK_STATE_INVALID`：单据或任务状态不允许该操作
- `OUTBOUND_RULE_VIOLATION`：暂存库位可被承诺、发运超绑定、已发运仍要求取消等

## 权限要求

`outbound.cancel`

## 业务风险

high

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/outbound_service.py`。
