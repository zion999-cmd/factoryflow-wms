# CAP-CFG-008 — 主数据批量导入预览（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `masterdata.write`

## 用途

把一份规整后的行数据（物料/伙伴/单位/分类）在**写入前**判定清楚：哪些新增、哪些更新、哪些冲突、哪些无效。

## 输入

| 字段 | 说明 |
|---|---|
| `dataset` | `product` / `partner` / `uom` / `category` |
| `rows` | 规整后的行（上限 500 行；前端负责 Excel 解析与列映射） |

## 输出

`{dataset,rows:[{row,action,reason?}],summary:{create,update,conflict,invalid,total},digest}`

## 规则

- 预览的严格程度与写入一致：货主越权、分类不存在或已停用、伙伴缺少角色或货主关联都会让该行 `invalid`。
- 同文件内重复代码判 `invalid`，不猜测保留哪一行。
- 已存在的代码默认 `conflict`；显式 `update=true` 才按更新处理。
- 返回的 `digest` 是写入凭据。

## 相关

- 应用：`CAP-CFG-009`
