# Standard WMS 能力差距审计（P0005-A1）

> 权威状态源：`docs/domain/wms-capability-coverage.md`。本文件**只做逐项证据审计，不建立第二份统计**。
> 基线 `0103e7b`；`STANDARD` 75 = 49 IMPLEMENTED / 17 PARTIAL / 9 DESIGNED。
> 证据等级：**E1** 源码+测试+业务场景；**E2** 源码+针对性测试；**E3** 源码+仅领域测试；**E4** 仅模型/字段；**待核验** 本次未逐行确认。

## 一、75 项逐项审计

| 能力 | 状态 | 业务含义 | 源码 | 测试 | 缺口 | F 域 | 证据等级 |
|---|---|---|---|---|---|---|---|
| CAP-MD-001 | PARTIAL | 仓库/库区/库位/物料维护 | `domain/masterdata.py`, `services/masterdata_service.py` | `tests/test_domain_foundation.py` | CRUD 已实现；缺批量维护/导入校验的产品化入口（服务级存在）— 待核验是否属 Core 缺口 | F01 | E3 |
| CAP-MD-002 | PARTIAL | 库区/巷道/货架层级 | `domain/masterdata.py`, `services/masterdata_service.py` | `tests/test_domain_foundation.py` | 缺巷道与货架层级实体、库位编码规则引擎 | F01 | E3 |
| CAP-MD-003 | IMPLEMENTED | 货主（Owner） | `domain/masterdata.py`, `services/masterdata_service.py` | `tests/test_domain_foundation.py` | — | F01 | E2 |
| CAP-MD-004 | IMPLEMENTED | UOM 与换算（可逆） | `domain/masterdata.py`, `services/masterdata_service.py` | `tests/test_domain_foundation.py` | — | F01 | E2 |
| CAP-MD-005 | IMPLEMENTED | 批次 Lot（有效期/质量属性） | `domain/masterdata.py`, `services/masterdata_service.py` | `tests/test_domain_foundation.py` | — | F01 | E2 |
| CAP-MD-006 | PARTIAL | 序列号管控（唯一、单件） | `domain/masterdata.py`, `services/masterdata_service.py` | `tests/test_domain_foundation.py` | `Serial` 支持存在；缺逐件唯一性校验与序列号全生命周期查询流程 | F01 | E3 |
| CAP-MD-007 | IMPLEMENTED | 包装规格（1 单元 = N 基本单位） | `domain/masterdata.py`, `services/masterdata_service.py` | `tests/test_domain_foundation.py` | — | F01 | E2 |
| CAP-RES-001 | PARTIAL | 库位类型（含发运暂存位） | — | — | 缺库位类型容量模板与分配策略联动 | F02 | E3 |
| CAP-RES-002 | PARTIAL | 容量校验（过账前） | — | — | 容量按总量校验；缺体积/重量核算与混放组合校验 | F02 | E3 |
| CAP-RES-003 | DESIGNED | 站点/工作站与库位解耦 | — | — | 缺站点/工作站实体与库位解耦（无 Station 模型） | F02 | E4 |
| CAP-RES-004 | PARTIAL | Carrier（物理器具）与 HU 分离 | — | — | `carrier_id` 外键存在；缺承运商主数据、责任归属与在途责任视图 | F02 | E3 |
| CAP-RES-005 | PARTIAL | StorageStack / StackPosition（物理堆叠） | — | — | 模型存在；缺层数与承重校验、堆叠占用服务 | F02 | E3 |
| CAP-RES-006 | PARTIAL | Accessibility（可达性 + 重排要求） | — | — | 仅停用堆叠不可达判断；缺可达性算法与重排任务 | F02 | E3 |
| CAP-RES-007 | PARTIAL | 承重/层数校验 | — | — | 字段存在；缺过账前层数/承重实际校验 | F02 | E3 |
| CAP-HU-001 | IMPLEMENTED | 建 HU / 装载 / 封箱 / 上架（内容由流水推导，ADJ-3） | `domain/hu.py`, `services/hu_service.py` | `tests/test_putaway_tasks.py`, `tests/test_acceptance_d.py` | — | F03 | E2 |
| CAP-HU-002 | PARTIAL（P0004.3-D | 混装（受 HUType.mixing_policy） | `domain/hu.py`, `services/hu_service.py` | `tests/test_putaway_tasks.py`, `tests/test_acceptance_d.py` | `hu_type` 为自由文本，无 HUType 实体与 mixing_policy 校验；多身份同托记账已验证，装载混装拒绝未实现 | F03 | E3 |
| CAP-HU-003 | IMPLEMENTED | 容器嵌套（箱⊂托，深度受限） | `domain/hu.py`, `services/hu_service.py` | `tests/test_putaway_tasks.py`, `tests/test_acceptance_d.py` | — | F03 | E2 |
| CAP-HU-004 | IMPLEMENTED | 拆分/合并/换装 + 双向追溯 | `domain/hu.py`, `services/hu_service.py` | `tests/test_putaway_tasks.py`, `tests/test_acceptance_d.py` | — | F03 | E2 |
| CAP-HU-005 | DESIGNED | 非标准载具（IBC/桶） | `domain/hu.py`, `services/hu_service.py` | `tests/test_putaway_tasks.py`, `tests/test_acceptance_d.py` | 缺 IBC/桶类非标载具类型与库位约束（依赖 HUType 主数据） | F03 | E4 |
| CAP-HU-006 | IMPLEMENTED | HU 位置与内容位置一致性对账 | `domain/hu.py`, `services/hu_service.py` | `tests/test_putaway_tasks.py`, `tests/test_acceptance_d.py` | — | F03 | E2 |
| CAP-INV-001 | PARTIAL | 现存与流水（业务单据来源） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | 缺流水上单据来源字段的产品化展示与追溯查询 | F07 | E3 |
| CAP-INV-003 | IMPLEMENTED | InventoryIdentity（7 属性身份键） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | — | F07 | E2 |
| CAP-INV-004 | IMPLEMENTED | 补偿过账（不删流水） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | — | F07 | E1 |
| CAP-INV-006 | IMPLEMENTED | 冻结 StockHold（独立事实） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | — | F07 | E1 |
| CAP-INV-007 | IMPLEMENTED | allocatable 计算式（质量前置门槛） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | — | F07 | E2 |
| CAP-INV-008 | PARTIAL | 预占重建 + 预占随库存移动 | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | rebuild/随货移动已实现；缺跨仓在途双计边界守卫（与 A-F7 同域） | F07 | E3 |
| CAP-INV-009 | IMPLEMENTED | 质量状态转换（身份转换过账） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | — | F07 | E1 |
| CAP-INV-010 | IMPLEMENTED | 身份转换通用机制（质量/HU/合并） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | — | F07 | E2 |
| CAP-INV-011 | DESIGNED | TaskTransit 在途记录 + `quantity_source` 区分 + 保护量（ADJ-4） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | `TaskTransit` + `quantity_source` 已实现；缺全量在途对账报表 | F07 | E4 |
| CAP-INV-012 | DESIGNED | 在途/位置对账（PositionMismatch + 在途双计检查，ADJ-5） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | `report_position_mismatch` 已提供；缺独立 PositionMismatch 记录与 HU 冻结联动 | F07 | E4 |
| CAP-INV-013 | IMPLEMENTED | 质量状态按身份隔离（待检不参与可用） | `domain/models.py`, `domain/posting.py`, `services/inventory_service.py` | `tests/test_posting.py`, `tests/test_consistency.py` | — | F07 | E2 |
| CAP-IN-001 | IMPLEMENTED | 入库通知 → 收货 → 待上架 | `domain/inbound.py`, `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | E1 |
| CAP-IN-002 | IMPLEMENTED | 部分收货 | `domain/inbound.py`, `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | E1 |
| CAP-IN-003 | IMPLEMENTED | 差异记录与裁决 | `domain/inbound.py`, `services/inbound_service.py` | `tests/test_inbound_receiving.py` | — | F05 | E1 |
| CAP-IN-004 | PARTIAL | 收货后待检/可用 | `domain/inbound.py`, `services/inbound_service.py` | `tests/test_inbound_receiving.py` | 收货可按质量状态入库；缺待检→可用的场景化验收（质量转换原语在 F 包，仅限 QUARANTINE 来源） | F05 | E3 |
| CAP-PA-001 | IMPLEMENTED | 上架任务 + 建议 + 确认 + 过账 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | E1 |
| CAP-PA-002 | IMPLEMENTED | 建议与实际分离 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | E2 |
| CAP-PA-003 | IMPLEMENTED | 容量/混放/堆叠可达性校验 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py` | — | F06 | E2 |
| CAP-MV-001 | IMPLEMENTED | 移库守恒（同 command）+ 预占携带 | `domain/transfer.py`, `services/transfer_service.py` | `tests/test_transfer_transit.py` | — | F08 | E1 |
| CAP-MV-002 | IMPLEMENTED | 取消/补偿/部分完成 | `domain/transfer.py`, `services/transfer_service.py` | `tests/test_transfer_transit.py` | — | F08 | E2 |
| CAP-IE-001 | DESIGNED | 补货（水位策略） | `domain/transfer.py`, `services/transfer_service.py` | `tests/test_transfer_transit.py` | 缺水位/安全库存补货策略与补货任务生成 | F08 | E4 |
| CAP-IE-002 | DESIGNED | 冻结/解冻 | `domain/transfer.py`, `services/transfer_service.py` | `tests/test_transfer_transit.py` | StockHold 原语存在；缺冻结/解冻策略编排（自动解冻、期限、审批联动） | F08 | E4 |
| CAP-IE-003 | DESIGNED | 质量状态转换 | `domain/transfer.py`, `services/transfer_service.py` | `tests/test_transfer_transit.py` | 守恒质量转换已实现；缺可配置状态迁移矩阵与审批联动 | F08 | E4 |
| CAP-IE-004 | DESIGNED | 重排任务（堆叠取货前置） | `domain/transfer.py`, `services/transfer_service.py` | `tests/test_transfer_transit.py` | 缺重排任务（堆叠取货前置动作） | F08 | E4 |
| CAP-IE-005 | DESIGNED | 在途位移与回源 | `domain/transfer.py`, `services/transfer_service.py` | `tests/test_transfer_transit.py` | 跨仓 IN_TRANSIT 与取消回源已实现；缺到达另一仓库的接收与货主转移（A-F7 受控拒绝） | F08 | E4 |
| CAP-OUT-001 | IMPLEMENTED | 出库需求单 | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E2 |
| CAP-OUT-002 | IMPLEMENTED | 分配 Allocation（不改变现存） | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E1 |
| CAP-OUT-003 | IMPLEMENTED | 预占 Reserve（来源作用域） | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E1 |
| CAP-OUT-004 | IMPLEMENTED | 拣货确认（守恒 BIN→STAGE） | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E1 |
| CAP-OUT-005 | IMPLEMENTED | 发运确认（仅从 STAGE 扣减） | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E2 |
| CAP-OUT-006 | IMPLEMENTED | 短拣显式记录 | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E2 |
| CAP-OUT-007 | IMPLEMENTED | 重复分配/扫描幂等 | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E1 |
| CAP-OUT-008 | IMPLEMENTED | 取消释放预占 | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E1 |
| CAP-OUT-009 | IMPLEMENTED | StagingBinding（暂存归属 + 不可再分配） | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E1 |
| CAP-OUT-010 | IMPLEMENTED | 暂存区不可分配（`Zone.promisable=false`，ADJ-7） | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E1 |
| CAP-OUT-011 | IMPLEMENTED | 部分发运收口（再发/回源/报废） | `domain/outbound.py`, `services/outbound_service.py` | `tests/test_outbound.py` | — | F09 | E2 |
| CAP-CNT-001 | IMPLEMENTED | 盘点计划 + 显式冻结策略 | `domain/counting.py`, `services/count_service.py` | `tests/test_counting.py` | — | F11 | E1 |
| CAP-CNT-002 | IMPLEMENTED | 实盘录入不过账 | `domain/counting.py`, `services/count_service.py` | `tests/test_counting.py` | — | F11 | E1 |
| CAP-CNT-003 | IMPLEMENTED | 差异复核 + 审批 | `domain/counting.py`, `services/count_service.py` | `tests/test_counting.py` | — | F11 | E1 |
| CAP-CNT-004 | IMPLEMENTED | 调整过账（仅审批后） | `domain/counting.py`, `services/count_service.py` | `tests/test_counting.py` | — | F11 | E1 |
| CAP-CNT-005 | IMPLEMENTED | 审批 ≠ 过账 | `domain/counting.py`, `services/count_service.py` | `tests/test_counting.py` | — | F11 | E1 |
| CAP-CNT-006 | IMPLEMENTED | 同一库位并发盘点互斥（DB 约束） | `domain/counting.py`, `services/count_service.py` | `tests/test_counting.py` | — | F11 | E1 |
| CAP-CNT-007 | IMPLEMENTED | 冻结释放与过账同事务 | `domain/counting.py`, `services/count_service.py` | `tests/test_counting.py` | — | F11 | E1 |
| CAP-RET-001 | IMPLEMENTED | 客户退货入待检 | `domain/returns.py`, `services/return_service.py` | `tests/test_returns.py` | — | F12 | E1 |
| CAP-RET-002 | IMPLEMENTED | 供应商退货/拒收 | `domain/returns.py`, `services/return_service.py` | `tests/test_returns.py` | — | F12 | E1 |
| CAP-RET-003 | IMPLEMENTED | 报废（审批 + 原因码） | `domain/returns.py`, `services/return_service.py` | `tests/test_returns.py` | — | F12 | E2 |
| CAP-TASK-001 | IMPLEMENTED | 执行中立的任务模型 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py`, `tests/test_recovery.py` | — | F13 | E1 |
| CAP-TASK-002 | PARTIAL | 任务状态与单据状态分离 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py`, `tests/test_recovery.py` | 任务与单据状态已分离；缺单据侧全状态联动的场景化验收 | F13 | E3 |
| CAP-TASK-003 | IMPLEMENTED | `confirmed` ≠ `posted` | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py`, `tests/test_recovery.py` | — | F13 | E2 |
| CAP-TASK-004 | IMPLEMENTED | 暂停/异常/人工接管/恢复 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py`, `tests/test_recovery.py` | — | F13 | E2 |
| CAP-TASK-005 | PARTIAL | 执行证据 + 接管留痕 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py`, `tests/test_recovery.py` | 接管与证据已实现；缺升级策略（超时/多级接管）与 S-09 取证流程 | F13 | E3 |
| CAP-TASK-006 | IMPLEMENTED | 在途保护（`protected_free`，仅 FREE 来源） | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py`, `tests/test_recovery.py` | — | F13 | E2 |
| CAP-TASK-007 | IMPLEMENTED | 超时不判完成/丢失 | `domain/task.py`, `services/task_service.py` | `tests/test_putaway_tasks.py`, `tests/test_recovery.py` | — | F13 | E2 |
| CAP-AUD-003 | PARTIAL | 业务状态转换留痕（含接管链） | — | — | 状态转换与接管链已审计；缺跨包统一追溯视图 | F17 | E3 |
| CAP-AUD-004 | PARTIAL | 补偿过账引用原 `command_ref` | — | — | 补偿引用原命令已实现；缺原命令↔补偿命令成对查询接口 | F17 | E3 |

## 二、状态统计（引用权威矩阵，不重新计数）

| 状态 | 数量 |
|---|---:|
| IMPLEMENTED | 49 |
| PARTIAL | 17 |
| DESIGNED | 9 |
| **STANDARD 合计** | **75** |

实现覆盖率 49/75 = **65.3%**（分母未调整）。

## 三、新增能力候选登记（A3）

候选项**不进入 75 项 STANDARD 分母**。判定原则：先检查现有 CAP 是否已覆盖，
仅语义确实不同者登记为候选；属"已有 CAP 的缺口补全"者不新增能力项。

| 候选 | 名称 | 现有 CAP 覆盖情况 | 结论 | 归属 | 优先级 |
|---|---|---|---|---|---|
| C-01 | `HUType` 主数据（含 `mixing_policy`） | `CAP-HU-002` 声称已实现但仓库中无该机制 | **缺口补全**（修好后 CAP-HU-002 可回 IMPLEMENTED） | Core / F03 | P1 |
| C-02 | `PackingUnit` 装箱与 HU 绑定 | 否（表已建、无服务） | Core 新候选 | Core / F03 | P2 |
| C-03 | 随机仓动态库位与堆叠策略 | 部分（`CAP-RES-005/006/007` PARTIAL） | **缺口补全** | Core / F04 | P1 |
| C-04 | 标准补货（水位/安全库存/缓存） | 否（`CAP-IE-001` DESIGNED） | **缺口补全** | Core / F10 | P2 |
| C-05 | 波次与分区拣货 | 否 | Core 新候选 | Core / F09 | P3 |
| C-06 | 库位策略引擎（上架/拣选策略可配置） | 部分（`CAP-PA-002` 建议位为内置规则） | Core 新候选（策略化） | Core / F06 | P3 |
| C-07 | Web 管理端 / PDA 作业端 | 否 | 产品交互层新候选（非 Core 能力） | Product / F16 | 待 P0005-C |
| C-08 | 标识体系（条码/二维码/RFID/标签打印） | 部分（`TaskEvidence(scan)` 已有扫码值） | Core/Product 新候选 | F14 | P2 |
| C-09 | 用户、角色、权限与生产审批平台 | 部分（`ApprovalGrant` 核验式授权已实现） | **缺口补全**（生产审批平台） | Core / F15 | P2 |
| C-10 | 运营分析（库存/效率/异常报表） | 否 | Product 新候选（只读分析层） | Product / F17 | P3 |
| C-11 | 产品运维（安装/升级/备份/诊断） | 部分（健康检查、审计、对账工具） | Product 新候选 | Product / F19 | P3 |
| C-12 | AI Copilot（知识/查询/诊断/建议/受控调用） | 部分（45 项 Capability Contract 为基础） | AI 域新候选（F20） | AI / F20 | 待 P0005-B |

**结论分类**：C-01/C-03/C-04/C-09 为"已有 CAP 缺口补全"（不新增分母）；
C-02/C-05/C-06/C-08 为 Core 新候选（是否纳入 STANDARD 目录需后续单独评审）；
C-07/C-10/C-11 为产品面；C-12 为 AI 域。

## 四、本次审计的局限（如实登记）

1. 证据分级依据仓库现有测试覆盖范围，**未做逐能力的运行时验证**（本轮不写代码）。
2. `E2` 中的主数据类能力缺少端到端业务场景，只能给到 E2/E3，不给 E1。
3. 25 项非 IMPLEMENTED 的缺口说明来自 P0004.3-D 复核 + 本次源码核对；
   `CAP-INV-001`、`CAP-AUD-003/004` 属"产品化展示/查询"缺口，**是否计入 Core 缺口待核验**。
4. `PLUGIN`(3) / `ADAPTER`(4) 未核验——不属 P0005-A 授权范围。
5. 未评估工作量，不给出工期估计。
