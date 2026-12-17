# CAP-INV-001 — 库存流水的业务来源追溯

**契约版本：** 1.0.0
**副作用级别：** read
**权限：** `stock.read`

## 动作

| `action` | 说明 |
|---|---|
| `ledger` | 按仓库/货主/物料/批次/序列号/HU/库位/时间过滤流水，返回变化后余额与 `command_ref` |
| `command` | 单个命令的流水、任务、执行证据与补偿引用 |
| `task_chain` | 任务 → 行 → 执行/证据 → 流水 |

## 规则

- **不建立第二套流水事实**：全部来自 `StockLedger`/`PostingCommand`/任务表/审计表。
- 缺失关联返回 `null` 并注明未知，不虚构业务来源。
- 查询强制按 `warehouse_id` + `owner_id` 授权：同一库位下其他货主的数据不可见。

## 问题批次定位

在库存管理的批次追溯页选择仓库和货主，按批号、供应商批号或物料编码查询。从匹配物料打开追溯流向。当前在库含已预占和冻结，出库占用表示未完成预占，实际发运含此后又被退回的历史发运。各视图不能求和。通过原单查看相关收货、出库和客户参考。无法从收货确认直接关联的过账请查看库存流转。页面不会锁批、扣库存或通知客户。

`action=lot_trace` 要求 warehouse_id 与 owner_id。view=lots 按 search 及可选 product_id 检索，本仓已过账的 lot_id 用于 positions、movements、receipts、reserved、shipped、production 或 usage。limit 为 1 至 200，offset 从 0 起。查收货需 inbound.read，查出库占用和发运需 outbound.read，查看生产占用与实作额外需要 production.read，所有视图均需 stock.read。生产实作展示供料点、现场凭据、送达、交接、消耗或退回的实作量和本次实际出账量。各阶段不可相加。
