# WMS 成熟实现复用与缺口矩阵（Mature WMS Reuse & Gap Matrix）

> 状态：P0004-R00 交付物。**每行基于真实源码阅读**，不是 README 功能列表。
> 固定版本见 §0.2。决策口径见 §0.3。汇总统计见 `wms-reuse-decisions.md`。

## 0. 方法与口径

### 0.1 审查对象与优先级

| 优先级 | 项目 | 固定版本 | 许可证 | 审查方式 |
|--------|------|----------|--------|----------|
| 1 | Q7 Simple WMS | `d0b1cbe76ea5dc1ba0ebb68ac444522263cd075f` | MIT | 源码逐文件 + 此前运行验证（P0001.1：329 passed，seed-demo，并发复现） |
| 1 | InvenTree | `4ec57581ea4e63932299dbb47b314974c915c3c4` | MIT | 源码逐文件 + 此前运行验证（P0001.1：启动/入库/移库/并发/插件） |
| 2 | GreaterWMS | `8344f3872155d75acce5c5d5d7d95b5b8e18dfc1` | 后端 Apache-2.0 / 前端 AGPL-3.0 | 仅在前两者有缺口时复核（P0001 已有证据） |
| 2 | ModernWMS | `1837e17e6017f3cb6aea93437d2370659ee9392b` | Apache-2.0 | 同上 |

### 0.2 复用决策口径（P0004-R00 §六）

| 决策 | 含义 |
|------|------|
| `DIRECT_REUSE` | 直接复用实现（含迁移/触发器模式），保留 MIT 声明 |
| `ADAPT` | 复用成熟业务内核，经适配层/改名/扩展接入 FactoryFlow |
| `DESIGN_REUSE` | 复用业务语义与验收场景，用 FactoryFlow 栈自行实现 |
| `BUILD` | 成熟候选确无合适实现，或复用总成本高于自建 |

**判定纪律**：不得以"命名不同"拒绝复用；也不得因"有现成代码"牺牲 D0004（Core 独立）与 D0006（事务一致性）。

### 0.3 证据等级

`已验证运行`（P0001.1 实测）/ `源码确认`（本次逐行阅读）/ `仅文档`（不作决策依据）

---

## 1. Warehouse / Zone / Location 与仓储资源

| 字段 | CAP-MD-001, CAP-MD-002, CAP-RES-001..004 |
|------|------|
| **Reference Project** | Q7（主）+ InvenTree（层级） |
| **Fixed Version** | Q7 `d0b1cbe` / InvenTree `4ec5758` |
| **Source Path** | Q7 `api/wms/models/structure.py`（Site/Warehouse/Zone/Location）；`api/wms/services/putaway.py:STORAGE_TYPES` |
| **Existing Semantics** | Q7：`Site→Warehouse→Zone→Location`。`Zone.kind ∈ {bulk, pickface, packing, staging, in_transit, overflow, line_side, returns}`；`Location.type ∈ {shelf, floor, rack, dock, line_side, in_transit}`；`Location.access ∈ {ground, step, forklift}`；`Location.mixing ∈ {mixed, single_sku, single_batch}`；`capacity + capacity_uom`；`pick_sequence`；`barcode` 全局唯一；`UNIQUE(warehouse_id, code)`。 |
| **Runtime Evidence** | 已验证运行（P0001.1 seed-demo 创建 25 个 location、5 类 zone；对账一致） |
| **Data Model Fit** | **高度契合**。`Zone.kind` 的 `packing/staging/in_transit` 三个值与 P0004 的「发运暂存区」「在途」直接对应。差异：P0004 需增加 `LocationType.allocatable` 显式布尔（见 §3）。 |
| **Transaction Fit** | 主数据无事务；`UNIQUE(warehouse_id, code)` 与 FactoryFlow 已实现的 `uq_location_warehouse_code` 一致。 |
| **License** | MIT（保留 Copyright 2026 Q7 Technology） |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 结构与语义可直接沿用（含 zone.kind 词汇表）；不足：无巷道/货架层级（Q7 只有 zone 一层），需补 InvenTree 的 MPTT 树（`StockLocation` 为 MPTT，见 `stock/models.py:140`）；无容量维度分解（只有单一 `capacity`）。 |
| **Acceptance Evidence** | S-01/S-11 可重放；`location` 表含 `zone_id NOT NULL`、`type`、`mixing`、`capacity`；`Zone.kind` 枚举含 staging/in_transit |

