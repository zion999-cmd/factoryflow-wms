# WMS 复用决策与 P0004 设计修正

> 状态：P0004-R00 交付物。基于 `wms-reuse-gap-matrix.md` 的真实源码证据。
> **本节修正 P0004 设计并给出 D0007/D0008/D0009 的最终建议（仍为 PROPOSED）。**

## 1. 复用决策汇总

### 1.1 按决策类型统计（以复用矩阵行为单位）

| 决策 | 行数 | 覆盖能力数（近似） | 主要来源 |
|------|------|-------------------|----------|
| `DIRECT_REUSE` | 3 | 14（ENG-001..005 + MV-001 + 已落地部分） | Q7 ledger/post/rebuild/触发器/守恒移库 |
| `ADAPT` | 9 | 48 | Q7（主导）+ InvenTree（Owner/Serial） |
| `DESIGN_REUSE` | 3 | 6 | Q7+InvenTree 语义，FactoryFlow 自实现 |
| `BUILD` | 6 | 15 | 堆叠/可达性、UOM 换算、Carrier、hu_relation、TaskEvidence/ManualOverride、StockHold |

> 说明："覆盖能力数"按矩阵分组归属估算；逐条对应见矩阵各表 §1–§12。
> **`STANDARD` 域 75 项中，约 60 项有成熟实现可参照（ADAPT/DESIGN_REUSE），
> 15 项确需新开发。** 因此"从零开发"不再默认成立。

### 1.2 逐能力归属（关键结论）

| 能力组 | Q7 | InvenTree | 结论 |
|--------|----|-----------|------|
| Warehouse/Zone/Location + 区域类型 | ✅ 强（`Zone.kind` 含 staging/in_transit/line_side） | ⚠️ MPTT 树 | ADAPT |
| 物理堆叠 / 可达性 / 承重 | ❌ | ❌ | **BUILD（GAP）** |
| Owner | ⚠️ 字符串进键 | ✅ 实体 + 位置继承 | ADAPT |
| Lot/批次 | ✅ 强（有效期/生产/供应商批/隔离） | ⚠️ 字符串 | ADAPT |
| Serial | ❌ | ✅ 强（条件唯一 + 建号锁） | ADAPT |
| UOM 换算 | ❌ | ❌ | **BUILD（GAP）** |
| 包装规格 | ⚠️ 绑条码 `qty_per` | ❌ | ADAPT |
| HU/容器/SSCC/嵌套 | ✅ 强（`Container` + `nest` + 环检测 + 流水推导内容） | ❌ | ADAPT |
| Carrier（物理器具） | ❌ 混在 Container.type | ❌ | **BUILD** |
| Ledger/Balance/重建/触发器 | ✅ 强 | ⚠️ 无 | DIRECT_REUSE（已落地） |
| InventoryIdentity 7 属性 | ⚠️ 4 属性子集 | ⚠️ 一物一行 | DESIGN_REUSE |
| 预占 / 可用量 / rebuild | ✅ **强（`promisable()` + 从开放拣货行重建）** | ⚠️ 派生属性 | ADAPT |
| StockHold 冻结 | ❌ | ⚠️ 状态替代 | **BUILD（轻量）** |
| 质量状态隔离 | ⚠️ 批次 2 值 | ✅ item 8 值 | ADAPT（4 门槛 + reason_code） |
| 入库/收货/差异 | ✅ 强 | ⚠️ | ADAPT |
| 上架建议 | ✅ 强（4 条规则链） | ⚠️ | ADAPT |
| 移库/补货 | ✅ 强（守恒 + pickface 水位） | ⚠️ | DIRECT_REUSE / ADAPT |
| **出库（分配/拣货/暂存/发运/取消）** | ✅ **强，直接验证 P0004 R01** | ❌ | ADAPT |
| 盘点 | ⚠️ 任务级，无审批两级 | ❌ | ADAPT |
| 逆向/退货 | ✅ 强（returns 区 + 回架任务） | ❌ | ADAPT |
| 通用任务引擎 | ✅ **强（单表 13 类 + 行级部分完成 + needs_supervisor）** | ❌ | ADAPT |
| 任务证据 / 接管历史 | ❌ | ❌ | **BUILD** |
| 在途 | ⚠️ **位置桶策略**（与 P0004 相反） | ❌ | 见 ADJ-4 |
| 事件/幂等/插件/Adapter | ✅ 语义 | ✅ 插件体系 | DESIGN_REUSE |

