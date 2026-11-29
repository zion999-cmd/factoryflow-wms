# WMS 实施路线（Implementation Roadmap）

> 状态：P0004 交付物。本文件规划后续阶段，**不代表已批准执行**。
> 阶段编号（P0004.1 / .2 / .3）为暂定规划，需逐阶段获得明确授权。

## 0. 当前基线（P0004 完成时的事实）

| 项 | 事实 |
|----|------|
| 工程基座 | FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16；结构化日志、关联 ID、错误分类、配置校验、健康检查、审计 |
| 库存核心 | 追加流水 + 物化余额 + 统一过账 + 幂等命令 + 并发安全 + 余额重建 |
| 数据表 | `warehouse`, `location`, `product`, `posting_command`, `stock_ledger`, `stock_balance`, `audit_event` |
| 业务单据 | **无** |
| 任务模型 | **无** |
| HU / 货主 / 批次实体 / 序列号 | **无** |
| 预占 / 冻结 | **无**（`reserved` 列存在但无写入路径，`rebuild_reserved()` 故意未实现） |
| 测试 | 237 backend + 83 contract（均为工程/协议层） |
| 业务能力 | 7/43 IMPLEMENTED（见 `wms-capability-coverage.md`） |

## 0.5 P0004.1 交付状态（2026-11-30）

| 项 | 状态 |
|----|------|
| M1 结构扩展 | ✅ 迁移 `0005`（19 张新表 + 列扩展） |
| M2 回填 | ✅ 默认货主 / identity / `identity_id` 回填；**演练在含历史数据的隔离库验证** |
| M3 影子校验 | ✅ `tools/wms-ops/shadow_compare.py`（drill 库差异 = 0） |
| M4 写路径切换 | ✅ 过账服务按 `(location, identity)` 写入 |
| M5 收敛（删旧列/旧键） | ⛔ **未执行**；但遗留唯一键 `uq_stock_balance_key` 已在 0005 降级为普通索引（见下） |
| 迁移演练证据 | `factoryflow_mig_drill` 库：0004→0005，守恒差异 0，触发器恢复 |

**关于遗留唯一键的例外说明**：`(location_id, product_id, batch)` 唯一约束与 D0007
**不可共存**——同一库位同一批次的两种身份（不同货主 / 可用 vs 待检）会被它拒绝。
因此本次迁移把它降级为普通索引 `ix_stock_balance_legacy`，这是 M5 中唯一必须提前执行的部分。
其余 M5 内容（删除 `stock_ledger/stock_balance` 的冗余列）仍待影子比对稳定期后单独执行。

## 1. 阶段划分与进入条件

| 阶段 | 核心交付 | 进入条件 | 出口（验收关口） |
|------|----------|----------|------------------|
| **P0004** | 标准业务架构、领域模型、生命周期、场景、覆盖矩阵 | 工程基座收口（已完成） | ChatGPT 审核领域完整性/架构一致性/场景覆盖 |
| **P0004.1** | 正式领域模型、Alembic 迁移、主数据与库存身份应用服务 | P0004 设计审核通过 | 迁移可回滚；库存身份/货主/HU/Lot 建表；主数据服务有业务级测试 |
| **P0004.2** | 标准仓储业务实施（入库、上架、移库、出库、盘点、逆向） | P0004.1 迁移与领域服务通过验收 | 各业务域场景测试（S-01~S-12）可端到端重放 |
| **P0004.3** | 跨生命周期、异常恢复、整体验收 | P0004.2 标准业务能力实施完成 | 并发/异常/补偿场景全绿；覆盖矩阵状态与实现一致 |

## 2. P0004.1 详细规划（领域模型落地）

### 2.1 交付范围

1. **主数据**：`zone`、`location_type`、`location.capacity`、`owner`、`uom`/`uom_conversion`、
   `packaging_spec`、`lot`、`serial`、`tracking_policy`。
2. **库存身份**：`inventory_identity`（或 `stock_identity`）落地；`stock_balance` 键改为
   `(location_id, identity_key)`；`stock_ledger` 增加 `identity` 相关列。
3. **HU**：`handling_unit`、`hu_relation`（拆分/合并/换装/装卸追溯）、`carrier`。
   **不建 `hu_content` 权威表**（内容由 `stock_ledger.hu_id` 聚合推导；物化视图仅可作缓存，见
   `docs/domain/wms-domain-model.md` §4.1b）。
4. **预占/冻结**：`reservation_group` + `reservation_allocation`（两层，F05）、`reservation_command`（幂等）、`stock_hold`；
   实现 `rebuild_reserved()` 的 dry-run/apply 双模式 + `reservation_rebuild_run` 运行记录（F06）。
