# CAP-WEB-004 — 任务中心（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `task.read`

## 用途

任务中心的数据源：授权范围内的全部仓储任务（上架/拣货/移库/调拨/补货…），带行明细、确认与过账进度，以及在途状态。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` | 可选收窄 |
| `kind` / `status` | 任务类型与状态（`created/assigned/in_progress/paused/exception/confirmed/posted/closed/cancelled`） |
| `assigned_to` / `source_type` | 执行人与来源单据类型 |
| `open_only` | 只看未完成任务 |

## 输出

`{total,rows,open_states}`；每行含 `line_count/confirmed_lines/posted_lines` 与行明细（建议库位、实际库位、在途记录）。

## 规则

- 任务可见性沿用 `authorize_task` 的 SQL 版本：任一资源不可证明即不可见。
- **确认与过账是两个事实**：`confirmed_lines` 与 `posted_lines` 分别统计。
- 状态取值来自 `task_service._TRANSITIONS` 与暂停/异常助手，不是界面自造。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
