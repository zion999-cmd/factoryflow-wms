# 标准 WMS 业务场景

> 状态：**DESIGNED**（P0004 设计阶段）。场景描述**预期行为**，用于后续实施验收；
> 当前**没有任何一个场景已实现**（除 S-13 描述的过账原语本身）。
> 逐项实现状态见 `wms-capability-coverage.md`。

## 0. 场景编写约定

每个场景给出：初始数据、执行步骤、期望结果（单据/任务/余额/流水/审计）、异常路径、验收判据。
`S-xx` 为场景编号；`CAP-xxx` 为能力编号（见 `wms-capability-coverage.md`）。

**验收判据的书写规则**（P0004 §9.3）：不得用 `N passed` 代替业务结果；
每个场景必须以「单据状态 + 任务状态 + 库存余额 + 流水条数/方向 + 审计条目」五元组收口。

---

## S-01 完整入库 → HU 建立 → 上架 → 库存可用

**能力**：CAP-IN-001、CAP-HU-001、CAP-PA-001、CAP-INV-001

**初始数据**
- 仓库 `WH1`，库区 `BULK`，库位 `DOCK-01`(收货位)、`BIN-01`(存储位，容量 2 托)
- 物料 `P-100`（批次管控，基本单位 EA），包装规格 `1 托 = 100 EA`
- 入库通知 `IN-001`：`P-100` × 200 EA，批次 `L-001`

**步骤**
1. 下发 `IN-001` → `open`
2. 到货登记 → `arrived`
3. 收货：2 托各 100 EA，装载到 HU `HU-01`、`HU-02` → 收货过账
4. 生成上架任务 `PA-001`（建议 `BIN-01`）
5. 执行上架，确认 `BIN-01`
6. 上架过账

**期望结果**

| 维度 | 期望 |
|------|------|
| 单据 | `IN-001` = `received`；`Receipt` = `received` |
| HU | `HU-01`/`HU-02` = `stored`，`location = BIN-01`，`parent = null`，各含 `P-100 × 100` |
| 任务 | `PA-001` = `posted`，`evidence` 含扫描记录 |
| 余额 | `(BIN-01, owner=DEFAULT, P-100, lot=L-001, status=AVAILABLE)` `on_hand=200`；`(DOCK-01, …)` `on_hand=0` |
| 流水 | 4 条：`receipt +100`×2（→ DOCK-01）、`move -100/+100`×2（DOCK→BIN）；或按实现合并为 `receipt 200` + 守恒 `move`。**净流向 BIN-01 +200** |
| 审计 | `inbound.receive`×2、`putaway.post`×2，均带 `actor`、`correlation_id` |
| 不变量 | 流水总和 = 余额；`reserved=0`、`held=0` |

**异常路径**
- 目标库位容量不足 → `PA-001.exception`，重新建议 `BIN-02`，不产生错误过账
- 收货位未清空即确认上架 → 拒绝（位置一致性强约束）

---

## S-02 部分收货、超收、短收及差异关闭

**能力**：CAP-IN-002、CAP-IN-003

**初始数据**：`IN-002` 需求 `P-200 × 100`；实际到货分两批 60 + 55（超收 15）。

**步骤与期望**

| 步骤 | 期望 |
|------|------|
| 收 60 | 单据 `partially_received`；余额 +60；流水 `receipt +60` |
| 收 55（超收 15） | 生成 `ReceiptVariance(over_receipt, 15)`，单据 `variance_pending` |
| 差异裁决「接受」 | 过账 +55 全额；单据 `closed`；余额 115；审计 `variance.accept` |
| 差异裁决「拒绝超收」 | 过账 +40（只收需求内），超收 15 **不入库**（退货/暂存）；余额 100 |

**短收**：需求 100，实收 80 → `ReceiptVariance(short_receipt, 20)` → 审批「短收关闭」→
单据 `closed`、余额 80、审计记录 `reason_code=short_receipt`。

**关键判据**：差异必须**独立成记录**，禁止用「调整数量」掩盖；超收默认拒绝（阈值可配）。

---

## S-03 混合 SKU / 混装 HU 与批次追溯

**能力**：CAP-HU-002、CAP-HU-004、CAP-INV-003

**初始数据**：托盘 `HU-10`（HUType=pallel，允许混装）；目标库位允许混放。

