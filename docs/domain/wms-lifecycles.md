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

### 2.1 P0004.2-A 实施后的实际状态机（A 包唯一口径）

已实现的转移（`services/inbound_service.py` 中 `_ORDER_TRANSITIONS` / `_RECEIPT_TRANSITIONS`
是权威表，非法转移一律 `INBOUND_STATE_INVALID`）：

```
InboundOrder: draft → open → partially_received ⇄ → received → closed
                                 ↘ received → closed        ↘ draft/open → cancelled
Receipt:      expected → arrived → receiving ⇄ → received → closed
                                    ↘ variance_pending ⇄ → received
```

| 与上表设计的差异 | 说明 |
|------------------|------|
| `received` 由「全部行达到需求」或「关闭收货」触发 | 部分收货期间订单只到 `partially_received` |
| `close_receipt` 在**存在 open 差异**时拒绝关闭 | 未裁决差异不允许静默收口（§5 硬约束） |
| **短收以"需求行余量"判定，而非单张收货单**（F01/F02） | 同一需求行可开多张收货单，关闭其中一张不等于整单短收；短收只在需求仍未满足时登记一次 |
| **短收关闭需要授权**（`ApprovalGrant` 覆盖 CAP-IN-010） | S-02 的"审批短收关闭"落地为强制授权，而不是可选参数 |
| 超收「接受」需 `ApprovalGrant` 覆盖 CAP-IN-011 | 不接受调用方在请求体里自称 `authorized_by` |
| 差异类型当前仅实现 `over_receipt` / `short_receipt` | `wrong_item / damaged / quality_reject` 属 B/D 包（未实现，矩阵不标 IMPLEMENTED） |
| 容忍阈值未实现 | Q7 的 `receipt_tolerance_pct` 机制未移植；当前规则是"超出需求余量即差异" |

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
| `loading` | 拆分 `loading`×n | HU 拆分 | 用户 | 守恒转换过账（身份 `hu_id` 变化） | ♻ 可合并回 |
| 任意 | `sealed`（合并后） | HU 合并 | 用户 | 守恒转换过账 | ♻ 可拆分 |
| `sealed`/`stored` | `sealed`（新容器） | **换装 repack**（箱换托/并托） | 用户 | 守恒转换过账（`hu_id` 变化）+ `hu_relation` | ♻ 可再换装 |

**强制约束**：`in_transit` 状态下 HU 不可再次分配（防止同一托盘被两单争用）。
**追溯**：拆分/合并/换装写 `hu_relation`（`split`/`merge`/`repack`/`load`/`unload`），只追加。
**与物理堆叠的区别**：`IN_TRANSIT` 描述"搬运中"；**堆叠**（托叠托）由
`StorageStack`/`StackPosition` 表达，两者不是一回事（见 domain-model §4）。
**失败恢复**：`in_transit` 超时 → 进入对账，**不得**自动判定到达或丢失；
人工核实后改为 `stored`（补偿过账）或 `retired`（差异流程）。

---

## 4. 上架任务生命周期（PutawayTask）

### 4.0 P0004.2-B 实施后的实际状态机（B 包唯一口径）

权威转移表在 `services/task_service.py` 的 `_TRANSITIONS`，非法转移一律
`TASK_STATE_INVALID`。

```
created → assigned → in_progress → confirmed → posted → closed
      ↘ in_progress        ↘ cancelled（未过账，任意非 posted 状态可达）
confirmed → in_progress   （退回重做，未过账）
```

| 规则 | 说明 |
|------|------|
| `confirmed_at` 与 `posted_at` **两个时间戳** | 现场声明 vs 库存事实；`confirmed` 状态下库存**未变** |
| 过账前必须确认 | `post_task` 在无已确认行时拒绝 |
| 过账后不允许取消 | 取消仅限 `created/assigned/in_progress/confirmed`；已过账必须反向移动 |
| 取消记录 `cancelled_from_state` | 作废已确认任务时，操作员声明的效力被回收并留痕 |
| 取消释放需求 | 关联 `putaway_demand` 回到 `pending`，工作可重做 |
| 建议库位与实到库位两列并存 | 建议永不覆盖，便于事后评估建议质量 |
| 确认与过账**都**校验容量/混放/身份 | 确认→过账之间库位可能被占满（测试已覆盖） |
| 整 HU 移动复用 `hu_service.move` | 预占/冻结随货转移、HU 位置更新，`movement_type=putaway` |
| **整 HU 判定以 HU 完整内容为准**（F01） | 不是"某条身份的余额等于行数量"，而是该 HU 所有身份余额之和 == 该 HU 的全部任务行之和 |
| **一个 HU 只能有一个目的地**（F01） | 同一 HU 的多条任务行指向不同库位 → 拒绝，必须先 `split`/`repack` |
| **不覆盖全内容即拒绝**（F01） | 任务行只覆盖部分内容 → "split it first"，禁止搬走别人的库存却留下未过账行 |
| **过账用 exclusive 仓库锁 + 目标库位行锁**（F02） | 锁序固定：仓库 scope 锁 → 按 id 排序的库位行锁 → 重新校验容量/混放 |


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

