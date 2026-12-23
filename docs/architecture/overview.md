# 架构总览（Architecture Overview）

> P0007 实现见[状态](../status.md)、[交接](../handoffs/P0007.md)与[产品矩阵](../research/P0007-product-benchmark.md)。
> 下文 P0003、P0004 为历史起点。当前 Web 与外部意图经受控能力调用，身份和权限由服务端核定。
> PostgreSQL 承载权威事实，库存过账见 domain/posting.py，保护和重建见 services/reservation_service.py。
> 预警、查询、标签和设备观测不自行改变库存。

## 目标架构（D0004）

FactoryFlow 采用 **Standard WMS Core + Business Plugins + Integration Adapters**：

- **Standard WMS Core**：标准库存核心（物料/库存/库位/HU/批次/预占/库存事务与追溯），不依赖具体 ERP/MES/AGV 厂商。
- **Business Plugins**：生产补料等业务扩展经插件机制接入，不修改库存核心。
- **Integration Adapters**：ERP/MES/RCS 等外部系统经独立 Adapter 隔离，厂商协议字段不进入核心。

复用来源：Q7 Simple WMS（MIT，commit d0b1cbe，见 `docs/research/q7-reuse-manifest.md`）；
设计参考：InvenTree（MIT）。

## 原则

见根目录 `README.md` 与 [boundaries.md](boundaries.md)。

## 工程结构（P0003 实际骨架，替代 P0000 逻辑目录）

技术栈：Python 3.12 / FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic（D0005）。

```text
backend/
├── src/factoryflow/
│   ├── config.py        # 配置（FFWMS_* 环境变量，凭据不入库）
│   ├── db.py            # engine / session / Base
│   ├── main.py          # FastAPI 应用工厂 + /health
│   ├── domain/          # Core：models / errors / posting（统一过账服务）
│   ├── plugins/         # Business Plugin 契约（无实现）
│   ├── adapters/        # Integration Adapter 契约（无实现）
│   └── api/             # routes
├── alembic/             # 迁移（含追加只读触发器）
├── tests/               # 并发/首建余额/追加只读/重建/幂等测试
└── pyproject.toml
```

`tools/rcs-mock/`（P0002）与 `infra/` 保留；`apps/`、`packages/`、旧 `tests/` 已移除。
前端（React+TS）与 PDA（Web/PWA）本阶段不开发。

## 依赖方向（强制）

```text
api ──> domain(posting) ──> domain(models) ──> db
            ▲                    ▲
plugins ────┘（只调用公开用例，不得直接写余额）
adapters ───┘（只做协议转换/事件，不得直接写核心库）
```

- **Core（domain）**：不依赖 plugins / adapters / 任何厂商。
- **Plugin**：只能调用 Core 公开用例/过账服务，不得绕过统一过账直接改余额。
- **Adapter**：只做协议转换与事件收发，不得直接修改核心业务数据库。

详细契约见 [technical-baseline.md](technical-baseline.md)。

## 目标领域架构（P0004 设计快照）

```text
主数据:    Warehouse → Zone → Location(类型/容量)   Owner  Product  Uom  Lot  Serial
资源/HU:   HandlingUnit(可嵌套，内容由流水推导) ─ hu_relation ─ Carrier
           StorageStack / StackPosition / Accessibility（物理堆叠，独立于嵌套）
库存核心:  InventoryIdentity → StockBalance；StockLedger(追加只读)；StockReservation / StockHold
单据:      InboundOrder→Receipt→Variance | PutawayOrder | TransferOrder
           OutboundOrder→Allocation→PickTask→Shipment | CountPlan→Adjustment | ReturnOrder
执行:      WarehouseTask(执行中立：人/叉车/AGV) ─ TaskExecution/TaskEvidence/ManualOverride
审计:      AuditEvent(只追加)   BusinessEvent
```

**当前已实现 vs 目标设计**：

| 层 | 已实现 | 设计态 |
|----|--------|--------|
| 库存核心 | `stock_ledger`/`stock_balance`/`posting_command` + 统一过账 + 幂等 + 并发 | InventoryIdentity（owner/status/HU/serial）、StockReservation、StockHold |
| 主数据 | `warehouse`/`location`(扁平)/`product` | Zone、LocationType/Capacity、Owner、Uom、Lot、Serial、PackagingSpec |
| 单据/任务 | — | 全部（入库/上架/移库/出库/盘点/逆向/任务） |
| 审计 | `audit_event` + 同事务写入 | BusinessEvent、业务状态转换留痕 |
| 集成 | RCS 协议 Mock + Adapter 契约 | 正式 Adapter、Plugin 实现 |

详细设计见：`docs/domain/wms-domain-model.md`、`wms-lifecycles.md`、
`wms-business-scenarios.md`、`wms-capability-coverage.md`、
`docs/architecture/wms-implementation-roadmap.md`。

## 关键决策

- 架构形态：Standard WMS Core + Business Plugins + Integration Adapters（D0004）。
- 技术路线：Python 3.12/FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic；复用 Q7 + 参考 InvenTree（D0005）。
- 生产就绪阻断项登记：见 [reliability-backlog.md](reliability-backlog.md)。
- P0004 提出候选决策 D0007（库存身份）、D0008（HU 原生建模）、D0009（派生量落库策略），
  **状态 PROPOSED，未获批前不得视为 ACTIVE**（见 `docs/domain/wms-domain-model.md` §9）。
