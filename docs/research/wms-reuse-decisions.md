# WMS 复用决策与 P0004 设计修正

> 状态：P0004-R00 交付物。基于 `wms-reuse-gap-matrix.md` 的真实源码证据。
> **本节修正 P0004 设计并给出 D0007/D0008/D0009 的最终建议（仍为 PROPOSED）。**

## 0. P0005.1 增补（2026-12-04）

本阶段只涉及"通用后端基础"，复用来源以成熟依赖为主，逐项依据见
`wms-reuse-provenance.md` §2：

- **DIRECT_REUSE（依赖）**：`argon2-cffi`（Argon2id）、`secrets`（令牌）、FastAPI/Pydantic（API 与校验）、
  SQLAlchemy/Alembic（模型与迁移）。
- **EQUIVALENT_DESIGN**：RBAC 数据模型（参考 InvenTree/Q7 语义）、会话与锁定策略、审批状态语义。
- **BUILD**：同事务审批核销、能力契约即 API 的信封与幂等证据、能力发现过滤（无外部等价物）。
- **NOT_USED**：独立 IdP 服务、异步任务队列、通用 BPMN 引擎。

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

### ADJ-1（F01 修订）— 预占：保留显式实体；**不采用** Q7 的 clamp 释放语义；重建契约重新定义

#### ADJ-1.1 先纠正上一轮的错误描述

上一轮写「释放语义采用 Q7 的 `max(0, reserved − qty)` —— 重复释放天然安全」。
**这句话是错的，必须撤回。** 源码事实（`api/wms/services/reservations.py:release()`）：

```python
balance.reserved = max(Decimal(0), balance.reserved - qty)
```

`max(0, …)` 只是一个**防御性下限**，防止出现负值；它**不是幂等机制**。反例（真实可构造）：

```text
① 余额键 K：on_hand=100, reserved=40（OUT-001 的预占 R1）
② 取消 OUT-001，release(R1, 40) → reserved = 40−40 = 0            ✓
③ OUT-002 分配 40 → reserved = 40（新的预占 R2）
④ 网络重试把 ② 的释放命令**再送一次** → max(0, 40−40) = 0        ✗ R2 被静默吃掉
```

Q7 之所以"看起来没问题"，是因为它的 `release_line()` 用的是**行剩余量**（`expected − actual`）且由
`release_task()` 只对 `OPEN_STATUSES` 行调用；但 `release()` 本身不改变行状态，
所以**同一开放行被重复释放仍然会二次递减**。Q7 在单预占/单键场景下不暴露，
在"同键多预占"场景下即为缺陷。**本设计不得把这个缺陷带进来。**

#### ADJ-1.2 FactoryFlow 的释放语义（修正后）

**三条硬性要求**：

1. **预占必须绑定唯一来源（F05 修正：两层模型）**：需求行 → `ReservationGroup`
   （一条需求行的"这次分配尝试"，按 `generation` 保留历史）；组内 → `ReservationAllocation`
   （1..N 条，每条一个余额键）。活跃期唯一性用**部分唯一索引**
   `(source_type, source_id, source_line) WHERE state IN ('open','partially_fulfilled')`，
   因此**同一条需求行可以从多个库位/批次/HU 分配**，且取消后重新分配不会被历史终态行卡住。
2. **每次预占状态变更必须有独立操作标识**：`ReservationCommand(command_ref UNIQUE, group_id,
   allocation_id, action, payload_hash)`（与 D0006 的 `PostingCommand` 同构）。
   重放同 `command_ref` + 同 `payload_hash` ⇒ 返回既有结果；
   同 `command_ref` + **不同** `payload_hash` ⇒ **`IdempotencyConflict`**。
3. **递减量来自分配行本身，不来自请求参数**：`remaining = allocation.qty − allocation.fulfilled_qty`，
   并受**状态守卫**：仅 `open` / `partially_fulfilled` 可释放；终态重放直接 no-op。
