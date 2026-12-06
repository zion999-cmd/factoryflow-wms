# CAP-RES-011 — 可达性与前置重排任务

**契约版本：** 1.0.0
**副作用级别：** write（`write:task`；`reachability`/`plan` 为只读）
**权限：** `task.write`

## 动作

| `action` | 说明 |
|---|---|
| `reachability` | 返回 `DIRECT` / `BLOCKED_BY_ABOVE` / `BLOCKED_BY_FRONT` / `SHUTTLE_REQUIRED`、阻挡 HU 与所在层位 |
| `plan` | 规划：阻挡 HU + 满足物理约束的临时库位候选（**只读推荐**） |
| `create_removal_task` | 登记前置搬运任务（`WarehouseTask(kind=removal)`，结构化 `params`：HU 编码 + 目标库位） |
| `confirm_removal_task` | 实际执行：经既有守恒移动搬迁阻挡 HU，并同步堆叠占用；随后重新计算可达性 |
| `cancel_removal_task` | 取消任务：库存与堆叠占用均不变 |

## 规则

- 任务创建**不动库存**；任务未实际确认前，目标 HU 仍不可达（不允许提前标记）。
- 无合法临时位置时拒绝创建任务（`EQUIPMENT_RULE_VIOLATION`），由人工处理。
- `SHUTTLE_REQUIRED` 表示设备型存储：系统不虚构设备已完成搬运。
