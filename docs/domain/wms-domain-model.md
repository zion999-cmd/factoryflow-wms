# 标准 WMS 领域模型

> 状态：**DESIGNED**（P0004 设计阶段，未经实施）。本文件给出实体、聚合边界、关系、
> 约束与关键建模论证，**不代表已实现**。
> 现有实现事实见 §0；候选 Decision 见 §9（**未获批，不得视为 ACTIVE**）。

## 0. As-Is 事实（实测，2026-11-29）

| 项 | 现状 | 状态 |
|----|------|------|
| 表 | `warehouse`, `location`, `product`, `posting_command`, `stock_ledger`, `stock_balance`, `audit_event` | IMPLEMENTED |
| 库位 | `location.warehouse_id + code + name + kind(String)` —— **扁平，无库区、无层级、无容量** | PARTIAL |
| 物料 | `product(sku, name, uom String, batch_tracked)` —— **无 Uom 实体/换算、无包装规格、无序列号规则** | PARTIAL |
| 批次 | `batch String` 直接放在 ledger/balance 上 —— **无 Lot 实体，无有效期、无质量属性** | PARTIAL |
| 库存身份 | `stock_balance` 唯一键 `(location_id, product_id, batch)` | PARTIAL（见 §A） |
| 货主 | **不存在** | NOT_IMPLEMENTED |
| 序列号 | **不存在** | NOT_IMPLEMENTED |
| HU / 载具 | **不存在** | NOT_IMPLEMENTED |
| 预占 | `stock_balance.reserved` 列存在，但 `rebuild_reserved()` 抛 `NotImplementedError`，无任何写入路径 | **NOT_IMPLEMENTED**（不得视为已完成） |
| 冻结 | **不存在** | NOT_IMPLEMENTED |
| 单据（入库/出库/盘点/移库单） | **不存在** | NOT_IMPLEMENTED |
| 任务模型 | **不存在**（`stock_ledger.movement_type` 含 `pick`/`move` 等字符串枚举，仅为流水分类，**不是拣货业务实现**） | NOT_IMPLEMENTED |
| 过账 | `posting.post()` / `move()` + `PostingCommand` 幂等 + 守恒校验 + 确定性锁序 | IMPLEMENTED |
| 审计 | `audit_event` 追加只读 + 同事务 `record_audit()` | IMPLEMENTED |
| 可观测/错误/配置/健康 | 见 `docs/architecture/observability.md`、`error-handling.md` | IMPLEMENTED |

## 1. 聚合边界总览

聚合根加粗。跨聚合只能引用 ID，不可跨聚合直接改字段。

```text
[Master Data]
  **Warehouse** ─┬─ **Zone** ─── **Location** (LocationType, Capacity)
                 └─ Station / WorkArea
  **Owner**
  **Product** ─── UomConversion / PackagingSpec / TrackingPolicy(batch,serial)
  **Lot** (batch 的业务实体化)          **Serial**

[Resource & Container]
  **HandlingUnit** ─── (内容由 stock_ledger.container_id 聚合，ADJ-3)
        │                 **hu_relation**（拆分/合并/换装/装卸 历史，只追加）
        │
        └── parent_hu_id (容器嵌套：箱⊂托)
  **Carrier** (物理器具，可跨 HU 复用)
  **StorageStack** ── StackPosition ── (occupied_by_hu_id)
        └─ Accessibility: DIRECT/BLOCKED_BY_ABOVE/BLOCKED_BY_FRONT/SHUTTLE_REQUIRED
           （物理堆叠：托叠托，与 HU 嵌套完全不同）

[Inventory]  ← Core，唯一事实源
  **InventoryIdentity** ─── StockBalance (一对多：同一身份可在多个库位)
  **StockLedger**  (append-only)
  **PostingCommand** (幂等)
  **StockHold**   **ReservationGroup** ── **ReservationAllocation**(来源预占 / 暂存预占)
  **StagingBinding** (暂存库存 ↔ 出库行，强制归属)
  **TaskTransit** (在途记录，不改余额)

[Documents]
  **InboundOrder** ── InboundLine
  **Receipt** ── ReceiptLine ── ReceiptVariance
  **PutawayOrder** ── PutawayLine
  **TransferOrder** ── TransferLine
  **OutboundOrder** ── OutboundLine ── **outbound_allocation** ── ReservationGroup
  **Shipment** ── PackingUnit
  **CountPlan** ── CountTask ── CountResult ── CountVariance ── **CountAdjustment**
  **ReturnOrder** ── ReturnReceipt

[Execution]
  **WarehouseTask** ── TaskLine ── TaskAssignment / TaskExecution / TaskEvidence
        │                                    └── TaskIncident / ManualOverride
        └── (可选) transport_request_id → 运输执行（RCS，经 Adapter）

[Audit]
  **AuditEvent**   **BusinessEvent**
```

## 2. 聚合根、实体、值对象

| 名称 | 类型 | 聚合根 | 说明 |
|------|------|--------|------|
| Warehouse | 实体 | ✅ | 仓库 |
| Zone | 实体 | ✅ | 库区；Location 的父级 |
| Location | 实体 | ✅ | 库位；引用 Zone/Type，携带容量 |
| LocationType | 值对象 | — | 存储位/拣选位/收货位/发货位/暂存/线边/不良/冻结 |
| Capacity | 值对象 | — | 体积、重量、托盘数、层数上限 |
| Owner | 实体 | ✅ | 货主（第三方仓储必需） |
| Product | 实体 | ✅ | 物料 |
| Uom / UomConversion | 值对象 | — | 单位与换算链 |
| PackagingSpec | 值对象 | — | 1 个物流单元含多少基本单位 |
| TrackingPolicy | 值对象 | — | 是否批次/序列号管控 |
| Lot | 实体 | ✅ | 批次（含有效期、质量属性） |
| Serial | 实体 | ✅ | 序列号（唯一，可追溯） |
| HandlingUnit | 实体 | ✅ | 物流单元（容器，可嵌套）；**内容由流水推导，无独立内容表**（ADJ-3） |
| Carrier | 实体 | ✅ | 物理器具（可复用，可跨 HU） |
| StorageStack / StackPosition | 实体 | ✅ | **物理堆叠**（托叠托），含 Accessibility |
| StagingBinding | 实体 | ✅ | 暂存库存 ↔ 出库行的强制归属 |
| TaskTransit | 实体 | ✅ | 在途记录（不改余额，派生 `protected_free`） |
| InventoryIdentity | 值对象（作为键）/实体（作为记录） | ✅ | 库存身份（见 §A） |
| StockBalance | 实体 | 从属 Inventory | 物化余额 |
| StockLedger | 实体（只追加） | ✅ | 流水，唯一库存事实源 |
| PostingCommand | 实体 | ✅ | 幂等记录 |
| StockHold | 实体 | ✅ | 冻结记录（原因/责任/期限） |
| ReservationGroup / ReservationAllocation | 实体 | ✅ | 预占组 + 组内分配（两层，D0007 口径） |
| InboundOrder / Receipt / ReceiptVariance | 实体 | ✅ | 入库需求 / 收货事实 / 差异（P0004.2-A 已实施，见 §6.6） |
| PutawayOrder | 实体 | ⏳ | 上架需求（A 以 `putaway_demand` 承载待上架，B 建任务） |
| TransferOrder / TransferLine / TaskTransit | 实体 | ✅ | 移库需求 / 行 / 在途保护（P0004.2-C） |
| OutboundOrder / `outbound_allocation` / Shipment | 实体 | ⏳ | 出库需求 / 分配 / 发运（D 包） |
| CountPlan / CountAdjustment | 实体 | ✅ | 盘点计划 / 调整 |
| ReturnOrder | 实体 | ✅ | 退货 |
| WarehouseTask / TaskLine / TaskExecution / TaskEvidence | 实体 | ✅ | 作业任务（执行中立，P0004.2-B 已实施） |
| TaskEvidence | 值对象 | — | 扫描/重量/照片指针（证据，非业务事实） |
| AuditEvent | 实体（只追加） | ✅ | 审计 |
| BusinessEvent | 实体（只追加） | ✅ | 领域事件（供 Plugin/Adapter 订阅） |

## 3. A. 库存身份（R02 收口）

### 3.1 现有 `(location_id, product_id, batch)` 为什么不足

`stock_balance` 当前唯一键为 `(location_id, product_id, batch)`。它隐含四条**未经验证的假设**：

1. **假设只有一种货主** → 第三方仓储无法表达同一库位同一 SKU 的两个货主库存。
2. **假设质量状态不需要区分** → 待检/冻结/不良会被合并进同一余额，`allocatable` 无法安全计算。
3. **假设 HU 归属无关紧要** → 无法回答「这个托盘上有哪些库存」，整托出库/混装校验/HU 级追溯失效。
4. **假设序列号库存可被聚合** → 序列号管控物料按数量聚合后，出库无法确认发出的是哪一台。