4. **三者同事务**：`ReservationCommand` 写入 + group/allocation 状态变更 + `stock_balance.reserved`
   更新必须在**同一事务**内，任一失败整体回滚。

```text
release(reservation_id, command_ref):
    cmd = idempotency_get(command_ref)
    if cmd: return cmd.result                       # 重放：直接返回，不动 reserved
    r = lock_row(StockReservation, reservation_id)  # SELECT ... FOR UPDATE
    if r.state not in (open, partially_fulfilled):
        record(cmd, result="already_terminal"); return  # 状态守卫，幂等
    remaining = r.qty - r.fulfilled_qty
    bal = lock_row(StockBalance, r.balance_key)
    if bal.reserved < remaining:
        raise DataIntegrityError(...)               # 不 clamp！数据错误必须暴露
    bal.reserved -= remaining
    r.state = released; r.released_at = now()
    record(cmd, result="released")
```

**与 Q7 的差异（必须显式记录）**：

| 项 | Q7 | FactoryFlow（本设计） |
|----|----|----------------------|
| 幂等键 | 无（依赖调用方不重放） | `ReservationCommand.command_ref` 唯一 |
| 递减量 | 调用方传 `qty` | 预占行剩余量 |
| 状态守卫 | 无（行状态不因释放而变） | 终态守卫 + no-op |
| 越界处理 | `max(0, …)` 静默 clamp | `DataIntegrityError`（暴露，不掩盖） |
| 多预占同键 | 可能互相蚕食 | 每预占独立，互不影响 |

**结论**：`max(0, reserved − qty)` **仅可**作为代码中的最后断言（若触发即报警），
**不得**作为语义实现。这一点已写入 `wms-domain-model.md` §5.5。

#### ADJ-1.3 `rebuild_reserved()` 契约（替代 Q7 的"全量清零"）

Q7 的实现是 `UPDATE stock_balance SET reserved = 0` 然后逐行累加。**不可机械复制**，原因：

- 清零与累加之间存在**可见窗口**，期间 `reserved=0` ⇒ 并发分配可以超发。
- 若中途异常，`reserved` 停留在部分重建状态（Q7 靠事务回滚兜底，但窗口问题仍在）。
- 无对账报告，无法判断"该不该自动修"。

FactoryFlow 契约（六条）：

| 条款 | 内容 |
|------|------|
| **R1 一致性快照** | 期望值在**单个聚合查询**内一次算出（按 `balance_key` 分组求和开放预占），或使用 `REPEATABLE READ` 事务；不允许"边读边写"。 |
| **R2 事务隔离** | 整个重建在**一个事务**内完成：取锁 → 读快照 → 比对 → 应用 → 审计 → 提交。失败则整体回滚，不留部分状态。 |
| **R3 并发写入保护** | 采用 **advisory lock 双模式**：预占写入路径（reserve/release）持 `pg_advisory_xact_lock_shared(ns, warehouse_id)`；重建持 `pg_advisory_xact_lock(ns, warehouse_id)`（排他）。⇒ 多个写入可并发，重建期间写入被阻塞且**不会观察到中间态**。 |
| **R4 应用方式** | 以"逐键绝对赋值"应用（`reserved := expected`），并对受影响的 `stock_balance` 行按 `balance_key` 确定性排序 `SELECT … FOR UPDATE`（沿用 P0003.1 确定性锁序，避免死锁）。**不做全局清零**。 |
| **R5 差异门禁与模式** | 默认 **`dry_run`**（只读 + 写运行记录）；`apply` 需显式授权（`authorized_by` + `reason` + `approved_mismatch_count`）。阈值默认 0：差异为 0 时 `apply` 为无操作；差异 >0 时**禁止自动 apply**，须 dry-run 出报告 → 人工审批 → 授权 apply。存在 `expected > on_hand` 时无条件中止。 |
| **R6 失败恢复** | 重建**幂等**（同一快照重算得同一结果），失败可直接重试；重试前必须重新取快照。数据错误中止时按 ADJ-5 处理，**不得**用重建掩盖。 |
| **R7 中止证据持久化** | `apply` 中止时应用事务整体回滚，故 `ReservationRebuildRun` + 失败审计必须用**独立事务**在回滚后写入（唯一允许的跨事务审计场景，需代码注释说明）。成功路径仍与 apply 同事务。 |

