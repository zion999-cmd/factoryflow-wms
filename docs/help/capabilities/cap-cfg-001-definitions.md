# CAP-CFG-001 — 业务定义查询（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `masterdata.read`

## 用途

产品所有「可选值」的单一来源：既包括程序决定的固定词汇（库区类型、库位类型、混放规则、取货方式、质量状态、容器混装规则、存储模式），也包括由客户维护的分类与原因码。界面据此渲染选择项，不再硬编码枚举。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `list_groups` / `list_items` / `describe` |
| `group` | 定义组代码（`zone.kind`、`location.kind`、`product.category`、`reason` 等） |
| `code` | 具体定义项代码（`describe` 必填） |
| `search` / `active` | 名称或代码过滤、启用状态过滤 |
| `offset` / `limit` | 分页（`limit` ≤ 100） |

## 输出

- `list_groups`：`{groups:[{code,name,kind,editable,description,item_count}]}`
- `list_items`：`{group,kind,editable,total,offset,limit,rows:[...]}`
- 每行：`code/name/description/sort_order/active/version/editable/source`

## 规则

- `kind=fixed` 的定义不可编辑：它们的代码切换容量、承诺与过账逻辑，客户不能新增或改义。
- `source=system` 表示由程序发布，`source=configurable` 表示客户维护的历史记录。
- 已停用的代码仍可查询（历史可读），但不能用于新的业务操作。

## 相关

- 维护入口：`CAP-CFG-002`
- 页面：基础配置 → 标准定义
