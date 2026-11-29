# 标准 WMS 生命周期与状态机

> 状态：**DESIGNED**（P0004 设计阶段）。所有状态机描述目标行为，**当前均未实现**
> （除库存流水的追加只读与过账幂等）。
>
> 每个状态机包含：状态定义、合法转换、触发条件、操作者/权限、库存动作、可撤销/补偿、
> 重复请求语义、失败恢复。**不提供纯箭头图**。

## 通用约定

| 约定 | 规则 |
|------|------|
| 状态即事实 | 状态转换必须经领域服务校验，禁止任意 `UPDATE ... SET status` |
| 终态不可逆 | `已过账/已发运/已报废/已关闭` 不允许回退 |
| 撤销 = 补偿 | 已写 `StockLedger` 的事实不能删除，只能补偿过账 |
| 重复请求 | 所有命令接受 `command_ref`；同 ref 同内容幂等返回，同 ref 异内容报冲突（D0006） |
| 超时 | 仅故障信号，不作业务终态判据 |
| 权限 | `actor_type ∈ {user, service, system}` + `actor_id`；关键转换要求 supervisor |
| 证据 | 每次转换写 `AuditEvent`；库存动作另写 `StockLedger` |

状态机符号：`→` 合法转换；`⇒` 触发副作用；`⛔` 禁止；`♻` 可补偿回退。

---

## 1. 入库单生命周期（InboundOrder）

| 状态 | 含义 |
|------|------|
| `draft` | 已创建，未下发 |
| `open` | 已下发给仓库，等货 |
| `partially_received` | 已部分收货 |
| `received` | 全部收货完成（含差异关闭） |
| `closed` | 业务终结（含短收关闭） |
| `cancelled` | 作废（仅未收货部分） |

| 从 | 到 | 触发 | 操作者 | 库存动作 | 可逆 |
|----|----|------|--------|----------|------|
| — | `draft` | 创建入库通知 | 用户/Adapter | 无 | — |
| `draft` | `open` | 下发 | 用户 | 无 | ♻ 可撤回 |
| `open` | `partially_received` | 首次收货过账后累计 < 需求 | 系统 | 由 Receipt 触发 | 否 |
| `open`/`partially_received` | `received` | 累计收货 >= 需求（或差异关闭） | 系统 | 由 Receipt 触发 | 否 |
| `open`/`partial` | `closed` | 短收关闭（审批） | supervisor | 无（差异留痕） | 否 |
| `draft`/`open` | `cancelled` | 取消 | 用户 | 无 | 否（终态） |
| `partially_received` | `cancelled` | ⛔ 禁止 | — | — | — |

**重复请求**：同一 `inbound_order_no` + 同内容创建 → 幂等返回原单。
**失败恢复**：收货过账失败 → 单据保持 `open`，差异未落库；重试使用同 `command_ref`。

---

## 2. 收货与差异生命周期（Receipt / ReceiptVariance）

| 状态 | 含义 |
|------|------|
| `expected` | 已通知，未到货 |
| `arrived` | 已到货，待收货 |
| `receiving` | 收货中（部分行已确认） |
| `received` | 收货完成 |
| `variance_pending` | 存在未处理差异（超收/短收/错料/破损） |
| `closed` | 差异已裁决，收货终结 |

| 从 | 到 | 触发 | 操作者 | 库存动作 | 可逆 |
|----|----|------|--------|----------|------|
| `expected` | `arrived` | 到货登记 | 用户/设备 | 无 | ♻ 可撤销登记 |
| `arrived` | `receiving` | 首行收货确认 | 用户 | ⇒ `receipt` 过账（进收货位/待检位） | ♻ 补偿过账 |
| `receiving` | `received` | 全部行确认且无差异 | 系统 | ⇒ 差额 `receipt` 过账 | 否 |
| `receiving` | `variance_pending` | 存在差异 | 系统 | ⇒ 仅实际数量过账 | 否 |
| `variance_pending` | `closed` | 差异裁决（接受/退货/补货） | supervisor | ⇒ 接受则补过账；退货则 `return_to_supplier` | 否 |
| `received` | `closed` | 自动关闭 | 系统 | 无 | 否 |

**差异类型**：`over_receipt` / `short_receipt` / `wrong_item` / `damaged` / `quality_reject`。
**规则**：差异必须独立记录，**不得**用"调整数量"掩盖；超收默认拒绝（可配置容忍阈值）。
**重复请求**：同 `receipt_line` 重复确认 → 幂等（同 `command_ref`）；不同 ref 但数量相同 → 幂等识别。
**失败恢复**：差异裁决过账失败 → 停留 `variance_pending`，不回退到 `receiving`。

---

## 3. HU 生命周期（HandlingUnit）