**写审计**：每次重建写一条 `AuditEvent(action="stock.reservation_rebuild", outcome, reason_code,
metadata={keys_checked, keys_changed, mismatch_count, aborted})`，与重建**同事务**。

#### ADJ-1.4 与 Q7 的复用关系（明确）

| 复用什么 | 不复用什么 |
|----------|-----------|
| ✅ "预占是可重建的派生量"这一核心判断 | ❌ 全量清零 + 逐行累加的实现 |
| ✅ 重建来源是"开放预占记录"而非余额反推 | ❌ 无锁无门禁的静默修复 |
| ✅ 分配排序（FEFO→FIFO→路径）与 `with_for_update` | ❌ `max(0, …)` 作为释放语义 |

**落地**：`docs/domain/wms-domain-model.md` §5.5（释放语义）、§5.7（重建契约）。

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
2. 更严重：P0004 原 `allocatable = on_hand - reserved - held - protected_in_transit`
   （该别名已废弃，统一为 `protected_free`，见 ADJ-3b），
   若"正在搬运的正是已预占的库存"，则同一数量被 `reserved` 与该在途量**各减一次** → 可用量被低估（重复占用）。

**修正 1（分区策略，二选一，不得混用）**：

| 场景 | 策略 | 余额位置 | 依据 |
|------|------|----------|------|
| **仓库内位移**（同 warehouse，短距离、无保管权变更） | `TaskTransit` 保护，**不建位置桶** | 仍在源库位 | P0004 原设计，简单可靠 |
| **跨仓库 / 跨站点调拨**（保管权变更、需可见可盘） | **真实 `in_transit` 位置桶**（`Zone.kind=in_transit`，`promisable=false`） | 过账进入桶 | **采纳 Q7 已验证实现** |

**硬性规则**：一次位移**只能**属于其中一种。若已过账进入在途桶，则源库位余额已为 0，
**不得**再施加 `protected_free`（否则重复占用）；反之若用保护，则不得同时建桶余额。

**修正 2（`TaskTransit` 必须声明数量来源）**：

```text
TaskTransit.quantity_source ∈ { RESERVED, FREE }
  RESERVED — 本次搬运动用的正是已预占给某需求的库存（履约搬运）
             ⇒ 只转移预占的位置（源 reserved−q、目标 reserved+q），**不增加 protected_free**
  FREE     — 本次搬运动用的是自由库存（整理/补货）
             ⇒ protected_free += q，reserved 不变
```

**修正 3（`allocatable` 计算式，F08 最终版）**：

```text
allocatable(location, identity):
    if quality_status != AVAILABLE   → 0      # 门槛先行，不参与减法
    if zone.promisable == false      → 0      # 门槛先行，不参与减法
    raw_available = on_hand - reserved - held - protected_free   # protected_free 仅含 FREE 来源
    if raw_available < 0: raise DataIntegrityError(...)          # 暴露，不 clamp
    allocatable = raw_available
```

> **F08 更正**：上一版写 `max(0, …)`，与"负值必须抛 `DataIntegrityError`"自相矛盾
> （clamp 会让异常永远不触发）。现已去掉 `max(0, …)`，改为先算 `raw_available` 再判定。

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

## 4. D0007 / D0008 / D0009 最终候选文本（**PROPOSED，未获批**）

> 依 P0004-R00 §七：「不得未经审批把三项 Decision 改为 ACTIVE」。
> 以下为**可直接提交审批的最终候选文本**。

### D0007（候选，最终）— 库存身份显式化为 `InventoryIdentity`

- **决策事项**：库存唯一性维度。
- **备选**：(a) 维持 `(location, product, batch)`；(b) 显式 7 属性身份 + 余额键分离。
- **最终决定（建议）**：(b)。身份键 = `(owner_id, product_id, uom, lot_id, serial_id,
  quality_status, hu_id)`，**全部不可变**；余额键 = `(location_id, identity_id)`，同一身份可分布多库位。