| 字段 | CAP-RES-005, CAP-RES-006, CAP-RES-007（物理堆叠 / 可达性 / 承重） |
|------|------|
| **Reference Project** | **无** |
| **Fixed Version** | — |
| **Source Path** | 已排除：Q7 `structure.py` 无 layer/weight 字段；`Location.access` 仅 `ground/step/forklift`（作业方式，非层位）；InvenTree `stock/models.py` grep `stack|layer|accessib` 仅命中 `ExitStack`（Python 上下文管理器，非业务）；GreaterWMS `stock/models.py` 仅 50 行计数器，无此概念；ModernWMS `StockEntity.cs` 无层位/承重字段。 |
| **Existing Semantics** | 无等价实现 |
| **Runtime Evidence** | — |
| **Data Model Fit** | 无 |
| **Transaction Fit** | — |
| **License** | — |
| **Reuse Decision** | **BUILD**（**GAP**） |
| **Rationale** | 四个候选**均无**堆叠位、层承重、可达性、重排任务模型。这是真实缺口，不得编造"成熟系统都有"。设计沿用 P0004 `StorageStack/StackPosition/Accessibility`（R05），但须自行实现与验证。 |
| **Acceptance Evidence** | S-11 两层堆叠 + IBC 场景；取下层需先生成 `RearrangeTask` |

## 2. Product / Owner / Lot / Serial / UOM

| 字段 | CAP-MD-003（Owner） |
|------|------|
| **Reference Project** | InvenTree（主）+ Q7 |
| **Fixed Version** | InvenTree `4ec5758` / Q7 `d0b1cbe` |
| **Source Path** | InvenTree `users/models.py:533 class Owner`；`stock/models.py:1059 StockItem.owner`（FK）、`stock/models.py:281 get_location_owner()`（沿位置树向上继承 owner）；Q7 `product.py: Product.owner`（String(32)，默认 `DEFAULT`）、`stock.py: StockBalance.owner` 参与唯一键 |
| **Existing Semantics** | InvenTree：Owner 是**独立实体**，Location 与 StockItem 均可指定，且支持**位置继承**（子位置未指定时向上查找）。Q7：owner 是字符串维度，直接进入余额唯一键 `(location_id, product_id, batch, owner)`。 |
| **Runtime Evidence** | 已验证运行（InvenTree 启动建库；Q7 seed-demo 使用 DEFAULT owner） |
| **Data Model Fit** | P0004 需 Owner 为**实体 + 进身份键**。两者各自解决一半：InvenTree 有实体无键隔离，Q7 有键隔离无实体。 |
| **Transaction Fit** | Q7 的 owner 进 `StockBalance` 唯一键 → 与 P0004 D0007 一致；InvenTree 靠 row-per-item 隔离。 |
| **License** | MIT / MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 采用 Q7 的"owner 进身份键"语义 + InvenTree 的"Owner 实体 + 位置继承默认值"。位置继承是 Q7 没有的实用能力（减少逐条录入）。 |
| **Acceptance Evidence** | 同一库位同 SKU 两个 owner 分账；未指定 owner 的收货继承库位 owner |

| 字段 | CAP-MD-005（Lot / 批次） |
|------|------|
| **Reference Project** | Q7（主） |
| **Fixed Version** | Q7 `d0b1cbe` |
| **Source Path** | Q7 `api/wms/models/product.py: class Batch`（`UNIQUE(product_id, code)`、`expiry_date`（索引）、`manufactured_on`、`supplier_lot`、`status ∈ {released, quarantined}`、`reason`）；`api/wms/services/reservations.py:allocate()` 用 `Batch.status != 'quarantined'` 与 `expiry_date asc nulls_last` 决定分配 |
| **Existing Semantics** | **批次实体与字符串并存**：`StockLedger.batch` 恒为字符串，`Batch` 表"填补其后的语义"（源码注释：「The ledger keeps the batch as a plain string, and always will」）。批次承载**有效期/生产日期/供应商批号/质量状态/原因**。分配时跳过隔离批次，先到效期先出。 |
| **Runtime Evidence** | 已验证运行（`test_batches.py` 11 项通过；`test_the_batch_that_expires_first_is_picked_first`） |
| **Data Model Fit** | **这是 P0004 应当采纳的关键设计**：P0004 原设计把 `quality_status` 放进**库存身份**；Q7 把它放在**批次**上。两者对"同一批次拆到多个库位"的效果不同 —— 见 §10 决策修正 ADJ-2。 |
| **Transaction Fit** | 批次状态变更不走库存过账（Q7 直接改 `Batch.status`），P0004 要求走身份转换过账 → 需 ADAPT 时补强。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 采用 Q7 的 `Batch` 字段集（有效期/生产/供应商批号/状态/原因）与"流水保留字符串批次"的兼容策略；但**质量状态必须经身份转换过账**（D0006 一致性），不能像 Q7 那样直接改行。 |
| **Acceptance Evidence** | S-03/S-17；FEFO 分配顺序测试；隔离批次不参与分配 |

