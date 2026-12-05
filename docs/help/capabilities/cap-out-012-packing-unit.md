# CAP-OUT-012 — 包装单元生命周期（装箱/封箱/拆箱/换装）

**契约版本：** 1.0.0
**副作用级别：** write（`write:outbound`）
**权限：** `outbound.write`
**数据范围：** 仓库 + 货主（经 `PackingUnit` 所属 HU 授权；范围外一律 404）

## 职责划分

- **HU**：物理容器与库存事实（身份、数量、嵌套关系）。
- **PackingUnit**：发运实例与商务/追溯链（`open → sealed → shipped`，另有
  `unpacked` / `repacked` / `cancelled`）。
- 两者 1:1（同一 HU 同时只能属于一个 open/sealed 单元，数据库部分唯一索引保证）。
- 包装单元**不保存库存内容**，内容永远从 HU 派生，因此不存在第二本内容账。

## 动作

| `action` | 说明 |
|---|---|
| `open` | 在既有 HU 上开箱；可选绑定包装规格 |
| `seal` | 封箱：必须非空；绑定规格时按精确换算核对实际装载量，不一致即拒绝（不做钳制） |
| `reopen` | 已封箱可重新开启（未发运前）；发运后必须走退货 |
| `unpack` | 经既有 HU 合并把内容移到目标 HU，单元转 `unpacked`，数量守恒 |
| `repack` | 换装：新建 HU + 新单元，经既有 HU 合并移动内容，`repack_of_id` 与 `hu_relation` 双向记录 |
| `link_shipment` | 封箱后关联 draft 发运单（同仓库） |
| `cancel` | 发运前取消；库存不动，HU 保持原状 |
| `describe` | 箱级追溯：单元 → HU → 内容 → 关系链 → 发运单 |

## 规则

- 库存变动一律走既有 Posting Core（HU 载入/合并/拆分），本能力不直接写库存。
- HU 存在未结预占分配时拒绝拆箱/换装（会撕裂预占键）。
- 发运单实际发运时，关联单元随之转 `shipped`（`outbound_service.ship` 内调用）。