## 2. P0004 设计修正（按 R00 §七）

### ADJ-1 — 预占模型：保留显式实体，但采用 Q7 的重建语义

**问题**：P0004 原设计 `StockReservation` 为独立实体，而 `rebuild_reserved()` 未实现（抛 `NotImplementedError`）；
Q7 证明"预占可从权威来源重建"是可行的，但其来源是**拣货任务行**。

**修正**：
- 保留 `StockReservation` 作为独立记录（需要表达"仅分配未开工"与"暂存预占"两种作用域，Q7 的任务行无法表达）。
- `rebuild_reserved()` 的**重建来源**明确为「未关闭的 `StockReservation`」，
  与 Q7 `rebuild_reservations()` 同构：**先清零再按权威来源重算**（源码：`UPDATE reserved=0` 后遍历开放行）。
- 释放语义采用 Q7 的 `max(0, reserved - qty)` —— **重复释放天然安全**，不抛错。

**落地影响**：`docs/domain/wms-domain-model.md` §5.5 已写明"来源为未关闭预占记录"，本轮补充引用与幂等语义。

### ADJ-2 — 质量状态：身份键 4 值 + `reason_code` 细分（吸收 InvenTree 8 值）

**问题**：P0004 用 4 个质量状态（AVAILABLE/QUARANTINE/BLOCKED/SCRAPPED）作为可用性门槛；
InvenTree 有 8 个（OK/ATTENTION/DAMAGED/DESTROYED/REJECTED/LOST/QUARANTINED/RETURNED）；
Q7 把隔离放在**批次**上（只有 released/quarantined）。

**修正**：
- **保留 4 个门槛值**（它们唯一地决定 `allocatable` 是否为 0），避免 8 值状态机爆炸。
- 引入 `reason_code` 承载 InvenTree 的细分语义，并给出映射表（§3）。
- **明确否决** Q7 的"状态放在批次上"：那会让"同一批次部分待检、部分可用"无法表达。
  状态必须在**库存身份**上（InvenTree 做法正确）。

### ADJ-3 — HU 内容：由流水推导，取消 `HUContent` 表

**问题**：P0004 原设计 `HUContent` 表；Q7 的 `contents()` **从流水推导**，源码注释明确
「Only movements that named the container count towards it, which is the honest answer」。

**修正**：采用 Q7 做法。
- 删除 `HUContent` 作为**权威表**；改为「由 `stock_ledger.container_id` 聚合的视图/物化视图」。
- 理由：内容表会与流水漂移（尤其拆分/合并/换装后），推导天然一致。
- 保留 `hu_relation`（拆分/合并/换装/装/卸的历史）—— Q7 **没有**这部分，属 BUILD。

### ADJ-4 — 在途：按业务域选策略，并修复"预占与在途重复占用"

**问题（P0004-R00 §七 明确要求修正）**：
1. P0004 原设计"不使用在途库位"，但 Q7 用一个**真实的 `in_transit` 位置桶**实现了跨仓调拨（`transfers.py`：
   「one order, two legs, an in-transit bucket between them」，`close_variance()` 由人关闭滞留桶）。
   两者是**互斥的两种策略**，混用会导致**同一库存被重复计入在途**。
2. 更严重：P0004 原 `allocatable = on_hand - reserved - held - protected_in_transit`，
   若"正在搬运的正是已预占的库存"，则同一数量被 `reserved` 与 `protected_in_transit` **各减一次** → 可用量被低估（重复占用）。

**修正 1（分区策略，二选一，不得混用）**：

