# Standard WMS 能力差距审计（P0005-A1，整改后）

> 权威状态源：`docs/domain/wms-capability-coverage.md`（状态列逐项比对，本文件不另立统计）。
> 基线 `23d1f98`；`STANDARD` 75 = **49 IMPLEMENTED / 17 PARTIAL / 9 DESIGNED**（分母未调整）。
> 每项给出 **Primary F Domain（唯一）**、**Related F Domains**、**Dependencies** 与证据等级：
> **E1** 源码+测试+业务场景；**E2** 源码+针对性测试；**E3** 源码/原语存在但仅领域级或现状固化测试；**E4** 仅设计依据（未实现）。

## 一、75 项逐项审计

| 能力 | 状态 | 业务含义 | 源码 / 设计依据 | 测试或证据 | 缺口 | Primary F | Related F | Dependencies | 等级 |
|---|---|---|---|---|---|---|---|---|---|
| CAP-AUD-003 | PARTIAL | 业务状态转换留痕（含接管链） | `audit/service.py` (record_audit) + `services/transfer_service.py` (manual_override 审计) | `tests/test_recovery.py::test_b1_takeover_then_duplicate_confirm_posts_once`、`tests/test_transfer_transit.py::test_s10_*` | 缺跨包统一追溯视图 | F17 | F13 | CAP-TASK-004（接管链）；各业务单据能力 | E2 |
| CAP-AUD-004 | PARTIAL | 补偿过账引用原 `command_ref` | `services/transfer_service.py` (move.compensate 引用原任务/命令) | `tests/test_recovery.py::test_b3_posted_move_is_reversed_by_a_new_conserving_movement` | 缺原命令↔补偿命令成对查询接口 | F17 | F08, F12 | CAP-MV-002（补偿）；CAP-INV-016（授权 apply） | E2 |
| CAP-CNT-001 | IMPLEMENTED | 盘点计划 + 显式冻结策略 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-002 | IMPLEMENTED | 实盘录入不过账 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-003 | IMPLEMENTED | 差异复核 + 审批 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-004 | IMPLEMENTED | 调整过账（仅审批后） | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | ApprovalGrant 核验（`capabilities/approval.py`）+ CAP-AUD-001/002（审计） | E1 |
| CAP-CNT-005 | IMPLEMENTED | 审批 ≠ 过账 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-006 | IMPLEMENTED | 同一库位并发盘点互斥（DB 约束） | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-CNT-007 | IMPLEMENTED | 冻结释放与过账同事务 | `services/count_service.py` | `tests/test_counting.py` | — | F11 | — | — | E1 |
| CAP-HU-001 | IMPLEMENTED | 建 HU / 装载 / 封箱 / 上架（内容由流水推导，ADJ-3） | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-HU-002 | PARTIAL | 混装（受 HUType.mixing_policy） | `domain/hu.py` (hu_type 自由文本，无 mixing_policy) | `tests/test_acceptance_d.py::test_s03_current_behaviour_multi_identity_pallet`（现状固化） | 无 `HUType`/`mixing_policy`：多身份同托记账已实现，装载混装拒绝未实现 | F03 | F05, F06 | CAP-HU-001（HU 实体）；依赖待建的 `HUType` 主数据（候选 C-01） | E3 |
| CAP-HU-003 | IMPLEMENTED | 容器嵌套（箱⊂托，深度受限） | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-HU-004 | IMPLEMENTED | 拆分/合并/换装 + 双向追溯 | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-HU-005 | DESIGNED | 非标准载具（IBC/桶） | 设计依据：`docs/domain/wms-domain-model.md` §4.1；无实现 | — | 无 IBC/桶类载具类型（依赖 HUType） | F03 | — | 候选 C-01（HUType）；CAP-RES-002（库位容量/约束）— 待核验具体库位约束 | E4 |
| CAP-HU-006 | IMPLEMENTED | HU 位置与内容位置一致性对账 | `domain/hu.py` | `tests/test_putaway_tasks.py` | — | F03 | — | — | E1 |
| CAP-IE-001 | DESIGNED | 补货（水位策略） | 设计依据：`docs/domain/wms-business-capabilities.md` §补货；无实现 | — | 无补货策略与补货任务生成（设计态） | F10 | F07, F08, F13 | CAP-INV-001/002（余额与可用量）；CAP-MV-001（补货移库）；CAP-TASK-001（任务） | E4 |
| CAP-IE-002 | DESIGNED | 冻结/解冻 | 原语：`domain/reservation.py` (StockHold) / `services/reservation_service.py` (create_hold/release_hold)；策略层无实现 | `tests/test_counting.py::test_cf1_failed_posting_restores_the_freeze`（原语） | 策略编排未实现（原语有） | F07 | F11 | CAP-INV-006（StockHold 原语）；CAP-AUD-003（留痕） | E3 |
| CAP-IE-003 | DESIGNED | 质量状态转换 | 原语：`services/return_service.py::release_quarantine`（QUARANTINE→AVAILABLE/BLOCKED 守恒转换） | `tests/test_returns.py::test_s12_customer_return_lands_in_quarantine` | 可配置状态迁移矩阵与审批联动未实现（守恒转换原语有） | F07 | F05, F12 | CAP-INV-003（身份 7 属性）；CAP-AUD-003（留痕） | E3 |
| CAP-IE-004 | DESIGNED | 重排任务（堆叠取货前置） | 设计依据：`docs/domain/wms-domain-model.md` §4.3（堆叠）；无实现 | — | 无重排任务（设计态） | F08 | F04 | CAP-RES-005/006（堆叠与可达性）；CAP-MV-001（守恒移库） | E4 |
| CAP-IE-005 | DESIGNED | 在途位移与回源 | 上游：`services/transfer_service.py` (跨仓 IN_TRANSIT / cancel 回源) | `tests/test_cross_lifecycle.py::test_af5_cross_warehouse_full_pallet_completes` | 跨仓出向/回源已实现；到达另一仓库接收未实现（A-F7） | F08 | F09 | CAP-MV-001/002（移库与补偿）；CAP-INV-011（TaskTransit）；跨仓接收（A-F7，待建） | E3 |
| CAP-IN-001 | IMPLEMENTED | 入库通知 → 收货 → 待上架 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | — | — | E1 |
| CAP-IN-002 | IMPLEMENTED | 部分收货 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | — | — | E1 |
| CAP-IN-003 | IMPLEMENTED | 差异记录与裁决 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | — | — | E1 |
| CAP-IN-004 | PARTIAL | 收货后待检/可用 | `services/inbound_service.py` | `tests/test_inbound_receiving.py` | 缺待检→可用转换的场景化验收 | F05 | — | CAP-IN-001/002（收货）；CAP-IE-003（质量转换原语） | E3 |
| CAP-INV-001 | PARTIAL | 现存与流水（业务单据来源） | `domain/models.py` (StockLedger/StockBalance) | `tests/test_posting.py`、`tests/test_consistency.py::test_c2_1_*` | 缺流水单据来源的产品化展示/追溯查询 | F07 | — | 待核验 | E1 |
| CAP-INV-003 | IMPLEMENTED | InventoryIdentity（7 属性身份键） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-004 | IMPLEMENTED | 补偿过账（不删流水） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-006 | IMPLEMENTED | 冻结 StockHold（独立事实） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-007 | IMPLEMENTED | allocatable 计算式（质量前置门槛） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-008 | PARTIAL | 预占重建 + 预占随库存移动 | `services/reservation_service.py::rebuild_reserved`；`hu_service.relocate_reserved_with_stock` | `tests/test_transfer_transit.py::test_s15_reserved_stock_moves_with_reservation`、`tests/test_consistency.py::test_c3_rebuild_reserved_*` | rebuild 与随货移动已实现；缺跨仓在途双计边界守卫（A-F7） | F07 | — | 待核验 | E1 |
| CAP-INV-009 | IMPLEMENTED | 质量状态转换（身份转换过账） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-010 | IMPLEMENTED | 身份转换通用机制（质量/HU/合并） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-INV-011 | DESIGNED | TaskTransit 在途记录 + `quantity_source` 区分 + 保护量（ADJ-4） | `domain/transfer.py` (TaskTransit) + `services/inventory_service.py` (protected_free_of) | `tests/test_transfer_transit.py::test_s16_*` | TaskTransit 已实现；缺全量在途对账报表 | F08 | F07, F13 | CAP-TASK-001（任务）；CAP-INV-001（余额） | E1 |
| CAP-INV-012 | DESIGNED | 在途/位置对账（PositionMismatch + 在途双计检查，ADJ-5） | `services/transfer_service.py::report_position_mismatch` | `tests/test_transfer_transit.py::test_s16_timeout_never_concludes_arrival_or_loss`（部分） | 有 mismatch 报告；缺独立记录表与 HU 冻结联动 | F08 | F07 | CAP-INV-011（TaskTransit）；CAP-HU-006（HU 位置对账） | E2 |
| CAP-INV-013 | IMPLEMENTED | 质量状态按身份隔离（待检不参与可用） | `domain/models.py` | `tests/test_posting.py` | — | F07 | — | — | E1 |
| CAP-MD-001 | PARTIAL | 仓库/库区/库位/物料维护 | `domain/masterdata.py` | `tests/test_domain_foundation.py` | 服务级 CRUD 有；缺批量维护/导入校验产品化入口 | F01 | — | 待核验 | E3 |
| CAP-MD-002 | PARTIAL | 库区/巷道/货架层级 | `domain/masterdata.py` (Zone/LocationType/Location) | `tests/test_domain_hardening.py` | 缺巷道与货架层级实体、库位编码规则 | F02 | F04 | CAP-MD-001（库位）；候选：巷道/货架实体 | E2 |
| CAP-MD-003 | IMPLEMENTED | 货主（Owner） | `domain/masterdata.py` | `tests/test_domain_foundation.py` | — | F01 | — | — | E1 |
| CAP-MD-004 | IMPLEMENTED | UOM 与换算（可逆） | `domain/masterdata.py` | `tests/test_domain_foundation.py` | — | F01 | — | — | E1 |
| CAP-MD-005 | IMPLEMENTED | 批次 Lot（有效期/质量属性） | `domain/masterdata.py` | `tests/test_domain_foundation.py` | — | F01 | — | — | E1 |
| CAP-MD-006 | PARTIAL | 序列号管控（唯一、单件） | `domain/masterdata.py` (Serial) + `domain/posting.py::resolve_identity` | `tests/test_domain_foundation.py`（身份解析） | 缺逐件唯一性校验与序列号全生命周期查询 | F01 | — | CAP-INV-003（身份含 serial）；CAP-IN-002（收货扫描） | E3 |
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
| CAP-OUT-008 | IMPLEMENTED | 取消释放预占 | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | ApprovalGrant 核验（`capabilities/approval.py`）+ CAP-AUD-001/002（审计） | E1 |
| CAP-OUT-009 | IMPLEMENTED | StagingBinding（暂存归属 + 不可再分配） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-OUT-010 | IMPLEMENTED | 暂存区不可分配（`Zone.promisable=false`，ADJ-7） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | F07 | — | E1 |
| CAP-OUT-011 | IMPLEMENTED | 部分发运收口（再发/回源/报废） | `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | — | — | E1 |
| CAP-PA-001 | IMPLEMENTED | 上架任务 + 建议 + 确认 + 过账 | `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | — | — | E1 |
| CAP-PA-002 | IMPLEMENTED | 建议与实际分离 | `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | — | — | E1 |
| CAP-PA-003 | IMPLEMENTED | 容量/混放/堆叠可达性校验 | `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | — | — | E1 |
| CAP-RES-001 | PARTIAL | 库位类型（含发运暂存位） | `domain/masterdata.py` (LocationType/Location.kind) | `tests/test_domain_hardening.py`（库位可分配性） | 缺库位类型的容量模板与分配策略联动 | F02 | F06, F09 | CAP-MD-001（库位） | E2 |
| CAP-RES-002 | PARTIAL | 容量校验（过账前） | `services/task_service.py` (_capacity_allows) | `tests/test_putaway_tasks.py::test_capacity_overflow_is_refused` | 容量按总量校验；缺体积/重量与混放组合 | F04 | F06 | CAP-RES-001（库位类型）；CAP-PA-003（过账前校验） | E2 |
| CAP-RES-003 | DESIGNED | 站点/工作站与库位解耦 | 设计依据：`docs/domain/wms-domain-model.md` §1 / `architecture/boundaries.md`（无 Station 模型） | —（无实现） | 无 Station 模型（设计态） | F02 | — | 待核验（无 Station 模型，与 CAP-MD-001 关系未定义） | E4 |
| CAP-RES-004 | PARTIAL | Carrier（物理器具）与 HU 分离 | `domain/hu.py` (Carrier, `hu.carrier_id`) | `tests/test_domain_foundation.py`（Carrier 实体存在性） | 无承运商主数据与责任归属视图 | F03 | F03, F07 | CAP-HU-001（HU 持有 carrier_id）；Carrier 主数据待建 | E3 |
| CAP-RES-005 | PARTIAL | StorageStack / StackPosition（物理堆叠） | `domain/masterdata.py` (StorageStack/StackPosition) | —（无行为测试） | 模型在、无层数/承重校验与堆叠占用服务 | F04 | F08, F13 | CAP-RES-001（库位类型）；CAP-RES-003（站点/工作站）— 待核验堆叠与站点关系 | E4 |
| CAP-RES-006 | PARTIAL | Accessibility（可达性 + 重排要求） | `services/task_service.py` (`StorageStack.active` 判断) | `tests/test_putaway_tasks.py::test_unreachable_stack_is_refused`（仅停用判断） | 仅停用判断；缺可达性算法与重排 | F04 | F08, F13 | CAP-RES-005（StorageStack）；`RearrangeTask` 待建（候选，对应 CAP-IE-004） | E3 |
| CAP-RES-007 | PARTIAL | 承重/层数校验 | `domain/masterdata.py` (max_layers / max_total_weight 字段) | —（无校验测试） | 字段在、缺过账前层数/承重校验 | F04 | F04 | CAP-RES-005（StorageStack 字段）；CAP-RES-002（容量校验点） | E4 |
| CAP-RET-001 | IMPLEMENTED | 客户退货入待检 | `services/return_service.py` | `tests/test_returns.py` | — | F12 | — | — | E1 |
| CAP-RET-002 | IMPLEMENTED | 供应商退货/拒收 | `services/return_service.py` | `tests/test_returns.py` | — | F12 | — | ApprovalGrant 核验（`capabilities/approval.py`）+ CAP-AUD-001/002（审计） | E1 |
| CAP-RET-003 | IMPLEMENTED | 报废（审批 + 原因码） | `services/return_service.py` | `tests/test_returns.py` | — | F12 | — | — | E1 |
| CAP-TASK-001 | IMPLEMENTED | 执行中立的任务模型 | `services/task_service.py` | `tests/test_recovery.py` | — | F13 | — | — | E1 |
| CAP-TASK-002 | PARTIAL | 任务状态与单据状态分离 | `services/task_service.py` | `tests/test_recovery.py` | 缺单据侧全状态联动的场景化验收 | F13 | — | CAP-TASK-001；相关单据能力（CAP-IN-001 / CAP-OUT-001 / CAP-MV-003） | E3 |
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