**堆叠相关**（R05）：目标为堆叠库位时，放置前必须校验
`layer_no ≤ max_layers`、逐层 `weight_limit`、`Σ重量 ≤ max_total_weight`；
若目标位被上层压住（`BLOCKED_BY_ABOVE`）需先执行 `RearrangeTask`。
取货同理：`Accessibility != DIRECT` 时不得直接取，否则拒绝并生成重排任务。
**失败恢复**：`confirmed` 后过账失败（余额/校验）→ 停留 `confirmed` 并重试；
连续失败升级为 `exception` 需人工处理，**不得**标记任务完成。

---

## 5. 移库任务生命周期（TransferTask）

### 5.0 P0004.2-C 实施后的实际状态机（C 包唯一口径）

`WarehouseTask` 在 B 包基础上扩展了中断/异常/部分完成/放弃四态，
转移表以 `task_service._TRANSITIONS` 与 `transfer_service` 为准：

```
created → assigned → in_progress → confirmed → posted → closed
                          ↕ paused / exception          ↘ partially_posted → posted
                          ↘ cancelled（未过账）           ↘ abandoned（补偿或放弃）
```

| 规则 | 说明 |
|------|------|
| 开始位移即建 `TaskTransit`（保护） | 执行中 ≠ 已移动：余额仍在源库位，`allocatable` 下降 |
| `quantity_source` 必填 | `FREE` 加保护；`RESERVED` 不加（已由 reserved 扣过）；`IN_TRANSIT` 已入桶、不加保护 |
| 一行可同时含 FREE 与 RESERVED | 生成两条保护记录（唯一键含 `quantity_source`），避免重复扣减 |
| 部分完成是状态而非错误 | `partially_posted`：已确认行过账，未确认行原样保留 |
| 已过账不可取消 | 只能 `compensate`：追加反向守恒流水 + `abandoned`，历史不改 |
| **`partially_posted` 也不可取消**（C 修复） | 部分库存已移动；直接取消会留下无法解释的已过账事实与凭空消失的保护，必须走补偿 |
| 补偿同时释放未完成部分的保护 | 残余 `TaskTransit` → `CANCELLED` 并写 `close_reason`，审计 `move.compensate.released_protections` 可追溯 |
| 同余额键保护不得叠加 | 启动时按 `free_available`/`available_reserved` 计算真实可搬量（I-C6 聚合校验） |
| 同一预占只能被搬走一次 | `available_reserved` 扣除其他任务已建立的 RESERVED 保护；残余只能用自由库存（若存在） |
| 超时不判到达/丢失 | `diagnose_stalled` 恒返回 `concludes_arrival=false`，只建议暂停与核实 |
| 丢失必须人工 + 审批 + 冻结 | `mark_lost` 需要 `ApprovalGrant` 并对源库位建 `StockHold` |
| 跨仓调拨用真实 `in_transit` 桶 | 过账进桶（源归零），到货从桶出；不得同时施加保护 |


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

## 6. 库存预占与释放生命周期（ReservationGroup → ReservationAllocation，R03）

### 6.1 两种作用域

| 类型 | 位置 | 产生 | 结束 |
|------|------|------|------|
| **来源预占** | 源库位（`BIN`） | 出库分配时 | 拣货确认时**等量转移**到暂存预占；取消时释放 |
| **暂存预占** | 发运暂存区（`STAGE`） | 拣货确认时 | 发运确认时履约；取消时释放 + 回源 |

**转移必须原子**：拣货确认的同一个 `PostingCommand` 事务内完成
「源 `on_hand` −q / 暂存 `on_hand` +q / 源 `reserved` −q / 暂存 `reserved` +q」。
禁止"先过账、稍后补预占"（会产生可超发窗口）。

### 6.2 状态与转换

| 状态 | 含义 |
|------|------|
| `open` | 生效中，锁定 `allocatable` |
| `partially_fulfilled` | 部分被拣货/发运消耗 |
| `fulfilled` | 全部履约 |
| `released` | 主动释放（取消/改配/短拣关闭） |
| `expired` | 超时释放 |

