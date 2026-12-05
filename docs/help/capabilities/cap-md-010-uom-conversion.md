# CAP-MD-010 — 计量单位换算维护

**契约版本：** 1.0.0
**副作用级别：** write（`write:masterdata`）
**权限：** `masterdata.write`

## 用途

维护**精确**的单位换算（如 `KG ↔ G`）。近似换算被拒绝，因为库存数量不允许被舍入。

## 动作

| `action` | 说明 |
|---|---|
| `create` | `from_uom` / `to_uom` / `factor`；同单位、非正因子、非精确 → 拒绝 |
| `list` | 列出现有换算 |

复用既有 `masterdata_service.create_uom_conversion` / `convert_qty`，不新建计量框架。