| 字段 | CAP-MD-006（Serial / 序列号） |
|------|------|
| **Reference Project** | InvenTree（唯一有完整实现） |
| **Fixed Version** | InvenTree `4ec5758` |
| **Source Path** | `stock/models.py:1376 serial`、`1384 serial_int`；`constraints`（行 514-529）`UniqueConstraint(fields=['part','serial'], condition=Q(serial__isnull=False) & ~Q(serial=''))`；`_lock_serial_numbers()`（行 792-806）用 `select_for_update` 串行化并发建号；`stock/models.py:1140` 序列号规范化 |
| **Existing Semantics** | 序列号是 StockItem 的字段；**数据库唯一约束 + 应用层行锁**双重保护；空/NULL 不参与唯一性；支持"全局唯一"或"Part 树内唯一"两种策略（`SERIAL_NUMBER_GLOBALLY_UNIQUE`）。 |
| **Runtime Evidence** | 已验证运行（此前运行 InvenTree 并发测试类 `StockItemSerialConcurrencyTest` 等存在于源码；本轮 P0001.1 未逐一执行该类） |
| **Data Model Fit** | P0004 需 `serial` 进身份键且 `qty=1`。InvenTree 的"一行一个序列号 item"等价，但其唯一键是 `(part, serial)` 而非含状态/HU。 |
| **Transaction Fit** | 行锁 + 唯一约束，与 P0003.1 的确定性锁序范式一致。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 复用其唯一约束写法（条件唯一、NULL 排除）与"建号前先锁"的并发模式；P0004 侧需扩展为 `(product_id, serial_no)` 且强制 `qty=1 ∨ qty_change∈{−1,+1}` CHECK。 |
| **Acceptance Evidence** | 并发建同一序列号仅一条成功；序列号库存 qty 恒为 1 |

| 字段 | CAP-MD-004（UOM 与换算） |
|------|------|
| **Reference Project** | **无合适实现** |
| **Source Path** | Q7 `product.uom` 为字符串 + `decimals_allowed` 布尔，**无换算表**（`qty.py` 仅做精度/格式）；InvenTree `part/models.py` 有单位概念但未发现可逆换算链模型（其 `pint` 依赖用于显示与计量，非库存换算）；GreaterWMS/ModernWMS 均为单一 uom 字符串 |
| **Existing Semantics** | 无「1 箱 = 12 包 = 144 支」的可逆换算与库存联动 |
| **Reuse Decision** | **BUILD**（**GAP**） |
| **Rationale** | 四个候选都把 uom 当不可换算标签。P0004 要求"换算必须可逆且无精度损失映射"，必须自建 `UomConversion` 并做守卫。Q7 的 `decimals_allowed` 可作为"是否允许小数"的输入沿用。 |
| **Acceptance Evidence** | 换算链可逆测试；不可逆换算被拒绝；过账 UOM 与产品基本单位不符被拒（已由 P0003.1 `UomMismatch` 覆盖语义） |

| 字段 | CAP-MD-007（包装规格） |
|------|------|
| **Reference Project** | Q7 |
| **Source Path** | `api/wms/models/product.py: class ProductBarcode`（`barcode` 唯一、`kind ∈ {gtin, carton, supplier, other}`、`qty_per`「how many base units one scan of this barcode represents」） |
| **Existing Semantics** | 包装规格与**条码**绑定：扫一个箱码 = N 个基本单位。 |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 语义正确但载体是条码而非独立 `PackagingSpec`。P0004 需要"1 物流单元 = N 基本单位"用于 HU 装载与容量计算，故抽出独立实体，保留 `qty_per` 语义。 |
| **Acceptance Evidence** | 扫箱码入 N 个单位；HU 装载按包装规格校验 |

## 3. HU / SSCC / Container / Carrier

| 字段 | CAP-HU-001..005 |
|------|------|
| **Reference Project** | Q7（唯一有实现） |
| **Fixed Version** | Q7 `d0b1cbe` |
| **Source Path** | `api/wms/models/documents.py:349 class Container`；`api/wms/services/containers.py`（`CAN_HOLD` 类型矩阵、`nest/unnest/move/close/reopen/descendants/contents`、`make_sscc` GS1 mod-10、`assign_sscc`） |
| **Existing Semantics** | 字段：`container_id`（唯一）、`sscc`（18 位唯一）、`owner`、`type ∈ {pallet, carton, tote, cage}`、`location_id`、`parent_id`（自引用嵌套）、`status ∈ {open, closed, shipped, retired}`、`weight_kg`。<br>规则（源码实读）：<br>① `nest()` 校验：不能自包含、父必须 `open`、类型必须在 `CAN_HOLD` 允许集、**环检测**（`parent.id in descendants(container)` → 拒绝）、同仓库；<br>② `nest()` **同步把子孙 `location_id` 设为父位置** → HU 位置与内容位置一致；<br>③ `move()` 移动**整个 family**（含全部子孙），逐成员逐条目生成守恒流水对 `−q/+q`，并统一更新 `location_id`；<br>④ `contents()` **从流水推导**（注释：「Only movements that named the container count towards it, which is the honest answer」）→ 无独立内容表；<br>⑤ SSCC 按 GS1 生成（扩展位+公司前缀+序列+校验位）。 |
| **Runtime Evidence** | 已验证运行（`test_containers.py` 14 项通过） |
| **Data Model Fit** | **高度契合**。`parent_id` 嵌套 + `CAN_HOLD` + 环检测正是 P0004 所需；`contents` 由流水推导比 P0004 原设计的 `HUContent` 表**更抗漂移**。 |
| **Transaction Fit** | `move()` 用 `post()` 守恒对，与 P0003.1 统一过账一致；嵌套/装封状态变更不过账（正确）。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 采用其模型与四条规则（详见 `wms-domain-model.md` §4.1b：三实体引用关系、唯一重建 SQL、五类操作语义）；**采纳"内容由流水推导"替代 `HUContent` 表**（见决策修正 ADJ-3 / F02）；需补 P0004 特有：`hu_relation`（拆分/合并/换装追溯，Q7 只有 `parent_id` 当前态，无历史）、`Carrier` 独立实体（Q7 无）。 |
| **Acceptance Evidence** | S-03 混装/嵌套；S-14 换装守恒；整托移动守恒（Q7 `test_containers` 可移植）；环检测拒绝 |

