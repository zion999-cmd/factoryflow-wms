# Standard WMS 能力差距审计（P0005-A1，R1/R2 收口后）

> 权威状态源：`docs/domain/wms-capability-coverage.md`。本文件不另立统计，只补证据、主域与依赖。
> 基线 `09e8dd7`（业务状态），可信授权基线更新于 RP-01 结案（`dfceeae`，RP-01 CLOSED / REVIEWED / PASS）。
> `STANDARD` 75 = **62 IMPLEMENTED / 8 PARTIAL / 5 DESIGNED**（分母未调整；P0005.3 结案后由独立复审确认）。
> 证据等级：**E1** 源码+测试+业务场景；**E2** 源码+针对性测试；**E3** 原语/现状存在，仅领域级测试；**E4** 仅设计依据。
> 引用约定：只引用矩阵中**已登记**的正式 CAP；契约（如 `CAP-INV-016` 受控 apply）与领域对象按名称引用，不冒充能力项。

## 一、75 项逐项审计

| 能力 | 状态 | 业务含义 | 源码 / 设计依据 | 测试或证据 | 缺口 | Primary F | Related F | Dependencies | 等级 |
|---|---|---|---|---|---|---|---|---|---|
| CAP-AUD-003 | PARTIAL | 业务状态转换留痕（含接管链） | `audit/service.py`；`services/transfer_service.py`（manual_override） | `tests/test_recovery.py::test_b1_takeover_then_duplicate_confirm_posts_once` | 缺跨包统一追溯视图 | F17 | F13 | CAP-TASK-004（接管链）；各业务单据能力 | E2 |
| CAP-AUD-004 | PARTIAL | 补偿过账引用原 `command_ref` | `services/transfer_service.py`（move.compensate） | `tests/test_recovery.py::test_b3_posted_move_is_reversed_by_a_new_conserving_movement` | 缺原命令↔补偿命令成对查询接口 | F17 | F08, F12 | CAP-MV-002（补偿）；CAP-INV-008（预占重建；受控 apply 由契约 `CAP-INV-016` 承载，非能力项） | E2 |
| CAP-CNT-001 | IMPLEMENTED | 盘点计划 + 显式冻结策略 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-002 | IMPLEMENTED | 实盘录入不过账 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-003 | IMPLEMENTED | 差异复核 + 审批 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-004 | IMPLEMENTED | 调整过账（仅审批后） | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | ApprovalGrant 核验（`capabilities/approval.py`）+ CAP-AUD-003（状态转换留痕） | E1 |
| CAP-CNT-005 | IMPLEMENTED | 审批 ≠ 过账 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-006 | IMPLEMENTED | 同一库位并发盘点互斥（DB 约束） | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-007 | IMPLEMENTED | 冻结释放与过账同事务 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-HU-001 | IMPLEMENTED | 建 HU / 装载 / 封箱 / 上架（内容由流水推导，ADJ-3） | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-HU-002 | IMPLEMENTED | 混装（受 HUType.mixing_policy） | `domain/hu.py`（hu_type 自由文本） | `tests/test_acceptance_d.py::test_s03_current_behaviour_multi_identity_pallet`；`tests/test_p00052_hu_types_carriers.py`、`tests/test_p00052_final.py`、`tests/test_p00052_rework.py`| —（混装受 HUType 三条策略约束；不提供跨货主混装） | F03 | F05, F06 | CAP-HU-001（HU 实体）；依赖待建的 `HUType` 主数据（候选 C-01） | E3 |
| CAP-HU-003 | IMPLEMENTED | 容器嵌套（箱⊂托，深度受限） | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-HU-004 | IMPLEMENTED | 拆分/合并/换装 + 双向追溯 | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-HU-005 | IMPLEMENTED | 非标准载具（IBC/桶） | 设计依据：`docs/domain/wms-domain-model.md` §4.1 | —；`tests/test_p00052_container_flows.py`（IBC/托盘全流程）、`tests/test_p00052_rework.py`（载具回收再绑定）| 载具容量/承重等物理阈值仅登记不强制（归 CAP-RES-002/007） | F03 | — | 候选 C-01（HUType）；CAP-RES-002（库位约束） | E4 |
| CAP-HU-006 | IMPLEMENTED | HU 位置与内容位置一致性对账 | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-IE-001 | IMPLEMENTED | 补货（水位策略） | 设计依据：`docs/domain/wms-business-capabilities.md` §补货；无实现 | —；`tests/test_p00054_rework.py`（水位/安全库存/预占保护/整托与拆零）| — | F10 | F07, F08, F13 | CAP-INV-001（余额）；`inventory_service.available()`（可用量原语，非能力项）；CAP-MV-001（补货移库）；CAP-TASK-001（任务） | E4 |
| CAP-IE-002 | DESIGNED | 冻结/解冻 | 原语：`domain/reservation.py` (StockHold)；策略层无实现 | `tests/test_counting.py::test_cf1_failed_posting_restores_the_freeze` | 策略编排未实现（原语有） | F07 | F11 | CAP-INV-006（StockHold 原语）；CAP-AUD-003（留痕） | E3 |
| CAP-IE-003 | DESIGNED | 质量状态转换 | 原语：`services/return_service.py::release_quarantine` | `tests/test_returns.py::test_s12_customer_return_lands_in_quarantine` | 可配置状态迁移矩阵与审批联动未实现（守恒转换原语有） | F07 | F05, F12 | CAP-INV-003（身份属性）；CAP-AUD-003（留痕） | E3 |
| CAP-IE-004 | IMPLEMENTED | 重排任务（堆叠取货前置） | 设计依据：`docs/domain/wms-domain-model.md` §4.3 | —；`tests/test_p00053_stacking.py`（plan/create/confirm/cancel + 确认前不可达）| 重排仅覆盖堆叠阻挡；全仓效率优化重排属 P0005.4 | F08 | F04 | CAP-RES-005/CAP-RES-006；CAP-MV-001（守恒移库） | E4 |
| CAP-IE-005 | DESIGNED | 在途位移与回源 | `services/transfer_service.py`（IN_TRANSIT / cancel 回源） | `tests/test_cross_lifecycle.py::test_af5_cross_warehouse_full_pallet_completes` | 跨仓出向/回源已实现；到达另一仓库接收未实现（A-F7） | F08 | F09 | CAP-MV-001/CAP-MV-002；CAP-INV-011（TaskTransit）；跨仓接收（A-F7，待建） | E3 |
| CAP-IN-001 | IMPLEMENTED | 入库通知 → 收货 → 待上架 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | — | — | E1 |
| CAP-IN-002 | IMPLEMENTED | 部分收货 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | — | — | E1 |
| CAP-IN-003 | IMPLEMENTED | 差异记录与裁决 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | — | — | E1 |
| CAP-IN-004 | PARTIAL | 收货后待检/可用 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | 缺待检→可用转换的场景化验收 | F05 | — | CAP-IN-001/CAP-IN-002（收货）；`return_service.release_quarantine`（质量转换原语） | E3 |
| CAP-INV-001 | PARTIAL | 现存与流水（业务单据来源） | `domain/models.py` (StockLedger/StockBalance) | `tests/test_posting.py`、`tests/test_consistency.py::test_c2_1_*` | 缺流水单据来源的产品化展示/追溯查询 | F07 | — | 待核验 | E1 |
| CAP-INV-003 | IMPLEMENTED | InventoryIdentity（7 属性身份键） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-004 | IMPLEMENTED | 补偿过账（不删流水） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-006 | IMPLEMENTED | 冻结 StockHold（独立事实） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-007 | IMPLEMENTED | allocatable 计算式（质量前置门槛） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-008 | PARTIAL | 预占重建 + 预占随库存移动 | `services/reservation_service.py::rebuild_reserved` | `tests/test_transfer_transit.py::test_s15_reserved_stock_moves_with_reservation` | rebuild 与随货移动已实现；缺跨仓在途双计守卫（A-F7） | F07 | — | 待核验 | E1 |
| CAP-INV-009 | IMPLEMENTED | 质量状态转换（身份转换过账） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-010 | IMPLEMENTED | 身份转换通用机制（质量/HU/合并） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-011 | DESIGNED | TaskTransit 在途记录 + `quantity_source` 区分 + 保护量（ADJ-4） | `domain/transfer.py` (TaskTransit)；`inventory_service.protected_free_of` | `tests/test_transfer_transit.py::test_s16_*` | TaskTransit 已实现；缺全量在途对账报表 | F08 | F07, F13 | CAP-TASK-001（任务）；CAP-INV-001（余额） | E1 |
| CAP-INV-012 | DESIGNED | 在途/位置对账（PositionMismatch + 在途双计检查，ADJ-5） | `services/transfer_service.py::report_position_mismatch` | `tests/test_transfer_transit.py::test_s16_timeout_never_concludes_arrival_or_loss` | 有 mismatch 报告；缺独立记录表与 HU 冻结联动 | F08 | F07 | CAP-INV-011（TaskTransit）；CAP-HU-006（HU 位置对账） | E2 |
| CAP-INV-013 | IMPLEMENTED | 质量状态按身份隔离（待检不参与可用） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-MD-001 | IMPLEMENTED | 仓库/库区/库位/物料维护 | `domain/masterdata.py` | `tests/test_domain_foundation.py`；`tests/test_p00052_masterdata_packaging.py::test_warehouse_structure_and_product_over_http`| —（站点/仓库/库区/库位/库位类型/物料均可 create/list/disable；停用不删除） | F01 | — | 待核验 | E3 |
| CAP-MD-002 | IMPLEMENTED | 库区/巷道/货架层级 | `domain/masterdata.py` (Zone/LocationType/Location) | `tests/test_domain_hardening.py`；`tests/test_p00053_resources.py::test_standard_shelf_hierarchy_and_capacity_limits`| —（site→warehouse→zone→aisle→rack→level→location 已建模；平面仓可跳过） | F02 | F04 | CAP-MD-001（库位）；巷道/货架实体待建 | E2 |
| CAP-MD-003 | IMPLEMENTED | 货主（Owner） | `domain/masterdata.py` | `tests/test_domain_foundation.py` | — | F01 | — | — | E1 |
| CAP-MD-004 | IMPLEMENTED | UOM 与换算（可逆） | `domain/masterdata.py` | `tests/test_domain_foundation.py` | — | F01 | — | — | E1 |
| CAP-MD-005 | IMPLEMENTED | 批次 Lot（有效期/质量属性） | `domain/masterdata.py` | `tests/test_domain_foundation.py` | — | F01 | — | — | E1 |
| CAP-MD-006 | PARTIAL | 序列号管控（唯一、单件） | `domain/masterdata.py` (Serial)；`posting.resolve_identity` | `tests/test_domain_foundation.py` | 缺逐件唯一性校验与序列号全生命周期查询 | F01 | — | CAP-INV-003（身份含 serial）；CAP-IN-002（收货扫描） | E3 |
| CAP-MD-007 | IMPLEMENTED | 包装规格（1 单元 = N 基本单位） | `domain/masterdata.py` | `tests/test_domain_foundation.py` | — | F01 | — | — | E1 |
| CAP-MV-001 | IMPLEMENTED | 移库守恒（同 command）+ 预占携带 | `services/transfer_service.py` | `tests/test_transfer_transit.py` | — | F08 | — | — | E1 |
| CAP-MV-002 | IMPLEMENTED | 取消/补偿/部分完成 | `services/transfer_service.py` | `tests/test_transfer_transit.py` | — | F08 | — | — | E1 |
| CAP-OUT-001 | IMPLEMENTED | 出库需求单 | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-002 | IMPLEMENTED | 分配 Allocation（不改变现存） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-003 | IMPLEMENTED | 预占 Reserve（来源作用域） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-004 | IMPLEMENTED | 拣货确认（守恒 BIN→STAGE） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-005 | IMPLEMENTED | 发运确认（仅从 STAGE 扣减） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-006 | IMPLEMENTED | 短拣显式记录 | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-007 | IMPLEMENTED | 重复分配/扫描幂等 | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-008 | IMPLEMENTED | 取消释放预占 | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | ApprovalGrant 核验（`capabilities/approval.py`）+ CAP-AUD-003（状态转换留痕） | E1 |
| CAP-OUT-009 | IMPLEMENTED | StagingBinding（暂存归属 + 不可再分配） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-010 | IMPLEMENTED | 暂存区不可分配（`Zone.promisable=false`，ADJ-7） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | F07 | — | E1 |
| CAP-OUT-011 | IMPLEMENTED | 部分发运收口（再发/回源/报废） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-PA-001 | IMPLEMENTED | 上架任务 + 建议 + 确认 + 过账 | `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | — | — | E1 |
| CAP-PA-002 | IMPLEMENTED | 建议与实际分离 | `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | — | — | E1 |
| CAP-PA-003 | IMPLEMENTED | 容量/混放/堆叠可达性校验 | `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | — | — | E1 |
| CAP-RES-001 | IMPLEMENTED | 库位类型（含发运暂存位） | `domain/masterdata.py` (LocationType/Location.kind) | `tests/test_domain_hardening.py`（可分配性）；`tests/test_p00053_resources.py`| —（库位类型 + kind 词汇 + 存储模式 fixed/random/mixed） | F02 | F06, F09 | CAP-MD-001（库位） | E2 |
| CAP-RES-002 | IMPLEMENTED | 容量校验（过账前） | `services/task_service.py` (_capacity_allows) | `tests/test_putaway_tasks.py::test_capacity_overflow_is_refused`；`tests/test_p00053_resources.py`（容量/单位不一致/重量未知）| 容量按单位比对；跨单位拒绝；无 HU 时按物料单位重量/体积计算 | F04 | F06 | CAP-RES-001（库位类型）；CAP-PA-003（过账前校验） | E2 |
| CAP-RES-003 | IMPLEMENTED | 站点/工作站与库位解耦 | 设计依据：`docs/domain/wms-domain-model.md` §1 / `architecture/boundaries.md` | —（无实现）；`tests/test_p00053_resources.py::test_resource_operations_over_http`| 工作站与库位解耦；未建设作业终端界面 | F02 | — | 待核验（无 Station 模型） | E4 |
| CAP-RES-004 | IMPLEMENTED | Carrier（物理器具）与 HU 分离 | `domain/hu.py` (Carrier, `hu.carrier_id`) | `tests/test_domain_foundation.py`（实体存在）；`tests/test_p00052_http_equipment.py`、`tests/test_p00052_task_and_ship_gate.py`| 载具状态 `departed` 需显式 `recover` 才能复用（发运 ≠ 回收） | F03 | F07 | CAP-HU-001（HU 持有 carrier_id）；Carrier 主数据待建 | E3 |
| CAP-RES-005 | IMPLEMENTED | StorageStack / StackPosition（物理堆叠） | `domain/masterdata.py` (StorageStack/StackPosition) | —（无行为测试）；`tests/test_p00053_stacking.py`| —（层位占用/一 HU 一位置/不悬空/释放随移动同步） | F04 | F08, F13 | CAP-RES-001（库位类型）；CAP-RES-003（站点/工作站） | E4 |
| CAP-RES-006 | IMPLEMENTED | Accessibility（可达性 + 重排要求） | `services/task_service.py`（`StorageStack.active` 判断） | `tests/test_putaway_tasks.py::test_unreachable_stack_is_refused`；`tests/test_p00053_stacking.py`（可达性/阻挡/重排）| 仅实现堆叠前/上层阻挡；设备型存储返回 SHUTTLE_REQUIRED 不虚构完成 | F04 | F08, F13 | CAP-RES-005（StorageStack）；重排任务候选（CAP-IE-004） | E3 |
| CAP-RES-007 | IMPLEMENTED | 承重/层数校验 | `domain/masterdata.py`（max_layers / max_total_weight） | —（无校验测试）；`tests/test_p00053_stacking.py`| —（单层承重、整堆承重、最大层数；未知重量拒绝） | F04 | — | CAP-RES-005（StorageStack 字段）；CAP-RES-002（容量校验点） | E4 |
| CAP-RET-001 | IMPLEMENTED | 客户退货入待检 | `services/return_service.py` | `tests/test_returns.py` | — | F12 | — | — | E1 |
| CAP-RET-002 | IMPLEMENTED | 供应商退货/拒收 | `services/return_service.py` | `tests/test_returns.py` | — | F12 | — | ApprovalGrant 核验（`capabilities/approval.py`）+ CAP-AUD-003（状态转换留痕） | E1 |
| CAP-RET-003 | IMPLEMENTED | 报废（审批 + 原因码） | `services/return_service.py` | `tests/test_returns.py` | — | F12 | — | — | E1 |
| CAP-TASK-001 | IMPLEMENTED | 执行中立的任务模型 | `services/task_service.py` | `tests/test_recovery.py` | — | F13 | — | — | E1 |
| CAP-TASK-002 | PARTIAL | 任务状态与单据状态分离 | `services/task_service.py` | `tests/test_recovery.py` | 缺单据侧全状态联动的场景化验收 | F13 | — | CAP-TASK-001；单据能力 CAP-IN-001 / CAP-OUT-001 / CAP-MV-001 | E3 |
| CAP-TASK-003 | IMPLEMENTED | `confirmed` ≠ `posted` | `services/task_service.py` | `tests/test_recovery.py` | — | F13 | — | — | E1 |
| CAP-TASK-004 | IMPLEMENTED | 暂停/异常/人工接管/恢复 | `services/task_service.py` | `tests/test_recovery.py` | — | F13 | — | — | E1 |
| CAP-TASK-005 | PARTIAL | 执行证据 + 接管留痕 | `services/task_service.py` | `tests/test_recovery.py` | 缺接管升级策略与 S-09 取证流程 | F13 | — | CAP-TASK-004（接管）；CAP-AUD-003（审计链） | E3 |
| CAP-TASK-006 | IMPLEMENTED | 在途保护（`protected_free`，仅 FREE 来源） | `services/task_service.py` | `tests/test_recovery.py` | — | F08 | F07 | — | E1 |
| CAP-TASK-007 | IMPLEMENTED | 超时不判完成/丢失 | `services/task_service.py` | `tests/test_recovery.py` | — | F13 | — | — | E1 |
## 二、状态统计（引用权威矩阵，不重新计数）

| 状态 | 数量 |
|---|---:|
| IMPLEMENTED | 49 |
| PARTIAL | 17 |
| DESIGNED | 9 |
| **STANDARD 合计** | **75** |

实现覆盖率 62/75 = **82.7%**。状态列逐项与 `wms-capability-coverage.md` 比对一致；
矩阵中 `CAP-HU-002` 曾把原因写在状态列（`PARTIAL（P0004.3-D…`），已修正为纯枚举值。

## 三、新增能力候选登记（A3，不进入 75 分母）

| 候选 | 名称 | 现有 CAP 覆盖 | 结论 | Primary F | 依赖 |
|---|---|---|---|---|---|
| C-01 | `HUType` 主数据 + `mixing_policy` | `CAP-HU-002` 声称但未实现 | 缺口补全 | F03 | CAP-HU-001；装载/入库/上架校验接入 `CAP-IN-002`、`CAP-PA-003` |
| C-02 | `PackingUnit` 装箱与 HU 绑定 | 否（表已建） | Core 新候选 | F03 | CAP-HU-001；`CAP-OUT-005`（发运） |
| C-03 | 随机仓堆叠（层数/承重/可达/重排） | `CAP-RES-005/006/007` PARTIAL | 缺口补全 | F04 | CAP-RES-001/005；`CAP-IE-004` |
| C-04 | 标准补货（水位/安全库存/缓存） | `CAP-IE-001` DESIGNED | 缺口补全 | F10 | CAP-INV-001；CAP-MV-001；CAP-TASK-001 |
| C-05 | 波次与分区拣货 | 否 | Core 新候选 | F09 | CAP-OUT-002/004；CAP-TASK-001 |
| C-06 | 库位策略引擎 | 部分（`CAP-PA-002` 内置规则） | Core 新候选 | F06 | CAP-RES-001/002；CAP-PA-001/003 |
| C-07 | Web / PDA 作业端 | 否 | 产品交互层 | F16 | 45 项 Capability Contract（统一入口） |
| C-08 | 标识体系（条码/二维码/RFID/标签） | 部分（`TaskEvidence(scan)`） | Core/Product 新候选 | F14 | CAP-TASK-005（证据）；CAP-MD-001（条码字段） |
| C-09 | 用户/角色/权限 + 生产审批平台 | 部分（`ApprovalGrant`） | 缺口补全 | F15 | `capabilities/approval.py`；CAP-AUD-003 |
| C-10 | 运营分析报表 | 否 | Product | F17 | CAP-AUD-*、对账工具（只读） |
| C-11 | 产品运维（安装/升级/备份/诊断） | 部分（健康检查/迁移/对账） | Product | F19 | CAP-ENG-* |
| C-12 | AI Copilot | 部分（45 契约） | AI 域 | F20 | 待 P0005-B 评估 |

## 四、依赖与跨域映射的核对说明（A-F03/A-F04）

- **一 CAP 一主域**：75 行 `Primary F` 均唯一；`Related F` 只做检索辅助，**不重复计数**
  （统计口径仍以矩阵为准）。
- 跨域统一后的重点项：
  - `CAP-RES-004`（Carrier）主域 **F03**（载具），关联 F07（库存占用）；
  - `CAP-RES-005/006/007` 主域 **F04**（动态位置与堆叠），关联 F08（库内作业）/F13（任务）；
  - `CAP-IE-001`（补货）主域 **F10**，关联 F07/F08/F13；
  - `CAP-MD-002`（巷道/货架层级）主域 **F02**，关联 F04。
- 依赖仅记录代码/领域模型中**真实存在**的前置能力；无法确认的标注 `待核验`
  （`CAP-RES-003`、`CAP-MD-001` 的批量入口、`CAP-INV-001/012` 的产品化边界）。

## 五、本次审计的局限

1. 未做逐能力运行时验证（本轮无代码变更）；等级按现有测试覆盖判定。
2. `E3` 包含"原语已实现、策略层未实现"的项目（`CAP-IE-002/003`、`CAP-INV-011`），
   已在缺口列注明。
3. 个别 PARTIAL 的缺口属"产品化展示/查询"（`CAP-INV-001`、`CAP-AUD-003/004`），
   **是否计入 Core 缺口待核验**。
4. `PLUGIN`(3) / `ADAPTER`(4) 未核验，不属本包范围。


## 二、RP-01 结案后的准入基线（不改变 75 分母）

RP-01 交付的是**可信执行基础**（身份上下文、数据范围、行级授权、高风险审批绑定、准入闸门），
不是新的业务能力。因此 RP-01 结案时上表 75 行的业务状态保持不变（`49 / 17 / 9`）；
P0005.2 结案后按**实际交付**重估为 `53 / 14 / 8`（见 §2.2）。
变化发生在"安全维度"而非"功能维度"，必须分开记录。

### 2.1 45 项契约准入 ≠ 75 项标准能力

| 口径 | 数量 | 含义 |
|---|---|---|
| 已准入契约（`ADMITTED_CAPABILITIES`） | **45** | 可执行能力契约（含操作级契约） |
| 其中落在上表 75 行 STANDARD 能力内 | **17** | 16 IMPLEMENTED + 1 PARTIAL（`CAP-INV-008` 预占重建） |
| 其余 28 项 | **28** | 操作级/单据级契约，**不属于** 75 项标准业务能力分母（见 C23 约束） |
| 75 行中尚无准入契约 | **58** | 这些能力的服务函数仍不带可信 `data_scope` 参数或未接线 |

**引用约定**：下表用反引号列 ID，避免与 §一 的 75 行审计表混同；本节不产生新的统计来源，
权威计数仍以 `docs/domain/wms-capability-coverage.md` §0.4 为准。

### 2.2 已准入且属 75 行标准能力的 17 项

`CAP-CNT-001` `CAP-CNT-002` `CAP-CNT-003` `CAP-CNT-004` `CAP-IN-001` `CAP-IN-002` `CAP-IN-003`
`CAP-MD-001` `CAP-MV-001` `CAP-MV-002` `CAP-INV-003` `CAP-INV-004` `CAP-INV-006` `CAP-INV-007`
`CAP-INV-008` `CAP-INV-009` `CAP-INV-010`

### 2.3 28 项操作级契约（已准入，不计入 75）

这 28 项是操作级/单据级契约（收货、上架、任务生命周期、盘点写入、退货、库存查询与维护等），
它们**不构成**标准业务能力行，C23 明确禁止用契约抬高 75 的分母。逐项清单不在此重复列举
（本文件不得引用未登记的 CAP ID），权威来源：
`docs/contracts/capability-manifest.json` 与 `factoryflow.security.ADMITTED_CAPABILITIES`。

### 2.4 RP-01 对这些能力的实际改变（安全维度）

| 能力 | 业务状态 | RP-01 后的安全事实 |
|---|---|---|
| `CAP-MV-002` 补偿 | IMPLEMENTED（不变） | 锁内重判 + 锁内构建补偿集合 + 审批事实摘要绑定；**支持边界**：仅同仓、可追溯、无活动预占冲突的 FREE 移动 |
| `CAP-INV-008` 预占重建 | PARTIAL（不变） | dry run + 审批 apply 走整仓授权；数据不自洽一律 `aborted`；**边界**：不修复 on_hand/held/Group/Allocation/Ledger |
| 供应商退货 / 报废（`CAP-RET-002` 及对应报废契约） | 契约准入 | 来源链 `Receipt→ReceiptLine→ReceiptHuAllocation` 证明 + 累计不超已接受量；RESERVED/混合不可自动补偿 |
| 全部 45 项 | — | 统一走可信 `AuthorizationContext` + 权限 + 数据范围 + 准入闸门；拒绝为 401/403/404 固定文案 |

### 2.5 仍然存在的**生产身份与审批平台**缺口

RP-01 建立的是**进程内可信边界**（面向可信应用代码的防误用屏障，不是沙箱），并未交付：

1. **生产身份认证**：无 OIDC/SAML/mTLS 接入，`StaticTokenVerifier` 仅用于测试与单机；
   会话、令牌刷新、用户目录、设备身份（PDA）全部未实现。
2. **生产审批平台**：`InMemoryApprovalRegistry` 为进程内实现，缺发行/核销/撤销、跨节点一致性、
   审批人与职责分离（SoD）策略；`commit()` ↔ `finalise_approval()` 仍存在非原子窗口。
3. **审批覆盖面**：仍有写能力无 `approval_scope_fields`（RP-07 清单），AI 写路径因此不可开启。

上述三项属于产品必需功能，不是"增强"，在 Core 完成定义中按阻断项登记（见路线图 §零）。

## 2.2 P0005.2 结案后的重估（分母不变，按实际交付）

| 能力 | 结案前 | 结案后 | 依据（可比对的业务事实） |
|---|---|---|---|
| `CAP-HU-002` 混装策略 | PARTIAL | **IMPLEMENTED** | HUType 三条策略落为主数据；`load`/`unload`/`split`/`merge`/`repack`/`nest`/`unnest` 与过账核心统一校验；嵌套子树与祖先策略均生效；跨货主一律拒绝；空 `can_hold` 表示禁止嵌套 |
| `CAP-HU-005` 非标准载具（IBC/桶） | DESIGNED | **IMPLEMENTED** | 自定义 HU 类型 + 载具建模/绑定/回收；IBC 与托盘端到端（收货→装载→绑定→移库→拣货→装箱→发运→载具 `departed`→`recover`） |
| `CAP-MD-001` 仓库/库区/库位/物料维护 | PARTIAL | **IMPLEMENTED** | 仓储层级与物料维护契约：站点、仓库、库区、库位、库位类型、物料均可创建/查询/停用；停用不删除 |
| `CAP-RES-004` Carrier 与 HU 分离 | PARTIAL | **IMPLEMENTED** | 载具独立生命周期（available/occupied/departed/retired）、类型约束、数据范围校验、发运即离开仓、`recover` 后复用 |

未升级项与原因（据实）：

- `CAP-MD-002` 库区/巷道/货架层级：已交付库区与库位类型，**巷道/货架层次模型未建立** → 仍 PARTIAL。
- `CAP-MD-006` 序列号管控：已交付序列号主数据、身份维度（含 trace 返回 serial_no），但**单件唯一性/序列号级拣选校验未强制** → 仍 PARTIAL。
- `CAP-RES-005/006/007`（堆叠/可达性/承重）：属 P0005.3 范围，未触碰。

统计：75 = **53 IMPLEMENTED / 14 PARTIAL / 8 DESIGNED**（49+4、17−3、9−1），覆盖率 **70.7%**。
契约数 53 与本题的 53 IMPLEMENTED 数值相同属于巧合，二者口径不同（C23/D0011）。

## 2.3 P0005.3 结案前的重估（分母不变）

| 能力 | P0005.2 后 | P0005.3 后 | 依据 |
|---|---|---|---|
| `CAP-MD-002` 库区/巷道/货架层级 | PARTIAL | **IMPLEMENTED** | 新增 `aisle`/`rack` 与 `location.level_no`，site→warehouse→zone→aisle→rack→level→location 可配置；平面仓可跳过 |
| `CAP-RES-001` 库位类型（含发运暂存位） | PARTIAL | **IMPLEMENTED** | 库位类型 + `kind` 词汇 + 存储模式（fixed/random/mixed）共同决定用途 |
| `CAP-RES-002` 容量校验（过账前） | PARTIAL | **IMPLEMENTED** | 数量容量按单位比对（跨单位拒绝）、重量/体积/尺寸在上架确认与整托移动前校验 |
| `CAP-RES-003` 站点/工作站与库位解耦 | DESIGNED | **IMPLEMENTED** | `workstation`（收货/上架/拣选/包装/暂存/发运）+ 库位映射表 |
| `CAP-RES-005` StorageStack / StackPosition | PARTIAL | **IMPLEMENTED** | 层位占用、一 HU 一位置、不悬空、移动时自动释放/落位 |
| `CAP-RES-006` Accessibility（可达性 + 重排） | PARTIAL | **IMPLEMENTED** | DIRECT / BLOCKED_BY_ABOVE / BLOCKED_BY_FRONT / SHUTTLE_REQUIRED + 前置重排任务 |
| `CAP-RES-007` 承重/层数校验 | PARTIAL | **IMPLEMENTED** | 单层承重、整堆承重、最大层数；未知重量一律拒绝 |
| `CAP-IE-004` 重排任务（堆叠取货前置） | DESIGNED | **IMPLEMENTED** | `WarehouseTask(kind=removal)`：创建不动库存、确认经守恒移动、可取消、确认前不可达 |

统计：75 = **61 IMPLEMENTED / 8 PARTIAL / 6 DESIGNED**（53+8、14−7、8−1），覆盖率 **81.3%**。
剩余 PARTIAL/DESIGNED 集中在库存语义细节、拣选策略、补货与波次（P0005.4/P0005.5 范围）。


## 2.4 P0005.4 新增策略功能（不计入 75 分母）

P0005.4 批准的空间模型、ABC 分类、标准补货、波次与分区拣选、布局优化及策略配置属于
**新增产品功能**，不在原 75 项标准能力口径内。它们按"产品验收状态"单独记录于
`docs/product/standard-wms-acceptance.md` §P0005.4，**不通过修改统计口径虚增完成度**：

- 75 项分母保持不变（当前 61 IMPLEMENTED / 8 PARTIAL / 6 DESIGNED）。
- 新增功能以契约与验收证据为准，不计入上表任何一行。