# CAP-MD-011 — 批次与序列号主数据

**契约版本：** 1.0.0
**副作用级别：** write（`write:masterdata`）
**权限：** `masterdata.write`

## 动作

| `action` | 说明 |
|---|---|
| `create_lot` | 批次产品专用；`code` 在物料内唯一，可记录有效期/生产日期/供应商批次 |
| `create_serial` | 序列号产品专用；`serial_no` 在物料内唯一 |
| `list_lots` | 可按 `product_id` 过滤 |

## 规则

- 非批次产品拒绝创建批次；非序列号产品拒绝创建序列号。
- 重复批次/序列号 → `CONFLICT`。
- 主数据**从不删除**：历史库存身份与流水必须始终可解析（停用通过状态表达）。