| 从 | 到 | 触发 | 操作者 | 库存动作 | 可逆 |
|----|----|------|--------|----------|------|
| — | `open` | 分配创建（生成 group + N 条 allocation） | 系统 | 无过账（`allocatable` −q） | ♻ 可释放 |
| `open` | （转移）`open@STAGE` | 拣货确认 | 系统 | 守恒过账 + 预占等量转移（同一事务） | 否（可回源补偿） |
| `open`@STAGE | `partially_fulfilled` | 部分发运 | 系统 | `ship −q @STAGE` | 否 |
| `open`/`partial` | `fulfilled` | 全部发运 | 系统 | `ship −q @STAGE` | 否 |
| 任意未履约 | `released` | 取消/改配 | 用户/系统 | 无过账（`allocatable` 恢复）；若有暂存库存则回源补偿 | 否 |
| `open` | `expired` | 超时（配置） | 系统 | 同 `released` | 否 |
| `fulfilled` | — | ⛔ 不可释放（货已发出） | — | — | — |

**重复释放**：同 `command_ref` + 同 `payload_hash` 幂等；同 ref 不同 hash ⇒ `IdempotencyConflict`（F05）。
**不变量**：`reserved == sum(open/partial reservation.qty)`（可按来源重建）。

---

## 7. 出库单与拣货任务生命周期（R01 固定模型）

### 7.0 过账时点总表（全文档唯一口径）

| 阶段 | 是否过账 | 过账内容 | 全仓 `on_hand` |
|------|----------|----------|----------------|
| 分配 Allocation | ❌ | — | 不变 |
| 预占 Reserve | ❌ | — | 不变 |
| 拣货确认 Pick | ✅ | 守恒对：`−q @BIN`、`+q @STAGE` | **不变** |
| 发运确认 Ship | ✅ | 单行：`−q @STAGE` | **−q** |

### 7.1 OutboundOrder

| 状态 | 含义 |
|------|------|
| `draft` | 已创建 |
| `open` | 已下发 |
| `allocated` | 已全量分配 + 预占 |
| `partially_allocated` | 部分分配（可用量不足） |
| `picking` | 拣货中 |
| `picked` | 拣货完成（含短拣），**库存已移到 STAGE** |
| `packed` | 已包装（HU 绑定） |
| `shipped` | 已发运，**STAGE 已扣减** |
| `closed` | 业务终结 |
| `cancelled` | 取消（未发运） |

| 从 | 到 | 触发 | 库存动作 | 预占动作 | 可逆 |
|----|----|------|----------|----------|------|
| `draft`→`open` | 下发 | 无 | 无 | ♻ |
| `open`→`allocated` | 全量分配 | 无 | 建来源预占 | ♻ 释放 |
| `open`→`partially_allocated` | 可用量不足 | 无 | 按可用量建预占 | ♻ |
| `allocated`→`picking` | 首个拣货任务开始 | 无 | 无 | ♻ |
| `picking`→`picked` | 全部行确认（含短拣） | 逐行守恒 `pick`（BIN→STAGE） | 来源预占 → 暂存预占（等量转移） | 否 |
| `picked`→`packed` | 包装完成 | 无（HU 绑定不变量） | 无 | ♻ 可拆包 |
| `packed`→`shipped` | 发运确认 | `ship −q @STAGE` | 暂存预占履约 | **否（终态）** |
| `allocated`/`picking`→`cancelled` | 取消 | 未拣部分无过账；已拣暂存**回源补偿** | 释放预占（含暂存） | 否 |
| `picked`/`packed`→`cancelled` | 取消（未发运） | `STAGE→BIN` 守恒补偿 + 释放预占 | 释放 | 否 |
| `shipped`→ | ⛔ 不可取消（走退货） | — | — | — |

### 7.2 PickTask

| 状态 | 含义 |
|------|------|
| `pending` / `assigned` / `in_progress` | 通用 |
| `confirmed` | 现场确认（扫描到正确库位/料号/批次/HU） |
| `posted` | 已过账（BIN −q / STAGE +q） |
| `short` | 短拣（显式数量差 + 原因码） |
| `exception` | 异常（可用量不足/被冻结/错料/在途保护冲突） |
| `cancelled` | 取消 |

**数量规则（部分拣货）**

| 场景 | 处理 |
|------|------|
| 需求 40，实拣 30 | 过账 30（守恒）；来源预占 40 → 30；暂存预占 +30；任务 `short`（差 10）；单据 `picked`（含短拣） |
| 需求 40，实拣 0 | 不过账；任务 `short`/`cancelled`；预占释放 40 |
| 重复确认同一行 | 幂等（同 `command_ref`），不重复 `pick` |
| 拣过量 | 拒绝（不得超过该行已预占量）；须先追加分配 |

**其他关键规则**：

- **暂存库存不可再分配**：`STAGE` 库位 `allocatable=false`，且余额行必须有 `StagingBinding`。
- **发运不得直接从 BIN 扣**：`ship` 只允许作用于 `STAGE` 余额；违反即拒绝。
- **不产生负数可用量**：`allocatable` 计算以 §domain-model 5.2 为准，质量状态为前置门槛。
- **不产生无归属暂存库存**：`StagingBinding` 与拣货过账同事务；取消时先解绑再回源。