### 3.2 身份键的定义

> **库位不是身份。** 库位是「这条库存在哪」的位置属性；移库是同一身份换位置，
> 而不是销毁旧身份、创建新身份。

`InventoryIdentity` 的身份键（**创建后不可变**，见 §3.3）：

| 属性 | 可为空 | 角色 |
|------|--------|------|
| `owner_id` | 否 | 货主（默认 `DEFAULT`） |
| `product_id` | 否 | SKU |
| `uom` | 否 | 基本单位（换算在业务入口完成） |
| `lot_id` | 是 | 批次；空 = 非批次管控 |
| `serial_id` | 是 | 序列号；空 = 非序列号管控 |
| `quality_status` | 否 | 4 个**可用性门槛**值：`AVAILABLE` / `QUARANTINE` / `BLOCKED` / `SCRAPPED`；细分语义（damaged / rejected / returned / lost）由 `reason_code` 承载（ADJ-2） |
| `hu_id` | 是 | 所属 HU；空 = 散货（无容器） |

**唯一约束**：

```sql
UNIQUE (owner_id, product_id, uom, lot_id, serial_id, quality_status, hu_id)
    -- NULLS NOT DISTINCT：NULL 是具体键值，不是一个通配符
```

**序列号强制约束**（数据库 CHECK + 服务校验）：

```sql
-- serial_id IS NOT NULL 时，余额恒为 1，过账量恒为 ±1
CHECK (serial_id IS NULL OR (qty = 1 AND qty_change IN (-1, 1)))
```

### 3.3 身份属性为什么"不可变"、如何变化

**身份键属性全部不可变**。任何变化（质量状态、HU 归属、散货合并）都不是
`UPDATE identity SET ...`，而是**身份转换过账**：

> **统一机制（唯一规则）**：身份转换 = 同一库位内一对守恒流水
> `-q @I_old` / `+q @I_new`（同一 `PostingCommand`），并写出溯源关系记录。
> 因此 `sum(ledger) == sum(balance)` 恒成立，且每次转换都有流水与审计可查。

| 转换 | 过账 | 关联记录 | 数量守恒 |
|------|------|----------|----------|
| 质量状态变更 `AVAILABLE → QUARANTINE` | `-q @(…,AVAILABLE,…)` / `+q @(…,QUARANTINE,…)`，同库位 | `quality_transition(reason, actor)` | ✅ |
| HU 换装 `huA → huB`（重打包） | `-q @(…,hu=huA)` / `+q @(…,hu=huB)`，同库位 | `hu_repack(from_hu, to_hu, task_ref)` | ✅ |
| 上托（散货 → HU） | `-q @(…,hu=NULL)` / `+q @(…,hu=huX)` | `hu_load(hu, items)` | ✅ |
| 下托（HU → 散货） | `-q @(…,hu=huX)` / `+q @(…,hu=NULL)` | `hu_unload(hu, reason)` | ✅ |
| 散货合并 `I1,I2 → I_t` | `-q1 @I1`, `-q2 @I2`, `+(q1+q2) @I_t` | `bulk_merge(sources, target)` | ✅ |
| 整托合并 `huA,huB → huC` | 同上，仅 `hu` 不同 | `hu_merge(sources, target)` | ✅ |
| 拆分（上者之逆） | 反向流水对/组 | `*_split` | ✅ |

**禁止的合并**（不同属性的库存在任何情况下都不得合并成同一身份）：

- 不同 `owner_id`（货主隔离，审计与结算要求）
- 不同 `product_id` / `uom`
- 不同 `lot_id`（批次追溯断裂）
- 不同 `quality_status`（待检品不得与可用品同账）
- 一个带 `serial_id` 一个不带（单件与散货语义不同）

**散货（bulk）与混装（mixed）的合并规则**：

| 目标容器 | 允许合并的条件 |
|----------|----------------|
| 散货库位（`LocationType=bulk`，且 `allow_bulk_merge=true`） | 六个身份属性（除 `hu_id` 同为 NULL）全部相同 |
| 混装 HU（`HUType.mixing_policy=MIXED`） | `owner/product/uom/lot/quality` 相同，`hu_id` 可不同（合并到目标 HU） |
| 单品 HU（`mixing_policy=SINGLE`） | 只允许同 `product/lot/quality` 且目标 HU 尚未装载其他 SKU |

### 3.4 身份与余额位置：一对多

**`InventoryIdentity` 是一个逻辑记录，可被多个库位的余额引用**：

```text
InventoryIdentity(I1)  = (DEFAULT, P-1, EA, L-1, NULL, AVAILABLE, NULL)
    ├── stock_balance(BIN-01, I1)  on_hand = 60     ← 在库
    └── stock_balance(STAGE-01, I1) on_hand = 40    ← 已拣至发运暂存区

唯一约束：UNIQUE (location_id, identity_id)
```

推论（必须由服务与对账共同保证）：

- 同一身份在不同库位的数量之和 = 该身份的**全仓账面量**。
- 同一身份不得在同一库位出现两行（否则重复计数）。
- 身份不因为"某库位清零"而删除；清零只让余额行变为 0（可清理，但需保留流水引用）。

### 3.5 三个键必须分开（避免巨型复合主键）

| 概念 | 定义 | 用途 | 示例 |
|------|------|------|------|
| **身份键** `identity_key` | 上表 7 个属性 | 语义唯一性、追溯、合并判定 | 「货主A 的 P-1 / 批次 L-1 / 待检 / 无 HU」 |
| **余额键** `balance_key` | `(location_id, identity_id)` | 物化余额、行锁粒度 | 「上述身份在 BIN-01 还有 60」 |
| **查询维度** | 任意组合过滤（仓库/库区/物料族/有效期/状态…） | 只读检索，**不进唯一约束** | 「本月到期的全部待检库存」 |

**禁止**把查询维度塞进复合主键：那会造成约束爆炸与语义混乱
（例如把「有效期」放进唯一键，同一批次会被有效期切碎，违背批次语义）。

### 3.6 与现状的迁移映射

```text
owner_id       := 'DEFAULT'          （新增；回填默认货主）
quality_status := 'AVAILABLE'        （新增；回填可用）
hu_id          := NULL               （新增；历史库存无 HU）
lot_id         := 由 batch 字符串创建/关联 Lot   （迁移步骤，非原地改列）
serial_id      := NULL               （新增；历史库存无序列号）
uom            := 沿用现有列
location_id    := 保留（成为余额键的一部分）
```

迁移执行要求（分步、可验证、可前滚）见
`docs/architecture/wms-implementation-roadmap.md` §2.2；**不得**一次性重建表并宣称"已迁移"。

## 4. B. HU、载具与物理堆叠（R05：三者分离）

### 4.1 三个概念必须分开

| 概念 | 含义 | 关系 |
|------|------|------|
| **HandlingUnit (HU)** | **物流单元**：有标签/SSCC、承载库存、参与追溯 | 库存的**容器归属**（在 `InventoryIdentity.hu_id` 中） |
| **Carrier** | **物理器具**：托盘本体、笼车、IBC、桶架，可跨 HU 生命周期复用 | HU 可（可选）绑定一个 Carrier |
| **StorageStack / StackPosition** | **物理堆叠**：托盘叠托盘、两层堆放 | 描述 HU 在库位中的**空间摆放**，与容器归属无关 |

> **修正（原设计错误）**：上一版把 S-11 的「两层堆叠」错误地表述成 **HU 嵌套**
> （即用「托盘装托盘」的容器关系表达堆叠）。这是错的，且会破坏追溯语义。
> - **HU 嵌套** = 容器包含关系（箱 ⊂ 托盘）。子 HU 在父 HU **内部**，随父 HU 一起移动。
> - **物理堆叠** = 垂直摆放关系（托盘 A 在下、托盘 B 在上）。两个 HU **互不包含**，
>   各自独立承载库存，只是空间上叠放，B 压着 A。
>
> 两者语义、过账、追溯完全不同，不得混用同一个模型。

### 4.1b HU 内容的权威来源与重建规则（F02）

**决定（保持）**：`StockLedger` 是库存事实源，**不新增 `HUContent` 权威表**。

#### 三个实体之间的引用关系

```text
StockLedger  ──(hu_id)──────────►  HandlingUnit        （这次移动属于哪个 HU）
     │                                 ▲
     ├──(identity_id)──► InventoryIdentity ──(hu_id)──┘  （这条库存的归属 HU）
     └──(location_id)──► Location                        （这条库存当前库位）
```