**步骤**
1. 装载 `P-1 / L-A × 50`、`P-1 / L-B × 30`、`P-2 × 20`
2. 封箱 → `sealed`
3. 上架 `BIN-05` → `stored` + 过账

**期望**
- HU 内容清单 3 条，各自独立 `InventoryIdentity`（批次不同 → 不同身份）
- 余额 3 条（同库位、同 owner、不同 `lot`/`product`）
- 流水 3 条 `receipt`（或合并为守恒 move 3 组）
- 查询「`HU-10` 上的全部库存」→ 3 条；
  查询「`L-A` 的全部位置」→ 1 条

**异常**：目标 HUType 为 `单品托` → 装载第 2 个 SKU 时拒绝（`mixing_policy` 违反）。

---

## S-04 库位间移库：执行中取消、部分完成、确认异常

**能力**：CAP-MV-001、CAP-MV-002、CAP-TASK-003

| 子场景 | 步骤 | 期望 |
|--------|------|------|
| S-04a 正常 | `A→B` 30 | 任务 `posted`；余额 A-30/B+30；流水 2 条同 `command_ref`；净零 |
| S-04b 执行中取消 | 未确认前取消 | 任务 `cancelled`；**无流水**；余额不变 |
| S-04c 部分完成（多行） | 行1 过账、行2 中断 | 任务 `partially_posted`；行1 有流水，行2 无；余额仅行1 变化 |
| S-04d 确认异常 | 目的库位被冻结 | 任务 `exception`；**无流水**；余额不变；审计记录 `reason_code=location_blocked` |
| S-04e 已过账后撤销 | 要求撤销 | 拒绝直接撤销；生成**补偿** `B→A` 移库；流水 4 条，净零；审计 `move.compensate` |

**关键判据**：`confirmed`（现场）与 `posted`（库存）分离；已过账事实不可删除（INV-1）。

---

## S-05 出库：分配 → 预占 → 拣货 → 发运（R01 固定模型）

**能力**：CAP-OUT-001..005、CAP-OUT-009

**初始数据**
- 库位 `BIN-01`、`STAGE-01`（`LocationType=shipping_staging`, `allocatable=false`）
- 身份 `I1` = (`DEFAULT`, `P-1`, `EA`, lot `L-1`, `AVAILABLE`, 无 HU)，`BIN-01` `on_hand = 100`
- 出库单 `OUT-001` 需求 40

**步骤与数量变化（唯一口径，其他文档与此一致）**

| 步骤 | 单据状态 | 操作 | 过账 | BIN on_hand/reserved | STAGE on_hand/reserved | 全仓 on_hand | 全仓 allocatable |
|------|----------|------|------|----------------------|------------------------|--------------|------------------|
| 初始 | `open` | — | — | 100 / 0 | 0 / 0 | 100 | 100 |
| ① 分配 40 | `allocated` | `Allocation(A-1)` | **无** | 100 / 0 | 0 / 0 | 100 | 100 |
| ② 预占 40 | `allocated` | `ReservationGroup(R-1)` + `ReservationAllocation(40)` | **无** | 100 / **40** | 0 / 0 | 100 | **60** |
| ③ 拣货确认 40 | `picking → picked` | `PickTask.posted` | ✅ `CMD-PICK-1`：`−40@BIN`, `+40@STAGE`（守恒） | **60 / 0** | **40 / 40** | **100** | **60** |
| ④ 发运确认 40 | `packed → shipped` | `Shipment` | ✅ `CMD-SHIP-1`：`−40@STAGE` | 60 / 0 | **0 / 0** | **60** | 60 |
| ⑤ 关闭 | `closed` | — | — | 60 / 0 | 0 / 0 | 60 | 60 |

**期望结果**

| 维度 | 期望 |
|------|------|
| 单据 | `OUT-001` = `closed`（经 `allocated→picking→picked→packed→shipped`） |
| 任务 | `PickTask` = `posted`，含扫描证据 |
| 暂存绑定 | `StagingBinding(OUT-001/line-1, I1, 40)` 于发运时关闭（`fulfilled`） |
| 流水 | **3 条 / 2 个命令**：`pick_out −40`、`pick_in +40`（同 `CMD-PICK-1`）、`ship −40`（`CMD-SHIP-1`） |
| 预占 | 终态 `reserved=0`（来源预占已转移到暂存并履约） |
| 审计 | `allocation.create`、`reservation.create`、`pick.post`、`ship.post`，含 `actor`/`correlation_id` |
| 不变量 | INV-9（拣货守恒）、INV-10（只从 STAGE 发运）、INV-11（暂存必有绑定）、INV-12（reserved ≤ on_hand） |