实现覆盖率 49/75 = **65.3%**。状态列逐项与 `wms-capability-coverage.md` 比对一致；
矩阵中 `CAP-HU-002` 曾把原因写在状态列（`PARTIAL（P0004.3-D…`），已修正为纯枚举值。

## 三、新增能力候选登记（A3，不进入 75 分母）

| 候选 | 名称 | 现有 CAP 覆盖 | 结论 | Primary F | 依赖 |
|---|---|---|---|---|---|
| C-01 | `HUType` 主数据 + `mixing_policy` | `CAP-HU-002` 声称但未实现 | 缺口补全 | F03 | CAP-HU-001；装载/入库/上架校验接入 `CAP-IN-002`、`CAP-PA-003` |
| C-02 | `PackingUnit` 装箱与 HU 绑定 | 否（表已建） | Core 新候选 | F03 | CAP-HU-001；`CAP-OUT-005`（发运） |
| C-03 | 随机仓堆叠（层数/承重/可达/重排） | `CAP-RES-005/006/007` PARTIAL | 缺口补全 | F04 | CAP-RES-001/005；`CAP-IE-004` |
| C-04 | 标准补货（水位/安全库存/缓存） | `CAP-IE-001` DESIGNED | 缺口补全 | F10 | CAP-INV-001/002；CAP-MV-001；CAP-TASK-001 |
| C-05 | 波次与分区拣货 | 否 | Core 新候选 | F09 | CAP-OUT-002/004；CAP-TASK-001 |
| C-06 | 库位策略引擎 | 部分（`CAP-PA-002` 内置规则） | Core 新候选 | F06 | CAP-RES-001/002；CAP-PA-001/003 |
| C-07 | Web / PDA 作业端 | 否 | 产品交互层 | F16 | 45 项 Capability Contract（统一入口） |
| C-08 | 标识体系（条码/二维码/RFID/标签） | 部分（`TaskEvidence(scan)`） | Core/Product 新候选 | F14 | CAP-TASK-005（证据）；CAP-MD-001（条码字段） |
| C-09 | 用户/角色/权限 + 生产审批平台 | 部分（`ApprovalGrant`） | 缺口补全 | F15 | `capabilities/approval.py`；CAP-AUD-001/002 |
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