| 引用 | 方向 | 基数 | 约束 |
|------|------|------|------|
| `StockLedger.hu_id → HandlingUnit` | 流水指向 HU | 每行 0..1 | 必须存在；散货为 NULL |
| `InventoryIdentity.hu_id → HandlingUnit` | 身份归属 HU | 每个身份 0..1 | 是**身份键的一部分**（§3.2） |
| `StockLedger.identity_id → InventoryIdentity` | 流水指向身份 | 每行 1 | 必填 |
| `StockLedger.location_id → Location` | 位置 | 每行 1 | 必填 |

**一致性强制（F07 第 1 条，可执行 SQL）**：

```sql
-- ① 流水署名 HU 与身份归属 HU 必须一致（否则内容会算到错误的 HU 上）
SELECT l.id, l.hu_id AS ledger_hu, i.hu_id AS identity_hu
  FROM stock_ledger l
  JOIN inventory_identity i ON i.id = l.identity_id
 WHERE l.hu_id IS DISTINCT FROM i.hu_id;

-- ② HU 位置必须等于其内容的库位（否则整托位置与账不一致）
SELECT h.id, h.location_id AS hu_loc, b.location_id AS balance_loc
  FROM handling_unit h
  JOIN stock_balance b ON b.identity_id IN (
        SELECT id FROM inventory_identity WHERE hu_id = h.id)
 WHERE b.on_hand <> 0
   AND h.location_id IS DISTINCT FROM b.location_id;
```

任一查询返回行 ⇒ `DataIntegrityError` + 对账冻结相关 HU（`StockHold(scope=hu)`）。
两条检查都必须在**每次 HU 相关过账后**可重跑（幂等只读）。

#### 当前内容的唯一重建规则

```sql
-- 当前内容（F07 第 2 条：owner 隔离必须显式，不能只靠 hu_id 隐式推断）
SELECT l.identity_id,
       l.uom,
       SUM(l.qty_change)  AS qty,
       MIN(l.received_at) AS received_at
  FROM stock_ledger l
  JOIN inventory_identity i ON i.id = l.identity_id
 WHERE l.hu_id IN (:codes)            -- :codes = {hu} ∪ descendants(hu) 由应用层 BFS 展开
   AND l.owner_id  = :hu_owner        -- 显式 owner 隔离（与 HU 的 owner 一致）
   AND i.owner_id  = :hu_owner        -- 身份侧同 owner 双保险
   AND i.hu_id     = l.hu_id          -- 一致性约束（见上），防串号
 GROUP BY l.identity_id, l.uom
HAVING SUM(l.qty_change) <> 0         -- 已搬空/清零的条目不出现在内容里
 ORDER BY l.identity_id;
```

> **为什么 owner 隔离要写两遍**：`stock_ledger.owner_id` 是移动时的记账 owner，
> `inventory_identity.owner_id` 是身份归属 owner。二者在正确数据下相等，
> 但若历史数据或迁移出错导致不一致，只过滤一侧会把别家的货算进这个 HU。
> 双侧过滤 + 一致性检查（上面的 ①）把这种错误暴露出来，而不是悄悄算错。

要点（对照 Q7 `services/containers.py:contents()`）：

| 规则 | 说明 | Q7 对应 |
|------|------|---------|
| 以 `hu_id` 为过滤键 | 只有**在流水上署名该 HU** 的移动才计入（"the honest answer"） | ✅ 同（Q7 用 `container_id` 字符串） |
| `HAVING sum <> 0` | 已搬空/已清零的条目不出现，避免"内容 0 但仍在清单" | ✅ 同 |
| `MIN(received_at)` | FIFO 日期随货走，取最早收货日 | ✅ 同 |
| 嵌套展开用 BFS | `descendants()` 逐层广度展开，防环 | ✅ 同（Q7 BFS） |
| 按 owner 隔离 | 内容查询限定同一 owner | ✅ 同 |
| **无独立内容表** | 内容永远由流水推导，不存在第二份真相 | ✅ 同 |

**性能**：`stock_ledger` 上建 `(hu_id)` 索引（Q7 已有 `ix_stock_ledger_container`）。
当某 HU 流水行数过多时，可加**物化视图** `mv_hu_content`，但（F07 第 5 条）：
① **只能**是缓存，可随时 `REFRESH` 重建；② **不得**被业务写入（无 INSERT/UPDATE 权限）；
③ 与流水不一致时**以流水为准**，缓存不参与任何一致性判定；
④ 不存在 `hu_content` 表——**任何**权威内容表都是被禁止的（docs-check C22）。

#### 五类操作的内容与追溯语义

| 操作 | 余额/内容变化 | 流水 | 追溯记录 |
|------|---------------|------|----------|
| **整托搬运**（HU 从 A→B） | 该 HU **全部身份**的守恒对 `−q@A / +q@B`；内容数量不变；`HU.location_id = B`（子孙同步） | 每个身份 2 行，`hu_id` 相同 | 无需额外表（`HU.location_id` 即当前态） |
| **嵌套**（箱⊂托） | 不改变任何数量；`child.location_id := parent.location_id`；子内容仍挂在子 HU 上 | **无流水**（纯关系变更） | `hu_relation(load/nest)` |
| **拆分**（1 托 → 2 托） | 守恒转换：`−q@hu_old` / `+q@hu_new1` / `+q@hu_new2`（同库位） | 3 行起，`hu_id` 不同 | `hu_relation(split)` |
| **合并**（2 托 → 1 托） | 守恒转换反向 | 同上 | `hu_relation(merge)` |
| **换装 repack**（箱↔托） | 守恒转换：`−q@hu_old` / `+q@hu_new`（同库位） | 2 行 | `hu_relation(repack)` |
| **历史追溯** | 查"这批货曾经在哪些 HU 上" = 查流水的 `hu_id` 序列 + `hu_relation` 链 | — | 二者**只追加**，不可改写 |

#### 五类操作的"从流水重建"正确性（F07 第 4 条）

每个操作后，`contents(hu)` 必须能仅凭流水得出正确结果：

| 操作 | 重建后应得 | 验证方法（对账断言） |
|------|-----------|---------------------|
| 整托搬运 A→B | 内容数量**不变**；`SUM(qty_change)` 按 `identity_id` 分组与搬运前一致（只是 location 变） | 搬运前后 `contents(hu)` 结果集完全相同 |
| 嵌套（箱入托） | 父 HU `contents(parent, include_nested=True)` 包含子内容；`include_nested=False` **不含** | 两个调用分别校验 |
| 拆分（1→2） | 两个新 HU 的 `contents` 之和 = 原 HU 拆分前内容 | `Σ children == parent_before` |
| 合并（2→1） | 目标 HU `contents` = 两个源 HU 之和 | `target == Σ sources` |
| 换装（箱↔托） | 新 HU `contents` = 旧 HU `contents`（数量不变，仅 `hu_id` 变） | 恒等断言 |

> 这些断言必须在 P0004.1 做成**对账作业**（`reconcile` 的一部分），而不只是文档约定。

> **关键点**：拆分/合并/换装之所以必须走**守恒转换过账**而非"改内容表"，
> 是因为内容的权威来源是流水 —— 只改关系表会让流水与内容不一致。
> 这与 §3.3 的"身份转换 = 同库位守恒流水对"是**同一条规则**。

#### 与 Q7 的复用关系（F02 结论）

| 复用 | 不复用 |
|------|--------|
| ✅ 内容由流水推导（`SUM(qty_change) HAVING <> 0`） | ❌ Q7 用 `container_id` **字符串**关联（FactoryFlow 用 `hu_id` 外键） |
| ✅ `MIN(received_at)` 作为 FIFO 期 | ❌ Q7 无 `hu_relation`，只有 `parent_id` 当前态（无历史） |
| ✅ 嵌套 BFS 展开 + `CAN_HOLD` 类型矩阵 + 环检测 | ❌ Q7 无 HU 内容物化缓存策略 |
| ✅ 整托搬运 = family 级守恒对 | — |

### 4.2 HU 自身规则

| 问题 | 设计决定 |
|------|----------|
| 是否可嵌套 | **可以**（`parent_hu_id` 自引用）。默认最大深度 2（箱⊂托），由产品配置。超限拒绝。 |
| 是否允许多 SKU / 多批次 | 允许，受 `HUType.mixing_policy`（`SINGLE` / `MIXED`）与目标 `LocationType` 约束。 |
| HU 位置与内容位置一致性 | **强制**：`HU.location_id` 必须等于其内容所有余额的 `location_id`；不一致即数据错误 → 对账作业检出 → 冻结 HU（`StockHold`）。 |
| 状态 | `EMPTY` / `LOADING` / `SEALED` / `STORED` / `IN_TRANSIT` / `RETIRED`。**不得**用"内容数量>0"推断。 |
| 与库存数量的关系 | HU 装载/拆分/换装**不改变数量**，只改变身份的 `hu_id`（§3.3 转换过账）。 |
| HU 位置变更 | 整托移动 = 该 HU 全部身份的守恒移库（`-q @src / +q @dst`，同 `command_ref`），并更新 `HU.location_id`。 |