**关键判据**：分配/预占**不产生流水**；拣货**不改变全仓总量**；只有发运减少全仓总量；
`STAGE` 库位 `allocatable=false`，暂存库存不可能被再次分配。

**异常路径**
- 若误将 `ship` 直接作用于 `BIN-01` → 拒绝（INV-10）
- 若拣货后未建 `StagingBinding` → 过账事务拒绝（INV-11）

## S-06 库存不足、重复分配、重复扫描、并发

**能力**：CAP-ENG-011（并发扣减原语，BASELINE）、CAP-OUT-006、CAP-OUT-007、CAP-OUT-010

| 子场景 | 初始 | 操作 | 期望（数量 + 状态 + 流水） |
|--------|------|------|---------------------------|
| S-06a 库存不足 | `BIN-01` available 100；需求 150 | 分配 | 分配 100；单据 `partially_allocated`；预占 100；**无流水**；剩余 50 待补；**不得**负库存 |
| S-06b 重复分配 | 已分配 40（`A-1`） | 同 `command_ref` 重复分配 | 幂等；预占仍 40；**无第二条预占** |
| S-06c 重复扫描 | 拣货行已 `posted` | 再次确认同行 | 幂等；`pick` 只过账一次；流水仍 2 条 |
| S-06d 并发扣减 | 余量 10 | 两单各发 6（同一 `BIN`） | 恰一单成功，另一单 `InsufficientStock`；终值 4；不超卖（**过账原语已实现**） |
| S-06e 并发首建余额 | 无该键余额 | 两并发各 +100 | 单行余额 200（**已实现，RB-001 修复**） |
| S-06f 对向移库并发 | A/B 各有 100 | A→B 与 B→A 同时 | 确定性锁序避免死锁；均成功；净零（**已实现**） |
| S-06g 暂存再分配尝试 | 暂存 40 且已绑定 OUT-001 | 用该暂存分配给 OUT-002 | **拒绝**（`STAGE.allocatable=false` + `StagingBinding` 占用）；审计 `reason_code=staging_not_allocatable` |

**判据**：并发必须有真实多线程证据；`allocatable` 全程 `>= 0`（INV-12/INV-13）。

## S-07 冻结库存不可分配，解冻后恢复可用

**能力**：CAP-INV-006、CAP-INV-007

**步骤与期望**

| 步骤 | 期望 |
|------|------|
| `BIN-01` `P-1` 100，冻结 30（`StockHold`，原因 `quality_check`） | `held=30`，`available=70` |
| 分配 80 | 拒绝/仅分配 70（`allocatable` = raw_available = 100−0−30−0 = 70）；审计 `reason_code=insufficient_available` |
| 解冻 30 | `held=0`，`available=100`；审计 `hold.release` |
| 再分配 80 | 成功，预占 80，`available=20` |

**判据**：`reserved + held <= on_hand` 全程成立（INV-2）；冻结不得以「改 status 字段」实现。

---

## S-08 盘点差异 → 审核 → 过账 → 对账

**能力**：CAP-CNT-001..005

**初始数据**：`BIN-07` 账面 `P-9 = 50`。

| 步骤 | 期望 |
|------|------|
| 创建盘点计划（冻结该库位） | `CountPlan.scheduled → frozen`；`StockHold` 生效 |
| 实盘录入 47 | `CountTask.counted`；**余额仍 50**（实盘不过账） |
| 差异 -3 | `CountVariance(-3)`；计划 `review` |
| 审批通过 | `CountAdjustment.approved`（**仍未过账**） |
| 调整过账 | 流水 `count_adjustment -3`；余额 47；计划 `closed`；冻结自动释放 |
| 对账 | `sum(ledger) == balance`；审计含审批人与原因码 |

**异常**：差异超阈值 → 强制复盘（`recount_required`）；审批被驳回 → 回到 `counting`，
不产生任何流水。

---

## S-09 已过账业务的补偿与撤销

**能力**：CAP-INV-004、CAP-TASK-005

