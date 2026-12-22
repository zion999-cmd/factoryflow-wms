# 开立盘点计划（并冻结）（CAP-CNT-001）

- **Capability ID**：CAP-CNT-001
- **契约版本**：2.0.0
- **风险级别**：write

## 用途

按范围开立盘点计划，服务端解析并保存**实际盘点范围**与**应盘项目**，并用现有 `StockHold` 冻结所盘库位。同一库位只能有一个有效盘点占用（PostgreSQL 部分唯一索引）。

范围：全仓（`scope_kind=warehouse`）、指定库区（`zone_id`）、指定库位（`locations`）、指定物料（`product_id`）。
策略：`full` 全部库位；`cycle` 只盘范围内当前有货库位；`spot` 抽盘，从有货库位按“最久未盘优先、再按库位顺序”取 `sample_size` 个。策略只决定哪些库位应盘，**执行仍使用整库位冻结**，不引入第二套库存口径。

应盘项目：每个范围内库位按当时账面快照保存库位 × 库存身份（物料/批次/序列/质量/容器）一项；**没有账面库存的库位也保存一条“空库位核实”项目**——空余额不等于已盘点。

## 使用条件

- 库位/库区/物料属于该仓库；调用方对**整个解析出的范围**都有授权（含范围内全部货主与库位），否则整张计划拒绝，不做裁剪
- 目标库位没有其他有效盘点计划
- 调用方持有 `count.write`

## 操作结果

- `count_plan`、`count_scope`、`count_item`（应盘项目）、`stock_hold`（整库位冻结）
- 审计 `count.plan_created` / `count.scope_frozen`

## 常见错误及原因

- `VALIDATION_ERROR`：范围/策略参数缺失或对象不存在（抽盘未给抽样数量、库区不属于本仓、范围内无可盘库位等）
- `CONFLICT`：单号重复，或库位已有有效盘点计划
- `SCOPE_VIOLATION`：范围整体授权不通过（含任一未授权库位或货主）
- `STOCK_INSUFFICIENT`：冻结数量不足

## 权限要求

`count.write`

## 业务风险

high

## 相关契约

`CAP-CNT-012`（执行工作台）、`CAP-CNT-013`（进度与准确率）、`CAP-CNT-014`（分派）、`capabilities/contracts.py`、`services/count_service.py`。
