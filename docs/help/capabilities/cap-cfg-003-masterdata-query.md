# CAP-CFG-003 — 主数据查询（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `masterdata.read`

## 用途

所有主数据页面与选择器的统一分页入口：物料、货主、单位、站点、仓库、库区、库位、库位类型、容器类型、载具、业务伙伴。作用域在 SQL 内过滤，先过滤再计数与分页。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `list` / `describe` / `by_ids` |
| `entity` | `product/owner/uom/site/warehouse/zone/location/location_type/hu_type/carrier/partner` |
| `id` | 稳定主键（`describe` 首选） |
| `code` + `warehouse_id` | 库区/库位的业务键；**只有 code 且跨仓重复时拒绝** |
| `search` / `active` / `parent_id` | 过滤 |
| `offset` / `limit` | 默认 30，最大 100 |
| `ids` | `by_ids` 用：稳定主键数组（最多 500），按调用者顺序回读 |

## 输出

`{action,entity,total,offset,limit,rows}`；`describe` 返回 `{action,entity,row}`；
`by_ids` 返回 `{action,entity,requested,rows,missing}`，`missing` 列出不存在或无权读取的主键。

## 规则

- 库区与库位代码**按仓库唯一**：只给代码且有多个匹配时必须拒绝，不能任选一行。
- 物料按货主授权；共享词汇（单位、站点、库位类型）只需读权限。
- 作用域外的对象按「不存在」回答（`404`），不泄露其存在。
- 只读契约不授予写入能力；写入仍走各自契约并重新鉴权。
- `by_ids` 用于跨页选择的服务端回读：重新执行同一作用域过滤，读不到的 id 明确列入 `missing`，
  既不静默丢弃，也不用客户端缓存冒充服务端事实；物料以 `sku` 为业务标识，回读一律按主键。

## 相关

- 兼容选择器：`CAP-WEB-008`（保留 `stock.read` 调用者）