| 场景 | 策略 | 余额位置 | 依据 |
|------|------|----------|------|
| **仓库内位移**（同 warehouse，短距离、无保管权变更） | `TaskTransit` 保护，**不建位置桶** | 仍在源库位 | P0004 原设计，简单可靠 |
| **跨仓库 / 跨站点调拨**（保管权变更、需可见可盘） | **真实 `in_transit` 位置桶**（`Zone.kind=in_transit`，`promisable=false`） | 过账进入桶 | **采纳 Q7 已验证实现** |

**硬性规则**：一次位移**只能**属于其中一种。若已过账进入在途桶，则源库位余额已为 0，
**不得**再施加 `protected_in_transit`（否则重复占用）；反之若用保护，则不得同时建桶余额。

**修正 2（`TaskTransit` 必须声明数量来源）**：

```text
TaskTransit.quantity_source ∈ { RESERVED, FREE }
  RESERVED — 本次搬运动用的正是已预占给某需求的库存（履约搬运）
             ⇒ 只转移预占的位置（源 reserved−q、目标 reserved+q），**不增加 protected_in_transit**
  FREE     — 本次搬运动用的是自由库存（整理/补货）
             ⇒ protected_in_transit += q，reserved 不变
```

**修正 3（`allocatable` 计算式，含来源约束）**：

```text
allocatable(location, identity) =
    0                                          if quality_status != AVAILABLE
    0                                          if location.zone.kind ∈ 非 promisable 集合（Q7 语义）
    max(0, on_hand - reserved - held - protected_free)   其中 protected_free 仅含 FREE 来源
```

> 负值仍视为数据错误（抛 `DataIntegrityError` 并进入对账），不静默取 0。

**必须给出的完整数量演算（R00 §五.B：100 件、预占 40、其中 40 开始搬运）**

场景设定：`BIN-01` 身份 `I1` `on_hand = 100`；`OUT-001` 已预占 40（`reserved = 40`）；现对一个移库任务搬运 40。

**(a) 搬运动用的正是那 40 件预占库存（`quantity_source=RESERVED`，如移到拣货面履约）**

| 时点 | on_hand@BIN-01 | on_hand@BIN-02 | reserved@BIN-01 | reserved@BIN-02 | protected_free | 全仓 allocatable |
|------|---------------|---------------|-----------------|-----------------|----------------|------------------|
| 初始 | 100 | 0 | 40 | 0 | 0 | 100−40−0−0 = **60** |
| 搬运中（保护登记，未过账） | 100 | 0 | 40（标记随货移动） | 0 | **0** | **60** |
| 到达确认（守恒过账） | 60 | 40 | 0 | **40** | 0 | (60−0)+(40−40) = **60** |

**(b) 搬运动用的是自由库存 40 件（`quantity_source=FREE`，如整理移位）**

| 时点 | on_hand@BIN-01 | on_hand@BIN-02 | reserved@BIN-01 | protected_free | 全仓 allocatable |
|------|---------------|---------------|-----------------|----------------|------------------|
| 初始 | 100 | 0 | 40 | 0 | **60** |
| 搬运中 | 100 | 0 | 40 | **40** | 100−40−0−**40** = **20** |
| 到达确认 | 60 | 40 | 40 | 0 | (60−40)+(40−0) = **60** |

**结论**：两种来源的**终态可用量都回到 60**（不变量），但中间态不同 ——
(a) 期间可用量保持 60（因为搬的就是已承诺的货），(b) 期间降到 20（40 件在途+40 件已承诺）。
**若不做来源区分**，原计算式在 (a) 会得到 `100−40−40=20`，即把同一批货扣了两次 → 这正是本轮要修的"重复占用"。

### ADJ-5 — 可用量异常检查语义统一（R00 §七 要求）

原 P0004 对"负可用量"只说"视为数据错误"，未定义统一异常。修正为单一语义：

