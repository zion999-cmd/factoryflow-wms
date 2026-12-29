# CAP-WEB-002 — 出库单据工作台（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `outbound.read`

## 用途

出库页的数据源：分页列出出库单及其分配、拣货、暂存与发运进度，并附发运记录。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` / `owner_id` | 可选收窄 |
| `status` | 出库单状态（`open/allocated/partially_allocated/picking/staged/shipped/…`） |
| `search` | 单号或客户参考 |
| `offset` / `limit` | 分页 |

## 输出

`{total,rows}`；每行含 `demand/allocated/picked/shipped/short_by_uom`、行明细（含分配与暂存绑定）以及 `shipments`。

## 规则

- **只读**；分配与预占是两个独立动作，界面不会用前端减法模拟。
- 只有发运过账才减少在手库存；暂存中的库存不再出现在可分配候选里。
- 作用域在 SQL 中生效，`total` 反映可见范围。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`

从履约分析打开原单时，使用 order_id 在授权范围内按稳定身份重新查询。交期未知的单据不显示推算日期。

## 按客户查单

可通过 `partner_id` 限定原单明确关联的客户，当前数据范围和其他筛选同时生效。单据的 `partner` 显示制单时的名称、代码、角色、版本和当时分类。未绑定时为空，不能用外部参考推断关联。
