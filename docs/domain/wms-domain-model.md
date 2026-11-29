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
  **HandlingUnit** ─── HUContent ─── (InventoryIdentity 引用)
        │
        └── parent_hu_id (嵌套)
  **Carrier** (物理载具，可与 HU 关联)

[Inventory]  ← Core，唯一事实源
  **InventoryIdentity** ─── StockBalance
  **StockLedger**  (append-only)
  **PostingCommand** (幂等)
  **StockHold**   **StockReservation**

[Documents]
  **InboundOrder** ── InboundLine
  **Receipt** ── ReceiptLine ── ReceiptVariance
  **PutawayOrder** ── PutawayLine
  **TransferOrder** ── TransferLine
  **OutboundOrder** ── OutboundLine ── **Allocation** ── StockReservation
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
| HandlingUnit | 实体 | ✅ | 物流单元（托盘/箱/笼车/料箱） |
| Carrier | 实体 | ✅ | 物理载具（可复用器具） |
| InventoryIdentity | 值对象（作为键）/实体（作为记录） | ✅ | 库存身份（见 §A） |
| StockBalance | 实体 | 从属 Inventory | 物化余额 |
| StockLedger | 实体（只追加） | ✅ | 流水，唯一库存事实源 |
| PostingCommand | 实体 | ✅ | 幂等记录 |
| StockHold | 实体 | ✅ | 冻结记录（原因/责任/期限） |
| StockReservation | 实体 | ✅ | 预占记录（绑定需求） |
| InboundOrder / Receipt | 实体 | ✅ | 入库需求 / 收货事实 |
| PutawayOrder | 实体 | ✅ | 上架需求 |
| TransferOrder | 实体 | ✅ | 移库/补库需求 |
| OutboundOrder / Allocation / Shipment | 实体 | ✅ | 出库需求 / 分配 / 发运 |
| CountPlan / CountAdjustment | 实体 | ✅ | 盘点计划 / 调整 |
| ReturnOrder | 实体 | ✅ | 退货 |
| WarehouseTask | 实体 | ✅ | 作业任务（执行中立） |
| TaskEvidence | 值对象 | — | 扫描/重量/照片指针（证据，非业务事实） |
| AuditEvent | 实体（只追加） | ✅ | 审计 |
| BusinessEvent | 实体（只追加） | ✅ | 领域事件（供 Plugin/Adapter 订阅） |

## 3. A. 库存身份（关键论证）

### 3.1 现有 `(location_id, product_id, batch)` 为什么不足

`stock_balance` 当前唯一键为 `(location_id, product_id, batch)`。它隐含了四条**未经验证的假设**：

1. **假设只有一种货主** → 第三方仓储无法表达同一库位同一 SKU 的两个货主库存。
2. **假设质量状态不需要区分** → 待检/冻结/不良库存会被合并进同一个余额，
   导致「可用量」无法安全计算（待检品被误发出库）。
3. **假设 HU 归属无关紧要** → 无法回答「这个托盘上有哪些库存」「这 10 件属于哪个托盘」，
   整托出库、混装校验、HU 级追溯都无法实现。
4. **假设序列号库存可被聚合** → 序列号管控物料若按数量聚合，将失去单件追溯能力
   （出库时无法确认发出的是哪一台）。

### 3.2 标准库存身份（InventoryIdentity）

库存身份 = **区分"这是哪一堆不可互换的库存"的最小属性集合**：

| 属性 | 必需性 | 说明 |
|------|--------|------|
| `owner_id` | **必需** | 货主；默认 `DEFAULT` |
| `product_id` | **必需** | SKU |
| `uom` | **必需** | 与产品基本单位一致；换算在入口完成 |
| `lot_id` | 条件必需 | 批次管控物料必需 |
| `serial_id` | 条件必需 | 序列号管控物料必需（此时数量恒为 1） |
| `stock_status` | **必需** | `AVAILABLE` / `QUARANTINE` / `BLOCKED` / `SCRAPPED` |
| `hu_id` | 可选 | 若库存归属某个 HU |

**结论**：
- 库存身份**不含库位**。库位是「这条库存在哪」，是可变的**位置属性**，不是身份。
  移库 = 同一身份换位置，不是"销毁旧身份、创建新身份"。
- 库存身份**必须含货主、状态、HU、序列号**，否则无法表达标准 WMS 业务。

### 3.3 三个键必须分开（避免巨型复合主键）

| 概念 | 定义 | 用途 | 示例 |
|------|------|------|------|
| **库存身份键** `identity_key` | `(owner, product, uom, lot, serial, status, hu)` | 语义唯一性、追溯 | 「货主A 的 P-1 批次 L-20260101 在待检状态的库存」 |
| **余额汇总键** `balance_key` | `(location, identity_key)` | 物化余额、行锁 | 「上述库存在 BIN-01 还有多少」 |
| **查询维度** | 任意组合的过滤（仓库/库区/物料族/有效期…） | 只读检索，**不进唯一约束** | 「本月到期的所有待检库存」 |

