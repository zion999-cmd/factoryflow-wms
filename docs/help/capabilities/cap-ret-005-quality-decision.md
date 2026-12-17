# 质检处置（待检→可用/隔离）（CAP-RET-005）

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

## 收货检验及在库抽检

在待检与质量处置页按仓库、货主、物料和库位选择待检实物，核对批次、序列号和容器。登记抽检或全检时，先填本次判定覆盖的数量，再选全检、比例或定量。比例以百分数填写，按可计单位向上取整。填写实检量、不合格量、检验凭据与说明，再明确选择合格放行或不合格隔离。例如受检 4 件，取样 30% 须检验至少 2 件。任一件不合格时，整个受检范围须隔离，未判定部分继续待检。抽样本身不扣库存。

若提示数量变化、已有上架任务、冻结或站点规则禁止，请先核对库存与任务，不能换入口重复提交。质量转换记录可按物料核对受检数量、凭据、结果及经办人。普通处置只记录结论，未登记的历史不能推断为全检。已隔离品不得通过待检放行。高风险库存质量转换仍走原审批。

契约在原必填项外可增加 `inspection`，此时必须同时提交明确的 `approve` 和非空 `reason`。方式 `method` 取 full、fixed 或 percent，后两种以 `value` 给出计划量或百分数。实际量 `sampled` 和不合格量 `defective` 均为基本单位十进制字符串，检验凭据 `report` 最多 80 字。
