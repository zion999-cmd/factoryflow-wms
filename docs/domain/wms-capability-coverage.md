# 业务能力覆盖与验收矩阵（Business Capability Coverage Matrix）

> 状态：**P0004 交付物**。所有状态反映**当前真实实现**，不因设计完成而提升。
>
> **强制规则**（P0004 §6.2）：
> - 不得用 pytest 通过数量推导业务完成百分比。
> - 不得用函数覆盖率代替业务场景覆盖率。
> - 状态为 `NOT_IMPLEMENTED` / `DESIGNED` 的能力，即使有测试文件覆盖其"原语"，也不能标记 PASS。

## 0. 统计总览（截至 2026-11-29，P0004 设计阶段）

| 状态 | 能力数 | 占比 |
|------|--------|------|
| IMPLEMENTED | **12** | 16.2% |
| PARTIAL | **6** | 8.1% |
| DESIGNED | **56** | 75.7% |
| NOT_IMPLEMENTED | 0（设计阶段无「未设计」项） | 0% |
| **合计** | **74** | 100% |

> 统计口径：按本文件全部 `CAP-*` 行逐行核对（脚本统计，非手工累加）。
> `IMPLEMENTED` 全部属于**工程基座**（过账/幂等/并发/重建/追加只读/审计/可观测/配置/健康/RCS 协议 Mock），
> **没有一项属于标准仓储业务**。

> 说明：`DESIGNED` 表示 P0004 已给出可实施设计（模型 + 生命周期 + 场景 + 验收判据），
> 代码尚未落地。`PARTIAL` 表示部分原语已实现但业务语义缺失。

## 1. 工程基座能力（ENG）

| 能力 ID | 域 | 场景 | 前置 | 操作 | 预期结果 | 库存影响 | 异常/补偿 | 领域实体 | 实现状态 | 验收状态 | 证据 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| CAP-ENG-001 | 工程 | S-13 | — | 调用 `posting.post()` | 追加流水 + 更新余额，同事务 | 立即过账 | 越界 `InsufficientStock`；死锁 `PostingConflict` 可重试 | StockLedger, StockBalance, PostingCommand | **IMPLEMENTED** | **PASS** | `domain/posting.py`；`test_posting.py` 19 项 |
| CAP-ENG-002 | 工程 | S-13 | 同 ref 同内容重复提交 | 重放过账 | 返回既有结果，不重复过账 | 不重复 | 同 ref 异内容 → `IdempotencyConflict` | PostingCommand | **IMPLEMENTED** | **PASS** | 迁移 `0002`；`test_idempotent_*` |
| CAP-ENG-003 | 工程 | S-06 | 余额被污染 | `rebuild_balances()` | 余额由流水精确重建 | 修复 | 幂等可重复执行 | StockBalance, StockLedger | **IMPLEMENTED** | **PASS** | `test_balances_rebuild_exactly_from_ledger` |
| CAP-ENG-004 | 工程 | S-09 | 需要对历史纠错 | 流水/审计 UPDATE/DELETE | 被数据库拒绝 | 不可变更 | 必须补偿过账 | StockLedger, AuditEvent | **IMPLEMENTED** | **PASS** | DB 触发器；`test_ledger_rows_cannot_be_*` |
| CAP-ENG-005 | 工程 | S-13 | 库存过账 | `record_audit()` 同事务 | 审计与过账同成功/同失败 | 一致 | 审计失败 → 过账回滚 | AuditEvent | **IMPLEMENTED** | **PASS** | `test_audit_failure_rolls_back_the_posting` |
| CAP-ENG-006 | 工程 | S-10 | 请求进入 | 中间件生成/校验 trace/correlation | 日志与响应头可关联 | 无 | 伪造 ID → 本地 mint + 记录 | — | **IMPLEMENTED** | **PASS** | `test_correlation.py` 37 项 |
| CAP-ENG-007 | 工程 | S-13 | 故障发生 | 结构化日志 + 错误分类 + 健康检查 | 可诊断、无泄露 | 无 | — | — | **IMPLEMENTED** | **PASS** | `test_{logging,errors,health,config}.py` |

## 2. 主数据（MD）