- **变化机制**：质量状态 / HU 归属 / 散货合并 / 拆分 / 换装，一律走
  「**同库位守恒流水对** `−q@old / +q@new` + 溯源记录」，禁止 `UPDATE identity`。
- **约束**：`UNIQUE(owner_id, product_id, uom, lot_id, serial_id, quality_status, hu_id)`
  （`NULLS NOT DISTINCT`）；`serial_id IS NOT NULL ⇒ qty=1 ∧ qty_change∈{−1,+1}`；
  `UNIQUE(location_id, identity_id)`。
- **复用依据**：Q7 的 4 属性键（`d0b1cbe` `models/stock.py`）验证"键即身份"可行；
  InvenTree 的 `StockItem` 验证"状态必须参与身份区分"（`stock/models.py`、`status_codes.py`）。
- **明确否决**：Q7 把质量状态放在 `Batch` 上（无法表达"同批次部分待检"）。
- **影响范围**：`stock_balance` 主键、`stock_ledger` 增加 `identity_id`、分步迁移（M0–M5）。
- **复审条件**：P0004.1 迁移完成后，若发现身份维度不足（如需要 `grade`/`supplier_lot` 进键）再议。
- **当前状态**：**PROPOSED（待项目负责人批准）**

### D0008（候选，最终）— HU 原生建模、内容由流水推导、Carrier 与堆叠独立

- **决策事项**：容器、器具与物理摆放如何建模。
- **最终决定（建议）**：
  1. HU 采用 **`parent_id` 自引用嵌套** + `HUType` 承接矩阵（`CAN_HOLD`）+ **环检测** + 同仓库约束；
  2. **不建 `HUContent` 权威表**：内容由 `stock_ledger` 按 `hu_id` 聚合推导（`HAVING SUM<>0`），
     可选物化视图仅作缓存；
  3. **新增 `hu_relation`**（split/merge/repack/load/unload，只追加）承载历史；
  4. **`Carrier` 独立实体**（物理器具，可跨 HU 复用）；
  5. **`StorageStack` / `StackPosition` / `Accessibility` 独立建模**（三层：物理堆叠 ≠ 容器嵌套）。
- **明确否决**：用 HU 嵌套表达"托盘叠托盘"（会破坏追溯与承重语义）。
- **复用依据**：Q7 `services/containers.py`（`nest/unnest/move/descendants/contents/CAN_HOLD`，
  `d0b1cbe`）已验证嵌套 + 环检测 + 流水推导内容 + family 级守恒搬运；`Carrier` 与堆叠**四候选均无**（GAP）。
- **影响范围**：新增 5 张表；`stock_ledger.hu_id` 外键。
- **复审条件**：若 P0004.1 实测发现流水推导内容性能不达标，再评估物化视图策略。
- **当前状态**：**PROPOSED（待批）**

### D0009（候选，最终）— 派生量落库边界

- **决策事项**：余额表存哪些派生量。
- **最终决定（建议）**：

| 量 | 是否落库 | 权威来源 |
|----|----------|----------|
| `on_hand` | ✅ 物化 | `stock_ledger` |
| `reserved` | ✅ 可重建缓存 | 开放 `StockReservation` |
| `held` | ✅ 可重建缓存 | 开放 `StockHold` |
| `protected_free` | ❌ | `TaskTransit(state=PENDING, quantity_source=FREE)` |
| `allocatable` | ❌ | 计算式（质量门槛 + `promisable` 门槛 + 减法） |

- **计算式（唯一版本，F08）**：
  ① `quality_status != AVAILABLE` ⇒ `allocatable = 0`（门槛先行）；
  ② `zone.promisable == false` ⇒ `allocatable = 0`（门槛先行）；
  ③ 否则 `raw_available = on_hand − reserved − held − protected_free`；
  ④ `raw_available < 0` ⇒ **`DataIntegrityError`**；否则 `allocatable = raw_available`。
  **禁止 `max(0, …)`**——clamp 会使第 ④ 步的异常永不触发（`docs-check` C18）。
