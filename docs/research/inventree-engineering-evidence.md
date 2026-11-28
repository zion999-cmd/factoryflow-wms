# InvenTree 工程验证证据

> 验证对象：InvenTree 当前稳定版本（1.7.4）；master 分支为 1.8.0-dev。
> 验证方式：代码级审计（运行时验证受环境限制，见 §10）。
> 本文件只陈述证据，不给出选型结论（选型由 ChatGPT 依据证据形成，P0003 决策）。

## 1. 来源、版本与 Commit

- 仓库：`https://github.com/inventree/InvenTree`
- 分支：`master`
- HEAD Commit：`4ec57581ea4e63932299dbb47b314974c915c3c4`（提交日期 2026-11-28）
- 最新稳定标签：`1.7.4`；master 版本号 `1.8.0 dev`（`INVENTREE_SW_VERSION`）
- 最低 Python：3.12（`MIN_PYTHON_VERSION = (3, 12)`）
- 仓库概况（GitHub API）：stars 7921 / forks 1644 / open issues 153，创建于 2017-03，最近推送 2026-11-28

## 2. 许可证

- `LICENSE`：**MIT**（Copyright (c) 2017 - InvenTree Developers）
- 宽松许可，无 AGPL 类传染义务。适合二开与商业化封装。

## 3. 技术栈

- 后端：Python/Django + Django REST Framework（`src/backend/InvenTree`）
- 前端：React（`src/frontend`）
- 数据库：PostgreSQL / MySQL（README 技术栈标注；`settings.py` 通过 `INVENTREE_DB_ENGINE` 配置）
- 依赖服务：Redis（缓存/任务队列）、可选用 OpenTelemetry 追踪
- 工具链：`invoke`（tasks.py 任务编排）、`pyproject.toml`

## 4. 数据模型（核心库存）

### 4.1 关键模型

- `StockItem`（库存项）：`serial`（序列号）、`serial_int`、`batch`（批次）、`quantity`（DecimalField）、
  `allocated`（已分配）、`status`、`packaging`（包装描述，如 reel/loose/tape）、`location`（外键到 StockLocation）
- `StockLocation`（库位）：MPTT 层级树（`tree_id/lft/rght/level`）+ `location_type` —— **支持仓库→库区→库位的多级层级**
- `Part`（物料/部件）：物料主数据（在 `part` 应用）
- `TransferOrder`（转运单/移库单）：`order` 应用内，含 `TransferOrderCancel/Hold/Complete`，使用 `ActionLockMixin`
- 序列号/批次/有效期跟踪：`serial`、`batch`、序列号全局唯一约束

### 4.2 库存事务与历史（重要发现：具备审计链）

- `StockHistoryCode`（`stock/status_codes.py`）：库存历史事件码（如 `STOCK_REMOVE`、`CREATED`）。
- `StockItem.tracking_event(...)`：记录库存追踪事件；`AUDIT_EVENT_TYPES = StockHistoryCode`，事件进入审计日志。
- `take_stock(quantity, user, code, ...)`：扣减时记录 `deltas`（`removed`、`quantity`），「即使条目被删除也记录 tracking event」。
- `move(location, notes, user, ...)`：移库；**先 `lock_quantity()`（行锁）再操作**；部分数量移动时 `splitStock` 拆分。

### 4.3 并发控制证据（重要发现：具备并发保护）

- `transaction.atomic()`：`stock/models.py` 多处（StockLocation 树操作、serial 分配等）。
- `select_for_update()`：`lock_quantity()` 及设置读取处。
- `F()` 表达式：`stock/api.py`（`quantity__gt=F('allocated')` 等）。
- 专门并发测试类：
  - `StockItemSerialConcurrencyTest` / `StockItemSerialBatchConcurrencyTest`
  - `StockItemSerialGloballyUniqueConcurrencyTest` / `StockItemSerialAPIConcurrencyTest`
  - `SalesOrderAllocateStockConcurrencyTest` / `BuildAllocateStockConcurrencyTest` / `BuildTrimAllocatedStockConcurrencyTest`
  - `TransferOrderSerialAllocateConcurrencyTest`

## 5. 测试覆盖（重要发现：覆盖充分）

- 全库测试文件 **101 个**；`stock` 应用测试文件合计 **约 9439 行**（test_api.py、tests.py、test_audit.py、
  test_expired_allocation.py、test_migrations.py、test_views.py）。
- 覆盖：API 测试、并发测试、审计测试、迁移测试、过期分配测试。

## 6. 迁移管理

- 使用 Django migrations（`stock/migrations` 等目录齐全，含 `test_migrations.py` 校验迁移）。

## 7. 插件 / 扩展点 / API

- **完整插件系统**（`plugin` 应用）：`base`（插件基类）、`mixins`、`samples`（示例插件）、`builtin`、
  `events`（事件）、`machine`（设备/机器接口）、`testing`、`mock`。
- **Machine API**（`machine` 应用）：设备/机器集成框架（与 AGV/RCS 等外部设备集成的潜在落点）。
- REST API：`stock/`、`part/`、`order/`、`build/`、`company/`、`machine/`、`plugin/`、`importer/`、
  `report/`、`label/`、`version/`、`license/` 等。
- 数据导入导出：`importer`、`data_exporter` 应用。

## 8. 若增加 HU / TransportTask / RCS Adapter 需触及的源码模块

- HU / 载具：InvenTree 无原生 HU/LPN/托盘模型（`packaging` 仅为描述字段）；需新增模型或经 `plugin` 扩展。
  `StockItem` 已具备 serial/batch/location 精细跟踪，HU 可建模为对 StockItem 的分组/容器。
- TransportTask：`TransferOrder`（转运单）是最接近的现成机制，可作为厂内物流任务的基础，但无 AGV/设备执行语义。
- RCS Adapter：`machine` 应用（Machine API）是设备集成框架，RCS Adapter 可落为 Machine driver 或独立
  Adapter（FactoryFlow 仍要求 `packages/adapters/hikrobot-rcs` 隔离厂商协议）。

## 9. 运行时验证状态

- **BLOCKED**：InvenTree 需要 PostgreSQL/MySQL + Redis，本地无可用 DB 服务；本机 Python 3.14
  （InvenTree 最低 3.12，依赖树对 3.14 不兼容，本机虽有 3.12 但缺 DB/Redis）。
- 已完成的运行时证据以代码级审计 + 现有测试套件（101 个测试文件）为准；未做本地启动/建库/移库实测。

## 10. 证据边界

- 已完成：代码审计（数据模型、事务历史、并发控制、插件系统、API、测试覆盖）、许可证核查。
- 未完成（BLOCKED）：本地系统启动与 CRUD/并发实测（缺 PostgreSQL/MySQL/Redis）。
- 未完成：与海康 RCS 的对接可行性仅做概念映射（见 `rcs-integration-evidence.md`），未实施。