| 能力 ID | 域 | 场景 | 前置 | 操作 | 预期结果 | 库存影响 | 异常/补偿 | 领域实体 | 实现状态 | 验收状态 | 证据 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| CAP-MD-001 | 主数据 | — | 无 | 建仓库/库位/物料 | 主数据可维护 | 无 | 编码重复拒绝 | Warehouse, Location, Product | **PARTIAL** | NOT_TESTED | 三张表存在；无维护 API/领域服务；`location` 无库区/层级/容量 |
| CAP-MD-002 | 主数据 | — | 无 | 建库区/巷道/货架层级 | 层级存储结构 | 无 | 循环引用拒绝 | Zone | **DESIGNED** | NOT_TESTED | `wms-domain-model.md` §2 |
| CAP-MD-003 | 主数据 | S-01 | 无 | 建货主 | 多货主隔离 | 无 | — | Owner | **DESIGNED** | NOT_TESTED | 同上 §3.2 |
| CAP-MD-004 | 主数据 | — | 无 | 维护 UOM 与换算 | 换算链可用且可逆 | 无 | 不可逆换算拒绝 | Uom, UomConversion | **DESIGNED** | NOT_TESTED | 同上 §2；当前仅 `product.uom` 字符串 |
| CAP-MD-005 | 主数据 | S-03 | 无 | 维护批次（Lot）实体 | 批次带有效期/质量属性 | 无 | — | Lot | **DESIGNED** | NOT_TESTED | 当前仅 `batch` 字符串 |
| CAP-MD-006 | 主数据 | — | 无 | 序列号管控配置 | 序列号单品可追溯 | 无 | 重复序列号拒绝 | Serial, TrackingPolicy | **DESIGNED** | NOT_TESTED | 同上 |
| CAP-MD-007 | 主数据 | S-01 | 无 | 维护包装规格 | 1 物流单元 = N 基本单位 | 无 | — | PackagingSpec | **DESIGNED** | NOT_TESTED | 同上 §4 |

## 3. 仓储资源（RES）

| 能力 ID | 域 | 场景 | 预期结果 | 实现状态 | 验收状态 |
|---|---|---|---|---|---|
| CAP-RES-001 | 资源 | S-01 | 库位有类型（收货/存储/拣选/发货/线边/不良/冻结） | **DESIGNED** | NOT_TESTED |
| CAP-RES-002 | 资源 | S-01, S-04d | 容量校验在过账前完成 | **DESIGNED** | NOT_TESTED |
| CAP-RES-003 | 资源 | S-11 | 站点/工作站与库位解耦 | **DESIGNED** | NOT_TESTED |
| CAP-RES-004 | 资源 | S-11 | 载具（Carrier）与 HU 分离 | **DESIGNED** | NOT_TESTED |

> 现状：`location.kind` 为自由字符串，无类型枚举校验、无容量列 → 全部 `PARTIAL` 起点。

## 4. HU 管理（HU）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 | 验收状态 |
|---|---|---|---|---|---|---|
| CAP-HU-001 | HU | S-01 | 建 HU、装载、封箱、上架 | 数量不变，归属改变 | **DESIGNED** | NOT_TESTED |
| CAP-HU-002 | HU | S-03 | 混装（多 SKU/多批次）受 HUType 策略约束 | 无 | **DESIGNED** | NOT_TESTED |
| CAP-HU-003 | HU | S-03 | 嵌套（箱⊂托），深度受限 | 无 | **DESIGNED** | NOT_TESTED |
| CAP-HU-004 | HU | S-03, S-09 | 拆分/合并双向追溯 | 无 | **DESIGNED** | NOT_TESTED |
| CAP-HU-005 | HU | S-11 | 非标准载具（IBC/桶）、两层堆叠 | 无 | **DESIGNED** | NOT_TESTED |

## 5. 库存（INV）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 | 验收状态 | 证据 |
|---|---|---|---|---|---|---|---|
| CAP-INV-001 | 库存 | S-01, S-13 | 现存/流水记录 | 过账即写入 | **PARTIAL** | PARTIAL | 过账原语已实现；无业务单据来源 |
| CAP-INV-002 | 库存 | S-13 | 余额可重建 | 修复 | **IMPLEMENTED** | **PASS** | `rebuild_balances()` |
| CAP-INV-003 | 库存 | S-03 | 库存身份含 owner/status/lot/serial/HU | 键定义 | **DESIGNED** | NOT_TESTED | 当前键仅 `(location, product, batch)` |
| CAP-INV-004 | 库存 | S-09 | 补偿过账（不删流水） | 负向过账 | **PARTIAL** | PARTIAL | 过账原语支持负向；无补偿业务流程 |
| CAP-INV-005 | 库存 | S-06d | 并发扣减不超卖 | 行锁 | **IMPLEMENTED** | **PASS** | `test_concurrent_deduction_no_oversell` |
| CAP-INV-006 | 库存 | S-07 | 冻结（held）独立事实，可查询原因 | `held` 增加 | **DESIGNED** | NOT_TESTED | 仅 `reserved` 列，无 StockHold |
| CAP-INV-007 | 库存 | S-07 | 可用量 = on_hand - reserved - held | 计算值 | **DESIGNED** | NOT_TESTED | — |
| CAP-INV-008 | 库存 | S-07 | 预占来源可重建 `rebuild_reserved()` | 修复 | **DESIGNED** | NOT_TESTED | 当前 `NotImplementedError`（**故意**） |
| CAP-INV-009 | 库存 | S-12 | 质量状态转换（可用↔待检↔不良↔报废） | 状态转换过账 | **DESIGNED** | NOT_TESTED | — |

