# CAP-CFG-006 — 应用初始化模板

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `config.manage` + `masterdata.write`

## 用途

按预览结果在真实仓库中创建所选功能区（库区）。

## 输入

| 字段 | 说明 |
|---|---|
| `template_code` / `warehouse_id` | 与预览一致 |
| `expected_digest` | 预览返回的摘要，必须原样回传 |
| `area_codes` | 与预览一致的选择 |
| `command_ref` | 幂等提交引用 |

## 输出

`{warehouse_id,template,created,skipped}`

## 规则

- 与预览同一摘要：仓库配置已变化则 `409`，必须重新预览。
- 重复应用不产生重复对象（已存在的库区记为 `skipped`）。
- 需要**全局数据范围**：模板是实施动作，影响整个仓库的配置基线。
- 只创建库区，不创建库位/容量/库存；不写任何库存事实。
- 与审计同事务（`onboarding.template_applied`）。

## 相关

- 预览：`CAP-CFG-005`；库位：仓库设计器