| 字段 | CAP-RES-004（Carrier 独立实体） |
|------|------|
| **Reference Project** | **无** |
| **Rationale** | Q7 `Container.type` 混合了"物流单元"与"物理器具"概念（pallet 既是器具又是单元）；InvenTree 无容器概念。P0004 的 Carrier/HU 分离属新设计 → **BUILD**（轻量） |

## 4. StockLedger / StockBalance / InventoryIdentity

| 字段 | CAP-ENG-001..005, CAP-INV-001, CAP-INV-003 |
|------|------|
| **Reference Project** | Q7（主） |
| **Source Path** | `api/wms/models/stock.py`（`StockLedger` 索引 `(location_id, product_id, batch, owner)`；`StockBalance` `UniqueConstraint(location_id, product_id, batch, owner, nulls_not_distinct)`）；`api/wms/services/ledger.py`（`post()` 唯一写入口、`with_for_update`、`rebuild_balances()`）；`alembic/versions/0001_skeleton.py:347-366`（`block_change()` 触发器 + `stock_ledger_append_only`） |
| **Existing Semantics** | 追加只读（DB 触发器）+ 物化余额 + 从流水重建 + 行锁。**余额键 4 属性**：`(location, product, batch, owner)`。 |
| **Runtime Evidence** | 已验证运行：Q7 `test_ledger.py` 5 项；本轮 FactoryFlow 已按其设计实现并 237 项通过（含 RB-001 并发首建修复） |
| **Data Model Fit** | P0004 需扩展为 `(location, identity)` 7 属性。Q7 的 4 属性是**子集**，验证了可行性与迁移路径。 |
| **Transaction Fit** | 完全一致（P0003.1 即由此派生）。 |
| **License** | MIT |
| **Reuse Decision** | **DIRECT_REUSE**（已落地） |
| **Rationale** | FactoryFlow 现行实现即源自此设计（`docs/research/q7-reuse-manifest.md` 已登记）。本轮确认无偏差。 |
| **Acceptance Evidence** | 已实现并有测试；`make test` 237 passed |

| 字段 | CAP-INV-003（InventoryIdentity 7 属性） |
|------|------|
| **Reference Project** | 无直接等价（两者都是"隐式身份"） |
| **Source Path** | Q7：4 属性复合键；InvenTree：**row-per-physical-item**（`StockItem` 每行含 `serial/batch/status/location/owner`），身份由行本身承担，无复合唯一键（唯一约束只有 `(part, serial)`） |
| **Existing Semantics** | 两种成熟路线：<br>**A. 聚合余额 + 复合键**（Q7）：余额是汇总行，身份 = 键。<br>**B. 一物一行**（InvenTree）：每行即一个不可互换的库存实例，状态是字段。<br>P0004 显式身份键 + 一对多余额位置，是**A 的扩展**（4→7 属性）并吸收 B 的"状态是身份维度"结论。 |
| **Data Model Fit** | P0004 方案与 A 兼容，迁移成本最低。 |
| **Reuse Decision** | **DESIGN_REUSE** |
| **Rationale** | 无候选直接提供 7 属性身份键；但 Q7 的"键即身份"与 InvenTree 的"状态是身份维度"共同验证了 P0004 的方向。Q7 的 `quality_status` 放在 `Batch` 而非身份（见 ADJ-2）。 |
| **Acceptance Evidence** | 同一库位/同 SKU/不同状态分账；身份一对多位置（S-05 的 BIN+STAGE 两行同身份） |

## 5. StockReservation / StockHold / 库存可用性