| 子场景 | 期望 |
|--------|------|
| S-09a 撤销已收货 | 不允许删除流水；生成 `return_to_supplier` 过账（负向），单据状态 `reversed` |
| S-09b 撤销已上架 | 生成 `move`（BIN→DOCK）补偿；不修改原流水 |
| S-09c 撤销已发运 | **禁止**直接撤销；走退货流程 `ReturnOrder` → 重新入库待检 |
| S-09d 审计 | 每次补偿写 `AuditEvent(action=..., reason_code=compensation)` + 引用原 `command_ref` |

**判据**：`StockLedger` 行数只增不减；撤销后仍满足 `sum(ledger) == balance`。

---

## S-10 执行中断、人工接管、恢复与最终状态核对

**能力**：CAP-TASK-004、CAP-TASK-005

| 步骤 | 期望 |
|------|------|
| 拣货任务执行中设备故障 | 任务 `exception`；**无流水** |
| 人工接管 | `manual_override`，记录 `from_actor/to_actor/at/evidence` |
| 恢复执行 | `resumed`；继续拣货 |
| 人工确认 | `confirmed`（附人工证据） |
| 过账 | `posted`；流水 `pick`；审计含接管链 |
| 放弃 | `abandoned`（审批）；已拣库存回库（补偿）；单据 `partially_allocated` 保持 |

**判据**：接管全程可追溯；中断期间**不得**出现「任务完成」或「库存已过账」的伪状态。

---

## S-11 司能参考实施适配检验（仅验证扩展能力）

**能力**：CAP-PLG-001（Plugin 编排）、CAP-HU-005（非标准载具）

**流程**：包材卸货 → 中转仓 → 包材仓 → 线边缓存。

**检验点**

| 检验点 | 期望（标准模型即可表达） |
|--------|--------------------------|
| 卸货区→中转仓 | 标准入库 + 上架（收货位 → 暂存位） |
| 中转仓→包材仓 | 标准移库（守恒），无客户专用字段 |
| 包材仓→线边缓存 | 标准移库；**按班次节拍补料**由 Plugin 编排调用的标准补货任务 |
| 随机成品仓 | 标准：库位无固定对应，靠 HU + 分配策略 |
| 两层堆叠 | 标准：**`StorageStack` + `StackPosition`**（托叠托，物理堆叠）——**不是** HU 嵌套。取下层需先判断 `Accessibility=BLOCKED_BY_ABOVE` 并执行重排 |
| 非标准载具（IBC/桶） | 标准：HUType 非立方体 + 承重/体积容量维度 + `StackPosition.weight_limit` |
| 线边缓存区 | 标准：LocationType=line_side + 容量上限 |

**禁止项**：Core 中不得出现 `sineng`/`qishi`/`hikrobot` 命名或 `if customer == ...` 分支。
线边节拍补料只能以 Plugin 调用标准补货能力实现。

**结论（设计层）**：标准模型字段足以表达上述场景；若实施中发现需扩展，须以候选 Decision 提出，
不得私自改 Core。

---

## S-12 退货与逆向

**能力**：CAP-RET-001..003

| 子场景 | 期望 |
|--------|------|
| 客户退货入库 | `ReturnOrder` → `ReturnReceipt` → 过账进 `QUARANTINE`（**默认不可用**） |
| 质检通过 | 状态转换过账 `quarantine → available` |
| 质检不通过 | 转 `BLOCKED` 或 `scrap`（审批） |
| 供应商退货 | 拒收记录引用原收货行；负向过账 `return_to_supplier` |
| 退货错料 | 拒收 + 证据 + 差异记录；不入可用库存 |

---

## S-14 HU 换装（repack）：箱换托 + 追溯

**能力**：CAP-HU-004、CAP-INV-010

**初始数据**
- `BIN-03`；`HU-A`（箱，`SEALED`）含身份 `I_a = (DEFAULT, P-1, EA, L-9, AVAILABLE, hu=HU-A)` qty 30
- 空托盘 `HU-B`（`pallet`，`EMPTY`），位于 `BIN-03`

**步骤**
1. 创建换装任务 `RP-001`（`HU-A → HU-B`）
2. 扫描确认 `HU-A`、`HU-B`
3. 执行换装过账（守恒身份转换）
4. 更新 `HU-B` 内容与状态；`HU-A` 转 `EMPTY`

**数量与状态**