- **复用依据**：InvenTree 的 `unallocated_quantity` 是**计算属性而非列**
  （`stock/models.py:1921`），佐证"可用量不落库"；Q7 的 `reserved` 落库但可从开放行重建
  （`reservations.py:rebuild_reservations`），佐证"可重建缓存"。
- **明确否决**：把 `allocatable` 落库（第四个可漂移字段，五条路径都需维护）。
- **复审条件**：若查询性能不达标，可加物化视图，但**不得**成为业务写入目标。
- **当前状态**：**PROPOSED（待批）**

## 4.5 P0004.1 模块级复用映射（F04）

> 供 P0004.1 立项使用：每个模块的**源码位置 / 复用方式 / 必要改造 / 验收场景**。
> `← Q7` / `← InvenTree` 表示参考来源（除已标注 COPIED/ADAPTED 者外，均为 EQUIVALENT_DESIGN）。

| P0004.1 模块 | 参考源码（固定版本） | 复用方式 | 必要改造 | 验收场景 |
|--------------|---------------------|----------|----------|----------|
| **M1 结构主数据**（Site/Warehouse/Zone/Location） | Q7 `models/structure.py`（`d0b1cbe`）；InvenTree `stock/models.py` MPTT `StockLocation`（`4ec5758`） | ADAPT | 库区层级改为 MPTT；`LocationType` 枚举化；`capacity` 拆多维度；`Zone.promisable` + 覆盖 | S-01、S-11 |
| **M2 物料与批次** | Q7 `models/product.py`（`Product`/`ProductBarcode`/`Batch`） | ADAPT | `Batch` 关联为 `lot_id` 外键；质量状态迁到身份（ADJ-2） | S-03、S-17 |
| **M3 Owner** | InvenTree `users/models.py:Owner` + `get_location_owner()` | ADAPT | Owner 进身份键（取自 Q7） | 同库位两 owner 分账 |
| **M4 序列号** | InvenTree `stock/models.py:514-529`（条件唯一）+ `_lock_serial_numbers()`（792-806） | ADAPT | Django 约束 → PostgreSQL 部分唯一索引；`qty=1` CHECK | 并发建号仅一成功 |
| **M5 UOM 换算** | **无参考（GAP）** | BUILD | 可逆换算链 + 不可逆拒绝 | 换算可逆测试 |
| **M6 InventoryIdentity** | Q7 4 属性键（ADAPT 思路） | DESIGN_REUSE | 4→7 属性；一对多余额位置；守恒转换过账 | 同 SKU 不同状态分账；S-05 同身份两位置 |
| **M7 HU 与嵌套** | Q7 `services/containers.py`（`nest/unnest/move/descendants/contents/CAN_HOLD/make_sscc`） | ADAPT | `container_id` 字符串 → `hu_id` 外键；新增 `hu_relation`；新增 `Carrier` | S-03、S-14、整托移动守恒 |
| **M8 物理堆叠** | **无参考（GAP）** | BUILD | `StorageStack`/`StackPosition`/`Accessibility` + 重排任务 | S-11 两层堆叠 + IBC |
| **M9 统一过账扩展** | 已落地 `domain/posting.py`（ADAPTED_CODE，源自 Q7 `services/ledger.py`） | DIRECT_REUSE | 增加 `identity_id` + `hu_id`；`conserving` 用于转换 | 现有 19 项 + 转换用例 |
| **M10 预占与释放** | Q7 `services/reservations.py`（`allocate/release/rebuild_reservations`） | ADAPT（**否决 clamp 与全量清零**） | 两层 `ReservationGroup` + `ReservationAllocation`（F05，支持跨余额键分配与取消后重新分配）；`ReservationCommand` 幂等 + payload_hash 冲突；状态守卫；advisory lock 双模式 + dry-run/apply（F06） | S-07、S-15；释放重放不吃新预占；同需求行跨两库位分配 |
| **M11 冻结 StockHold** | **无参考（GAP）** | BUILD | 原因/责任/期限/作用域 + 释放留痕 | S-07 |
| **M12 入库与收货** | Q7 `documents.py:Receipt/ReceiptLine` + `tasks.py:_confirm_receive` | ADAPT | 独立 `ReceiptVariance`（类型/裁决/审批） | S-02 |
| **M13 上架** | Q7 `services/putaway.py:suggest()`（4 规则链） | ADAPT | 增加容量/混放/堆叠可达性校验 | S-01、S-11 |
| **M14 移库/补货** | Q7 `tasks.py:_confirm_move`（守恒）+ `Product.pickface_min/max` | DIRECT_REUSE / ADAPT | 在途 `quantity_source` 区分（F01/ADJ-4） | S-04、S-15 |
| **M15 出库（分配/拣货/发运/暂存）** | Q7 `services/outbound.py`（`staging_location`/`_pick_finished`/`ship`/`stranded_at_staging`/`putaway_stranded_stock`） | ADAPT | 显式 `Allocation` + 显式 `StagingBinding`（Q7 靠 delivery 推导） | S-05、S-06g、S-18 |
| **M16 盘点** | Q7 `tasks.py`（count 任务 + 短拣自动建盘点）+ `blind_counts` | ADAPT | 独立 `CountPlan`/`CountVariance`/`CountAdjustment`（审批≠过账） | S-08、S-19 |
| **M17 逆向** | Q7 `outbound.py:came_back` + `returns` 区 | ADAPT | 退货默认进待检；拒收引用原收货行 | S-12 |
| **M18 任务引擎** | Q7 `models/task.py` + `services/tasks.py`（单表 13 类、行级部分完成、`NeedsSupervisor`、`COMPLETION_HOOKS`） | ADAPT | 新增 `TaskEvidence`、`ManualOverride`、`TaskTransit`（Q7 无） | S-10、S-04c |
| **M19 在途** | Q7 `services/transfers.py`（`in_transit_location` + `close_variance`） | ADAPT | 分区策略（仓库内保护 / 跨仓桶）；`quantity_source`；禁双计 | S-16 |
| **M20 审计扩展** | 已落地 `audit/`（同事务写入）；语义参考 Q7 `AuditLog` + InvenTree `AuditLogEntry` | DESIGN_REUSE | 增加业务状态转换与接管链留痕 | S-04/S-09/S-10 |
| **M21 事件/插件/Adapter** | Q7 `models/integration.py` + `services/events.py`；InvenTree `plugin/` | DESIGN_REUSE | 契约与语义复用，实现自研 | 插件不得绕过过账 |
| **M22 迁移工具** | 无参考 | BUILD | `verify_invariants`/`backfill_identity`/`shadow_compare`/`reconcile` | G1.2/G1.2b 关口 |