**失败恢复**：`confirmed` 后过账失败 → 停留 `confirmed` 可重试；
连续失败 → `exception` 需人工；**不得**标记完成。

### 7.3 在途与在途中断（R04）

| 事件 | 任务状态 | TaskTransit | 余额 | `protected_free` | 过账 |
|------|----------|-------------|------|------------------------|------|
| 开始位移（`quantity_source=FREE`） | `in_progress` | `PENDING` | 不变（仍在源库位） | +q @源 | 无 |
| 开始位移（`quantity_source=RESERVED`，履约搬运） | `in_progress` | `PENDING` | 不变 | **+0**（只转移预占） | 无 |
| 到达确认 | `confirmed → posted` | `CONFIRMED_ARRIVAL` | 源 −q / 目标 +q | −q | 守恒移库 |
| 执行中断 | `paused`/`exception` | 保持 `PENDING` | **不变** | **保持**（防重复分配） | 无 |
| 重复确认 | 幂等 | 唯一约束阻止重复 | 不变 | — | 同 `command_ref` 幂等 |
| 取消（未确认） | `cancelled` | `CANCELLED` | 不变 | −q（释放） | 无 |
| 回源（已确认后） | `exception`→人工 | `RETURNED` | 补偿移库 `dst→src` | −q | 补偿过账 |
| 超时 | `paused` + 对账 | 保持 `PENDING` | 不变 | 保持 | **无**（绝不判定到达/丢失） |
| 判定丢失 | 人工核实 | `LOST` | 差异流程 + `StockHold` | −q | 差异过账 |

**跨仓库调拨例外（ADJ-4 修正 1）**：跨 warehouse / 跨站点调拨**不使用** `TaskTransit` 保护，
而是过账进入真实的 `in_transit` 位置桶（`Zone.kind=in_transit`，`promisable=false`）。
源库位余额在发运腿过账后即为 0，因此**不得**再施加 `protected_free`（否则在途双计，INV-A7）。

**硬性规则**：

1. **通信超时不得判定任务完成或货物丢失**（只产生"待核实"）。
2. 在途期间余额仍在源库位；不使用"虚拟在途库位"记账（避免长期错账）。
3. 账面位置 ≠ 证据确认位置 → 生成 `PositionMismatch` + 冻结相关 HU，人工裁决。
4. 在途保护未释放前，同一库存不得被再次分配。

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

**在途库存处理**（R04，与 §7.3 一致）：中断时 `TaskTransit` 保持 `PENDING`，
余额仍在源库位、`protected_free` 保持（仅 FREE 来源），人工接管后四选一：
继续执行（保持）／到达确认（过账）／回源（释放保护，无过账）／判定丢失（差异流程 + `StockHold`）。
**任何情况下不得**因超时把任务置为 `posted` 或 `abandoned`。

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
| INV-9 | 拣货过账守恒：`BIN −q == STAGE +q`（同一 `command_ref`） | 过账服务（守恒校验已实现） |
| INV-10 | 发运只从 `STAGE` 扣减，且 `ship_qty <= staged_qty` | 发运前校验 |
| INV-11 | 暂存余额必有 `StagingBinding`；`STAGE` 库位 `allocatable=false` | 服务校验 + 对账 |
| INV-12 | 每个余额行 `reserved + held + protected_free <= on_hand` | 服务校验 + 对账 |
| INV-13 | `quality_status != AVAILABLE` 的行：`reserved = 0` 且不在分配候选集 | 分配前过滤 + 对账 |
| INV-14 | 在途（`TaskTransit.PENDING`）期间余额仍在源库位 | 过账时点规则 |
| INV-15 | `TaskTransit.quantity_source=RESERVED` 时 `protected_free` 不增加 | 任务服务校验 |
| INV-16 | 在途桶余额与 `protected_free` 不得对同一数量同时存在 | 对账（INV-A7） |
| INV-17 | `zone.promisable == false` 的行不进入分配候选（由 `kind` 推导 + 受控覆盖） | 分配前过滤（ADJ-7 / F03） |
| INV-18 | `group.total_qty = Σ allocation.qty` | 预占服务校验（F05） |
| INV-19 | 需求行活跃期至多一个 group（部分唯一索引） | DB 约束（F05） |
| INV-20 | `allocatable` 不使用 clamp；`raw_available < 0` 必须抛 `DataIntegrityError` | 服务 + docs-check C18（F08） |

## 11. 与其他文档的关系

- 能力全景 → `wms-business-capabilities.md`
- 实体与约束 → `wms-domain-model.md`
- 场景与预期结果 → `wms-business-scenarios.md`
- 状态在覆盖矩阵中的落点 → `wms-capability-coverage.md`