| 状态 | 含义 |
|------|------|
| `empty` | 已创建/已清空，无内容 |
| `loading` | 装载中（可追加内容） |
| `sealed` | 已封箱，内容不可变 |
| `stored` | 在库位存放 |
| `in_transit` | 搬运中（离开源库位、未达目标） |
| `retired` | 停用（报废/归还） |

| 从 | 到 | 触发 | 操作者 | 库存动作 | 可逆 |
|----|----|------|--------|----------|------|
| — | `empty` | 建 HU | 用户/设备 | 无 | ♻ 可删除（未使用） |
| `empty` | `loading` | 首次装载 | 用户 | 无数量变化（改变 HU 归属） | ♻ 可卸空 |
| `loading` | `sealed` | 封箱 | 用户 | 无 | ♻ 可解封（留痕） |
| `loading`/`sealed` | `stored` | 上架确认 | 系统 | ⇒ `putaway` 过账（守恒） | 否 |
| `stored` | `in_transit` | 移库/拣货开始 | 系统 | 无（数量未变） | ♻ 回库 |
| `in_transit` | `stored` | 到达确认 | 用户 | ⇒ `move` 过账（守恒） | 否 |
| `sealed`/`stored` | `retired` | 报废/归还承运 | supervisor | ⇒ 若仍有内容必须先清空（过账） | 否 |
| `loading` | 拆分 `loading`×n | HU 拆分 | 用户 | 无 | ♻ 可合并回 |
| 任意 | `sealed`（合并后） | HU 合并 | 用户 | 无 | ♻ 可拆分 |

**强制约束**：`in_transit` 状态下 HU 不可再次分配（防止同一托盘被两单争用）。
**追溯**：拆分/合并写 `hu_split` / `hu_merge` 关系表，只追加。
**失败恢复**：`in_transit` 超时 → 进入对账，**不得**自动判定到达或丢失；
人工核实后改为 `stored`（补偿过账）或 `retired`（差异流程）。

---

## 4. 上架任务生命周期（PutawayTask）

| 状态 | 含义 |
|------|------|
| `pending` | 待生成/待指派 |
| `assigned` | 已指派（人/设备） |
| `in_progress` | 执行中（已开始搬运） |
| `confirmed` | 现场已确认（扫描/重量） |
| `posted` | 库存已过账 |
| `cancelled` | 取消 |
| `exception` | 异常（容量不足/目标被占/设备故障） |

| 从 | 到 | 触发 | 操作者 | 库存动作 | 可逆 |
|----|----|------|--------|----------|------|
| `pending` | `assigned` | 指派 | supervisor/系统 | 无 | ♻ 可改派 |
| `assigned` | `in_progress` | 开始执行 | 执行者 | 无 | ♻ 可释放 |
| `in_progress` | `confirmed` | 到位确认 + 扫描 | 执行者 | 无（数量未变） | ♻ 可撤销确认 |
| `confirmed` | `posted` | 过账成功 | 系统 | ⇒ `putaway`/守恒 `move` | 否 |
| `in_progress` | `exception` | 容量不足/目标被占 | 系统/用户 | 无 | ♻ 回 `assigned` 重试 |
| `pending`/`assigned` | `cancelled` | 取消 | supervisor | 无 | 否 |
| `posted` | — | ⛔ 不可取消（只能补偿移库） | — | — | — |

**关键分离**：`confirmed`（现场事实）与 `posted`（库存事实）**必须是两个状态**。
**失败恢复**：`confirmed` 后过账失败（余额/校验）→ 停留 `confirmed` 并重试；
连续失败升级为 `exception` 需人工处理，**不得**标记任务完成。

---

## 5. 移库任务生命周期（TransferTask）

| 状态 | 含义 |
|------|------|
| `pending` | 待指派 |
| `assigned` | 已指派 |
| `in_progress` | 执行中（源库位已减少未确认时**不得**过账） |
| `confirmed` | 现场确认 |
| `posted` | 已过账（守恒） |
| `partially_posted` | 部分行已过账（多行任务） |
| `cancelled` | 取消（仅未过账部分） |
| `exception` | 异常 |

| 从 | 到 | 触发 | 操作者 | 库存动作 | 可逆 |
|----|----|------|--------|----------|------|
| `pending` | `assigned` → `in_progress` | 同 上架 | | 无 | ♻ |
| `in_progress` | `confirmed` | 到位确认 | 执行者 | 无 | ♻ |
| `confirmed` | `posted` | 过账成功（单事务两行） | 系统 | ⇒ `move`（源-、目标+，同 `command_ref`） | 否 |
| 多行 | `confirmed` → `partially_posted` | 部分行过账 | 系统 | ⇒ 按行过账 | ♻ 剩余行继续 |
| `in_progress` | `cancelled` | 执行中取消 | supervisor | 无（未过账） | 否 |
| `partially_posted` | `cancelled` | 剩余行取消 | supervisor | 无（已过账行保留） | 否 |
| `posted` | — | ⛔ 不可取消 | — | — | — |