5. **主数据与库存服务**：`masterdata`、`inventory` 应用服务（只读查询 + 受控变更）。

### 2.2 迁移策略（R07 修订：可校验、可切换、可恢复、可前滚）

> **推翻上一版的错误表述**：「每一步均可独立回滚」是**不成立的笼统承诺**。
> 一旦新路径写入过业务数据，退回旧结构会丢失信息（例如 `hu_id`、`quality_status`）。
> 正确做法是**前滚优先（forward-fix）+ 可验证的分阶段切换 + 迁移前备份**，
> 并明确哪些步骤可逆、哪些只可前滚。

#### 2.2.1 六个阶段

| 阶段 | 内容 | 可逆性 |
|------|------|--------|
| **M0 备份与基线** | 全库逻辑备份 + 迁移前一致性快照（`sum(ledger)==balance` 逐键校验通过才允许继续） | 可恢复（restore） |
| **M1 结构扩展（加列）** | 新增 nullable 列（owner_id / quality_status / hu_id / lot_id / serial_id / identity_id），**不删不改旧列** | ✅ 可回滚（drop column，无数据损失） |
| **M2 回填** | `owner='DEFAULT'`、`quality_status='AVAILABLE'`、由 `batch` 生成 `lot`、生成 `identity` 行 | ⚠️ **只可前滚**（旧列不承载新语义；回滚会丢 `identity`） |
| **M3 影子校验（双读）** | 新键与旧键并行计算，逐键比对；差异必须为 0 才进入 M4 | ✅ 可回滚（仅读） |
| **M4 切换（写路径）** | 应用切到新键写入；旧键进入只读比对模式（dual-read compare） | ⚠️ **只可前滚**（一旦写入新结构，回退将丢数据） |
| **M5 收敛（删旧）** | 删除旧唯一约束与旧列 | ⛔ 不可逆（需从备份恢复） |

#### 2.2.2 每个阶段的前置校验（gate）

| 阶段 | 必须通过的校验 |
|------|----------------|
| M0 | 备份可成功 restore 到临时库；基线不变式全绿（INV-1..3、INV-A1..A6） |
| M1 | `alembic upgrade` / `downgrade` 双向成功；旧代码在新 schema 上仍可运行（兼容性） |
| M2 | 回填行数 = 期望行数；无 NULL 残留；`lot` 与 `batch` 一一对应；`identity` 去重后无冲突 |
| M3 | 影子比对差异 = 0；抽样 100% 覆盖（按余额行数分桶）；性能可接受（< 阈值） |
| M4 | 切换窗口内无写入丢失（写路径切换前后双读一致）；错误率不升高 |
| M5 | 连续 N 天双读差异 = 0；无回退需求；备份仍可用 |

#### 2.2.3 失败处理（不得笼统宣称回滚）

| 失败点 | 处理 |
|--------|------|
| M0/M1 失败 | 从备份恢复，或 `alembic downgrade` 回到迁移前（无数据写入，安全） |
| M2 失败 | **前滚修复**：修正回填脚本后重跑（回填是幂等的）；不得靠回滚掩盖数据错误 |
| M3 差异 ≠ 0 | **停止切换**，修正映射后重跑影子比对；此时旧路径仍为主路径，业务无影响 |
| M4 切换后发现问题 | **前滚修复**为主；必要时进入"紧急恢复"：停写 → 从 M0 备份恢复 → 重放 M4 之后的业务流水（需可重放） |
| M5 后发现问题 | 只能从备份恢复 + 重放；因此 M5 必须在双读零差异稳定期后执行 |

#### 2.2.4 必备工具（P0004.1 交付）

1. `scripts/verify_invariants.py` — 逐条校验 INV-1..3、INV-A1..A6，输出差异报告。
2. `scripts/backfill_identity.py` — 幂等回填（可重复执行，输出统计）。
3. `scripts/shadow_compare.py` — 新旧键双读逐键比对，输出差异清单（含样本）。
4. `scripts/reconcile.py` — 三方对账：流水↔余额、预占↔需求、HU↔内容位置。
5. 迁移演练记录（在测试库完整跑一遍 M0→M5，记录耗时与校验结果）。

> **禁止**：一次性重建表并宣称"数据已迁移"；用 `TRUNCATE` 简化迁移；
> 在未通过 M3 影子校验时切换写路径。

### 2.3 出口条件（可验证）

