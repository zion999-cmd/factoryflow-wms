# GreaterWMS 工程验证证据

> 验证对象：GreaterWMS 开源版本（指定开源版本 = 当前 master 分支 V2.1.54）。
> 验证方式：代码级审计 + 本地运行时冒烟验证（Python 3.10 + SQLite）。
> 本文件只陈述证据，不给出选型结论（选型由 ChatGPT 依据证据形成，P0003 决策）。

## 1. 来源、版本与 Commit

- 仓库：`https://github.com/GreaterWMS/GreaterWMS`
- 分支：`master`
- HEAD Commit：`8344f3872155d75acce5c5d5d7d95b5b8e18dfc1`
- 最新标签：`V2.1.54`（HEAD 即该标签），提交日期 2026-10-13
- 仓库概况（GitHub API）：stars 4471 / forks 1182 / open issues 74，创建于 2020-05，最近推送 2026-10-26

## 2. 许可证（重要发现：双许可证）

- 根目录 `LICENSE`：**Apache-2.0**（后端 Django 代码）
- `app/LICENSE`：**AGPL-3.0**（前端 Quasar/Vue 应用，`app/` 目录）

**风险**：AGPL-3.0 为强 Copyleft，要求网络使用（SaaS）场景也需开源派生代码。前端 `app/` 若被直接
二开并作为产品部署，将触发 AGPL 传染义务。后端为 Apache-2.0（宽松）。二者混用需要明确法律评估，
不得「把许可证问题留到后期处理」（P0000 §3.3）。

## 3. 技术栈

- 后端：Django 4.1.2 + Django REST Framework 3.14 + daphne（ASGI/WebSocket）+ pandas/numpy/openpyxl
  （数据导入导出）+ PyJWT（鉴权）+ drf-spectacular（OpenAPI/Swagger）
- 前端：Quasar/Vue（Cordova 混合 App，含扫码/盘点/ASN/DN 页面）
- 数据库：`settings.py` 默认 **SQLite**；生产镜像使用 MySQL（`docker-compose.yml` 仅声明 frontend/backend 镜像，DB 内置在镜像中）
- 运行时要求：Django 4.1 需 Python 3.8~3.10（本仓库无 requirements 锁定的 Python 版本声明）

## 4. 数据模型（核心库存）

### 4.1 模型概览（全部为「计数器 + 状态桶」模型）

- `warehouse`：warehouse_name/city/address/contact/manager（扁平，无库区层级）
- `binset`（库位）：bin_name/bin_size/bin_property/empty_label/bar_code（扁平，无 warehouse 外键）
- `goods`（物料）：code/desc/supplier/尺寸(w,d,h)/unit_volume/unit/class/brand/color/shape/specs/origin/safety_stock/cost/price/bar_code
- `stock.StockListModel`（物料级汇总库存）：`goods_qty`、`onhand_stock`、`can_order_stock`、`ordered_stock`、
  `inspect_stock`、`hold_stock`、`damage_stock`、`asn_stock`、`dn_stock`、`pre_load_stock`、`pre_sort_stock`、
  `sorted_stock`、`pick_stock`、`picked_stock`、`back_order_stock` —— 十几列状态桶
- `stock.StockBinModel`（库位级库存）：`bin_name/goods_code/goods_desc/goods_qty/pick_qty/picked_qty/bin_size/bin_property/t_code`
- ASN/DN：`asnlist/asndetail`（收货，goods_qty/actual_qty/sorted_qty/shortage/more/damage）、`dnlist/dndetail`（发货）、`pickinglist`（拣货记录）

### 4.2 关键结论（对照 FactoryFlow 原则）

| 检查项 | 结果 |
|--------|------|
| 库存事务流水/台账表 | **不存在**（全库无 transaction/ledger/journal 模型；表清单见 §7） |
| 库区（Zone）层级 | **不存在**（`binset` 扁平，与 `warehouse` 无外键） |
| Handling Unit（HU/托盘/载具/LPN） | **不存在** |
| TransportTask / AGV 任务模型 | **不存在** |
| 库存变动方式 | **直接改计数器**（read-modify-write + `save()`），无 `transaction.atomic` / `select_for_update` / `F()` 表达式 |
| 多租户 | 每表带 `openid` 字段（微信 OpenID 租户隔离） |
| 软删除 | `is_delete` 布尔字段 |