**守恒强制**：单行移库必须源减 = 目标增，同 `PostingCommand`；多行任务整体不要求净零，
但**每行**必须守恒。**失败恢复**：过账失败（如目标库位被冻结）→ 停留 `confirmed`，
异常升级；已过账行不回滚（事实已成立）。

---

## 6. 库存预占与释放生命周期（StockReservation）

| 状态 | 含义 |
|------|------|
| `open` | 生效中，锁定 `available` |
| `partially_fulfilled` | 部分被拣货消耗 |
| `fulfilled` | 全部被消耗（拣货过账完成） |
| `released` | 主动释放（取消/改配） |
| `expired` | 超时释放 |

| 从 | 到 | 触发 | 操作者 | 库存动作 | 可逆 |
|----|----|------|--------|----------|------|
| — | `open` | Allocation 创建 | 系统 | 无（`available` 减） | ♻ 可释放 |
| `open` | `partially_fulfilled` | 部分拣货过账 | 系统 | ⇒ `pick` 过账，预占按量减少 | 否 |
| `open`/`partial` | `fulfilled` | 全部拣货过账 | 系统 | ⇒ `pick` 过账 | 否 |
| `open`/`partial` | `released` | 出库取消/改配 | 用户/系统 | 无（`available` 恢复） | 否 |
| `open` | `expired` | 超时（配置） | 系统 | 无 | 否 |
| `fulfilled` | — | ⛔ 不可释放（库存已出） | — | — | — |

**不变量**：`sum(open/partial reservation.qty) == stock_balance.reserved`（可按需求重建）。
**重复释放**：同 ref 重复释放 → 幂等（不重复减少）。**失败恢复**：`rebuild_reserved()` 重建。

---

## 7. 出库单与拣货任务生命周期（OutboundOrder / PickTask）

### 7.1 OutboundOrder

| 状态 | 含义 |
|------|------|
| `draft` | 已创建 |
| `open` | 已下发 |
| `allocated` | 已全量分配（含预占） |
| `partially_allocated` | 部分分配（库存不足） |
| `picking` | 拣货中 |
| `picked` | 拣货完成（含短拣） |
| `packed` | 已包装 |
| `shipped` | 已发运（库存已减） |
| `closed` | 业务终结 |
| `cancelled` | 取消（未发运） |

| 从 | 到 | 触发 | 库存动作 | 可逆 |
|----|----|------|----------|------|
| `draft`→`open` | 下发 | 无 | ♻ |
| `open`→`allocated` | 分配成功并建预占 | 无（`available` 减） | ♻ 释放预占 |
| `open`→`partially_allocated` | 部分分配 | 无 | ♻ |
| `allocated`/`partial`→`picking` | 首个拣货任务开始 | 无 | ♻ |
| `picking`→`picked` | 全部行确认（含短拣） | ⇒ `pick` 过账逐行 | 否 |
| `picked`→`packed` | 包装完成（HU 生成） | 无 | ♻ 可拆包 |
| `packed`→`shipped` | 发运确认 | ⇒ `ship` 过账（+ 预占 `fulfilled`） | **否（终态）** |
| `allocated`/`picking`→`cancelled` | 取消 | 预占 `released` | 否 |
| `shipped`→ | ⛔ 不可取消（只能退货） | — | — |

### 7.2 PickTask

| 状态 | 含义 |
|------|------|
| `pending` → `assigned` → `in_progress` | 同仓储任务通用 |
| `confirmed` | 拣货现场确认（扫描到正确库位/料号/批次） |
| `posted` | 拣货过账（源库位减） |
| `short` | 短拣（数量不足，显式记录） |
| `exception` | 异常（库存不足/冻结/错料） |
| `cancelled` | 取消 |

| 关键规则 | 说明 |
|----------|------|
| 重复扫描 | 幂等：同 `command_ref` 同内容返回原结果，不重复减库存 |
| 短拣 | 必须显式 `short` + 原因码，**不得**静默少发 |
| 库存不足 | `exception` + 重新分配；不得负数出库（`InsufficientStock` 已实现） |
| 并发 | 同一余额键加行锁（已实现确定性锁序）；死锁 → `PostingConflict` 可重试 |
| 冻结冲突 | 拣到被冻结库存 → `exception`，不得强行出库 |

**失败恢复**：`confirmed` 后过账失败 → 停留 `confirmed` 可重试；已拣货未发运可回库（补偿 `move`）。

---

## 8. 盘点与差异调整生命周期（CountPlan / CountTask / CountAdjustment）

### 8.1 CountPlan

