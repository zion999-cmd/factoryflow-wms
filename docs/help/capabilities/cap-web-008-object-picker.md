# CAP-WEB-008 — 业务对象选择器（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `stock.read`

## 用途

所有业务表单的对象选择数据源：物料、货主、计量单位、批次、序列号、库位、HU 与单据，服务端搜索、分页并遵守作用域。

## 输入

| 字段 | 说明 |
|---|---|
| `kind` | `product/owner/uom/lot/serial/location/hu/document/outbound/zone/receiving_dock` |
| `object_id` | 在当前授权和筛选范围内重新核对已选对象 |
| `offset` | 从零开始的偏移，按稳定排序连续读取 |
| `search` | 编码或名称前缀/模糊匹配 |
| `warehouse_id` / `owner_id` | 收窄 |
| `limit` | 返回数量上限（≤200） |

## 输出

`{kind,rows}`：每行 `id/code/label` 及业务相关字段（单位、是否批次管理、库位类型、HU 状态等）。

## 规则

- 已停用资源与作用域外资源**不是选项**；界面不允许手工输入数据库主键。
- 选择器只返回引用，不授权：后续写入仍按目标契约重新鉴权。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
