# 主数据批量导入说明

## 1. 适用范围

首批支持四个数据集：物料（product）、业务伙伴（partner）、计量单位（uom）、物料分类（category）。
导入是**预览 → 应用**两步：预览给出每行判定与摘要，应用必须携带同一摘要，整批或全回滚。

## 2. 行格式

| 数据集 | 必填 | 可选 |
|---|---|---|
| product | `code`（SKU）、`name`、`uom`、`owner_id` | `category`、`batch_tracked`、`serial_controlled`、`decimals_allowed`、`unit_net_weight_kg`、`unit_volume_l`、`update` |
| partner | `code`、`name`、`roles`、`linked_owner_ids` | `update` |
| uom | `code` | `name`、`decimals_allowed` |
| category | `code` | `name`、`description` |

`roles` 取值 `SUPPLIER`/`CUSTOMER`/`CARRIER`；`linked_owner_ids` 必须是数组（或逗号分隔字符串）。

## 3. 判定规则

- `create`：新代码，将新增。
- `update`：已存在且行内 `update` 为真，将更新允许的字段。
- `conflict`：已存在但未声明更新。
- `invalid`：字段缺失、代码重复、单位/分类不存在或已停用、货主越权。

## 4. 安全约束

- 预览与写入使用同一严格度：预览判定无效的行在应用时整批拒绝。
- 摘要不一致（预览后文件或数据变化）返回冲突，必须重新预览。
- 导入只新增/更新主数据：不创建库存、单据或任务，不修改既有库存事实。
- 单批上限 500 行。

## 5. 主数据页的导出

主数据页的「导出当前范围」导出的是**当前筛选条件下的全部记录**，不是屏幕上的这一页：服务端按
调用者的数据范围逐页读取后生成 CSV，因此受限账号只能导出自己范围内的仓库与货主数据。导出文件名
包含行数，便于与界面计数核对。
