# CAP-CFG-001 — 业务定义查询（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `masterdata.read`

## 用途

产品所有「可选值」的单一来源：既包括程序决定的固定词汇（库区类型、库位类型、混放规则、取货方式、质量状态、容器混装规则、存储模式），也包括由客户维护的分类与原因码。界面据此渲染选择项，不再硬编码枚举。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `list_groups` / `list_items` / `describe` / `my_uses` |
| `group` | 定义组代码（`zone.kind`、`location.kind`、`product.category`、`reason` 等） |
| `code` | 具体定义项代码（`describe`、`my_uses` 必填） |
| `search` / `active` | 名称或代码过滤、启用状态过滤 |
| `download` | 在 `list_items` 取完整筛选清单时传 true，省略分页，返回工作簿和总数 |
| `offset` / `limit` | 分页（`limit` ≤ 100） |

## 输出

- `list_groups`：`{groups:[{code,name,kind,editable,description,item_count}]}`
- `list_items`：`{group,kind,editable,total,offset,limit,rows:[...]}`
- 每行：`code/name/description/sort_order/active/version/editable/source`

- `describe` 返回当前项，可维护项附可核实的版本记录。物料分类另附授权范围内物料和库位限制。
- `my_uses` 按专用原因组和代码查询本人办理的业务，仅显示时间、当时名称及版本。沿用办理所需权限及原仓库、货主、委托和账号边界。查询其他人的操作须使用相应的业务或审计入口。

## 选择业务原因

在「标准定义」选择「业务原因」，切换适用业务后维护。库存冻结、收货差异、任务异常、任务取消、盘点差异、客户退货、生产退料和异常判定各有独立的适用组。只显示已启用的选项。若提交前版本发生变化，刷新后重新选择并核对原单状态。

带分类的业务命令使用 `business_reason` 传组、代码和版本（`group`、`code`、`version`），须有命令号、主数据读取权和原操作权限。名称由服务端核实并写入回执。实盘数量、判定说明、责任人、交接证据及系统差异类型仍按原业务要求填报。通用原因不能替代特定业务分类。

## 规则

- `kind=fixed` 的定义不可编辑：它们的代码切换容量、承诺与过账逻辑，客户不能新增或改义。
- `source=system` 表示由程序发布，`source=configurable` 表示客户维护的历史记录。
- 已停用的代码仍可查询（历史可读），但不能用于新的业务操作。

## 相关

- 维护入口：`CAP-CFG-002`
- 页面：基础配置 → 标准定义

## 业务原因选择

按适用业务查询 list_items。八种专用原因另返回 requirement，表示整个用途的必选状态、版本、全部有效项数和变更摘要。搜索结果为空不能当作可选。必选时请选用当前版本，保留现场说明和原始证据。全部停用时联系配置人员处理。已成功提交的原命令可按现行权限查当时名称和版本。