### 4.3 物理堆叠模型（新增，标准能力）

```text
StorageStack
  stack_id            主键
  location_id         所属库位（一个库位可有多个 stack，如双深位两列）
  max_layers          允许层数（默认 2；IBC/桶由 LocationType 决定）
  max_total_weight    堆叠总承重
  accessibility_policy 枚举，见下

StackPosition
  stack_id + layer_no + position_no   唯一键（如 L1-P1）
  weight_limit        该层承重上限
  occupied_by_hu_id   当前占用的 HU（可空）

Accessibility（中性枚举，描述"能否直接取货"）
  DIRECT              最上层/最前位，可直接取
  BLOCKED_BY_ABOVE    被上层 HU 压住 → 需先移走上层（重排）
  BLOCKED_BY_FRONT    被前排 HU 挡住（深位/双深）→ 需先移前排
  SHUTTLE_REQUIRED    需穿梭车/堆垛机介入（CTU/立库）
```

**规则**：

1. 取货前必须计算 `Accessibility`；非 `DIRECT` 需先生成 `RearrangeTask`（重排）。
2. 放置时校验：`layer_no ≤ max_layers`，且"自身重量 + 其上已占用层的重量 ≤ max_total_weight"，
   逐层 `weight_limit` 亦须满足。
3. 重排是独立任务（有前置/后置移动），必须记录 `rearrange(reason, moved_hus)` 溯源。
4. 异常：重排失败（目标位亦被占）→ 任务 `exception`，**不得**强行取货（会造成上层货物跌落/计数错误）；
   人工接管可选择取消或换库位。
5. **堆叠不是身份属性**：HU 在 stack 中的层位变化不改变 `InventoryIdentity`，
   只更新 `StackPosition.occupied_by_hu_id`；若伴随库位变化则走守恒移库过账。

### 4.4 拆分 / 合并 / 换装的追溯

| 操作 | 语义 | 记录 |
|------|------|------|
| `hu_split` | 一个 HU 拆成多个（如整托拆零） | `hu_relation(parent=src, child=dst, qty, at, actor)` |
| `hu_merge` | 多个 HU 合并为一个 | 同上，方向相反 |
| `hu_repack` | 换装（箱换托、托换箱），容器层级变化 | `hu_relation(old, new, qty)` + `reason` |
| `hu_load` / `hu_unload` | 散货 ↔ HU | `hu_relation(hu, identity, qty, direction)` |

全部**只追加**，不覆盖；任何一次换装都能回答「这批货曾经在哪个 HU 上」。

## 5. C. 可用量、预占与冻结（R03 收口）

### 5.1 六个量的严格定义

| 量 | 定义 | 落库 | 可为负 | 来源 |
|----|------|------|--------|------|
| `on_hand` | 该余额行（库位 × 身份）的账面物理量 | ✅ 物化 | 否（DB 约束 + 过账校验） | `sum(stock_ledger.qty_change)` 按余额键 |
| `reserved` | 被**已承诺需求**锁定的量（出库分配、发运暂存绑定） | ✅ 可重建缓存 | 否 | `Σ(open ReservationAllocation.qty − fulfilled_qty)`（按余额键） |
| `held` | 被**冻结**的量（质量/审计/调查，与需求无关） | ✅ 可重建缓存 | 否 | `sum(open StockHold.qty)` |
| `protected_free` | 已承诺给**在途任务**、尚未完成位移确认的**自由**库存量（`quantity_source=FREE`） | ❌ 由任务记录派生 | 否 | `sum(TaskTransit.qty where state=PENDING and quantity_source=FREE)` |
| `allocatable` | 可被新需求分配的量 | ❌ **不落库** | 否 | 见 §5.2 计算式 |
| `quality_status` | 身份属性（AVAILABLE/QUARANTINE/BLOCKED/SCRAPPED） | ✅ 身份键 | — | §3.2 |

> **术语唯一化（F03）**：全文档只用 `protected_free` 一个名字。
> `protected_in_transit` 是**已废弃别名**，仅出现在历史 Handoff（P0004/P0004-R00）中，
> 不得在新设计/代码/公式里使用。理由：`quantity_source=RESERVED` 的在途量**不构成**保护
> （它已被 `reserved` 覆盖），若沿用"在途"字面会诱导把它也算进减法，正是 ADJ-4 修的重复占用。
> `docs-check` C15 会拒绝新出现的 `protected_in_transit`。

**为什么 `allocatable` 不落库**：任何落库的派生量都是第四个可漂移字段。
落库会迫使预占、冻结、在途、移库、盘点五条路径同时维护它，任一路径遗漏即长期错账。
改为按需计算 + 同一快照/行锁读取，代价小得多。

### 5.2 计算式与质量状态门槛

```text
allocatable(location, identity):
    # ① 门槛先行（不参与减法，直接归零）
    if identity.quality_status != 'AVAILABLE'   → 0     (reason=quality_gate)
    if zone.promisable == false                 → 0     (reason=zone_gate)

    # ② 正常路径：先算 raw，负值必须暴露
    raw_available = on_hand - reserved - held - protected_free
    if raw_available < 0:
        raise DataIntegrityError(raw_available, components={on_hand, reserved, held, protected_free})
    allocatable = raw_available
```

> **F08 修正说明**：此前写作 `max(0, on_hand − reserved − held − protected_free)`，
> 与 §5.3.1「可用量为负 ⇒ `DataIntegrityError`」**逻辑矛盾**——`max(0, …)` 会把负值静默吞成 0，
> 使异常判定永远不触发，数据错误被长期掩盖。
> 现改为「算 `raw_available` → 负则抛错 → 否则 `allocatable = raw_available`」。
> **`max(0, …)` 在本公式中已禁止**（`docs-check` C18 静态检查）。
> 质量状态与区域门槛是**前置归零**，不参与减法，因此不会与负值判定耦合。

| 项 | 来源 | 说明 |
|----|------|------|
| `zone.promisable` | ADJ-7（采纳 Q7 `promisable()`） | **标准产品内策略**，非插件。默认规则见 §5.2.1；允许受控覆盖。 |
| `protected_free` | ADJ-4 修正 2 | **仅**计入 `TaskTransit.quantity_source = FREE` 的在途量。`RESERVED` 来源的搬运只转移预占位置，**不再叠加到 protected**（否则同一数量被扣两次）。 |

**质量状态是硬门槛，先于数量**：

| quality_status | 可否被分配 | 可否出库 | 说明 |
|----------------|-----------|----------|------|
| `AVAILABLE` | ✅ | ✅ | 正常可用 |
| `QUARANTINE` | ⛔ | ⛔ | 待检；必须先转为 AVAILABLE |
| `BLOCKED` | ⛔ | ⛔ | 质量/审计冻结；转出须审批 |
| `SCRAPPED` | ⛔ | ⛔ | 已判废；只能报废出库 |

**冻结与质量状态不得重复扣减**：

- `BLOCKED` 状态**已经**通过质量门槛使 `allocatable = 0`；
  在此身份上再建 `StockHold` 只作**记录与责任追踪**，不再参与减法（否则会二次扣减，甚至算成负数）。
- 计算式用 `max(0, …)` 兜底，但**出现负值即为数据错误**，必须抛错并进入对账，
  不允许静默取 0 掩盖问题。
- `QUARANTINE` 与 `AVAILABLE` 是不同身份（§3.2），因此「待检库存」天然不参与可用量，
  不依赖任何减法。

### 5.2.1 `Zone.promisable`：默认配置与受控覆盖（F03）

**归属**：属于**标准产品能力**（不是 Business Plugin）。理由：任何标准 WMS 都需要
"哪些区域的货不能承诺给订单"，这是产品语义而非客户流程。

**默认规则**（与 Q7 `HELD_ZONE_KINDS` 一致）：

| `Zone.kind` | `promisable` 默认 | 理由 |
|-------------|-------------------|------|
| `bulk` | ✅ | 正常存储 |
| `pickface` | ✅ | 正常拣选面 |
| `overflow` | ✅ | 正常溢出存储 |
| `packing` | ❌ | 已在打包，归属特定订单 |
| `staging` | ❌ | 已拣待发 |
| `in_transit` | ❌ | 在途桶 |
| `line_side` | ❌ | 已发到产线 |
| `returns` | ❌ | 退货待处理 |

**受控覆盖的三种形式**（优先级从高到低）：

1. `Location.allocatable`（库位级单点覆盖）—— 用于个别格子例外（如该位临时封锁）。
2. `Zone.promisable_override`（库区级覆盖，**需审批**）—— 用于"某区域临时开放/关闭"，
   必须记录 `reason` 与审批人，并写审计。
3. 默认规则（由 `kind` 推导）。