### 4.3 并发控制证据

全库搜索 `select_for_update` / `transaction.atomic` / `F(` 无业务使用（仅 `utils/logs.py` 有日志类）。
库存变更示例（`dn/views.py` 拣货逻辑）为典型读改写：

```python
goods_bin_stock_list[j].pick_qty = goods_bin_stock_list[j].pick_qty + bin_can_pick_qty
goods_qty_change.ordered_stock = goods_qty_change.ordered_stock - bin_can_pick_qty
goods_qty_change.pick_stock = goods_qty_change.pick_stock + bin_can_pick_qty
goods_qty_change.save()
goods_bin_stock_list[j].save()
```

→ 并发场景下存在**丢失更新（race condition）风险**，不满足 FactoryFlow「并发库存操作必须提供对应测试」与
「同一外部事件重复送达不能造成重复库存变动」的要求。

## 5. 测试覆盖（重要发现：几乎为零）

- 全库 `tests.py` 合计 **3 行**（仅 `dashboard/tests.py`，其余 30+ 个应用 `tests.py` 均为空）。
- `stock/tests.py`（核心库存应用）为**空文件**。
- 无并发测试、无库存事务测试。

## 6. 迁移与 Schema 管理（重要发现）

- 业务应用 `migrations/` 目录**仅有空 `__init__.py`**，仓库未提交任何业务迁移文件。
- 生产 Schema 依赖 Docker 镜像内预置数据，仓库内无可复现的 SQL 脚本。
- 验证过程：本地需手工 `makemigrations` 才能生成业务表迁移（`manage.py migrate` 仅创建 Django 内置表）。

## 7. 运行时冒烟验证（Python 3.10.19 + SQLite，ORM 级）

执行环境：`.venv`（python 3.10.19）+ `requirements.txt` 全量安装成功。

结果：

```text
1. manage.py migrate              -> 内置表 OK（业务表需 makemigrations 后 OK）
2. 创建仓库 WH-01                 -> 成功（表 warehouse）
3. 创建库位 BIN-A-01 / BIN-A-02   -> 成功（表 binset，扁平）
4. 创建物料 MAT-10001             -> 成功（表 goods）
5. 创建库存 StockBin qty=100      -> 成功（需手工传 create_time）
6. 移库（qty 100 -> 70）          -> 直接改计数器 save()，无流水
7. 事务流水表检查                  -> 无（仅 django 内置 admin_log/migrations）
```

模型一致性发现：`StockBinModel.create_time` 为 `auto_now_add=False`（其他模型为 `True`），
创建记录时若不手工传入 `create_time` 会触发 `NOT NULL constraint failed`。属模型设计不一致。

表清单（26 张）：auth 内置 7 张 + `asndetail/asnlist/binset/company/customer/dndetail/dnlist/goods/pickinglist/staff/stafftype/stockbin/stocklist/supplier/warehouse`。

## 8. 插件 / 扩展点 / API

- **无插件系统**。扩展方式为直接新增 Django app 或修改现有 app。
- API：DRF `ModelViewSet` 风格（`StockListViewSet`、`StockBinViewSet` 等），`StockBinViewSet.create/update`
  承载库位级库存操作（上架/拣货）；Swagger 位于 `/api/debug/`、`/api/docs/`（drf-spectacular）。

## 9. 若增加 HU / TransportTask / RCS Adapter 需触及的源码模块

- HU / 载具：需新增模型（当前无），并改造 `stock`、`asn`、`dn` 全部库存计数逻辑。
- TransportTask：需新增任务模型与状态机，当前无任务概念。
- RCS Adapter：`packages/adapters/hikrobot-rcs`（P0002）需从零建立，与现有 `dn/asn` 的拣货/上架计数逻辑对接。
- 库存事务化改造：需要把「计数器直改」重构为「事务流水 + 余额」，涉及 `stock/views.py`、`dn/views.py`、`asn/views.py` 及全部 `StockListModel/StockBinModel` 读写点。

## 10. 证据边界

- 已完成：代码审计、许可证核查、ORM 级冒烟（系统启动 + 建库位/物料/库存 + 移库）。
- 未完成（BLOCKED/受限）：完整 HTTP API + 前端 + MySQL 生产镜像联调（本地无 MySQL，未启动 docker 生产镜像）；
  并发真实压测（代码级已确认无并发控制，未做多进程实测）。
