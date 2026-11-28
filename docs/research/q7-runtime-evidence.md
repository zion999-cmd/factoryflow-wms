# Q7 Simple WMS 运行验证证据

> 验证对象：`https://github.com/q7-technology/simple-wms`（MIT License, Copyright 2026 Q7 Technology）
> 固定 Commit：`d0b1cbe76ea5dc1ba0ebb68ac444522263cd075f`（分支 main）
> 依赖版本：Python 3.12.12 + FastAPI/SQLAlchemy 2/psycopg 3/Alembic（见 `api/pyproject.toml`，全部锁在 requirements）
> 环境：隔离 Python venv + Docker PostgreSQL 16 + Docker Redis 7（第三方源码位于 `~/Workspace/factoryflow-wms-research/`，未并入本仓库）

## 1. 结论摘要

Q7 Simple WMS 在**追加式库存流水（append-only ledger）**、**统一任务模型**、**容器/HU**、**生产发料与线边库存**、
**并发扣减**、**幂等**等核心维度上，均通过真实运行验证，与 FactoryFlow「Transaction First / Execution Neutral /
Integration First」原则高度一致。

发现 **1 个关键并发缺陷**：首次创建库存余额存在竞态（详见 §6.3）。

## 2. 架构与关键源码路径

- 追加式流水：`api/wms/services/ledger.py`（`post()` 是唯一写入口，`rebuild_balances()` 从流水重建余额）
- 流水/余额模型：`api/wms/models/stock.py`（`StockLedger` 追加只读；`StockBalance` 物化余额）
- 追加只读触发器：`api/alembic/versions/0001_skeleton.py`（`block_change()` 触发器，禁止 UPDATE/DELETE）
- 统一任务模型：`api/wms/models/task.py`（`Task` 类型覆盖 receive/putaway/pick/pack/ship/move/count/replenish/transfer/production_issue/production_receipt）
- 容器/HU：`api/wms/models/documents.py`（`Container`：pallet/carton/tote，SSCC，`parent_id` 嵌套）
- 生产发料：`api/wms/models/documents.py`（`ProductionOrder`/`ProductionComponent.deliver_to_id` 线边库位/`ProductionReceipt`）
- 集成/事件：`api/wms/models/integration.py`（`Subscriber` HTTP/RFC、`OutboundEvent`、`InboundMessage`）；`api/wms/services/sap.py`（SAP 适配器示例）
- 幂等：文档级 `message_id`（UUID）+ `UniqueConstraint(owner, external_ref)`

## 3. 数据库迁移

- `alembic upgrade head`：17 个迁移（0001 Skeleton → 0017），创建 **40 张表**。
- 关键表：`stock_ledger`、`stock_balance`、`task`、`task_line`、`container`、`production_order`、
  `production_component`、`production_receipt`、`warehouse`、`zone`、`location`、`inbound_message`、`outbound_event`、`subscriber`。

## 4. 测试套件（真实 PostgreSQL）

```
$ .venv/bin/pytest -q
329 passed, 2 failed in 210.34s (0:03:30)   # 共 331 个用例
```

- 27 个测试文件；`test_ledger.py`、`test_stock.py`、`test_containers.py`、`test_production.py`、
  `test_transfers.py`、`test_inbound.py`、`test_outbound.py` 等全部通过。
- **2 个失败**均位于 HTTP 出站投递层（`test_worker.py::test_delivery_is_signed_and_marked_delivered`、
  `test_printing.py::test_worker_sends_a_job_to_platen_and_records_accepted`），断言 `X-WMS-Signature` / `X-WMS-Job-Id`
  请求头时 `KeyError`（测试 mock 监听器与 worker 的 httpx 客户端在请求头大小写处理上的差异），
  **不涉及库存/流水/并发核心**。未进一步诊断根因，如实记录。

## 5. 核心业务运行证据

### 5.1 完整工作日（seed-demo，经 API 全链路）

```
$ wms seed-demo
demo data loaded: BAL-WH01 Ballarat and MEL-WH01 Melbourne
```

