# CAP-CFG-002 — 业务定义维护

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `config.manage`

## 用途

维护**承载不了业务行为**的分类与原因码（物料分类、业务原因）。固定词汇没有可写路径。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `create` / `update` / `disable` / `enable` |
| `group` / `code` | 目标定义项（代码创建后不可改） |
| `name` / `description` / `sort_order` | 可维护的属性 |
| `expected_version` | `update`/`disable`/`enable` 必填，用于并发保护 |
| `command_ref` | 幂等提交引用 |

## 输出

`{action,item:{...}}`，`item.version` 每次变更递增。

## 规则

- 仅可编辑组可写；固定组一律拒绝。
- 共享定义影响所有仓库，要求**全局数据范围**（`*.global`）与 `config.manage`。
- 版本不匹配返回 `409 CONFLICT`，不做静默覆盖。
- 停用不是删除：历史引用仍可读，新业务引用被拒绝。
- 变更与审计同事务，记录变更前后值。

## 相关

- 只读：`CAP-CFG-001`；审计：`audit_event`（`definition.*`）