**统计**：`ADAPT` 13 个模块、`DESIGN_REUSE` 3、`DIRECT_REUSE` 2（含已落地）、**`BUILD` 4**
（UOM 换算、物理堆叠、StockHold、迁移工具）。
**确需新开发的模块占比 4/22 ≈ 18%**，其余 18 个模块有成熟实现可参照。

> 说明：`q7-reuse-manifest.md`（P0003 交付）登记的是**已落地的代码级复用**；
> 本表登记的是**P0004.1 计划级映射**。两者不冲突，前者是后者的子集。

## 4.6 代码复用与等价设计的区分（F04）

| 类别 | 数量 | 明细 |
|------|------|------|
| **COPIED**（实际复制源码/DDL） | 1 | `0001_initial.py` 的 `block_change()` 触发器 + `stock_ledger_append_only`（Q7 `0001_skeleton.py:347-366`） |
| **ADAPTED_CODE**（改写实现） | 2 | `domain/posting.py`（Q7 `services/ledger.py`）；`domain/models.py` 的 Ledger/Balance 结构（Q7 `models/stock.py`） |
| **EQUIVALENT_DESIGN**（仅语义借鉴） | 13+ | 见 `docs/research/wms-reuse-provenance.md` §2 |
| **NOT_USED** | 7 组 | 见同文件 §3 |