| 状态 | 含义 |
|------|------|
| `draft` | 已创建 |
| `scheduled` | 已排期 |
| `frozen` | 冻结已生效（按策略：全仓/库区/库位/不冻结） |
| `counting` | 盘点中 |
| `review` | 差异复核中 |
| `adjusting` | 差异调整过账中 |
| `closed` | 已关闭 |
| `cancelled` | 取消（未过账） |

### 8.2 CountTask

| 状态 | 含义 |
|------|------|
| `pending` → `assigned` → `counting` | 通用 |
| `counted` | 实盘已录入（**不过账**） |
| `recount_required` | 需复盘 |
| `approved` | 差异已审批 |
| `posted` | 调整已过账 |
| `exception` | 异常（库位不可达/标签缺失） |

### 8.3 差异调整（CountAdjustment）

| 从 | 到 | 触发 | 库存动作 | 可逆 |
|----|----|------|----------|------|
| — | `pending_approval` | 实盘与账面差异 | 无 | ♻ 可撤销差异 |
| `pending_approval` | `approved` | supervisor 审批 | 无 | 否 |
| `approved` | `posted` | 过账成功 | ⇒ `count_adjustment`（±数量）+ 审计 | 否（可反向补偿） |
| `pending_approval` | `rejected` | 驳回 → 复盘 | 无 | ♻ |

**关键规则**：
- 实盘录入**绝不允许**直接改余额（禁止式规则，已在 P0004 §九 固定）。
- 差异必须审批；审批与过账分离（`approved` ≠ `posted`）。
- 冻结策略必须显式；`frozen` 状态与 `StockHold` 记录关联，关闭时自动释放并留痕。
- **失败恢复**：过账失败 → 停留 `approved` 并告警；不宣称盘点完成。

---

## 9. 仓储任务异常与人工接管生命周期

| 状态 | 含义 |
|------|------|
| `pending` / `assigned` / `in_progress` | 通用 |
| `paused` | 暂停（等待、缺料、设备暂停） |
| `exception` | 异常（设备故障、库位不符、证据冲突） |
| `manual_override` | 人工接管中（责任转移给 supervisor） |
| `resumed` | 接管后恢复执行 |
| `confirmed` | 现场确认 |
| `posted` | 已过账 |
| `cancelled` | 取消 |
| `abandoned` | 放弃（需审批 + 差异记录） |

| 从 | 到 | 触发 | 权限 | 库存动作 | 可逆 |
|----|----|------|------|----------|------|
| `in_progress` | `paused` | 暂停 | 执行者 | 无 | ♻ 恢复 |
| `in_progress`/`paused` | `exception` | 故障/不符 | 系统/用户 | 无 | ♻ |
| `exception` | `manual_override` | 人工接管 | supervisor | 无 | ♻ 可交回 |
| `manual_override` | `resumed` | 恢复执行 | supervisor | 无 | — |
| `manual_override` | `confirmed` | 人工确认（附证据） | supervisor | 无 | — |
| `manual_override` | `abandoned` | 放弃 | supervisor + 审批 | ⇒ 已拣库存回库（补偿） | 否 |
| 任意非终态 | `cancelled` | 取消 | supervisor | 未过账则无 | 否 |

**接管必须留痕**：`ManualOverride(reason, from_actor, to_actor, at, evidence_ref)`。
**设备中断语义**（RCS）：`TASK_INTERRUPT` / 超时 → `paused` 或 `exception`，
**不得**判定任务失败或完成（见 `docs/contracts/transport-execution.md` §4 规则 3/4）。

---

## 10. 跨生命周期不变量

| 编号 | 不变量 | 校验点 |
|------|--------|--------|
| INV-1 | `StockLedger` 只追加，任何撤销走补偿 | DB 触发器（已实现） |
| INV-2 | `reserved + held <= on_hand` | 预占/冻结服务 + 对账 |
| INV-3 | 单据 `shipped`/`posted` 与流水存在一一对应的 `command_ref` | 过账 + 审计同事务 |
| INV-4 | 任务 `posted` 必有 `TaskExecution` + `AuditEvent` | 同事务 |
| INV-5 | HU `in_transit` 时不可被分配 | 分配前校验 |
| INV-6 | 终态不可回退（`shipped`/`closed`/`posted`/`retired`） | 状态机守卫 |
| INV-7 | 重复 `command_ref` 不产生第二组流水 | `PostingCommand` 唯一键（已实现） |
| INV-8 | 已过账单据不可删除 | 无 DELETE 权限 + 审计 |

## 11. 与其他文档的关系

- 能力全景 → `wms-business-capabilities.md`
- 实体与约束 → `wms-domain-model.md`
- 场景与预期结果 → `wms-business-scenarios.md`
- 状态在覆盖矩阵中的落点 → `wms-capability-coverage.md`