| 关口 | 判据 |
|------|------|
| G1.1 | M1 阶段 `alembic upgrade head` 与 `downgrade` 双向通过（M2/M4/M5 只可前滚，已声明） |
| G1.2 | M2 回填 + M3 影子比对差异 = 0；`sum(ledger) == balance` 逐键成立（有测试） |
| G1.2b | 备份可 restore；迁移演练在测试库完整跑通并记录耗时 |
| G1.3 | 库存身份唯一性有数据库级约束（非仅应用层） |
| G1.4 | `rebuild_reserved()` 由预占记录重建，且有「未实现前不得清零」的守卫测试 |
| G1.5 | 主数据停用（非删除）有测试；删除已引用主数据被拒绝 |
| G1.6 | 继续满足 D0006（PostingCommand 分层）与 INV-1/2 |

## 3. P0004.2 详细规划（标准业务实施）

### 2.4 P0004.1 模块级复用映射（F04）

P0004.1 立项时**必须按下表逐模块指明复用来源**（完整表见
`docs/research/wms-reuse-decisions.md` §4.5）：

| 模块 | 复用方式 | 参考来源 |
|------|----------|----------|
| M1 结构主数据 | ADAPT | Q7 `models/structure.py` + InvenTree MPTT |
| M2 物料与批次 | ADAPT | Q7 `models/product.py` |
| M3 Owner | ADAPT | InvenTree `users/models.py` |
| M4 序列号 | ADAPT | InvenTree `stock/models.py:514-529` |
| M5 UOM 换算 | **BUILD（GAP）** | 无 |
| M6 InventoryIdentity | DESIGN_REUSE | Q7 4 属性键思路 |
| M7 HU 与嵌套 | ADAPT | Q7 `services/containers.py` |
| M8 物理堆叠 | **BUILD（GAP）** | 无 |
| M9 过账扩展 | DIRECT_REUSE | 已落地（源自 Q7 ledger） |
| M10 预占与释放 | ADAPT（**否决 clamp/全量清零**；改双层 group+allocation） | Q7 `services/reservations.py` |
| M11 StockHold | **BUILD（GAP）** | 无 |
| M12 入库收货 | ADAPT | Q7 `tasks.py:_confirm_receive` |
| M13 上架 | ADAPT | Q7 `services/putaway.py` |
| M14 移库/补货 | DIRECT_REUSE / ADAPT | Q7 `tasks.py:_confirm_move` |
| M15 出库 | ADAPT | Q7 `services/outbound.py` |
| M16 盘点 | ADAPT | Q7 count 任务 + 盲盘 |
| M17 逆向 | ADAPT | Q7 `came_back` + returns 区 |
| M18 任务引擎 | ADAPT | Q7 `models/task.py` + `services/tasks.py` |
| M19 在途 | ADAPT | Q7 `services/transfers.py` |
| M20 审计扩展 | DESIGN_REUSE | 已落地 + Q7/InvenTree 语义 |
| M21 事件/插件/Adapter | DESIGN_REUSE | Q7 `integration.py`、InvenTree `plugin/` |
| M22 迁移工具 | **BUILD** | 无 |

`ADAPT` 13 · `DESIGN_REUSE` 3 · `DIRECT_REUSE` 2 · **`BUILD` 4（18%）**。

**许可证义务（P0004.1 出口项）**：

- [ ] 根目录新增 `THIRD_PARTY_NOTICES.md`（集中 MIT 文本 + 来源 commit）
- [ ] 每个含第三方改写的文件头标注 `Derived from <项目> (<license>, commit <sha>)`
- [ ] 更新 `docs/research/wms-reuse-provenance.md`（COPIED / ADAPTED / EQUIVALENT 分类）
- [ ] FactoryFlow 自身许可证决策（若仍未定，不得添加产品 LICENSE）

### 3.0 复用优先原则（P0004-R00）

每项业务能力实施前，**必须先查阅** `docs/research/wms-reuse-gap-matrix.md` 对应行：

| 决策 | 实施要求 |
|------|----------|
| `DIRECT_REUSE` | 直接沿用（已落地的保持），校验无偏差 |
| `ADAPT` | **先读 Q7/InvenTree 对应源码**，按其业务内核实现；差异处（如显式 `Allocation`、`StagingBinding`）单独说明 |
| `DESIGN_REUSE` | 复用语义与验收场景，实现自研，不得直接复制其代码结构 |
| `BUILD` | 无参考实现（堆叠/可达性、UOM 换算、Carrier、`hu_relation`、`TaskEvidence`/`ManualOverride`、`StockHold`），需完整设计与评审 |

> 禁止"未查复用矩阵即安排从零开发"（P0004-R00 §一）。

### 3.1 实施顺序（依赖驱动）

