# CAP-WEB-014 — 创建拣货任务

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `task.write`

## 用途

为出库单的已预占分配创建拣货任务，指定拣出后的暂存位。

## 输入

| 字段 | 说明 |
|---|---|
| `order_id` | 出库单 |
| `staging_location_id` | 暂存位（须为同仓 `staging`/`dock`） |
| `task_no` | 可选任务号 |

## 输出

`{task_id,task_no,state}`。

## 规则

- 只创建任务；确认与过账由 `CAP-OUT-004` 完成。
- 暂存位必须是本仓的暂存/月台类型（服务端校验）。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
