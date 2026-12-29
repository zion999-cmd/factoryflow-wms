# 创建入库单（CAP-IN-006）

- **Capability ID**：CAP-IN-006
- **契约版本**：1.0.0
- **风险级别**：draft

## 用途

登记"我们要收什么"的入库需求。默认落在 `draft`，需显式 `dispatch` 才成为
可收货的 `open` 单据。此能力**不移动库存**。

## 使用条件

- 货主与仓库存在且匹配
- `order_no` 未被使用
- 每行 UOM 必须等于物料主数据的 UOM（系统不做单位换算）
- 调用方持有 `inbound.write`

## 操作步骤

1. 给出 `order_no / owner_id / warehouse_id / lines`
2. 每行给出 `product_id / expected_qty`，可选 `lot_code / uom / line_no`
3. 需要立即进入可收货状态时传 `dispatch=true`

## 操作结果

返回 `inbound_order_id`、`state`（`draft` 或 `open`）、行数。审计写入
`inbound_order.created` / `inbound_order.dispatched`。

## 常见错误及原因

- `CONFLICT`：`order_no` 重复
- `UOM_MISMATCH`：行 UOM 与物料 UOM 不一致
- `VALIDATION_ERROR`：仓库/货主/物料不存在，`expected_qty <= 0`，重复 `line_no`

## 权限要求

`inbound.write`

## 业务风险

medium：错误的 `expected_qty` 会直接决定后续超收/短收差异的判定基准

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-IN-006`。

## 批次效期

批次行可约定最短剩余天数 min_remaining_days（整数 0 至 36500，默认 0）。正数要求先登记有效期，收货及超收接收入账按站点当日核对。已过期、停用、锁定或尚未生产的批次不能通过普通收货。

## 选取供应商

选择货主后可按代码或名称搜索有效供应商。选取时需要 masterdata.read，并在 `partner` 中提交所选伙伴的 id 和 version。货主、角色、启用状态、伙伴和分类版本不匹配时须重新选择或解除。供应商参考仍填写外部原文。审批按制单时的版本核对，已经建立的单据保留历史名称。