**校验**：任何覆盖都不得把 `in_transit` 区域改为 promisable（会导致在途库存被二次承诺）；
违反即 `DataIntegrityError`。分配候选集的计算必须**每次都读取**当前生效值，不得缓存为常量。

### 5.3 不变量（必须由服务 + 对账双重保证）

| 编号 | 不变量 |
|------|--------|
| INV-A1 | 每个余额行：`0 <= reserved`、`0 <= held`、`0 <= on_hand` |
| INV-A2 | `reserved + held + protected_free <= on_hand`（按余额行） |
| INV-A3 | 全仓同一身份：`sum(balance.on_hand) == sum(ledger.qty_change)` |
| INV-A4 | `reserved == sum(open reservation.qty)`；`held == sum(open hold.qty)` |
| INV-A5 | `quality_status != AVAILABLE` 的行：`reserved == 0` 且不出现在任何分配候选中 |
| INV-A6 | 同一身份不得在`同一库位`出现两行余额 |
| INV-A7 | `protected_free` 与"在途桶余额"不得同时存在（在途双计） | 过账/任务服务 + 对账 |

### 5.3.1 异常检查语义（ADJ-5 统一）

| 检查 | 触发 | 异常 | 处理 |
|------|------|------|------|
| 余额为负 | `on_hand < 0` | `InsufficientStock`（已实现） | 拒绝过账 |
| 预占/冻结超额 | `reserved+held+protected_free > on_hand` | `DataIntegrityError` | 拒绝 + 对账差异 + 告警 |
| 可用量为负 | 计算式结果 < 0 | `DataIntegrityError` | 拒绝，**不静默取 0** |
| 预占孤儿 | `reserved` ≠ 开放预占之和 | 对账检出 `ReservationMismatch` | 禁止自动清零，人工确认后 `rebuild_reserved()` |
| 在途双计 | 同一数量同时在桶余额与 `protected_free` | `DataIntegrityError` | 拒绝 + 对账 |

### 5.4 预占类型（两种作用域）

| 类型 | 作用域 | 何时产生 | 何时消失 |
|------|--------|----------|----------|
| **来源预占**（source reservation） | 源库位（如 `BIN-01`） | 出库分配时 | 拣货确认时按量**转移**到暂存区预占；取消时释放 |
| **暂存预占**（staging reservation） | 发运暂存区（`STAGE-01`） | 拣货确认时（与来源预占等量转移） | 发运确认时履约；取消时释放并回源 |

**转移必须原子**：拣货确认的同一个 `PostingCommand` 事务内完成
「源库位 on_hand −q、暂存 on_hand +q、源预占 −q、暂存预占 +q」四件事。
禁止先过账再补预占（会产生短暂的可超发窗口）。

### 5.5 预占生命周期

```text
open ──┬─► partially_fulfilled ──► fulfilled
       ├─► released（取消/改配）
       └─► expired（超时，配置）
```

- 必须绑定 `source_type + source_id`（哪张出库单哪一行）。
- 释放必须留痕（`cancelled` / `expired` / `reallocated` / `short_closed`）。
- **重建来源**：`rebuild_reserved()` 由「未关闭的 ReservationGroup + 其 open ReservationAllocation」重算；
  当前抛 `NotImplementedError` 是**正确的**——预占来源（Allocation/OutboundOrder）未建立前，
  任何"清零 reserved"都会造成数据损坏。

### 5.5.1 预占的标识与释放幂等（F01 修正）

**F05 修正：需求行与分配行必须分两层**

上一轮用 `UNIQUE(source_type, source_id, source_line)` 直接约束预占记录，**是错的**：
一条出库需求行经常需要**跨多个余额键**（不同库位、不同批次、不同 HU）分配，
单一唯一键会强制"一行只能从一个库位拿货"；且取消后重新分配时，历史终态行仍占着该键。

**两层模型**：

```text
ReservationGroup               —— 一条需求行的"这次分配尝试"
  source_type, source_id, source_line
  generation        1..n   （取消后重新分配递增，保留历史）
  total_qty, uom
  state: open | partially_fulfilled | fulfilled | released | expired
  UNIQUE (source_type, source_id, source_line, generation)
  ── 部分唯一索引（只约束活跃期）：
     UNIQUE (source_type, source_id, source_line)
       WHERE state IN ('open','partially_fulfilled')

ReservationAllocation          —— 组内的一次具体分配（1..N 条）
  group_id, location_id, identity_id     （= 一个余额键）
  qty, fulfilled_qty
  state: open | fulfilled | released
  UNIQUE (group_id, location_id, identity_id)   ← 同组同余额键只一条
```

**由此得到的语义**：

| 问题 | 答案 |
|------|------|
| 一条需求行能否从多个库存余额/批次/库位分配？ | **能**。一个 group 下挂 N 条 allocation，覆盖多个余额键 |
| 取消后重新分配是否被唯一键卡住？ | **不会**。旧 group 转终态，新 group `generation+1`；**部分唯一索引只看活跃组** |
| `reserved` 如何汇总？ | 每个余额键 `reserved = Σ(open allocation.qty − fulfilled_qty)` |
| 组与分配的数量关系 | `group.total_qty = Σ allocation.qty`（不变量 INV-R1） |

**三条硬性约束（F05 修正版）**：

| 约束 | 形式 |
|------|------|
| 需求行活跃期唯一 | 部分唯一索引 `(source_type, source_id, source_line) WHERE state IN (open, partially_fulfilled)` |
| 每次分配尝试可追溯 | `UNIQUE(source_type, source_id, source_line, generation)`，终态组**保留不删** |
| 释放有独立操作标识 | `ReservationCommand(command_ref UNIQUE, group_id, allocation_id, action, payload_hash)`（与 D0006 同构） |
| 递减量来自分配行 | `remaining = allocation.qty − allocation.fulfilled_qty`，**不取请求参数** |

**幂等与冲突（F05 第 6 条）**：

| 情况 | 行为 |
|------|------|
| 同 `command_ref` + 同 `payload_hash` | **重放**：返回既有结果，不动余额 |
| 同 `command_ref` + **不同** `payload_hash` | **`IdempotencyConflict`**（复用 `domain/errors.py` 已有异常），不执行 |
| 不同 `command_ref` + 同 `payload_hash`（重复业务请求） | 按业务规则：若已存在活跃组 ⇒ 返回该组（业务级幂等） |

**事务边界（F05 第 7 条）**：`ReservationCommand` 写入、group/allocation 状态变更、
`stock_balance.reserved` 更新**必须在同一事务**内完成；任一失败整体回滚。

**释放算法（状态守卫 + 幂等记录，无 clamp）**：

```text
release(group_id, command_ref, payload_hash):
    cmd = idempotency_get(command_ref)
    if cmd:
        if cmd.payload_hash != payload_hash:  → raise IdempotencyConflict(command_ref)
        return cmd.result                                # 重放

    g = SELECT … FOR UPDATE (ReservationGroup, group_id)
    if g.state not in {open, partially_fulfilled}:        → 记 already_terminal，no-op
    for a in SELECT … FOR UPDATE (ReservationAllocation WHERE group_id=g.id ORDER BY balance_key):
        remaining = a.qty − a.fulfilled_qty               # 递减量来自分配行
        if remaining <= 0: continue
        bal = SELECT … FOR UPDATE (a.balance_key)
        if bal.reserved < remaining:  → raise DataIntegrityError（**不 clamp**）
        bal.reserved −= remaining
        a.state = released
    g.state = released;  g.closed_at = now()
    INSERT ReservationCommand(command_ref, payload_hash, group_id, result="released")
```

> **明确否决** Q7 的 `max(0, reserved − qty)` 作为释放语义。
> 它只是防御性下限，无法阻止"旧命令重放吃掉新预占"：
> `release R1(40)` → 0；`R2` 新增 40；重放 `R1` → `max(0, 40−40)=0` ⇒ **R2 被静默清除**。
> `max(0,…)` 仅可作为最终断言（触发即报警），不得用于实现。

### 5.5.2 `rebuild_reserved()` 契约（F01）

| 条款 | 要求 |
|------|------|
| **R1 一致性快照** | 期望值由**单条聚合查询**一次算出（按 `balance_key` 对 open allocation 求和），或 `REPEATABLE READ`；禁止边读边写 |
| **R2 事务隔离** | 取锁 → 读快照 → 比对 → 应用 → 审计 → 提交，**全在一个事务**；失败整体回滚 |
| **R3 并发保护** | 预占写入持 `pg_advisory_xact_lock_shared(ns, warehouse_id)`；重建持**排他**同键锁 ⇒ 重建期间写入阻塞且看不到中间态 |
| **R4 应用方式** | **逐键绝对赋值** `reserved := expected`，受影响行按 `balance_key` 确定性排序加锁；**不做全局清零** |
| **R5 差异门禁** | 先产出 `ReservationMismatch`；见 §5.5.3 的模式与阈值 |
| **R6 失败恢复** | 重建幂等（同快照同结果）⇒ 可重试；数据错误按 ADJ-5 处理，**不得用重建掩盖** |