```text
1  入库（InboundOrder / Receipt / Variance）        ← 依赖主数据 + 库存身份
2  上架（PutawayOrder / Task）                       ← 依赖入库 + 仓储资源 + HU
3  移库/补货（TransferOrder / Task）                 ← 依赖上架 + 仓储资源
4  出库（OutboundOrder / Allocation / Reservation / PickTask / Shipment）
5  盘点（CountPlan / CountTask / Variance / Adjustment）
6  逆向（ReturnOrder / Rejection / Scrap）
7  任务通用能力（接管/证据/恢复）在所有域中复用
```

### 3.2 每个业务域的完成定义

一个业务域"完成"必须同时满足：

1. 领域模型 + 迁移（含回滚）
2. 应用服务（状态机守卫，禁止任意改状态）
3. 库存过账集成（经统一过账，不绕过）
4. 审计集成（关键转换留痕，与过账同事务）
5. 单元 / 集成 / 业务场景 / 恢复 四类测试
6. 覆盖矩阵中对应能力状态更新为 IMPLEMENTED
7. 对应场景（S-xx）可端到端重放

### 3.3 出口条件

| 关口 | 判据 |
|------|------|
| G2.1 | S-01~S-12 全部可重放，五元组（单据/任务/余额/流水/审计）与期望一致 |
| G2.2 | 无任何直接 `UPDATE stock_balance` 的代码路径（有静态检查/评审） |
| G2.3 | 终态不可回退有测试；已过账撤销只走补偿 |
| G2.4 | 覆盖矩阵 IMPLEMENTED 数 ≥ 标准业务能力总数（不含 Plugin/Adapter） |

## 4. P0004.3 详细规划（跨流程与异常）

1. 并发：多用户/多设备同时操作同一库存/任务（行锁 + 幂等）。
2. 异常恢复：设备中断、人工接管、跨库位事务失败回滚、重复回调。
3. 补偿：已过账业务的反向流程与审计链。
4. 对账：流水↔余额、预占↔需求、HU↔内容位置三方对账作业。
5. 整体验收：按 `wms-capability-coverage.md` 全量复核。

## 5. 依赖与风险

| 风险 | 影响 | 缓解 |
|------|------|------|
| 库存身份迁移影响现有流水/余额 | 数据不一致 | §2.2 分步迁移 + 逐步校验 + 可回滚 |
| 预占重建在需求来源未建前不可实现 | 无法验证 reserved | P0004.1 与预占记录同时落地，保持 `NotImplementedError` 直到来源就绪 |
| HU 与库存位置一致性漂移 | 追溯失真 | 对账作业 + HU 冻结机制 |
| 业务状态用字符串随意修改 | 状态机失效 | 状态机守卫 + 禁止直接 UPDATE 的评审规则 |
| 客户专有规则渗入 Core | 产品不可复用 | 归属表（capabilities §13）+ 评审检查（禁止 `if customer ==`） |
| 用测试数量代替业务完成度 | 虚假达标 | 覆盖矩阵为准；Handoff 必须分别报告测试数与业务能力数 |

## 6. 后续阶段必须遵守的规范

见 `docs/proposals/P0004.md` §九，要点复述：

**开发前**：必须明确能力 ID、领域实体与状态转换、输入输出、事务边界、日志与审计事件、
权限主体、异常恢复、验收场景。禁止只凭 API 路由下发编码任务。

**开发中**：禁止直接改余额绕过过账；禁止客户协议字段进领域模型；禁止无状态机改状态；
禁止用 HTTP 超时决定业务终态；禁止用 TODO/空实现/Mock 替代交付范围内能力；
数据结构变更须有迁移与兼容评估。

**测试**：Unit / Integration / Business Scenario / Recovery / Acceptance 五类。
Handoff 必须分别报告：自动化测试数量与结果、完成的业务能力、通过的验收场景、
未实现的标准能力、未验证的生产能力。**不能只报告 `N passed`。**

## 7. 与运输执行契约的关系

- `docs/contracts/transport-execution.md` 保持独立，不因 P0004 改写。
- 运输执行（RCS）是仓储任务的**一种执行通道**；`execution_completed` ≠ 库存过账。
- 未来 `WarehouseTask` 通过 `transport_request_id` 关联运输执行，但 `transport_request_id`
  **不得**进入库存身份或流水键。
- RCS Adapter 属 P0004.3 之后或并行独立任务，不在 P0004.1/.2 范围。

## 8. 明确不在本路线内的内容

- 前端 / PDA / Dashboard（独立任务）。
- 正式 SAP / MES Adapter（需接口文档与联调）。
- 完整 WCS、AGV 路径规划、PLC 控制。
- 司能现场流程固化进 Core。
- 生产部署与运维体系。
