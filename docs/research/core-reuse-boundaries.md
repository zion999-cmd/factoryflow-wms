# 核心复用边界（Core Reuse Boundaries）

> 本文件对照 P0001.1 §五 的 8 个问题，分别评估 Q7 Simple WMS 与 InvenTree。
> 所有回答附源码路径或运行证据；不给出最终选型结论（由 ChatGPT 审核、项目负责人批准）。

## 0. 判定框架（D0004 待决策）

FactoryFlow 目标架构：**Standard WMS Core + Business Plugins + Integration Adapters**。
Core 不依赖 MES、ERP、RCS；司能仅为首个参考实施项目，不构成核心业务边界。

## 1. Q7 Simple WMS（MIT）

### 1.1 标准 WMS 能否不接 MES 独立运行？

**能。** 核心库存（流水/余额）、任务、容器、生产模块与外部系统通过事件封套解耦：
`Subscriber`（`api/wms/models/integration.py`）可接 HTTP 或 RFC（SAP），未接任何 MES 时系统完整运行
（seed-demo 全链路通过，见 `q7-runtime-evidence.md` §5.1）。`services/sap.py` 仅为可选适配器。

### 1.2 能否不修改库存核心就增加生产补料 Plugin？

**能（需区分「生产补料」语义）。** Q7 已内置生产发料（`ProductionOrder`/`ProductionComponent.deliver_to_id`
线边库位），属核心能力而非插件；若需自定义补料策略，可经 `services/events.py` 事件封套订阅，
不改 `services/ledger.py`/`models/stock.py`。证据：`test_production.py`（14 用例通过）、`services/events.py`。

### 1.3 能否不修改库存核心就增加 RCS Adapter？

**能。** 集成边界清晰：入库经 `InboundMessage`（幂等）、出库事件经 `OutboundEvent`+`Subscriber`（签名/排队/重试）。
RCS Adapter 作为新 `Subscriber`（或独立进程）消费事件并回写任务状态，不触碰 `ledger.py`。
证据：`models/integration.py`、`services/outbound.py`、`services/inbound.py`、`worker.py`。

### 1.4 能否统一表达 HU、库位、批次和库存预占？

**能（大部分）。** HU=`Container`（pallet/carton/tote + SSCC + `parent_id` 嵌套）；库位=`Location`（含 `zone` 库区）；
批次=`batch`（流水/余额键之一）；预占=`StockBalance.reserved`（由未完成拣货任务线派生，`services/reservations.py`，
`test_outbound.py::test_reservations_rebuild_from_open_pick_tasks`）。四者可统一表达。

### 1.5 哪些代码可以直接复用？

- `api/wms/services/ledger.py`（追加流水 + 行锁 + 余额同事务更新 + `rebuild_balances`）
- `api/wms/models/stock.py`（`StockLedger`/`StockBalance` 建模 + 唯一约束）
- 追加只读触发器（`api/alembic/versions/0001_skeleton.py`）
- `api/wms/models/task.py`（统一任务模型 + 状态机字段）
- `api/wms/models/documents.py` 的 `Container`（HU/SSCC/嵌套）
- `services/inbound.py`/`outbound.py`/`events.py`（幂等、签名、排队、重试封套）

### 1.6 哪些代码需要局部重构？

- **首建余额竞态**（§6.3 of q7-runtime-evidence）：`ledger.post()` 首次创建余额行时需改为
  `INSERT ... ON CONFLICT` + 重选行锁，或对父键加锁。（关键缺陷，需修复）
- 生产模块与任务耦合较紧，若想完全「Plugin 化」需抽取接口。

### 1.7 哪些能力仍然缺失？

- 无 RCS/AGV 专用任务下发/回馈适配（需新增 Adapter，核心已具备承载条件）。
- 无 MES 具体协议适配（仅 SAP/RFC 示例）。
- 无 3D 可视化/Dashboard（符合 FactoryFlow Minimal UI 原则，非缺失）。

