# CAP-OUT-014 — 波次与分区拣选

**契约版本：** 1.0.0
**副作用级别：** write（`write:outbound`）
**权限：** `outbound.write`

## 动作

| `action` | 说明 |
|---|---|
| `create` / `add_orders` / `remove_order` | 波次与订单归属（**一个订单只能属于一个有效波次**，数据库唯一约束） |
| `preview` | 释放前预览（只读） |
| `release` | 释放：逐单复用既有 `allocate_order` → `reserve_order` → `create_pick_task` |
| `zone_tasks` | 按库区 + 库位顺序（或已声明距离）输出拣货顺序 |
| `progress` | 波次进度 |
| `cancel` | 取消：仅取消未过账任务并归还预占，**不回滚已执行库存事实** |
| `close` | 关闭已完成波次 |

## 规则

- 波次是**组织方式**，不是库存引擎：分配、预占、拣货任务全部走既有单流程。
- 不重复纳入、不重复预占；取消后已过账事实保持不变。
- 分区任务保留每单、每行、每笔预占的归属（`StagingBinding` 不变），不建公共暂存库存。
- 堆叠不可达时沿用 P0005.3 重排机制，不绕过。