禁止：把所有查询维度塞进一个复合主键。那会导致约束爆炸、索引膨胀、语义混乱
（例如把「有效期」放进唯一键，则同一批次不同有效期会分裂成多条余额，违背批次语义）。

### 3.4 与现状的迁移关系

`(location_id, product_id, batch)` → `(location_id, identity_key)` 的映射：

```text
owner_id     := 'DEFAULT'（新增，回填默认货主）
stock_status := 'AVAILABLE'（新增，回填可用）
hu_id        := NULL（新增，历史库存无 HU）
lot_id       := 由 batch 字符串迁移为 Lot 实体引用（迁移时创建 Lot 记录）
serial_id    := NULL（历史库存无序列号）
uom          := 沿用现有列
```

**向后兼容评估**：迁移必须 (1) 先加列并回填，(2) 再建新唯一约束，(3) 最后删除旧约束；
每一步可独立回滚。**不得**一次性重建表并宣称"数据已迁移"。

## 4. B. HU 与载具

| 问题 | 设计决定 |
|------|----------|
| HU 是否可嵌套 | **可以**。`parent_hu_id` 自引用；最大深度由产品配置（默认 2：箱⊂托盘）。深度超限拒绝。 |
| 一个 HU 是否允许多 SKU/多批次 | **允许**，但受 `HUType.mixing_policy` 与目标 `LocationType` 约束（如「单品托」不允许混装）。 |
| HU 与物理载具的区别 | **HU = 物流单元**（承载库存、有条码/SSCC、参与追溯）；**Carrier = 物理器具**（托盘本体、笼车、IBC，可复用于不同 HU 生命周期）。一个 Carrier 同一时刻最多承载一个顶层 HU。 |
| HU 位置与内容位置一致性 | **强制约束**：`HU.location_id` 必须等于其所有内容库存的 `location_id`。不一致即为数据错误，由对账作业检出并冻结 HU。 |
| 状态 | `EMPTY`（空）/ `LOADING`（装载中）/ `SEALED`（满载待发）/ `STORED`（在库）/ `IN_TRANSIT`（搬运中）/ `RETIRED`（停用）。**不得**用"内容数量>0"推断状态。 |
| 拆分/合并追溯 | `hu_split(parent_hu_id, child_hu_id, at, actor)`、`hu_merge(source_hu_ids, target_hu_id, at, actor)`；子 HU 保留 `origin_hu_id`。**只追加，不覆盖**。 |
| HU 与库存数量变更的关系 | HU 操作**不改变库存数量**；数量变化仍须统一过账。扣减库存后的空 HU 变为 `EMPTY`，但 HU 记录保留（可复用/可追溯）。 |

## 5. C. 预占与冻结

### 5.1 四个量的定义与约束

| 量 | 定义 | 可减为负 | 来源 |
|----|------|----------|------|
| `on_hand` | 该余额键下的物理数量合计 | 否（DB 约束 + 过账校验） | `sum(stock_ledger.qty_change)` |
| `reserved` | 被**特定需求**锁定的数量 | 否 | `sum(open StockReservation.qty)` |
| `held` | 被**冻结**的数量（与需求无关） | 否 | `sum(open StockHold.qty)` |
| `available` | `on_hand - reserved - held` | 否 | **计算值，不落库**（避免第四个可漂移状态） |

**互斥约束**：
- `reserved + held <= on_hand` 必须恒成立；违反即为数据错误。
- 同一库存身份的不同状态（AVAILABLE / QUARANTINE / BLOCKED）是**不同余额键**，
  因此「待检库存」不参与可用量计算，天然不可分配。
- `available` 不落库：落库会引入第四个可漂移字段；查询时按上式即时计算，
  并在读取时用 `FOR UPDATE` 或同一快照保证一致。

### 5.2 预占生命周期（设计）

```text
创建（分配产生） → 有效 → { 履约（拣货过账时按量消耗） | 释放（取消/超时） | 部分履约 }
```

- 预占**必须**绑定 `source_type + source_id`（哪张出库单的哪一行）。
- 预占不改变 `on_hand`；只影响 `available`。
- 预占释放必须留痕（原因码：`cancelled` / `expired` / `reallocated`）。
- **重建来源**：`rebuild_reserved()` 由「未关闭的 StockReservation」重算，
  **不是**由余额反推。当前 `rebuild_reserved()` 抛 `NotImplementedError` 是**正确的**：
  在预占来源（Allocation/OutboundOrder）未建立前，任何"清零 reserved"的行为都是数据损坏。

### 5.3 冻结生命周期（设计）

```text
申请（原因/责任人/期限） → 生效（held 增加） → { 释放（held 减少） | 转报废（过账） }
```

