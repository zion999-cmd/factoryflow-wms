# CAP-HU-008 — 维护 HU 类型主数据

**契约版本：** 1.0.0
**副作用级别：** write（`write:masterdata`，无库存变动）
**权限：** `hu.write`

## 用途

维护物流单元类型：编码、名称、容量（体积/重量）、允许嵌套的子类型、适用载具类型，以及
**互斥的混装策略**。

## 混装策略（唯一口径）

| 策略 | 允许 | 说明 |
|---|---|---|
| `SINGLE_IDENTITY` | 单个库存身份 | 桶/专用容器 |
| `SINGLE_PRODUCT` | 同货主同物料，可多批次 | 纸箱/周转箱 |
| `MIXED_PRODUCT` | 同货主，可多物料多批次 | 托盘/笼车/IBC |

**跨货主混装永远不允许**，不是策略选项：一个托盘承载两个货主是数据完整性问题。

## 请求

```json
{"action": "create", "code": "TOT-600", "name": "Tote 600",
 "mixing_policy": "SINGLE_PRODUCT", "can_hold": ["carton"],
 "max_weight_kg": "25", "capacity_l": "60"}
```

`action` ∈ `create` / `list` / `disable` / `enable`（`disable|enable` 需 `code`）。

## 行为

- 创建：编码唯一，重复即 `CONFLICT`；未知策略 → `VALIDATION_ERROR`。
- 停用：只影响**新的**装载/嵌套；历史单据与既有库存不变。
- 未知历史类型（迁移映射为 `UNVERIFIED`）保持最严策略，必须显式确认后才能改。
