# InvenTree 运行验证证据（补充验证）

> 验证对象：InvenTree 稳定版本代码（master 分支 = 1.8.0-dev，稳定标签 1.7.4）
> 固定 Commit：`4ec57581ea4e63932299dbb47b314974c915c3c4`
> 依赖版本：Python 3.12.12 + Django 5.2.19 + DRF 3.18 + psycopg 3.3.9（`src/backend/requirements.txt`）
> 环境：隔离 Python venv + Docker PostgreSQL 16 + Docker Redis 7（第三方源码位于 `~/Workspace/factoryflow-wms-research/`，未并入本仓库）
> 本文件补充 P0001 中未完成的运行时验证。

## 1. 环境与启动

- PostgreSQL 16（Docker，`inventree` 库）+ Redis 7（Docker，127.0.0.1:6379）就绪。
- 依赖安装：`pip install -r src/backend/requirements.txt` 成功（Python 3.12.12）；额外安装 `psycopg[binary]`（PostgreSQL 绑定）。
- 配置：`INVENTREE_DB_ENGINE=postgresql` + `INVENTREE_CACHE_HOST/PORT/ENABLED`（Redis 缓存）等环境变量。
- 系统检查：`manage.py check` → `System check identified no issues`。
- 迁移：`manage.py migrate` 全部应用成功（含 `stock.0129_migrate_stock_tracking_to_audit_log`、
  `stock.0130_delete_stockitemtracking` —— 1.8.0-dev 已把库存追踪并入通用审计日志）。
- 启动：`manage.py runserver` → `GET /api/` 返回 **HTTP 200**（`/api/health/` 需认证，返回 401 符合预期）。

## 2. 库位与物料初始化（层级）

```text
StockLocation WH-Verify → ZONE-A → BIN-01 / BIN-02   （MPTT 树，tree_id/lft/rght/level）
Part "Smoke Part"（category=None, is_template=False）
```

## 3. 入库与移库

```text
1. StockItem.objects.create(part, location=BIN-01, quantity=10)  → qty=10
2. si.move(BIN-02, notes, user, quantity=4)                       → 返回 True（部分移动拆分为新 StockItem）
3. 原 StockItem qty=6 @ BIN-01；拆分项 qty=4 @ BIN-02
4. 物料总库存 = 10（6+4，守恒）✓
```

`move()` 源码证据（`src/backend/InvenTree/stock/models.py:3239`）：先 `lock_quantity()`（行锁）再移动，
部分数量移动走 `splitStock`。

## 4. 库存历史追踪

- 上述「入库 + 拆分移库」后，`AuditLogEntry`（`audit.models.AuditLogEntry`）针对两个 StockItem 共记录 **3 条审计/追踪条目**。
- 追踪事件基于 `StockHistoryCode`（`stock/status_codes.py`）与 `take_stock/move` 的 `deltas` 记录。

## 5. 并发库存操作

```text
StockItem qty=100，两线程各 take_stock(40)：
线程0: ok → 结束时 qty=20
线程1: ok → 结束时 qty=60
最终 qty = 20（100-40-40）✓  无丢失更新、无超卖、不为负
```

并发保护源码证据：`StockItem.lock_quantity()`（`select_for_update`）+ `transaction.atomic()` +
`F()` 表达式（`stock/models.py`、`stock/api.py`）；测试套件含 `StockItemSerialConcurrencyTest`、
`StockItemSerialBatchConcurrencyTest`、`StockItemSerialAPIConcurrencyTest`、`BuildAllocateStockConcurrencyTest` 等。

## 6. 插件加载与扩展机制

运行时加载 **11 个内置插件**（`plugin._internal.registry.PluginsRegistry`）：

```text
bom-exporter, inventree-email-notification, inventree-exporter, inventree-machines,
inventree-ui-notification, inventree-well-known, inventreebarcode, inventreecurrencyexchange,
inventreelabel, inventreelabelmachine, parameter-exporter
```

插件框架含 `base`/`mixins`/`samples`/`builtin`/`events`/`machine`；`machine` 应用提供设备集成（Machine API）。

## 7. 证据边界

- 已完成：启动、迁移、层级库位/物料初始化、入库+拆分移库、库存历史审计、并发扣减、插件加载。
- 未做（如实记录）：InvenTree 自身完整测试套件（101 个测试文件）未在本环境运行（需额外 test 依赖与前端构建）；
  React 前端构建未做；真实设备联调未做。P0001 中「不得把现有测试文件数量等同于测试已通过」——本文件以
  实际运行结果为准，未用测试文件数量替代通过结果。