| 检查 | 触发条件 | 异常 | 处理 |
|------|----------|------|------|
| 余额非负 | `on_hand < 0` | `InsufficientStock`（已实现） | 拒绝过账 |
| 预占/冻结超额 | `reserved+held+protected_free > on_hand` | `DataIntegrityError` | 拒绝本次操作 + 写对账差异 + 提升告警 |
| 可用量为负 | 计算式结果 < 0 | `DataIntegrityError` | 同上（不静默取 0） |
| 预占孤儿 | `reserved` 与开放预占记录之和不符 | 对账作业检出 | 生成 `ReservationMismatch`，禁止自动清零 |
| 在途双计 | 同一数量同时出现在在途桶余额与 `protected_free` | `DataIntegrityError` | 拒绝 + 对账 |

### ADJ-6 — 出库模型确认（R01 得到成熟实现验证）

**结论：P0004 R01 无需修改。** Q7 源码实读证明：

- `_confirm_pick()`：`post([−qty@src, +qty@staging])` → **守恒拣货**（与 R01 ③ 一致）
- `ship()`：`qty_change = −pl.qty`，`from_id = staging_location_id`（或退货区）→ **只从暂存扣减**（与 R01 ④ 一致）
- `allocate()` 只建预占与拣货任务，**不过账**（与 R01 ①② 一致）
- 取消：`putaway_stranded_stock()` 自动建上架任务把滞留库存回架（与 R01 取消回源一致）

补强项（ADAPT）：显式 `Allocation` 实体、显式 `StagingBinding`（Q7 靠 `delivery` 关联推导，多单共用暂存位时较弱）。

### ADJ-7 — 新增 `promisable()` 区域名单（采纳 Q7）

P0004 原设计只说"`STAGE` 库位 `allocatable=false`"。Q7 的做法更完整：**按 `Zone.kind` 维护非可分配名单**
（`packing / staging / in_transit / line_side / returns`）。修正为：
`Zone.promisable = kind ∉ {packing, staging, in_transit, line_side, returns}`，
`LocationType.allocatable` 保留为单点覆盖（用于个别格子例外）。

### ADJ-8 — 任务证据与接管历史（确认 BUILD）

Q7 的 `needs_supervisor` 只是**布尔当前态**，`note/device` 字段只是自由文本，**无接管链、无证据表**。
P0004 的 `TaskEvidence` / `ManualOverride` 确属新开发；但可沿用 Q7 的 `NeedsSupervisor` 异常驱动模式
（抛异常 → 任务进入待督导，而非静默降级）。

## 3. 质量状态映射（ADJ-2 附表）

| P0004 `quality_status` | 决定 `allocatable` | 可承载的 InvenTree 状态（经 `reason_code`） |
|---|---|---|
| `AVAILABLE` | 是 | OK；ATTENTION（已通知但未测试，仍可用） |
| `QUARANTINE` | 否 | QUARANTINED；ATTENTION 待检变体 |
| `BLOCKED` | 否 | DAMAGED；REJECTED；LOST（待调查） |
| `SCRAPPED` | 否 | DESTROYED |
| —（无对应） | — | RETURNED → 映射为 `QUARANTINE` + `reason_code=returned` |

## 4. D0007 / D0008 / D0009 最终建议（**保持 PROPOSED**）

> 依 P0004-R00 §七：「不得未经审批把三项 Decision 改为 ACTIVE」。以下为**基于复用分析的最终建议稿**。

### D0007（候选，最终建议）— `InventoryIdentity` 7 属性；状态与 HU 进键；变化走守恒转换过账

- **复用依据**：Q7 的 `(location, product, batch, owner)` 复合键验证了"键即身份"路线可行（4 属性子集）；
  InvenTree 的"状态是 item 字段、一物一行"验证了"状态必须参与身份区分"。
- **建议**：采用 7 属性键；**明确否决** Q7 的"质量状态放批次"（无法表达同批次拆分待检）。
- **新增约束**：序列号 `(product_id, serial_no)` 条件唯一 + `qty=1` CHECK（取自 InvenTree 模式）。
- **迁移**：4→7 属性，分步（M0–M5），见 roadmap §2.2。
- **状态**：PROPOSED（待项目负责人批准）。