| 项 | 换装前 | 换装后 |
|----|--------|--------|
| `BIN-03` 总 on_hand | 30 | 30（不变） |
| 身份 `I_a`(hu=HU-A) | 30 | **0** |
| 身份 `I_b`(hu=HU-B) | 0 | **30** |
| `HU-A` 状态 | `SEALED` | `EMPTY`（可复用） |
| `HU-B` 状态 | `EMPTY` | `SEALED`/`STORED` |
| `reserved` / `held` | 0 / 0 | 0 / 0 |

**流水与审计**：`CMD-REPACK-1` = `−30 @(…,hu=HU-A)`、`+30 @(…,hu=HU-B)`（同一库位，守恒）；
`hu_relation(repack, HU-A→HU-B, qty=30)`；审计 `hu.repack`（含 actor + evidence）。

**最终不变量**：INV-3（全仓 30 == ledger 和）、INV-A1..A4、HU 内容位置一致（都在 `BIN-03`）。

**异常**：`HU-B` 已装其他 SKU 且 `mixing_policy=SINGLE` → 拒绝（§domain-model 3.3 合并规则）。

---

## S-15 预占移位（re-slotting 期间的预占与库存同步移动）

**能力**：CAP-INV-008、CAP-MV-001、CAP-OUT-003

> F05 说明：本例一条需求行只涉及一个余额键；若跨两个库位，则同一 `ReservationGroup` 下
> 有两条 `ReservationAllocation`，移动时各自独立改位置，组不变。

**初始数据**
- `BIN-01` 身份 `I1` on_hand 100、`reserved 40`（`OUT-001` 已分配未拣）
- 需要把 `I1` 全部从 `BIN-01` 移到 `BIN-02`（库位整理）

**步骤与期望**

| 步骤 | 操作 | 过账 | BIN-01 on_hand/reserved | BIN-02 on_hand/reserved | 全仓 allocatable |
|------|------|------|--------------------------|--------------------------|------------------|
| 初始 | — | — | 100 / 40 | 0 / 0 | 60 |
| 移库 100 | `TransferTask.posted`（守恒） | `−100@BIN-01`, `+100@BIN-02`（同 `CMD-MOVE-1`） | 0 / **0** | 100 / **40** | 60 |

**关键规则**：预占必须**随库存一起移动**（同一事务内把 `ReservationAllocation` 的 `location_id`
从源库位改到目标库位；组 `group_id` 不变），
否则会出现"In 库位 A 有预占、库存已到 B"的错配，并导致 `allocatable` 计算错误
（A 上出现负可用量）。移动前后**全仓 allocatable 必须都是 60**。

**流水与审计**：2 条守恒流水；审计 `transfer.post` + `reservation.relocate`（引用原预占 id）。

**不变量**：INV-A2（每行 `reserved <= on_hand`）、INV-A4、全仓 `allocatable` 不变。

---

## S-16 在途中断（账面位置 ≠ 已确认位置）

**能力**：CAP-INV-011、CAP-TASK-004

**初始数据**：`BIN-01` 身份 `I1` on_hand 50，`allocatable` 50；移库任务 `MV-007`（`BIN-01 → BIN-09`）已开始，qty 50。

| 步骤 | 任务 | TaskTransit | BIN-01 on_hand / protected | BIN-09 on_hand | 过账 |
|------|------|-------------|----------------------------|----------------|------|
| 开始位移 | `in_progress` | `PENDING(50)` | 50 / **50** | 0 | 无 |
| 此窗期 `allocatable` | — | — | **0**（50 − 0 reserved − 50 protected_free） | 0 | — |
| 设备中断（RCS `TASK_INTERRUPT`） | `exception` | `PENDING`（保持） | 50 / **50** | 0 | 无 |
| 人工核实：实到 `BIN-09` | `confirmed → posted` | `CONFIRMED_ARRIVAL` | **0 / 0** | **50** | ✅ `CMD-MV-007` 守恒对 |
| 或者：人工核实仍在原点 | `exception → cancelled` | `RETURNED`/`CANCELLED` | 50 / **0** | 0 | 无过账（释放保护） |
| 或者：核实丢失 | `abandoned`（审批） | `LOST` | 50 / 0 + `StockHold(50)` | 0 | 差异过账 |