许可证与来源记录：`docs/research/wms-reuse-provenance.md`。
**义务待办（P0004.1）**：根目录 `THIRD_PARTY_NOTICES.md`（集中 MIT 文本与来源 commit）。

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
| **F01** | 撤回 Q7 `max(0, reserved−qty)` 描述；预占唯一来源 + `ReservationCommand` 幂等 + 状态守卫 + 不 clamp；`rebuild_reserved()` 六条契约 | `wms-domain-model.md` §5.5.1/§5.5.2、本文件 ADJ-1.1–1.4 |
| **F02** | HU 内容权威来源：三实体引用关系 + 唯一重建 SQL + 五类操作语义 + 与 Q7 对照 | `wms-domain-model.md` §4.1b |
| **F03** | 术语统一为 `protected_free`（废弃 `protected_in_transit`）+ 公式/不变量同步 + `Zone.promisable` 默认配置与受控覆盖 | `wms-domain-model.md` §5.2/§5.2.1/§5.3、`wms-lifecycles.md`、`wms-business-capabilities.md` |
| **F04** | D0007–D0009 最终候选文本 + P0004.1 模块映射（22 模块）+ COPIED/EQUIVALENT 区分 | 本文件 §4、§4.5、§4.6、`wms-reuse-provenance.md` |

## 6. 未验证 / 无法判定

| 项 | 状态 | 说明 |
|----|------|------|
| InvenTree 序列号并发测试类实跑 | 未验证 | 仅引用源码约束（条件唯一 + 建号锁），未宣称测试通过 |
| Q7 在途桶在多仓库真实场景表现 | 无法判定 | 无生产运行记录；ADAPT 需 P0004.1 实测确认 |
| Q7 `test_worker` 2 项失败 | 已知缺陷 | HTTP 头大小写；不影响复用决策，已在可靠性待办 |
| 堆叠/可达性在其它开源 WMS 是否存在 | 未审查 | 按 R00 §二"不开展无边界重新选型"，未扩大候选；标记 GAP |
| Q7 `release()` 在多预占同键下的实际后果 | 源码推断 | 本文 ADJ-1.1 给出可构造反例，但**未在 Q7 上实测复现**；结论基于代码逻辑，不改写为"已验证缺陷" |
| Q7 `rebuild_reservations()` 在并发写入下的行为 | 源码推断 | 其"清零+累加"存在可见窗口，**未实测**；本设计据此改为 advisory lock + 绝对赋值 |


## P0005.4 复用与自研边界（策略层）

| 能力 | 决策 | 说明 |
|---|---|---|
| 空间与距离数据 | **DESIGN_REUSE**（扩展既有实体） | 坐标/距离作为 `Location`/`Zone`/`Workstation` 的附加属性；不引入 GIS 依赖；直线距离与通行距离分列 |
| ABC 分类 | **BUILD（轻量）** | 仅按累计贡献率分档，标准且可在 30 行内解释；无开源依赖必要 |
| 库位评分 | **BUILD（轻量、确定性）** | 两阶段：复用既有物理合法性；评分是显式加权和 + 排序，未引入求解器（筛选/排序/分组不构成优化问题） |
| 补货 | **ADAPT**（Q7 水位思想） | 复用既有 `WarehouseTask` 与守恒过账；水位/批量模型自建，无外部依赖 |
| 波次/分区 | **DESIGN_REUSE**（复用出库模型） | 释放逐单复用 allocate/reserve/pick；波次仅组织订单，不复制库存事实 |
| 布局优化 | **BUILD（贪心、可解释）** | 明确规则 + 合法目标推荐；未引入 OR-Tools/NetworkX（无路径或装箱求解需求） |
| 新增第三方依赖 | **无** | 本阶段未新增依赖，故许可证清单不变 |