#### 5.5.3 重建的两种模式与差异处理（F06）

**默认 dry-run，apply 需显式授权**：

| 模式 | 写余额 | 写运行记录 | 授权要求 |
|------|--------|-----------|----------|
| `dry_run`（**默认**） | ❌ | ✅ `ReservationRebuildRun(mode=dry_run)` | 无 |
| `apply` | ✅ | ✅ `ReservationRebuildRun(mode=apply)` | **必须**提供 `authorized_by`（actor）+ `reason`，且 `approved_mismatch_count` 必须等于本次快照的 `mismatch_count` |

**阈值语义（`threshold` 默认 0）**：

| 阈值 | 差异数 | 行为 |
|------|--------|------|
| `0` | 0 | `apply` 为**无操作**（写一条 changed=0 的运行记录，幂等返回） |
| `0` | >0 | **禁止自动 apply**。必须先 `dry_run` 出报告 → 人工审批 → 带 `approved_mismatch_count` 的 `apply` |
| `N>0` | ≤N | 允许直接 `apply`（仅在明确配置放宽时使用，且仍写审计） |
| 任意 | 存在 `expected > on_hand` | **无条件中止**（这不是"差异"，是数据损坏），不因阈值放宽 |

**中止时的持久化（关键）**：

- `apply` 因差异门禁或数据错误中止 ⇒ 应用事务**整体回滚**，因此
  **运行记录与审计必须在回滚之后用独立事务写入**（否则会被一并回滚，留下"什么都没发生"的假象）。
- 使用 `ReservationRebuildRun`（`run_id, mode, warehouse_id, started_at, finished_at,
  keys_checked, keys_changed, mismatch_count, threshold, outcome, aborted_reason, authorized_by`）
  + `AuditEvent(action="stock.reservation_rebuild", outcome=failure, ...)`。
- **例外**：成功路径的审计与 apply **同事务**（满足"库存与审计强一致"）；
  仅**中止路径**用独立事务持久化失败证据。这是**唯一**允许的跨事务审计场景，必须在代码注释中写明理由。

**并发写入与重建互斥的验收场景（F06 第 5 条）**：

| 场景 | 期望 |
|------|------|
| A. 重建持有排他锁期间，另一事务 reserve | 写入**阻塞**直到重建提交；之后读到的是 apply 后的值，**看不到中间态** |
| B. 重建期间另一事务读取 allocatable | 只能读到重建前或重建后的完整状态（单事务原子可见） |
| C. 两个重建并发 | 第二个阻塞在 advisory lock；先后执行，结果一致（幂等） |
| D. 重建中止 | 余额保持重建前值（回滚）；`ReservationRebuildRun(outcome=aborted)` 与失败审计**存在** |
| E. 写入方持 shared 锁期间发起重建 | 重建等待所有写入结束；不出现"重建读到半更新（dirty read）" |

审计：`AuditEvent(action="stock.reservation_rebuild", metadata={keys_checked, keys_changed,
mismatch_count, aborted})`，与重建**同事务**。

### 5.6 冻结生命周期

```text
申请（原因/责任人/期限/作用域） → 生效（held 增加） → { 释放 | 转报废(过账) }
```

- 冻结是**独立业务事实**，必须有原因码与责任人；不得用 `quality_status` 隐式代替。
- 冻结作用域可以是：库位、身份、HU、单据批次。
- 冻结期间：不可分配、不可拣货、不可移出冻结库位（可配置例外）。
- 解冻后 `allocatable` 自动恢复，无需额外过账（`held` 归零即可）。

## 6. D. 单据、任务、在途与过账时点（R01 / R04 收口）

### 6.1 三层分离

```text
业务单据（需求/意图）          仓储任务（作业执行）              库存事实（不可辩驳）
InboundOrder/OutboundOrder →  WarehouseTask(putaway/pick/move) → StockLedger
```

**六类事实必须分开记录**（不得用单一 `completed` 覆盖）：

1. 需求已创建（单据存在）
2. 已分配（`Allocation` 已确定用哪些身份、多少量）
3. 已执行（任务执行完成，含证据）
4. 已现场确认（`handover confirmed` / 扫描确认）
5. 已库存过账（`StockLedger` 已写入）
6. 已关闭（单据终态，可含短拣等不完美结果）

> 「任务已完成」**不等于**「库存已过账」：过账可能因约束失败，此时任务必须停留在
> `confirmed` 可重试，而不是标记完成。

### 6.2 出库过账模型（R01 固定，所有文档以此为准）

定义三个区域：**源库位**（`BIN`）、**发运暂存区**（`STAGE`，`LocationType=shipping_staging`）、
**发运**（离开仓库）。

| 阶段 | 单据状态 | 库存动作 | on_hand | reserved | allocatable |
|------|----------|----------|---------|----------|-------------|
| ① 分配 Allocation | `open → allocated` | **无过账** | 不变 | 不变 | 不变 |
| ② 预占 Reserve | 同上 | **无过账**（预占是记录） | 不变 | **+q @BIN** | **−q** |
| ③ 拣货确认 Pick | `allocated → picking → picked` | **守恒过账对**：`−q @BIN`、`+q @STAGE`（同一 `command_ref`） | BIN −q / STAGE +q，**全仓总量不变** | BIN **−q** / STAGE **+q**（等量转移） | BIN 恢复 q（因为预占转走）；STAGE 为 0 |
| ④ 发运确认 Ship | `picked → packed → shipped` | **单行过账**：`−q @STAGE` | STAGE −q，**全仓总量 −q** | STAGE **−q**（履约） | 不变 |

**核心约束（必须同时成立）**：

1. **分配与预占都不改变现存量**。
2. **拣货确认守恒**：源库位减少量 = 暂存区增加量；全仓 `on_hand` 不变。
3. **发运确认才减少全仓总量**，且**只能从 `STAGE` 扣减**，不得直接从 `BIN` 扣减。
4. **暂存库存必须绑定需求**：`StagingBinding(outbound_line_id, identity_id, qty)`；
   暂存库位 `LocationType.allocatable = false`，因此暂存库存**不可能**被再次自由分配。
5. 不得出现**重复扣减**（同一 `command_ref` 幂等；ship 前校验 `staged_qty`）、
   **负数可用量**（INV-A2 + 计算式前置门槛）、
   **失去归属的暂存库存**（`StagingBinding` 为强制关联，取消时回源）。

### 6.3 数量规则示例（全文统一口径）

初始：`BIN-01 / I1`（P-1, L-1, AVAILABLE, 无 HU）`on_hand = 100`，`reserved = 0`。

| 事件 | BIN on_hand | BIN reserved | STAGE on_hand | STAGE reserved | 全仓 on_hand | 全仓 allocatable |
|------|------------|--------------|---------------|----------------|--------------|------------------|
| 初始 | 100 | 0 | 0 | 0 | 100 | 100 |
| 分配 40（无过账） | 100 | 0 | 0 | 0 | 100 | 100 |
| 预占 40（无过账） | 100 | **40** | 0 | 0 | 100 | **60** |
| 拣货确认 40（守恒） | **60** | **0** | **40** | **40** | **100** | **60** |
| 发运确认 40 | 60 | 0 | **0** | **0** | **60** | **60** |

流水：拣货 = 2 行（`pick_out −40 @BIN`, `pick_in +40 @STAGE`），发运 = 1 行（`ship −40 @STAGE`）。
命令：`CMD-PICK-1`（守恒）、`CMD-SHIP-1`。

**部分拣货 30/40**：BIN `70 / reserved 10`，STAGE `30 / reserved 30`，全仓 100。
**再部分发运 25/30**：STAGE `5 / reserved 5`，全仓 75。
**取消（暂存余 5）**：释放暂存预占 5，**补偿移库** `STAGE→BIN 5`（`CMD-RETURN-1`，守恒），
BIN `75 / reserved 0`，STAGE `0`，全仓 75（取消**不改变**全仓总量）。

### 6.4 在途语义（R04 收口）

| 概念 | 定义 |
|------|------|
| **账面库位**（book location） | 系统当前记账的库位；`stock_balance.location_id` |
| **实际已确认位置**（confirmed position） | 最后一次由**证据**（扫描/称重/设备回馈）确认的位置 |
| **在途**（in transit） | 已承诺给某个任务、但**尚未获得到达确认**的位移 |

**选定策略：按业务域二选一（ADJ-4 修正 1，采纳 Q7 已验证的调拨实现）**