**关键判据**：
- 中断期间余额**仍在源库位**（不使用虚拟在途库位），但 `allocatable = 0`：
  `protected_free = 50`（`quantity_source=FREE`）使 50−0−50 = 0（INV-14 / INV-12）。
  若该 50 件本身是已预占库存（`quantity_source=RESERVED`），则 `protected_free` **不增加**，
  `allocatable` 由 `reserved` 决定（避免重复扣减，见 domain-model §5.2 / ADJ-4）。
- **超时不得**产生任何"到达"或"丢失"判定；只能 `paused` + 对账。
- 对账检出 `confirmed position ≠ book location` → 生成 `PositionMismatch` + 冻结 HU。

---

## S-17 质量状态转换（可用 → 待检 → 不良）

**能力**：CAP-INV-009、CAP-INV-013

**初始数据**：`BIN-04` 身份 `I_av = (DEFAULT, P-5, EA, L-7, AVAILABLE, 无 HU)` on_hand 60。

| 步骤 | 操作 | 过账 | AVAILABLE 身份 | QUARANTINE 身份 | allocatable |
|------|------|------|----------------|-----------------|-------------|
| 初始 | — | — | 60 | 0 | 60 |
| 转待检 60（质检抽样） | 状态转换 | ✅ `CMD-Q1`：`−60@I_av`, `+60@I_qa`（同库位） | **0** | **60** | **0** |
| 期间尝试分配 | 分配候选 | 无 | — | — | **拒绝**：`quality_status != AVAILABLE`（INV-13） |
| 质检合格 60 | 状态转换 | ✅ `CMD-Q2`：`−60@I_qa`, `+60@I_av` | **60** | 0 | 60 |
| 或质检不合格 60 | 状态转换 | ✅ `−60@I_qa`, `+60@I_bl`(BLOCKED) | 0 | BLOCKED 60 | 0 |

**关键规则**：
- 质量状态是**身份键**，转换 = 守恒过账对，**不得** `UPDATE quality_status`。
- `QUARANTINE`/`BLOCKED` 天然不可分配，无需额外减法（不重复扣减）。
- 全仓 on_hand 全程 60 不变（质量转换不改变数量）。
- 每次转换需 `reason_code` + 审批人；审计 `quality.transition`。

**不变量**：INV-3、INV-5（非 AVAILABLE 行 `reserved=0`）、INV-13。

---

## S-18 部分发运（暂存余量的三种收口）

**能力**：CAP-OUT-005、CAP-OUT-011

**初始数据**：§S-05 执行到拣货完成：`BIN-01` 60/0，`STAGE-01` 身份 `I1` on_hand **40** / reserved **40**（绑定 `OUT-001/line-1`）。

| 子场景 | 操作 | STAGE on_hand/reserved | 全仓 on_hand | 状态 |
|--------|------|------------------------|--------------|------|
| S-18a 全额发运 40 | `ship −40@STAGE` | 0 / 0 | 60 | `shipped → closed` |
| S-18b 部分发运 25 | `ship −25@STAGE` | **15 / 15** | **75** | 单据 `shipped`；余 15 需收口 |
| S-18b-1 余量二次发运 15 | `ship −15@STAGE` | 0 / 0 | 60 | `closed` |
| S-18b-2 余量取消回源 15 | 释放预占 15 + `STAGE→BIN` 守恒补偿 | 0 / 0；BIN 75 | 75 | `cancelled`(余量) |
| S-18b-3 余量报废（破损） | `ship −15@STAGE` + `scrap` 流程 | 0 / 0 | 60 | 报废出库 |

**关键判据**：
- 部分发运后暂存余量**仍绑定原出库行**（`StagingBinding` 未关闭），不可被其他单据分配。
- 三种收口方式都必须留下：流水 + 审计 + 绑定状态（`fulfilled`/`cancelled`/`scrapped`）。
- 任何收口后 `STAGE` 余额必须为 0，不留无归属库存（INV-11）。
- 全仓 on_hand 在"发运"路径减少，在"回源"路径不变，在"报废"路径减少（与业务事实一致）。

---

## S-19 并发盘点（同一库位被两个盘点计划命中）

**能力**：CAP-CNT-006、CAP-CNT-007

**初始数据**：`BIN-11` 身份 `I1` on_hand 50；`CP-A`（循环盘点，已冻结该库位）正在进行。