- 冻结是**独立业务事实**，必须有原因码与责任人；不得用 `status` 字段隐式表达。
- 冻结期间：不可分配、不可拣货、不可移库到非冻结库位（可配置）。
- 解冻后 `available` 自动恢复，无需额外过账。

## 6. D. 单据与任务的关系

### 6.1 三层分离

```text
业务单据（需求/意图）        仓储任务（作业执行）           库存事实（不可辩驳）
InboundOrder/OutboundOrder →  WarehouseTask(putaway/pick…) →  StockLedger
        │                            │                             │
        └── 状态：需求已创建/已分配    └── 状态：待指派/执行中/确认    └── 过账后不可改
```

**四类状态必须分开记录**（P0004 §四.D）：
1. `需求已创建`（单据存在）
2. `已分配`（Allocation 已确定用哪些库存）
3. `已执行`（任务执行完成，含现场证据）
4. `已现场确认`（handover confirmed / 扫描确认）
5. `已库存过账`（StockLedger 已写入）
6. `已关闭`（单据终态，可能包含短拣等不完美结果）

**禁止**用单一 `completed` 覆盖以上任意两个。例如「任务已完成」不等于「库存已过账」：
过账可能因余额不足失败，此时任务需回到可恢复状态。

### 6.2 运输执行 ≠ 仓储任务

- `WarehouseTask` 是**仓储作业**（上架、拣货……），执行者可以是人、叉车或 AGV。
- 运输执行（RCS `robotTaskCode`）是任务的**一种执行通道**，由 Adapter 翻译。
- 契约见 `docs/contracts/transport-execution.md`：`execution_completed` **不等于**库存过账，
  必须另经 `handover_confirmed` + 过账。
- 因此：`transport_request_id` 只能出现在任务侧，**不得**进入 `StockLedger` 的身份或键。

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

## 8. 实体关系要点（约束清单）

| 约束 | 说明 | 强制方式 |
|------|------|----------|
| 库位编码仓库内唯一 | 已实现 | `uq_location_warehouse_code` |
| 库位必属库区 | 设计 | `location.zone_id NOT NULL` |
| 余额键唯一 | 设计（取代 `(location,product,batch)`） | `UNIQUE(location_id, identity_key)`，NULLS NOT DISTINCT |
| 流水只追加 | 已实现 | DB 触发器 |
| 审计只追加 | 已实现 | DB 触发器 |
| `reserved+held <= on_hand` | 设计 | 过账/预占服务校验 + 定期对账 |
| 序列号全局唯一 | 设计 | `UNIQUE(product_id, serial_no)` |
| HU 内容位置一致 | 设计 | 对账作业 + HU 冻结 |
| 已过账单据不可删 | 设计 | 状态机 + 审计 + 无 DELETE 权限 |
| 事务过账必须带 `command_ref` | 已实现 | `posting.post()` 必填 |

## 9. 候选 Decision（**未获批，状态 PROPOSED**）

> 依据 P0004 §十：「未经项目负责人批准，不得自行宣称为 ACTIVE 决策」。

### D0007（候选）— 库存身份从 `(location, product, batch)` 演进为显式 InventoryIdentity

- 决策事项：库存唯一性维度。
- 备选：(a) 维持现键；(b) 引入显式 `inventory_identity`，余额键 = `(location, identity)`。
- 建议：(b)。理由见 §3.1/§3.2。
- 影响：`stock_balance` 主键、`stock_ledger` 增加 `identity` 相关列、迁移需回填。
- 状态：**PROPOSED（待批）**。

### D0008（候选）— HU 作为标准能力内置 Core，Carrier 与 HU 分离

- 决策事项：HU 是否原生建模。
- 备选：(a) 用 `batch`/自由字段模拟；(b) 原生 HU + 嵌套 + 追溯表。
- 建议：(b)。理由：整托作业、混装校验、HU 级追溯是标准 WMS 能力，模拟会导致数据不可靠。
- 状态：**PROPOSED（待批）**。

### D0009（候选）— `reserved` 不落库，`available` 为计算值

- 决策事项：余额表存哪些派生量。
- 备选：(a) `on_hand/reserved/held/available` 全部落库；(b) 只落 `on_hand`，其余由记录派生。
- 建议：(b) 的折中：`on_hand` 落库（物化），`reserved/held` 落库为**缓存但可由记录重建**，
  `available` **不落库**。避免第四个可漂移字段。
- 状态：**PROPOSED（待批）**。

## 10. 与其他文档的关系

- 能力全景与归属 → `wms-business-capabilities.md`
- 生命周期与状态机 → `wms-lifecycles.md`
- 业务场景与预期结果 → `wms-business-scenarios.md`
- 实现状态与验收 → `wms-capability-coverage.md`
- 实施路线 → `docs/architecture/wms-implementation-roadmap.md`
