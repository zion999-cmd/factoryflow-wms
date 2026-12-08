# CAP-DSN-002 — 设计预览与校验（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `designer.read`

## 用途

在**不写入任何数据**的前提下，算出一次设计将要创建的真实对象、数量与全部冲突，供操作员确认。
预览与最终应用使用**同一套**计划与校验代码，预览不是"前端粗略估计"。

## 支持的 `kind`

| kind | 说明 |
|---|---|
| `rack_grid` | 巷道 × 货架 × 层 × 位的参数化生成 |
| `floor_area` | 画布区域内的地堆/堆叠位生成（含通道排除） |
| `bulk_edit` | 多选库位的批量属性变更（逐行校验） |
| `duplicate_area` | 库区配置复制到新库区（不含任何业务事实） |

## 输出

`objects`（将要写入的对象；超过 500 个库位时只返回样本并置 `*_truncated`）、
`conflicts`（`duplicate_code` / `duplicate_aisle` / `duplicate_rack` / `space_conflict` /
`unknown_parent` / `invalid_capacity` / `empty_area` 等，含定位信息）、
`counts`、`applicable`、`request`（审核过的输入）。

## 规则

- **只读**：不写 `location`、不建草稿、不改库存。
- 冲突检测在服务端：重复编码、父级不存在、尺寸/容量非法、区域越界、同层空间重叠、停用资源。
- 一次生成上限 20000 库位（2400 是验收规模，不是产品上限）。