### 1.8 对上游版本升级的影响？

- 项目活跃、结构清晰（FastAPI + SQLAlchemy 2 + Alembic），迁移链完整（17 个迁移）。
- 风险点：项目较新（2026），API 仍可能演进；`httpx2` 等依赖版本尚在快速迭代（本次 2 个测试失败即来自 HTTP 层版本差异）。

## 2. InvenTree（MIT）

### 2.1 标准 WMS 能否不接 MES 独立运行？

**能。** InvenTree 为通用库存管理系统，核心（part/stock/order/build/company）独立于 MES/ERP，
经 REST API + 插件 + Machine API 集成。本次运行验证已启动并完成入库/移库（见 `inventree-runtime-evidence.md`）。

### 2.2 能否不修改库存核心就增加生产补料 Plugin？

**能。** InvenTree 有成熟插件系统（11 个内置插件 + `plugin` 框架 + `samples` 示例）。
生产/补料逻辑已有 `build`（生产制造）、`order`（采购/销售/转运）应用；插件可经 hook/mixin 扩展而不改核心。
证据：`plugin/_internal/registry.py`、`plugin/samples/`。

### 2.3 能否不修改库存核心就增加 RCS Adapter？

**能（经 Machine API 或插件）。** `machine` 应用提供设备/机器集成框架（Machine API），RCS 可作为
machine driver 或独立插件接入；核心 `stock` 应用无需修改。证据：`machine/`、`plugin/`。

### 2.4 能否统一表达 HU、库位、批次和库存预占？

**部分能。** 库位=`StockLocation`（MPTT 层级，仓库→库区→库位）；批次=`batch`；预占=`StockItem.allocated`。
**HU/托盘无原生模型**：`packaging` 仅为描述字段（reel/loose/tape），无 SSCC/嵌套容器概念（`Container` 缺失）。
需新增 HU 模型或在插件层表达。

### 2.5 哪些代码可以直接复用？

- `stock/models.py` 的 `StockItem`（serial/batch/quantity/allocated/location）与 `move`/`take_stock`/`lock_quantity`（行锁）
- `StockHistoryCode` + `AuditLogEntry`（库存追踪/审计）
- `TransferOrder`（转运单，order 应用）
- `plugin` 框架 + `machine`（Machine API）
- 并发测试模式（`StockItemSerialConcurrencyTest` 等）

### 2.6 哪些代码需要局部重构？

- HU/托盘：需从零新增容器模型（SSCC/嵌套/载具绑定），并关联到 StockItem。
- RCS 任务模型：需新增「厂内物流任务/设备执行」语义（现有 `TransferOrder` 不面向设备执行）。
- 生产补料：`build` 面向离散制造 BOM，需映射为「线边补料」语义。

### 2.7 哪些能力仍然缺失？

- HU/LPN/托盘/载具（核心缺失）。
- AGV/RCS 设备任务调度（需 Machine driver/插件实现）。
- 面向「制造型 WMS」的线边缓存/包材循环搬运语义（需业务层补充）。

### 2.8 对上游版本升级的影响？

- 项目最成熟（2017 至今，stars 7921）、迁移链完整、测试充分（101 个测试文件）。
- 风险点：1.8.0-dev 处于大版本演进（库存追踪刚迁移到审计日志 `stock.0129/0130`），
  二开时需锁定稳定分支并跟进迁移；插件 API 版本化稳定。

## 3. 结论（事实层面，非选型）

- Q7：核心库存（追加流水+余额+并发+幂等+HU+统一任务）最贴合 FactoryFlow 原则，但项目较新、存在 1 个已复现的并发缺陷。
- InvenTree：成熟、插件/设备集成强、测试充分，但缺 HU/载具原生模型，制造型线边语义需补充。
- 两者均为 MIT 许可，无 AGPL 传染（与 GreaterWMS 前端 AGPL-3.0 形成对比）。

最终选型由 ChatGPT 依据上述证据形成意见，项目负责人批准（P0003）。