## 6. 入库（IN）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 |
|---|---|---|---|---|---|
| CAP-IN-001 | 入库 | S-01 | 入库通知 → 收货 → 待上架 | 收货过账 | **DESIGNED** |
| CAP-IN-002 | 入库 | S-02 | 部分收货 | 按实收过账 | **DESIGNED** |
| CAP-IN-003 | 入库 | S-02 | 差异记录与裁决（超收/短收/错料/破损） | 按裁决过账 | **DESIGNED** |
| CAP-IN-004 | 入库 | S-02 | 收货后进入待检或可用（按物料策略） | 状态转换过账 | **DESIGNED** |

## 7. 上架（PA）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 |
|---|---|---|---|---|---|
| CAP-PA-001 | 上架 | S-01 | 上架任务 + 库位建议 + 确认 + 过账 | 守恒移库 | **DESIGNED** |
| CAP-PA-002 | 上架 | S-01 | 建议与实际可不同，记录实际库位 | 无 | **DESIGNED** |
| CAP-PA-003 | 上架 | S-01 | 容量/混放校验在确认前 | 无 | **DESIGNED** |

## 8. 库内作业（IE）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 |
|---|---|---|---|---|---|
| CAP-MV-001 | 库内 | S-04 | 移库守恒（源- = 目标+，同 command） | 守恒过账 | **PARTIAL**（`posting.move()` 已实现，无单据/任务） |
| CAP-MV-002 | 库内 | S-04b | 执行中取消不产生流水 | 无 | **DESIGNED** |
| CAP-IE-001 | 库内 | S-11 | 补货（水位上下限为产品策略） | 移库过账 | **DESIGNED** |
| CAP-IE-002 | 库内 | S-07 | 冻结/解冻 | `held` 变化 | **DESIGNED** |
| CAP-IE-003 | 库内 | S-12 | 库存状态转换 | 状态过账 | **DESIGNED** |

## 9. 出库（OUT）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 |
|---|---|---|---|---|---|
| CAP-OUT-001 | 出库 | S-05 | 出库需求单 | 无 | **DESIGNED** |
| CAP-OUT-002 | 出库 | S-05 | 分配（Allocation） | 无（不改数量） | **DESIGNED** |
| CAP-OUT-003 | 出库 | S-05 | 预占（Reservation） | `available` 减 | **DESIGNED** |
| CAP-OUT-004 | 出库 | S-05 | 拣货过账 | 库位减 | **DESIGNED** |
| CAP-OUT-005 | 出库 | S-05 | 发运过账 + 预占履约 | 出库减 | **DESIGNED** |
| CAP-OUT-006 | 出库 | S-06 | 短拣显式记录 | `short` 过账 | **DESIGNED** |
| CAP-OUT-007 | 出库 | S-06 | 重复分配/重复扫描幂等 | 不重复 | **DESIGNED** |
| CAP-OUT-008 | 出库 | S-05 | 取消释放预占 | `available` 恢复 | **DESIGNED** |

## 10. 盘点（CNT）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 |
|---|---|---|---|---|---|
| CAP-CNT-001 | 盘点 | S-08 | 盘点计划 + 冻结策略显式 | 冻结生效 | **DESIGNED** |
| CAP-CNT-002 | 盘点 | S-08 | 实盘录入**不过账** | 无 | **DESIGNED** |
| CAP-CNT-003 | 盘点 | S-08 | 差异复核 + 审批 | 无 | **DESIGNED** |
| CAP-CNT-004 | 盘点 | S-08 | 调整过账（仅审批后） | 差异过账 | **DESIGNED** |
| CAP-CNT-005 | 盘点 | S-08 | 审批 ≠ 过账（两状态） | — | **DESIGNED** |

