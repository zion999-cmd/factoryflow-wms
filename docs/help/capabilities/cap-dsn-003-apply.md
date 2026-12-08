# CAP-DSN-003 — 设计应用（写）

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `designer.write`

## 用途

把一次**已预览**的设计写入真实业务资源：`zone`、`aisle`、`rack`、`location`（含 `level_no`、
坐标、尺寸、物理限制）以及地堆的 `StorageStack`/`StackPosition`；或执行批量编辑、区域复制、
Excel 批次。

## 输入

`warehouse_id`、`kind`（`rack_grid` / `floor_area` / `bulk_edit` / `duplicate_area` / `excel`）、
生成参数（与 CAP-DSN-002 相同）、可选 `draft_id`、可选 `command_ref`。

## 输出

`created`（`locations` / `stacks` / `reused`、`location_ids` 样本、`total_locations`）、`counts`。

## 规则

- **重新校验**：应用前按当前数据库状态重新计算计划；期间发生的变化会使应用被拒绝。
- **单事务**：任何冲突整批拒绝，不留下"半套仓库"；失败不消耗 `command_ref`。
- **幂等**：同一 `command_ref` + 相同 payload 由能力层重放，不重复创建资源；已存在的编码按复用处理
  并计入 `reused`。
- 一切写入走既有服务（`masterdata_service` / `resource_service` / `space_service` /
  `stack_service`），不直接写列、不新建第二套资源表。
- 生成后立即可被 `CAP-RES-009`（候选）、`CAP-RES-013`（上架推荐）与库存查询使用。
