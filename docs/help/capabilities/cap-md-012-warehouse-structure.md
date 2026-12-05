# CAP-MD-012 — 仓储层级主数据维护

**契约版本：** 1.0.0
**副作用级别：** write（`write:masterdata`）
**权限：** `masterdata.write`
**数据范围：** 仓库/库区/库位写入受调用方仓库作用域约束（范围外 = 404）

## 用途

维护物理层级：`site → warehouse → zone → location`，以及 `location_type`。
复用既有 `masterdata_service`，不新建主数据框架。

## 动作

| `action` | `entity` | 说明 |
|---|---|---|
| `create` | `site` / `warehouse` / `zone` / `location` / `location_type` | 校验父级存在、编码唯一、类型枚举合法 |
| `list` | 同上 | 返回 `id` / `code` / `active` |
| `disable` | 同上 | 停用（`active=false`），**从不删除**：历史单据与库存引用必须始终可解析 |

## 规则

- 库位容量/承重/拣选顺序/存取方式/混装策略在创建时即校验（沿用既有服务校验）。
- 停用不影响既有库存与历史单据；停用行仍可被查询与引用。