| 场景 | 策略 | 余额位置 | 依据 |
|------|------|----------|------|
| **仓库内位移**（同一 warehouse，短距离、无保管权变更） | Confirmed-step posting：`TaskTransit` 保护，**不建位置桶** | 仍在源库位 | P0004 原设计 |
| **跨仓库 / 跨站点调拨**（保管权变更、需可见可盘） | **真实 `in_transit` 位置桶**（`Zone.kind=in_transit`，`promisable=false`） | 过账**进入桶**，收货腿再出桶 | **Q7 `transfers.py` 已验证实现** |

> **硬性规则：一次位移只能属于其中一种。**
> 已过账进入在途桶 ⇒ 源库位余额为 0，**不得**再施加 `protected_free`；
> 使用保护 ⇒ 不得同时建桶余额。违反即为"在途双计"（ADJ-5 检查项）。

**为什么不做单一策略**：仓库内短移用桶会污染余额、产生大量空桶与滞留；
跨仓调拨若不用桶，则在途库存无法被盘点、无法回答"货在哪"。Q7 用桶解决前者不可能的跨仓场景，
P0004 用保护解决后者的高频短移场景，二者互补但**不可混用**。

在途用独立记录表达，不改余额：

```text
TaskTransit
  task_line_id, identity_id, qty
  quantity_source: RESERVED | FREE        ← ADJ-4 修正 2（必填，防重复占用）
  from_location_id, to_location_id
  from_hu_id, to_hu_id                    （整托移动时非空）
  state: PENDING → CONFIRMED_ARRIVAL | RETURNED | LOST | CANCELLED
  started_at, confirmed_at, evidence_ref
  唯一约束: UNIQUE(task_line_id, identity_id)
```

`quantity_source` 的语义与后果：

| 取值 | 含义 | 对 `protected_free` | 对 `reserved` |
|------|------|---------------------|----------------|
| `RESERVED` | 本次搬运的正是已预占给某需求的库存（履约搬运，如移到拣货面） | **+0** | 位置转移：源 −q、目标 +q（到达时） |
| `FREE` | 本次搬运的是自由库存（整理/补货） | **+q** | 不变 |

**若不做来源区分**：`allocatable = 100 − 40(reserved) − 40(protected)` = 20，而真实可用是 60 ——
同一批货被扣了两次。详见 `docs/research/wms-reuse-decisions.md` ADJ-4 的数量演算。

- 在途期间：`on_hand` **仍在源库位**，`protected_free = qty`（仅 `quantity_source=FREE`），
  因此 `allocatable` 已在源库位被扣减（不会被二次分配）。
- **到达确认** → 过账守恒移库（`−q @src / +q @dst`，`command_ref` 固定）→ `TaskTransit.CONFIRMED_ARRIVAL`。
- **执行中断** → 任务 `paused`/`exception`；`TaskTransit` 保持 `PENDING`；
  余额不变、保护不释放（防止重复分配）。
- **重复任务/重复确认** → 同 `command_ref` 幂等；`TaskTransit` 唯一约束阻止重复记录。
- **取消（未确认）** → `TaskTransit.CANCELLED`，释放保护，**无过账**。
- **回源**（已确认到达后反悔）→ 走**补偿**守恒移库 `dst→src`，不得删除原流水。
- **超时** → 任务 `paused` + 进入对账；**只能**产生"待核实"，**绝不**判定到达或丢失。
  判定 `LOST` 必须由人工核实 + `StockHold` + 差异流程。
- **账面 vs 实际不一致**（对账检出：`confirmed position ≠ book location`）→
  生成 `PositionMismatch` 差异记录 + 冻结相关 HU；人工核实后选择
  「确认到达（过账）」或「回源（释放保护）」。

### 6.5 运输执行 ≠ 仓储任务

- `WarehouseTask` 是仓储作业，执行者中立（人/叉车/AGV）。
- 运输执行（RCS `robotTaskCode`）是任务的**一种执行通道**，由 Adapter 翻译。
- `execution_completed` / `TASK_COMPLETE` **不等于**库存过账（见
  `docs/contracts/transport-execution.md` §5.1）。
- `transport_request_id` / `vendor_task_code` **不得**进入 `InventoryIdentity` 或 `StockLedger` 键。

### 6.5a 库内移动与在途保护（P0004.2-C，已实施）

| 概念 | 实现 |
|------|------|
| 移库需求 | `transfer_order` / `transfer_line`（kind: internal / replenish / cross_warehouse） |
| 作业 | `warehouse_task(kind='transfer')` + `task_line(transfer_line_id)` |
| 在途保护 | `task_transit(line, identity, quantity_source)`，唯一键含来源 |
| 真实在途桶 | `Zone.kind='in_transit'` 下的活动库位；跨仓调拨在此过账，**不**施加保护 |

**在途保护的真实可搬量**（P0004.2-C F01）：同一余额键只能被保护一次。

```text
free_available     = on_hand − reserved − held − Σ(other PENDING FREE protection)
available_reserved = min(Σ unfulfilled reservation remainder, balance.reserved)
                     − Σ(other PENDING RESERVED protection)
```

`RESERVED` 部分取**未履约剩余**（`qty − fulfilled_qty`），不用原始 `qty`；
`FREE` 部分不得超过 `free_available`。超出即拒绝启动，整事务回滚。
聚合校验 **I-C6**：`Σ PENDING 保护 ≤ on_hand`、`Σ FREE 保护 ≤ on_hand − reserved − held`、
`Σ RESERVED 保护 ≤ 当前有效预占剩余量`（同一预占只能被搬走一次）。

`quantity_source` 的三值与后果（ADJ-4）：

| 值 | 何时 | `protected_free` | `reserved` |
|----|------|------------------|------------|
| `FREE` | 搬自由库存 | `+q` | 不变 |
| `RESERVED` | 搬已预占库存 | `+0` | 位置随库存迁移 |
| `IN_TRANSIT` | 跨仓（已入桶） | `+0`（源已归零） | 不变 |

> **与 §6.4 原始表述的差异（须复审）**：§6.4 写 `UNIQUE(task_line_id, identity_id)`，
> 即一行只能有一个来源。S-15 的场景（100 件中 40 已预占、全部搬走）在该约束下无解：
> 若整行标 `FREE` 则 100 保护 + 40 预占 = 可用 −40（重复扣减）；若标 `RESERVED`
> 则 60 自由库存失去保护。实现改为**唯一键含 `quantity_source`**，一行可拆成
> `RESERVED 40 + FREE 60` 两条记录，两条语义各自精确，可用量在途期间归零、
> 到达后恢复 60。这是对既有设计的收窄性修正，已记入 Handoff。

### 6.5b 任务层与上架（P0004.2-B，已实施）

三层分离在实现中的落点：

| 层 | 表 | 说明 |
|----|----|------|
| 单据 | `putaway_demand` | 收货产生的待上架需求（要搬什么） |
| 任务 | `warehouse_task` / `task_line` | 谁在做、做到哪一步（不写库存） |
| 库存 | `stock_ledger` / `stock_balance` | 实际移动（只有过账写） |

- **执行中立**：`assigned_to` / `device` 是自由文本，服务中无任何按执行方分支的逻辑。
  人、叉车、AGV 走同一条路径（D0004 / R01 §6.5）。
- **`confirmed` ≠ `posted`**：确认写 `task_line.confirmed_qty/confirmed_at`，
  过账写 `posted_qty/posted_at` 与流水。确认后库存未变，可取消。
- **建议 ≠ 实际**：`suggested_location_id` 与 `actual_to_location_id` 两列并存。
- **放置校验**（确认与过账两次）：容量（`location.capacity`）、混放
  （`location.mixing` ∈ mixed/single_sku/single_batch）、库位可分配
  （`location_is_allocatable`，含 zone/override 规则）、堆叠可达（`StorageStack.active`）、
  身份一致（`identity.hu_id == task_line.hu_id` 且 HU 位置 == 任务来源）。
- **过账**：整 HU 走 `hu_service.move(movement_type="putaway")`（守恒、携带预占/冻结、
  更新 HU 位置）；部分量走 `post()` 守恒 `−q/+q`。**不存在第二套库存引擎。**
- **整 HU 的判定依据是 HU 的完整内容**（F01）：所有身份的余额之和必须等于该 HU 全部
  任务行的确认量之和，且这些行必须指向同一目的地。否则拒绝并提示先拆分/换装——
  部分搬迁会让托盘上的其余库存滞留在原库位，同时留下未过账的任务行。
- **容量/混放属于"读后决策"**（F02）：过账时先取仓库 scope 锁，再按 id 排序锁住目标
  库位行，然后重新校验。两个会话同时往同一空位放货时，后者会看到前者的库存而被拒绝。

### 6.6 收货与 HU 的数量关联（P0004.2-A / intake D-2，已实施）

收货不是"往一个库位写一个数量"，而是三个可能互不相等的事实：

