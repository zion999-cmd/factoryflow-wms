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

## S-05 出库：需求 → 分配 → 预占 → 拣货 → 发运

**能力**：CAP-OUT-001..005

**初始数据**：`BIN-01` 有 `P-1 / L-A` 100 EA（`AVAILABLE`）；出库单 `OUT-001` 需求 40。

**步骤与期望**

| 步骤 | 单据 | 余额 | 预占 | 流水 |
|------|------|------|------|------|
| 下发 `OUT-001` | `open` | 100 | 0 | 无 |
| 分配 + 预占 40 | `allocated` | 100 | **40** | 无 |
| `available` | — | **60** | 40 | 无 |
| 拣货确认 40 | `picked` | 60 | 40 | `pick -40` |
| 发运确认 | `shipped` | 60 | **0**（`fulfilled`） | `ship -40`?? |

> 说明：若拣货即从库位移除（`pick` 减少 `BIN-01` 到 60 并在发运区增加 40），
> 则发运时从发运区减 40。两种落库方式都可，但**必须**在实施前固定，
> 并在覆盖矩阵中记录所选方式。本设计采用：
> `pick -40 @BIN-01` / `pick +40 @STAGING`（守恒）→ `ship -40 @STAGING`。

**最终期望**
- 单据 `OUT-001` = `shipped` → `closed`
- 余额：`BIN-01` 60、`STAGING` 0
- 预占 0（`fulfilled`）
- 流水 3 条，`command_ref` 分别对应 pick（守恒 2 行）与 ship（1 行）
- 审计：`allocation.create`、`pick.post`、`ship.post`，含 `actor` 与 `evidence`

---

## S-06 库存不足、重复分配、重复扫描、并发

**能力**：CAP-INV-005、CAP-OUT-006、CAP-OUT-007

| 子场景 | 期望 |
|--------|------|
| S-06a 库存不足 | 需求 150 / 可用 100 → 分配 100，单据 `partially_allocated`；剩余 50 待补；**不得**负库存 |
| S-06b 重复分配 | 同 `OUT-001` 重复分配同量 → 幂等（同 `command_ref`），预占不叠加 |
| S-06c 重复扫描 | 同一拣货行重复确认 → 幂等，`pick` 只过账一次 |
| S-06d 并发扣减（余量 10，两单各 6） | 恰好一单成功，另一单 `InsufficientStock`；终值 4；不超卖（**已实现的过账原语可支撑**） |
| S-06e 并发首建余额 | 两并发各 +100 → 余额 200 单行（**已实现修复 RB-001**） |
| S-06f 死锁 | 对向移库 → `PostingConflict`（可重试），最终一致；确定性锁序已实现 |

**判据**：并发场景必须有真实多线程证据（沿用 P0003.1 的并发测试范式）。

---

## S-07 冻结库存不可分配，解冻后恢复可用

**能力**：CAP-INV-006、CAP-INV-007

**步骤与期望**

| 步骤 | 期望 |
|------|------|
| `BIN-01` `P-1` 100，冻结 30（`StockHold`，原因 `quality_check`） | `held=30`，`available=70` |
| 分配 80 | 拒绝/仅分配 70（`available` 约束）；审计 `reason_code=insufficient_available` |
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
| 两层堆叠 | 标准：HU 嵌套（托⊂托）+ `layer_no` |
| 非标准载具（IBC/桶） | 标准：HUType 非立方体 + 承重/体积容量维度 |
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
| S-06 | CAP-INV-005, CAP-OUT-006, CAP-OUT-007 | PARTIAL（仅过账原语的并发已实现） |
| S-07 | CAP-INV-006, CAP-INV-007 | NOT_IMPLEMENTED |
| S-08 | CAP-CNT-001..005 | NOT_IMPLEMENTED |
| S-09 | CAP-INV-004, CAP-TASK-005 | PARTIAL（补偿过账原语可用，业务未实现） |
| S-10 | CAP-TASK-004, CAP-TASK-005 | NOT_IMPLEMENTED |
| S-11 | CAP-PLG-001, CAP-HU-005 | NOT_IMPLEMENTED（设计层已验证可表达） |
| S-12 | CAP-RET-001..003 | NOT_IMPLEMENTED |
| S-13 | CAP-INV-001/002, CAP-ENG-* | IMPLEMENTED |
