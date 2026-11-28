# ModernWMS 工程验证笔记（辅助核查）

> 验证对象：ModernWMS（辅助核查，轻量）。
> 范围：技术栈、版本维护、关键库存逻辑证据。不要求与 GreaterWMS/InvenTree 同规模的运行验证。
> 本文件只陈述证据，不给出选型结论。

## 1. 来源、版本与 Commit

- 仓库：`https://github.com/fjykTec/ModernWMS`（注意：组织名为 `fjykTec`，非 `ModernWMS`）
- 分支：`master`
- HEAD Commit：`1837e17e6017f3cb6aea93437d2370659ee9392b`（提交日期 2025-06-22）
- Git 标签：**无**（`git ls-remote --tags` 为空）；`frontend/package.json` version 为 `0.0.0`
- 仓库概况（GitHub API）：stars 1822 / forks 485 / open issues 38，创建于 2022-12，最近推送 2025-06-22

## 2. 许可证

- `LICENSE`：**Apache-2.0**（宽松，无 AGPL 传染义务）。

## 3. 技术栈

- 后端：**.NET 7**（ASP.NET Core + Entity Framework Core 7 + Mapster + Swashbuckle/Swagger + Hangfire 后台任务 + JWT 鉴权）
- 前端：**Vue 3.2** + Vite + TypeScript + **Vuetify 3** + echarts + socket.io-client
- 数据库：多提供方（EF Core）—— `Microsoft.EntityFrameworkCore.SqlServer` / `Sqlite` / `Npgsql(PostgreSQL)` /
  `Pomelo.MySql`；`appsettings.json` 默认 `Database.db = MySql`
- 模块：Warehouse、Warehousearea（库区）、Goodslocation（库位）、Sku、Stock、Stockmove、Stocktaking、
  Stockadjust、Stockfreeze、Stockprocess、Asn、Dispatchlist、Freightfee、GoodsOwner 等

## 4. 关键库存逻辑证据

### 4.1 库存实体（`stock` 表，`StockEntity.cs`）

- 字段：`sku_id`、`goods_location_id`、`qty`、`goods_owner_id`、`is_freeze`（冻结）、`last_update_time`、
  `tenant_id`、`series_number`（序列号）、`expiry_date`（有效期）、`price`、`putaway_date`
- 性质：**计数器模型**（库存行 = sku+库位+货主+租户+序列号+有效期 的组合 + qty），库存主表无事务流水表。

### 4.2 层级与操作模块

- 具备 `Warehouse → Warehousearea（库区）→ Goodslocation（库位）` 层级（优于 GreaterWMS 的扁平 bin）。
- 具备独立操作单据模块：`Stockmove`（移库）、`Stocktaking`（盘点）、`Stockadjust`（调整）、`Stockfreeze`（冻结）、
  `Stockprocess`（加工/处理）、`Asn`（收货）、`Dispatchlist`（发货）。
- 多租户：`tenant_id` 字段。

### 4.3 测试与迁移

- 测试：仓库中仅 2 个名称含 test 的文件（`frontend/src/api/sys/test.ts`、`backend/ModernWMS.Core/Job/TestJob.cs`），
  **无有效自动化测试套件**。
- 迁移：EF Core 支持 migrations（未做逐文件核验）。

## 5. 版本维护观察

- 无 Git 标签、前端版本 `0.0.0`、最近提交距今约 1 年（2025-06），发布节奏与版本规范弱于 GreaterWMS/InvenTree。

## 6. 与 FactoryFlow 的契合度提示（事实层面）

- 优点：库区/库位层级齐全、冻结/盘点/调整/移库模块清晰、许可宽松（Apache-2.0）、.NET 技术栈多 DB 支持（含 SQLite，便于隔离验证）。
- 风险点：计数器库存（无事务流水）、无有效测试、发布维护节奏弱、`StockEntity` 无并发控制/行版本字段（未深入核验 EF Core 乐观并发配置）。

## 7. 证据边界

- 已完成：技术栈、许可证、数据模型、模块结构、版本维护的证据采集。
- 未完成（BLOCKED/未做）：运行启动验证、并发行为验证、EF Core 迁移逐项核验。