## 11. 退货与逆向（RET）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 |
|---|---|---|---|---|---|
| CAP-RET-001 | 逆向 | S-12 | 客户退货入待检 | 入库过账 | **DESIGNED** |
| CAP-RET-002 | 逆向 | S-12 | 供应商退货/拒收（引用原收货） | 负向过账 | **DESIGNED** |
| CAP-RET-003 | 逆向 | S-12 | 报废（审批 + 原因码） | 报废过账 | **DESIGNED** |

## 12. 仓储任务（TASK）

| 能力 ID | 域 | 场景 | 预期结果 | 库存影响 | 实现状态 |
|---|---|---|---|---|---|
| CAP-TASK-001 | 任务 | S-01, S-05 | 执行中立的任务模型（人/叉车/AGV） | 无 | **DESIGNED** |
| CAP-TASK-002 | 任务 | S-04, S-05 | 任务状态与单据状态分离 | 无 | **DESIGNED** |
| CAP-TASK-003 | 任务 | S-04 | `confirmed`（现场）≠ `posted`（库存） | 分两状态 | **DESIGNED** |
| CAP-TASK-004 | 任务 | S-10 | 暂停/异常/人工接管/恢复 | 无 | **DESIGNED** |
| CAP-TASK-005 | 任务 | S-09, S-10 | 执行证据 + 接管留痕 | 无 | **DESIGNED** |

## 13. 集成与插件（INT / PLG）

| 能力 ID | 域 | 场景 | 预期结果 | 实现状态 | 验收状态 | 证据 |
|---|---|---|---|---|---|---|
| CAP-INT-001 | 集成 | — | Adapter 契约（协议隔离，不写核心库） | **PARTIAL** | NOT_TESTED | `adapters/base.py` 仅 ABC，无实现 |
| CAP-INT-002 | 集成 | — | RCS 协议 Mock 与合同测试 | **IMPLEMENTED** | **PASS**（仅协议层） | `tools/rcs-mock` + 83 项 contract |
| CAP-INT-003 | 集成 | — | 正式 RCS/SAP/MES Adapter | **DESIGNED** | NOT_TESTED | — |
| CAP-PLG-001 | 插件 | S-11 | Plugin 契约（不得绕过过账） | **PARTIAL** | NOT_TESTED | `plugins/base.py` 仅 Protocol |
| CAP-PLG-002 | 插件 | S-11 | 生产线节拍补料编排 | **DESIGNED** | NOT_TESTED | 属 Plugin，不入 Core |

## 14. 审计（AUD）

| 能力 ID | 域 | 场景 | 预期结果 | 实现状态 | 验收状态 |
|---|---|---|---|---|---|
| CAP-AUD-001 | 审计 | S-13 | 审计追加只读 | **IMPLEMENTED** | **PASS** |
| CAP-AUD-002 | 审计 | S-13 | 与过账同事务 | **IMPLEMENTED** | **PASS** |
| CAP-AUD-003 | 审计 | S-04, S-09, S-10 | 业务状态转换留痕（含接管链） | **DESIGNED** | NOT_TESTED |
| CAP-AUD-004 | 审计 | S-09 | 补偿过账引用原 `command_ref` | **DESIGNED** | NOT_TESTED |

## 15. 验收维度分离（P0004 §6.2）

| 维度 | 当前证据 | 结论 |
|------|----------|------|
| 领域完整性 | 本矩阵 43 项能力 + 12 份生命周期/场景设计 | **DECLARED**（待 ChatGPT 审核） |
| 功能完整性 | 12 项 IMPLEMENTED（全为工程基座）、6 项 PARTIAL、56 项 DESIGNED | 标准业务功能**尚未交付** |
| 业务闭环 | 0 个场景可端到端重放（S-13 仅为过账原语） | **NOT_ACHIEVED** |
| 数据一致性 | 过账层一致（流水↔余额）；业务层无单据可核 | 部分 |
| 工程可靠性 | 237 backend + 83 contract 通过 | **PASS**（工程层） |

> **必须明确**：237 项自动化测试与 83 项合同测试证明的是**工程基座可靠**，
> **不证明任何 WMS 业务能力已完成**。业务完成度以 §0 的 **12/74 IMPLEMENTED**（且全部为工程基座）
> 计，而非测试数。

## 16. 与其他文档的关系

- 能力归属与原则 → `wms-business-capabilities.md`
- 实体与约束 → `wms-domain-model.md`
- 生命周期 → `wms-lifecycles.md`
- 场景细节 → `wms-business-scenarios.md`
- 实施阶段 → `docs/architecture/wms-implementation-roadmap.md`
