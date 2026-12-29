# CAP-AUD-003 — 业务状态与执行历史追溯

**契约版本：** 1.0.0
**副作用级别：** read
**权限：** `stock.read`

## 动作

| `action` | 说明 |
|---|---|
| `events` | 按仓库、货主和主题查询业务时间线、直接因果与凭证 |
| `task_history` | 任务状态时间线、行执行记录（assign/start/confirm/post/close）、接管步骤与审计轨迹 |
| `identity_history` | 单个库存身份的质量/冻结/调整留痕（审计事件） |
| `document_history` | 业务单据（入库单、收货、出库单、调拨、逆向单据、盘点计划、波次、打包单元）的审计历史 |

## 规则

- 历史**只来自已存在的事实**：`audit_event`（与业务变更同事务写入、只追加）、任务表与
  `stock_ledger`。不维护第二份状态历史。
- 作用域按**解析后的对象**判定（其仓库与货主），不接受调用方声明的 id 作为授权依据：
  看不到的任务、身份或单据直接拒绝，不做"脱敏返回"。
- 不支持的单据类型明确拒绝并列出支持清单，不猜测。
- 缺失关联以 `link: "unknown"` 表达，不编造来源。

## 业务事件

在报表与追溯中进入「业务事件」。先选择仓库和货主，再选主题。输入单据号、物料编码、批次、序列号或消息号中的文字，也可按任务号、容器编码、经办账号、岗位职责和时间范围筛选。选择时间段时包含起点，不含终点。

1. 选择「追溯凭证」查看直接依据、发生时间、记录时间和后续结果。点击关系图中的卡片逐级查看。一个来源可以有多项后续，超过五项时可翻页。
2. 从库存过账按该流水切换业务主题。找到来源后选「同一业务全过程」，返回完整对象时间线。单独查看容器和库存身份时，以本仓本货主流水为准。跨订单拆装不可按当前容器反推历史。
3. 原始回执仅在本人及原委托上下文下提供下载入口。下载时重新检查原命令的权限。未经证实的历史关系、缺少原始调用的线下记录显示未知。下载文件只交付给获授权人员。
4. 「导出全部匹配」重读同一条件的全部分页。中途范围、授权、结果变化时停止。发生变化后请先刷新。发生时间采用原业务时钟，记录时间是命令与原业务凭证关系的记录时间。

`events` 动作需要 `warehouse_id`、`owner_id`、`topic` 和库存读权限。可按 `event_key`、`parent_key`、`chain`、`ledger_id`、`identity_id` 精确回查。时间带时区。页长上限 200。导出传 `verify_set=true` 核对集合标识、总数、范围、页偏移和唯一事件键。聚合库存必须按单位分别核对流水，不能将作业实绩与流水重复相加。

|主题|追加读取权限|
|---|---|
|stock|无|
|inbound|inbound.read、task.read|
|outbound|outbound.read、task.read|
|production|production.read、task.read、inbound.read|
|strategy|task.read、outbound.read|
|approval|approval.read|
|incident|incident.read|
|counting|count.read|
|messages_production、messages_supply、messages_snapshot、messages_device|本人岗位、integration.read 及相应的 production.read、inbound.read、stock.read、task.read|
|releases_production、releases_supply、releases_snapshot、releases_device|同上，另查 integration.configure 才能回查发布依据|