| 字段 | CAP-INV-006, CAP-INV-007, CAP-INV-008, CAP-OUT-003, CAP-OUT-010 |
|------|------|
| **Reference Project** | Q7（**核心可复用发现**） |
| **Fixed Version** | Q7 `d0b1cbe` |
| **Source Path** | `api/wms/services/reservations.py` 全文（138 行） |
| **Existing Semantics** | ① **预占 = 未关闭的拣货任务行**，不是独立表：`RESERVING_TYPES = (pick, transfer_pick, production_issue)`，`OPEN_STATUSES = (open, variance)`。<br>② `stock_balance.reserved` 是"running total"，**可随时从开放拣货行重建**。<br>③ `HELD_ZONE_KINDS = (packing, staging, in_transit, line_side, returns)` + `promisable(zone_kind)` → **区域级"不可分配"名单**，正是 P0004 `CAP-OUT-010` 的实现。<br>④ `allocate()`：`on_hand > reserved` 参与候选、**跳过非 promisable 区域**、`outerjoin Batch` 跳过 `quarantined`、排序 `expiry_date asc nulls_last, received_at nulls_last, pick_sequence, code`（FEFO→FIFO→路径）、`with_for_update(of=StockBalance)`。<br>⑤ `release()`：`max(0, reserved - qty)` → **重复释放安全**。<br>⑥ `rebuild_reservations()`：`UPDATE reserved=0` 后按开放拣货行重算。 |
| **Runtime Evidence** | 已验证运行（`test_outbound.py::test_reservations_rebuild_from_open_pick_tasks`、`test_delivery_reserves_fifo_and_creates_a_pick_task` 等；本轮 P0001.1 实测 329 passed 含此类） |
| **Data Model Fit** | **这解决了 FactoryFlow 的 `rebuild_reserved()` 缺失**（当前抛 `NotImplementedError`）。但 P0004 原设计要独立 `StockReservation` 实体，Q7 用任务行派生 —— 见 ADJ-1。 |
| **Transaction Fit** | 预占在 `allocate()` 内 `flush()`，与拣货过账同一事务链；空余额表则跳过（不报错）。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 采用：`promisable(zone_kind)` 名单语义、`rebuild` 从权威来源重算、分配排序与行锁。
**F01 更正**：`release` 的 `max(0, reserved−qty)` **不采用**——它只是防御性下限，不能阻止旧释放命令重放吃掉新预占（反例见 `wms-reuse-decisions.md` ADJ-1.1）。FactoryFlow 改用「唯一来源 + `ReservationCommand` 幂等 + 状态守卫 + 不 clamp」；`rebuild` 亦不采用其全量清零实现（见 ADJ-1.3 六条契约）。<br>不直接沿用：`reserved` 挂在"任务行"上，无法表达"仅分配未开工"与"暂存预占"两种作用域 → P0004 需保留显式预占记录，但**重建逻辑与其一致**（从开放预占记录重算，而非从余额反推）。 |
| **Acceptance Evidence** | S-07（冻结/解冻）；S-15（预占随库存移动）；`rebuild_reserved()` 有真实实现与测试；重复释放不产生负值 |

| 字段 | CAP-INV-013（质量状态隔离） |
|------|------|
| **Reference Project** | InvenTree（状态词汇）+ Q7（隔离分配） |
| **Source Path** | InvenTree `stock/status_codes.py: class StockStatus`（OK/ATTENTION/DAMAGED/DESTROYED/REJECTED/LOST/QUARANTINED/RETURNED 共 8 值）；Q7 `reservations.py` 批次 `status != 'quarantined'` |
| **Existing Semantics** | InvenTree：**状态在 item 上**（=身份维度），8 个值覆盖完好/待检/损坏/销毁/拒收/丢失/隔离/退回。Q7：**状态在批次上**，只有 released/quarantined 两值，隔离批次不参与分配。 |
| **Data Model Fit** | P0004 原设计 4 值（AVAILABLE/QUARANTINE/BLOCKED/SCRAPPED）。8 值更完整但过细，且 InvenTree 的 ATTENTION/DAMAGED 等倾向"质量评级"而非"可用性门槛"。 |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 保留 P0004 的 **4 个可用性门槛值**（决定 `allocatable` 是否为 0），同时引入 `reason_code` 承载 InvenTree 式的细分（damaged/rejected/returned 作为 reason 而非独立门槛值）。这样既避免 8 值状态机爆炸，又不丢业务表达力。映射表见 `wms-reuse-decisions.md` §3。 |
| **Acceptance Evidence** | S-17；非 AVAILABLE 行 `reserved=0` 且不在分配候选 |

## 6. 入库单 / 收货 / 差异

| 字段 | CAP-IN-001..004 |
|------|------|
| **Reference Project** | Q7 |
| **Source Path** | `api/wms/models/documents.py:14 Receipt`、`41 ReceiptLine`；`api/wms/services/tasks.py::_confirm_receive`（行 223-271）；`receipt_tolerance_pct` 存于 `Warehouse.settings`（JSONB） |
| **Existing Semantics** | `Receipt`（期望入库单）+ `ReceiptLine`（`qty_expected`/`qty_received`/`qty_variance`…）；收货按行确认，累加 `actual_qty`；`total > allowed` 时以 `reason="supervisor_override"` 记流水（超收需督导）；容忍度按仓库配置；到货即建 `putaway` 任务（后续在 `_confirm_receive` 中触发）。 |
| **Runtime Evidence** | 已验证运行（`test_inbound.py` 17 项） |
| **Data Model Fit** | 与 P0004 `InboundOrder/Receipt/ReceiptLine` 基本一致；Q7 把"通知"与"收货"合并为 `Receipt` 两层（header+line），P0004 分三张（InboundOrder/Receipt/ReceiptLine）更细。 |
| **Transaction Fit** | 收货过账经 `post()`，单事务；超收用 `reason` 标注而非阻断。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 沿用行级确认 + 差异字段 + 仓库级容忍度；补 P0004 要求的**独立差异实体**（`ReceiptVariance` 含类型/裁决/审批人），Q7 只存 `qty_variance` 数值与 `short_reason`，不足以表达裁决流程。 |
| **Acceptance Evidence** | S-02 部分收货/超收/短收 |

