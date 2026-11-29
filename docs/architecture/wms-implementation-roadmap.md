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
3. **HU**：`handling_unit`、`hu_content`、`hu_relation`（拆分/合并追溯）、`carrier`。
4. **预占/冻结**：`stock_reservation`、`stock_hold`；实现 `rebuild_reserved()`。
5. **主数据与库存服务**：`masterdata`、`inventory` 应用服务（只读查询 + 受控变更）。

### 2.2 迁移策略（必须遵守）

**分步迁移，每步可独立回滚**（`docs/domain/wms-domain-model.md` §3.4）：

```text
Step 1  新增列（owner_id, stock_status, hu_id, lot_id, serial_id），全部 nullable
Step 2  回填：owner='DEFAULT', stock_status='AVAILABLE', lot 由 batch 字符串创建
Step 3  新增唯一约束 (location_id, identity_key)
Step 4  切换读写路径到新约束
Step 5  删除旧约束 (location_id, product_id, batch)
Step 6  收紧为 NOT NULL
```

禁止：一次性重建表并宣称"数据已迁移"。

### 2.3 出口条件（可验证）

| 关口 | 判据 |
|------|------|
| G1.1 | `alembic upgrade head` 与 `downgrade` 双向通过 |
| G1.2 | 存量数据迁移后 `sum(ledger) == balance` 逐键成立（有测试） |
| G1.3 | 库存身份唯一性有数据库级约束（非仅应用层） |
| G1.4 | `rebuild_reserved()` 由预占记录重建，且有「未实现前不得清零」的守卫测试 |
| G1.5 | 主数据停用（非删除）有测试；删除已引用主数据被拒绝 |
| G1.6 | 继续满足 D0006（PostingCommand 分层）与 INV-1/2 |

## 3. P0004.2 详细规划（标准业务实施）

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
