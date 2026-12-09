# CAP-WEB-017 — 创建月台/暂存库位

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `masterdata.write`

## 用途

创建 `dock` 或 `staging` 库位。Designer 的货架/地堆生成器只产出存储类库位，而收货与拣货暂存需要这两类库位，因此单独暴露。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` | 仓库 |
| `code` / `name` | 编码与名称 |
| `kind` | `dock` / `staging` |
| `zone_id` | 可选库区 |

## 输出

`{location_id,code,state}`（`state` 为库位类型）。

## 规则

- 只创建这两类库位：存储库位由 Designer 生成，避免两条创建路径。
- 走既有库位规则（编码唯一、仓库有效）。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