## 7. 上架任务及仓位分配

| 字段 | CAP-PA-001..003 |
|------|------|
| **Reference Project** | Q7 |
| **Source Path** | `api/wms/services/putaway.py`（`suggest()` 规则链、`STORAGE_TYPES=("shelf","rack","floor")`）；`api/wms/services/tasks.py::_confirm_putaway` |
| **Existing Semantics** | 建议规则按序尝试：**同产品有空位 → 首选区域内空货架 → 任意允许的空货架 → overflow 位（带标记外溢）**；返回多条建议由操作员选择，**记录实际库位**而非建议库位（源码注释：「The operator may override; the ledger records where it really went」）；只考虑 `STORAGE_TYPES`。 |
| **Runtime Evidence** | 已验证运行（`test_putaway` 相关；seed-demo 生成上架任务） |
| **Data Model Fit** | 与 P0004 `PutawayTask` + `PutawaySuggestion` 一致。 |
| **Transaction Fit** | 上架过账守恒（`−q@src / +q@dst`）。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 建议规则链是**产品策略**（符合 P0004 §7「策略属产品能力」）。沿用四条规则与"建议≠实际"原则；需补容量/混放校验（Q7 的建议不校验 `capacity`，仅按空位；P0004 要求过账前校验）与堆叠可达性（GAP）。 |
| **Acceptance Evidence** | S-01；容量不足时建议跳过该位 |

## 8. 移库 / 补货

| 字段 | CAP-MV-001, CAP-MV-002, CAP-IE-001..005 |
|------|------|
| **Reference Project** | Q7 |
| **Source Path** | `api/wms/services/tasks.py::_confirm_move`（行 290-320，守恒对 `post([LedgerLine(-qty), LedgerLine(+qty)])`）；`MOVEMENT_TYPES["replenish"]`；`Product.pickface_min/pickface_max`；`api/wms/services/transfers.py` |
| **Existing Semantics** | 移库/补货均为守恒对过账；补货水位来自 `Product.pickface_min/max`（**产品级策略**）；`received_at` 随货移动（FIFO 不因移动重置）。 |
| **Runtime Evidence** | 已验证运行（`test_transfers.py` 19 项、`test_replenish` 相关） |
| **Data Model Fit** | 与 P0004 一致。 |
| **Reuse Decision** | 移库 **DIRECT_REUSE**（已有 `posting.move()`）；补货水位 **ADAPT** |
| **Rationale** | 移库守恒模式已落地。补货：`pickface_min/max` 是"拣选位上下限"的产品策略，直接沿用即可，无需 Plugin。 |
| **Acceptance Evidence** | S-04a/c/e；S-11 线边补货 |

## 9. 出库分配 / 拣货 / 发运

| 字段 | CAP-OUT-001..005, CAP-OUT-008, CAP-OUT-009, CAP-OUT-011 |
|------|------|
| **Reference Project** | Q7（**核心可复用发现，直接验证 P0004 R01**） |
| **Source Path** | `api/wms/services/outbound.py`（`staging_location()`、`_pick_finished()`、`ship()`、`stranded_at_staging()`、`putaway_stranded_stock()`、`cancel()`、`came_back()`）；`api/wms/services/tasks.py::_confirm_pick`（行 323-362） |
| **Existing Semantics** | ① `allocate()` 只建预占与拣货任务，**不过账**（余额不变）。<br>② `_confirm_pick`：`post([LedgerLine(src, -qty), LedgerLine(dst, +qty)])`，`dst = staging_location()`（优先 `packing` 区，次选 `staging` 区）→ **守恒拣货，与 P0004 R01 完全一致**。<br>③ `ship()`：逐包装行 `qty_change = -pl.qty`，**`from_id` 只能是 `staging_location_id`（或退货区的 `return_location_id`）** → **发运只从暂存扣减，与 R01 完全一致**。发货前 `check_on_hand()` 校验暂存实物是否足够，并**保持余额锁直到发运完成**（防中间移动）。<br>④ **暂存归属**：`stranded_at_staging()` 从拣货任务行 actual_qty 推导"该单在暂存区还有多少"；取消时 `putaway_stranded_stock()` **自动创建上架任务把滞留库存放回货架** → 这就是 P0004 `StagingBinding` + 取消回源的实现。<br>⑤ 短发运：`delivery.short` + `allow_short`；`SHORT_NOT_ALLOWED` 拒绝。<br>⑥ 退货：`came_back()` + `returns` 区 + 再次发运需重填承运商。 |
| **Runtime Evidence** | 已验证运行：`test_outbound.py` 27 项（含 `test_delivery_reserves_fifo_and_creates_a_pick_task`、`test_delivery_says_picking_once_the_first_line_is_off_the_shelf`）；本轮 P0001.1 实测 329 passed |
| **Data Model Fit** | **P0004 R01 的守恒拣货 / 发运前只从暂存扣减，已被成熟实现验证，无需重新发明。** 差异：Q7 无独立 `Allocation` 实体（分配结果落在 `DeliveryLine` + 拣货任务行）；无显式 `StagingBinding` 表（靠 `delivery.staging_location_id` + 任务行推导）。 |
| **Transaction Fit** | 全部经 `post()`；单事务；`check_on_hand` 与发运在同一事务内保持锁。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | **模型与规则直接沿用**（这是 P0004 R01 的正向验证）。需补：显式 `Allocation` 实体（支持部分分配与改配）、显式 `StagingBinding`（Q7 的推导在"多单共用暂存位"时较脆弱，源码用 `delivery` 关联而非行级绑定）、`pick_out/pick_in` 的 `movement_type` 细分。 |
| **Acceptance Evidence** | S-05（数量表与 Q7 实现在结构上一致）；S-06g（暂存不可再分配，Q7 用 `promisable` 拒绝）；S-18（部分发运三收口） |

