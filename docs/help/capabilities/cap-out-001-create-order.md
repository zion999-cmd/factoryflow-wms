# 创建出库单（CAP-OUT-001）

- **Capability ID**：CAP-OUT-001
- **契约版本**：1.0.0
- **风险级别**：write

## 用途

登记客户出库需求（单 + 行），单据进入 `open`。**不分配、不预占、不过账**。

制单时可填写带时区的承诺发运时间和优先级，默认普通、交期未知。送审后承诺和优先级受签核保护。参见[出货占用与积压](outbound-fulfilment.md)。

## 使用条件

- 仓库存在
- 若指定暂存库位，必须是**不可承诺**（非 promisable）的 staging 库位
- 调用方持有 `outbound.write`

## 操作步骤

见契约 `input_schema`；调用能力后按返回值核对。

## 操作结果

- 新单据与其行
- 审计 `outbound.created`
- **无流水**

## 常见错误及原因

- `VALIDATION_ERROR`：参数缺失或对象不存在
- `CONFLICT`：单号/发运号重复
- `TASK_STATE_INVALID`：单据或任务状态不允许该操作
- `OUTBOUND_RULE_VIOLATION`：暂存库位可被承诺、发运超绑定、已发运仍要求取消等

## 权限要求

`outbound.write`

## 业务风险

medium

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 与 `services/outbound_service.py`。

## 发运要求

直接发运保留既有流程。制单指定逐行复核装车后，所有批次均需[实际复核与装车](outbound-dispatch.md)，未装车不能过账。装车后撤销草稿前须先登记实际卸车。

## 批次效期

按批次物料行填写最短剩余天数 min_remaining_days（整数 0 至 36500，默认 0）。按操作日与承诺发运日的较晚日期检查，不能替代客户实际签收日。未达到要求时不分配，已预占的库存不会自动释放。发运前失效需先卸车、核实退拣并由有权人员处理余量。

## 选取客户

选择货主后可按代码或名称搜索有效客户。选取时需要 masterdata.read，并在 `partner` 中提交所选伙伴的 id 和 version。货主、角色、启用状态、伙伴和分类版本不匹配时须重新选择或解除。客户参考仍填写外部原文。审批按制单时的版本核对，已经建立的单据保留历史名称。