数据量：`stock_ledger` 72 行、`stock_balance` 32 行、`task` 28、`task_line` 68、
`receipt` 11、`delivery` 8、`transfer` 3。流水 movement_type 分布：receipt 24 / pick 26 / ship 4 / transfer_in 6 / transfer_out 12。

### 5.2 StockLedger vs StockBalance 一致性（对账）

seed-demo 后 SQL 对账：**不一致键数 = 0**（`stock_balance.on_hand` 严格等于对应键的 `sum(stock_ledger.qty_change)`）。

### 5.3 库存流水重建（rebuild）

```text
1. UPDATE stock_balance SET on_hand = on_hand + 999  →  对账不一致键数 = 36
2. wms rebuild-balances                              →  "stock_balance rebuilt from the ledger: 36 rows"
3. 再对账                                             →  不一致键数 = 0
```

余额表可被破坏后完全由流水重建，证明「流水是唯一事实源，余额是物化视图」。

### 5.4 追加只读（数据库触发器强制）

`test_ledger_rows_cannot_be_updated` / `test_ledger_rows_cannot_be_deleted`：对 `stock_ledger` 执行 UPDATE/DELETE
触发 `append-only` 数据库异常（`block_change()` 触发器）。

### 5.5 幂等请求

`test_inbound.py::test_confirm_is_idempotent_per_message_id`、`test_production.py::test_a_receipt_is_idempotent_per_message_id`、
`test_printing.py::test_print_job_is_idempotent_per_message_id` 通过——按 `message_id` 幂等去重。

## 6. 并发扣减与首次创建库存余额（自建最小复现）

使用 Q7 真实 `ledger.post()` + PostgreSQL 双线程实测：

### 6.1 并发扣减（余额 10，两线程各 -6）

```
线程0: ok                        （扣 6 成功）
线程1: InsufficientStock on_hand=4 wanted=6
最终 on_hand = 4                  （10-6，绝不为负）✓
```

### 6.2 并发扣减（余额 100，两线程各 -40）

```
线程0: ok / 线程1: ok
最终 on_hand = 20                 （100-40-40）✓
```

行级锁（`SELECT ... FOR UPDATE`，见 `ledger.post()` 的 `.with_for_update()`）正确序列化并发扣减。

### 6.3 并发首次入库（首次创建库存余额）—— **缺陷复现**

```
两线程对同一（新库位×新物料）各并发 +100：
线程0: ok
线程1: IntegrityError: UniqueViolation uq_stock_balance...
结果：余额行数=1，on_hand=100（期望 200）
```

**缺陷**：当余额行尚不存在时，`SELECT ... FOR UPDATE` 无行可锁（PostgreSQL 无间隙锁），两个线程都判定
`balance is None` 并各自 INSERT，后到者撞唯一约束 → **一笔入库（100）被静默丢失**（抛 500，需上层重试）。

**修复方向**（供 FactoryFlow 自研 Kernel 参考）：首次创建改用 `INSERT ... ON CONFLICT DO NOTHING/UPDATE` 后
重新 `SELECT ... FOR UPDATE`，或对父键（location/product 行）加锁以串行化首建。

## 7. HU / 容器 / 统一任务 / 生产发料

- 容器：`Container`（pallet/carton/tote + SSCC + `parent_id` 嵌套），`test_containers.py` 14 个用例通过。
- 统一任务：`Task` 单表覆盖全流程，`test_transfers.py`（19）、`test_outbound.py`（27）、`test_inbound.py`（17）通过。
- 生产发料：`ProductionComponent.deliver_to_id`（线边库位）表达「发料到线边」，`test_production.py` 14 个用例通过。

## 8. API 启动

```
GET /v1/health   → 200 {"status":"ok"}
GET /docs        → 200
GET /v1/products → 401（未认证）
```

## 9. 证据边界

- 已完成：迁移、全测试套件、seed-demo、对账、流水重建、追加只读、幂等、并发扣减、首建余额竞态复现、API 启动、容器/任务/生产模型核查。
- 未做：前端 React/Scanner PWA 构建与浏览器联调；真实 SAP（pyrfc 需许可 SDK）联调。