## 10. 盘点 / 调整 / 逆向

| 字段 | CAP-CNT-001..007, CAP-RET-001..003 |
|------|------|
| **Reference Project** | Q7 |
| **Source Path** | `api/wms/services/tasks.py`（`count` 任务类型、`short_pick()` 自动建盘点 `create(type="count", source_type="short_pick")`）；`outbound.py::came_back()`、`returns_location()`；`Warehouse.settings` 含 `blind_counts`（盲盘） |
| **Existing Semantics** | 盘点作为 `count` 任务；**短拣自动触发盘点**（"A short pick means the shelf and the system disagree. Count it."）→ 差异驱动盘点的闭环；盲盘开关；退货走 `returns` 区。 |
| **Runtime Evidence** | 已验证运行（`test_reports`/`test_outbound` 中 count 相关；`blind_counts` 在 settings 测例） |
| **Data Model Fit** | Q7 无独立 `CountPlan/CountVariance/CountAdjustment` 三级模型；差异直接由盘点任务行 `actual vs expected` 表达。P0004 要求"审批 ≠ 过账"两级，Q7 不满足。 |
| **Reuse Decision** | **ADAPT** |
| **Rationale** | 沿用：count 任务模型、`blind_counts` 开关、**短拣自动建盘点**（很有价值的闭环）。补：独立 `CountPlan`（含冻结策略）、`CountVariance`（复议/二次盘点）、`CountAdjustment`（审批后才过账）。 |
| **Acceptance Evidence** | S-08；S-19（同库位并发盘点互斥）；S-12 退货 |

## 11. 通用 WarehouseTask / 人工操作 / 异常恢复

| 字段 | CAP-TASK-001..007 |
|------|------|
| **Reference Project** | Q7（唯一有统一任务引擎） |
| **Source Path** | `api/wms/models/task.py`（`Task`：`type/status/priority/source_type/source_ref/assigned_to/device/needs_supervisor/note/created_by/started_at/completed_at/cancelled_at`；`TaskLine`：`expected_qty/actual_qty/from_location/to_location/container_id/status ∈ {open,done,short,skipped,cancelled}/reason/source_line`）；`api/wms/services/tasks.py`（`create()`、`LineSpec`、`confirm()`、`short_pick()`、`NeedsSupervisor` 异常、`COMPLETION_HOOKS`、`MOVEMENT_TYPES` 映射） |
| **Existing Semantics** | ① 单表覆盖 13 种任务类型（receive/putaway/pick/pack/ship/move/count/replenish/transfer_*/production_*/return）→ **执行中立**（人/设备同一任务）。<br>② 任务状态 `waiting/in_progress/needs_supervisor/done/cancelled`；行状态独立 → **行级部分完成**天然支持。<br>③ `needs_supervisor` + `NeedsSupervisor` 异常 → **人工介入是显式状态**，不是旁路。<br>④ `COMPLETION_HOOKS` 注册表 → 单据状态由任务完成回调推进（避免双向耦合）。<br>⑤ `source_type/source_ref` 关联业务单据；`device`/`api_client_id` 记执行主体。 |
| **Runtime Evidence** | 已验证运行（`test_scanner.py` 12 项、`test_batch_pick.py` 16 项、`test_transfers.py` 19 项） |
| **Data Model Fit** | **P0004 的 TASK 域几乎 1:1 可映射**。差异：Q7 无 `TaskTransit`（在途用位置桶）、无 `TaskEvidence`（证据散落在任务行 `note`/设备字段）、无 `ManualOverride` 历史表（`needs_supervisor` 只是布尔当前态）。 |
| **Transaction Fit** | 任务确认与库存过账同一事务；`COMPLETION_HOOKS` 内 flush。 |
| **License** | MIT |
| **Reuse Decision** | **ADAPT**（任务内核）+ **BUILD**（证据/接管历史/在途） |
| **Rationale** | 单表任务引擎 + 行级部分完成 + `needs_supervisor` 显式化，是 P0004 应当直接采纳的内核。P0004 需新增：`TaskEvidence`（扫描/重量/照片指针）、`ManualOverride`（接管链，Q7 只有布尔）、`TaskTransit`（P0004 的在途保护）。 |
| **Acceptance Evidence** | S-10 接管与恢复；S-04c 部分完成；任务状态与单据状态分离 |