| 事实 | 落点 | 说明 |
|------|------|------|
| 需求 | `inbound_line.expected_qty` | 计划收多少，**不随到货改写** |
| 实到 | `receipt_line.arrived_qty` | 现场实际到货累计（可能超收/短收） |
| 入库 | `receipt_line.accepted_qty` | 真正进入库存的数量，等于流水净额 |

三者在同一行上并存，差额必须由差异记录解释，**不得**用调整数量抹平。

**数量关联明细**：`receipt_hu_allocation(receipt_line_id, hu_id, identity_id, qty, uom)` 是
"本次入库量如何分布到各 HU"的唯一物化事实。

关联规则（A 包登记，B 之后包必须遵守）：

1. `receipt_line` 可以关联**多个** HU：一行 200 可以拆成两个 HU 各 100。
2. `hu_id` 可为 `NULL`，表示**散货**（无载具）入库；散货按 `identity_id` 汇总一行。
3. HU 必须与收货单**同仓库、同货主**，且未 `retired`，否则拒绝（不兼容 HU）。
4. 数量关联必须能区分**货主、批次、质量状态、库存身份**（`identity_id` 是解析后的结果，
   不是由调用方自由填写）。
5. **守恒**：`Σ receipt_hu_allocation.qty == receipt_line.accepted_qty`（I-A4），
   任一不一致即拒绝确认，不允许部分过账。
6. 货主默认继承单据头；业务覆盖必须显式给出并有权限，不得由物料主数据反推。
7. 批次经 `posting.resolve_identity` 解析；批次管理物料缺批次即拒绝确认。
8. 收货只产生**收货库位库存 + 待上架需求**（`putaway_demand`），
   **不代表已上架**。上架是 B 包的任务，`putaway_demand` 只是它取用的需求队列。
9. 收货库位限 `dock` / `staging` 类；直接收到存储位等于悄悄完成上架，A 包明确拒绝。
10. **需求余量的唯一权威是 `inbound_line`**（F01/F02）：同一需求行可对应多张收货单，
    可用余量 = `expected_qty − received_qty`，在行锁内计算；`receipt_line.accepted_qty`
    只是本单的累计展示，不得作为额度来源。
11. **超收必须可追溯身份**（F04）：`receipt_variance` 记录 `hu_id / identity_id /
    lot_code / quality_status`；接受超收时按该身份过账并生成对应待上架需求，
    不得无条件转为散货（无身份的差异拒绝接受）。
12. **幂等以业务载荷为准**（F03）：同一 `command_ref` 携带不同 `qty`/HU/Lot/质量状态
    时是另一个命令，必须报 `IDEMPOTENCY_CONFLICT`，不得当作重放。

**差异记录**：`receipt_variance(kind, qty, state, reason_code, approval_grant_id)`。

- `over_receipt`：到货超过需求余量的部分。到货时**不入库**，等裁决。
- `short_receipt`：关闭收货时实到少于需求的部分，由**授权**关闭，数量永不计入库存。
- `state`：`open → accepted | rejected | closed`。接受超收需 `ApprovalGrant`（CAP-IN-011）。

## 7. E. 事务与幂等

保持 D0006 分层不变：

| 层 | 实体 | 语义 |
|----|------|------|
| 幂等层 | `PostingCommand(command_ref, payload_hash)` | 一次业务过账命令 |
| 事实层 | `StockLedger(command_id, ...)` | 追加只读，可多条/命令 |

**单库事务内**（可强一致）：
```text
BEGIN
  业务单据状态推进（如 Receipt: posted）
  任务执行记录 + 证据
  posting.post(...)            → StockLedger + StockBalance
  record_audit(...)            → AuditEvent（同事务，失败则整体回滚）
COMMIT
```

**跨系统（不可强一致）**：RCS / MES / SAP 与 WMS **不是**同一数据库事务。因此：
- 对外只承诺**最终一致**，通过 Outbox/事件 + 幂等键 + 对账收敛。
- 不得假设「调用了 RCS 且返回 SUCCESS」= 业务完成。
- 不得用 HTTP 超时判定物流任务终态（已在 `boundaries.md` 固定）。

## 8. 约束清单（数据库级 + 服务级）

| 约束 | 说明 | 强制方式 | 实现状态 |
|------|------|----------|----------|
| 库位编码仓库内唯一 | `(warehouse_id, code)` | UNIQUE | ✅ 已实现 |
| 库位必属库区 | `location.zone_id NOT NULL` | NOT NULL + FK | 设计 |
| 身份键唯一 | `(owner, product, uom, lot, serial, quality_status, hu)` NULLS NOT DISTINCT | UNIQUE | 设计 |
| 余额键唯一 | `(location_id, identity_id)` | UNIQUE | 设计 |
| 序列号恒为 1 | `serial_id IS NOT NULL ⇒ qty = 1 ∧ qty_change ∈ {−1,+1}` | CHECK | 设计 |
| 流水只追加 | UPDATE/DELETE 拒绝 | DB 触发器 | ✅ 已实现 |
| 审计只追加 | 同上 | DB 触发器 | ✅ 已实现 |
| 余额非负 | `on_hand >= 0` | CHECK + 服务校验 | 设计（当前服务级） |
| 预占/冻结非负且不超额 | `reserved >= 0`，`held >= 0`，`reserved+held+protected <= on_hand` | CHECK + 服务校验 + 对账 | 设计 |
| 暂存库存必须绑定需求 | `staging` 余额行必有 `StagingBinding` | 服务校验 + 对账 | 设计 |
| 在途唯一 | `UNIQUE(task_line_id, identity_id)` | UNIQUE | 设计 |
| 堆叠位置唯一 | `UNIQUE(stack_id, layer_no, position_no)` | UNIQUE | 设计 |
| 堆叠承重 | `Σ重量(占用层) <= max_total_weight` 且逐层 `weight_limit` | 服务校验 | 设计 |
| HU 内容位置一致 | `HU.location_id == 其内容余额的 location_id` | 对账作业 → 冻结 | 设计 |
| 已过账单据不可删 | 状态机 + 无 DELETE 权限 + 审计 | 服务 + 权限 | 设计 |
| 事务过账必须带 `command_ref` | 幂等 | 服务必填 | ✅ 已实现 |

## 9. 候选 Decision（**PROPOSED，未获批**）

> 依 P0004 §十：「未经项目负责人批准，不得自行宣称为 ACTIVE 决策」。
> 以下为 **P0004 审核整改后修订版**建议。

### D0007（候选，修订）— 库存身份显式化为 `InventoryIdentity`

- 决策事项：库存唯一性维度。
- 备选：(a) 维持 `(location, product, batch)`；(b) 显式身份 + 余额键分离。
- 建议：(b)。身份键 7 属性（owner/product/uom/lot/serial/quality_status/hu）**不可变**；
  任何变化走「守恒转换过账 + 溯源记录」，不做 `UPDATE identity`。
- 关键取舍：把 `quality_status` 与 `hu_id` 放进身份键，从而使**待检隔离**与**整托追溯**
  无需额外的分配过滤逻辑；代价是转换时产生额外流水（可接受：转换本就是业务事实）。
- 影响：`stock_balance` 键、`stock_ledger` 列、迁移（分步、可前滚）。
- 状态：**PROPOSED（待批）**。

### D0008（候选，修订）— HU 原生建模；Carrier 与 HU 分离；物理堆叠独立建模

- 决策事项：容器与摆放如何建模。
- 备选：(a) 用自由字段模拟；(b) 原生 HU + 嵌套 + 追溯，物理堆叠用独立 `StorageStack`。
- 建议：(b)。并**明确否决**"用 HU 嵌套表达两层堆叠"（见 §4.1 修正）。
- 影响：新增 `handling_unit` / `hu_relation` / `carrier` / `storage_stack` / `stack_position`。
- 状态：**PROPOSED（待批）**。

### D0009（候选，修订）— 派生量落库边界

- 决策事项：余额表存哪些量。
- 建议：
  - `on_hand` **落库**（物化，可由流水重建）
  - `reserved` / `held` **落库但可重建**（来源为预占/冻结记录）
  - `protected_free` **不落库**（由 `TaskTransit` 派生，且仅计 `quantity_source=FREE`）
  - `allocatable` **不落库**（按 §5.2 计算，质量状态为前置门槛）
- 理由：避免第四/第五个可漂移字段；每增加一个落库派生量，就多一条必须同时维护的路径。
- 状态：**PROPOSED（待批）**。

## 10. 与其他文档的关系

- 能力全景与归属 → `wms-business-capabilities.md`
- 生命周期与状态机 → `wms-lifecycles.md`
- 业务场景与预期结果 → `wms-business-scenarios.md`
- 实现状态与验收 → `wms-capability-coverage.md`
- 实施路线 → `docs/architecture/wms-implementation-roadmap.md`
