# CAP-CFG-007 — 业务伙伴维护

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `masterdata.write`

## 用途

维护供应商、客户与承运商作为**业务伙伴**：企业级唯一代码、固定角色、按货主的显式关联。伙伴不是货主，不授予库存权属。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `create` / `update` / `enable` / `disable` / `attach_owner` / `detach_owner` |
| `id` | 伙伴稳定主键（除 `create` 外必填） |
| `code` / `name` / `roles` | 代码（不可改）/ 名称 / `SUPPLIER`、`CUSTOMER`、`CARRIER` |
| `linked_owner_ids` / `linked_owner_id` | 关联货主（创建时至少一个；关联需在自身授权范围内） |
| `classification` | 创建或编辑时选取启用的伙伴分类，提交代码 code 和版本 version。省略保留原分类，明确传 null 解除。引用和解除均需 masterdata.read |
| `expected_version` | 并发保护 |
| `command_ref` | 幂等提交引用 |

## 输出

`{action,row:{id,code,name,active,version,roles,classification,owner_ids,owners}}`；只披露调用者有权看到的货主关联。

## 规则

- 伙伴可见性通过货主关联证明；无关联的伙伴仅全局管理员可见。
- 不能通过 `attach_owner` 把伙伴拉进自己未授权的货主。
- **最后一个货主关联不可删除**：应停用伙伴而不是制造孤立记录。
- 缩小共享伙伴的关联范围需要覆盖全部关联货主的授权或全局范围。
- 角色是固定词汇，不是自由标签；本契约不涉及财务、采购或 CRM。

## 关联原单

在业务伙伴列表选择「关联原单」。按当前仓库、货主和入库或出库读取权限查看单号、业务状态、制单时的伙伴和分类版本。伙伴改名或停用后仍可查询原单。旧单仅有外部参考时不计入关联。分类版本变化后，编辑伙伴重新选取或解除分类，才能用于新单。

## 相关

- 只读：`CAP-CFG-003`（`entity=partner`）
- 设计：`docs/product/P0007-foundation-rules.md` §3