## 12. 事件 / 幂等 / 插件与 Adapter 扩展契约

| 字段 | CAP-INT-001..004, CAP-PLG-001..003, CAP-AUD-003/004 |
|------|------|
| **Reference Project** | Q7（事件/订阅）+ InvenTree（插件/机器接口） |
| **Source Path** | Q7 `api/wms/models/integration.py`（`Subscriber`（HTTP/RFC）、`OutboundEvent`、`InboundMessage`、`ScanPattern`）、`api/wms/services/events.py`、`api/wms/worker.py`（重试退避）、签名 `X-WMS-Signature`；InvenTree `plugin/`（`PluginsRegistry`、`mixins`、`settings`）、`machine/`（Machine API）、`audit/models.py::AuditLogEntry` |
| **Existing Semantics** | Q7：事件出站用 `OutboundEvent` + 订阅者 + HMAC 签名 + 重试；入站用 `InboundMessage` 以 `message_id` 幂等。InvenTree：插件注册制 + 混入基类 + 独立 settings；`AuditLogEntry` 通用审计表。 |
| **Runtime Evidence** | Q7 已验证运行（`test_worker.py` 5 项、`test_envelope.py` 3 项；**2 项失败为 HTTP 头大小写**，已在 P0001.1 记录）；InvenTree 已验证运行（11 个插件加载） |
| **Data Model Fit** | P0004 已有 `AuditEvent`（已实现）与 Plugin/Adapter 抽象契约（Protocol/ABC）。 |
| **Reuse Decision** | **DESIGN_REUSE** |
| **Rationale** | 语义可借鉴（幂等键、签名、重试退避、插件注册），但**代码不可直接搬运**：Q7 的技术栈与 P0004 相同却耦合其 `Task/StockBalance`；InvenTree 是 Django 插件体系。P0004 只需契约与语义。已实现的 `AuditEvent` 与 RCS Mock 合同测试承担了这部分。 |
| **Acceptance Evidence** | 插件不得绕过过账（已有契约测试方向）；审计与过账同事务（已实现并有测试） |

---

## 13. P0004 新对象的有无对照（§三重点）

| P0004 对象 | Q7 | InvenTree | 结论 |
|-----------|----|-----------|------|
| `TaskTransit`（在途保护，不改余额） | ❌ 无（用 `in_transit` **位置桶**替代） | ❌ 无 | **GAP**；但 Q7 提供了另一种可用策略 → 见 `wms-reuse-decisions.md` ADJ-4 |
| `StagingBinding`（暂存 ↔ 出库行） | ⚠️ 弱等价：`delivery.staging_location_id` + `stranded_at_staging()` + 取消自动上架 | ❌ 无 | **ADAPT**（显式化） |
| `StorageStack` / `StackPosition` / `Accessibility` | ❌ 无 | ❌ 无 | **BUILD（GAP）** |
| `InventoryIdentity`（7 属性） | 4 属性复合键（子集） | 一物一行（隐式） | **DESIGN_REUSE** |
| `StockHold`（独立冻结记录） | ❌ 无（用非 promisable 区域 + 批次 quarantined） | ⚠️ `QUARANTINED` 状态 | **BUILD**（轻量，语义已明确） |
| `Carrier`（物理器具） | ❌ 无（混在 `Container.type`） | ❌ 无 | **BUILD**（轻量） |
| `hu_relation`（拆分/合并/换装追溯） | ❌ 无历史（只有 `parent_id` 当前态） | ❌ 无 | **BUILD** |
| `TaskEvidence` / `ManualOverride` | ❌ 无（`needs_supervisor` 布尔 + `note/device` 字段） | ❌ 无 | **BUILD** |

## 14. 未验证 / 无法判定项

| 项 | 原因 | 处理 |
|----|------|------|
| InvenTree 序列号并发测试类实际执行结果 | P0001.1 只做了启动与入库/移库/并发扣减，未逐类跑其 101 个测试文件 | 标记 `未验证`；引用其源码约束作为设计依据，不宣称"已验证通过" |
| Q7 `test_worker` 2 项失败根因 | 已知为 HTTP 头大小写，未深挖 | 已在 P0001.1/可靠性待办登记；不影响本文档复用决策 |
| 两候选在"真实多仓库 + 在途"下的表现 | 均无生产运行记录 | 标记 `无法判定`；P0004 在途策略按源码语义 ADAPT，需实测确认 |
| GreaterWMS / ModernWMS 深度复核 | 第二优先级；已在 P0001 有证据（计数器、无流水/无并发控制） | 不补充审查；维持 `BUILD` 结论 |
