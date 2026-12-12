# CAP-CFG-009 — 主数据批量导入应用

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `masterdata.write`

## 用途

应用已预览的批次：**整批或全部回滚**，并绑定预览摘要。

## 输入

| 字段 | 说明 |
|---|---|
| `dataset` / `rows` | 与预览一致 |
| `expected_digest` | 预览返回的摘要 |
| `command_ref` | 幂等提交引用 |

## 输出

`{dataset,created,updated,digest}`

## 规则

- 摘要不一致 → `409`：文件或数据在预览后发生变化，必须重新预览。
- 任一行无效或冲突 → 整批拒绝，不做部分写入。
- 只新增/更新主数据，不创建库存、单据或任务；不改变既有库存事实。
- 与审计同事务（`masterdata.import_applied`）。

## 相关

- 预览：`CAP-CFG-008`；导入说明：`docs/help/foundation-masterdata-import.md`