### D0008（候选，最终建议）— HU 原生建模；内容由流水推导；Carrier 独立；堆叠独立建模

- **复用依据**：Q7 `Container` 的嵌套模型 + `CAN_HOLD` + 环检测 + **内容由流水推导** 可直接沿用；
  但 `Container.type` 混装器具与单元，需拆出 `Carrier`；堆叠在**两个候选中均不存在**（GAP，需 BUILD）。
- **建议**：
  1. HU 采用 Q7 的 `parent_id` 嵌套 + 类型矩阵 + 环检测 + 同仓库约束；
  2. **取消 `HUContent` 权威表**，内容由 `stock_ledger.container_id` 聚合（ADJ-3）；
  3. 新增 `Carrier`（BUILD，轻量）；
  4. 新增 `StorageStack/StackPosition/Accessibility`（BUILD，**无成熟参考**）；
  5. 新增 `hu_relation`（拆分/合并/换装历史，Q7 无）。
- **状态**：PROPOSED（待批）。

### D0009（候选，最终建议）— 派生量落库边界（含在途来源区分）

- **复用依据**：InvenTree 的 `unallocated_quantity` 是**计算属性**（源码：`unallocated_quantity()` 方法而非列），
  与 P0004 "`allocatable` 不落库"一致；Q7 的 `reserved` 落库但**可从开放行重建**，与"可重建缓存"一致。
- **建议**：
  - `on_hand`：落库（物化，可由流水重建）；
  - `reserved`：落库，**可从未关闭 `StockReservation` 重建**（ADJ-1）；
  - `held`：落库，可从未关闭 `StockHold` 重建；
  - `protected_in_transit`：**不落库**，由 `TaskTransit(state=PENDING, quantity_source=FREE)` 派生（ADJ-4 修正 2）；
  - `allocatable`：**不落库**，计算式含质量门槛 + `promisable` 区域门槛（ADJ-4 修正 3 / ADJ-7）。
- **状态**：PROPOSED（待批）。

## 5. 需写入 P0004 文档的修正清单（本轮已执行）

| 编号 | 修正 | 落地文件 |
|------|------|----------|
| ADJ-1 | 预占重建来源与释放幂等语义（引用 Q7 同构做法） | `wms-domain-model.md` §5.5 |
| ADJ-2 | 质量状态 4 门槛 + `reason_code`；否决"状态放批次" | `wms-domain-model.md` §5.2、§3.3 |
| ADJ-3 | 取消 `HUContent` 权威表，内容由流水推导 | `wms-domain-model.md` §4 |
| ADJ-4 | 在途分区策略 + `quantity_source` + 计算式修正 + 100/40/40 演算 | `wms-domain-model.md` §5.2/§6.4、`wms-lifecycles.md` §7.3 |
| ADJ-5 | 可用量异常检查语义统一（`DataIntegrityError` 等） | `wms-domain-model.md` §5.3 |
| ADJ-6 | 出库模型确认（不改）+ 补强项 | `wms-domain-model.md` §6.2 |
| ADJ-7 | `promisable()` 区域名单 | `wms-domain-model.md` §5.2、`wms-business-capabilities.md` §2 |
| ADJ-8 | 任务证据/接管历史确认 BUILD | `wms-capability-coverage.md` §12 |

## 6. 未验证 / 无法判定

| 项 | 状态 | 说明 |
|----|------|------|
| InvenTree 序列号并发测试类实跑 | 未验证 | 仅引用源码约束（条件唯一 + 建号锁），未宣称测试通过 |
| Q7 在途桶在多仓库真实场景表现 | 无法判定 | 无生产运行记录；ADAPT 需 P0004.1 实测确认 |
| Q7 `test_worker` 2 项失败 | 已知缺陷 | HTTP 头大小写；不影响复用决策，已在可靠性待办 |
| 堆叠/可达性在其它开源 WMS 是否存在 | 未审查 | 按 R00 §二"不开展无边界重新选型"，未扩大候选；标记 GAP |