| 步骤 | 期望 |
|------|------|
| `CP-A` 冻结 `BIN-11` | `StockHold(scope=location)` 生效；该库位 `allocatable = 0` |
| `CP-B` 试图创建对同一库位的盘点任务 | **拒绝**（库位已存在 open 盘点任务/冻结）；审计 `reason_code=count_conflict` |
| `CP-A` 实盘录入 47 | `CountTask.counted`；**余额仍 50**（实盘不过账） |
| `CP-A` 审批 → 过账 | `count_adjustment −3`；余额 47；冻结释放 |
| `CP-B` 此时可创建 | 允许（前一计划已 `closed`） |
| 并发同时提交两个计划 | 数据库唯一约束（`scoped_active_count` 部分唯一索引）保证只有一个成功 |

**关键判据**：
- 同一库位同一时刻最多一个 open 盘点；由**数据库约束**保证（非仅应用层）。
- 实盘与账面差异绝不直接覆盖余额（CAP-CNT-002）。
- 冻结释放与调整过账同事务（避免"已解冻但未过账"窗口）。
- 不变量：INV-3、INV-A2、INV-12。

---

## S-13 工程基线已具备的能力（唯一真正可运行的部分）

> 说明：以下**已实现**，可作为后续业务场景的底层支撑，但**不等于业务场景完成**。

| 已有能力 | 证据 |
|----------|------|
| 统一过账（追加流水 + 物化余额 + 守恒移库） | `backend/src/factoryflow/domain/posting.py` |
| 幂等（`PostingCommand`） | 迁移 `0002`；`tests/test_posting.py` |
| 并发安全（首建余额、并发扣减、确定性锁序） | `test_concurrent_*`（含 RB-001 回归） |
| 余额重建 | `rebuild_balances()` + `test_balances_rebuild_exactly_from_ledger` |
| 追加只读（流水/审计） | DB 触发器 + `test_ledger_rows_cannot_be_*` |
| 审计同事务 | `record_audit()` + `test_audit_failure_rolls_back_the_posting` |
| 结构化日志 / 关联 ID / 错误分类 / 健康检查 | `tests/test_{logging,correlation,errors,health,config}.py` |
| RCS 协议 Mock（非 Adapter） | `tools/rcs-mock` + `tests/contract`（83 项） |

---

## 场景 → 能力 → 覆盖矩阵

| 场景 | 能力 ID | 当前状态 |
|------|---------|----------|
| S-01 | CAP-IN-001, CAP-HU-001, CAP-PA-001 | NOT_IMPLEMENTED |
| S-02 | CAP-IN-002, CAP-IN-003 | NOT_IMPLEMENTED |
| S-03 | CAP-HU-002, CAP-HU-004, CAP-INV-003 | NOT_IMPLEMENTED |
| S-04 | CAP-MV-001, CAP-MV-002, CAP-TASK-003 | NOT_IMPLEMENTED |
| S-05 | CAP-OUT-001..005 | NOT_IMPLEMENTED |
| S-06 | CAP-ENG-011, CAP-OUT-006, CAP-OUT-007, CAP-OUT-010 | PARTIAL（仅 BASELINE 并发原语已实现） |
| S-07 | CAP-INV-006, CAP-INV-007 | NOT_IMPLEMENTED |
| S-08 | CAP-CNT-001..005 | NOT_IMPLEMENTED |
| S-09 | CAP-INV-004, CAP-TASK-005 | PARTIAL（补偿过账原语可用，业务未实现） |
| S-10 | CAP-TASK-004, CAP-TASK-005 | NOT_IMPLEMENTED |
| S-11 | CAP-PLG-001, CAP-HU-005 | NOT_IMPLEMENTED（设计层已验证可表达） |
| S-12 | CAP-RET-001..003 | NOT_IMPLEMENTED |
| S-13 | CAP-INV-001/002, CAP-ENG-* | IMPLEMENTED |
| S-14 | CAP-HU-004, CAP-INV-010 | NOT_IMPLEMENTED |
| S-15 | CAP-INV-008, CAP-MV-001, CAP-OUT-003 | NOT_IMPLEMENTED |
| S-16 | CAP-INV-011, CAP-TASK-004 | NOT_IMPLEMENTED |
| S-17 | CAP-INV-009, CAP-INV-013 | NOT_IMPLEMENTED |
| S-18 | CAP-OUT-005, CAP-OUT-011 | NOT_IMPLEMENTED |
| S-19 | CAP-CNT-006, CAP-CNT-007 | NOT_IMPLEMENTED |
