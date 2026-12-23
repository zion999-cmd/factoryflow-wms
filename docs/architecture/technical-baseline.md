# 技术基线（Technical Baseline）

> 本页记录早期基线。当前实现以[架构总览](overview.md)和[验收指南](../help/P0007-acceptance.md)为准。
> 历史状态：P0003 确立技术基线；P0003.1 修正库存核心；P0003.2/.2.1/.2.2/.2.3 补齐工程基础；
> P0004 追加**目标领域结构**（设计态）。**已实现**与**计划中**在此明确分开。

## 1. 技术栈

| 层 | 选型 | 说明 |
|----|------|------|
| 后端 | Python 3.12 / FastAPI | 首选复用来源 Q7 同为 FastAPI 技术栈 |
| 数据库 | PostgreSQL 16 | 复用开发机既有实例（localhost:5433） |
| ORM | SQLAlchemy 2 | `with_for_update` / `on_conflict_do_nothing` 用于并发与幂等 |
| 迁移 | Alembic | `0001` 初始 → `0002` 幂等命令 → `0003` 库位唯一 |
| 前端 | React + TypeScript | 本阶段不开发（P0004 及以后） |
| PDA | Web / PWA | 本阶段不开发 |
| 复用来源 | Q7 Simple WMS @ `d0b1cbe…` | MIT；见 `docs/research/q7-reuse-manifest.md` |
| 设计参考 | InvenTree | MIT；插件/设备集成/并发/审计模式 |

## 1.1 已实现 vs 计划中（P0004 §8.4）

| 项 | 状态 |
|----|------|
| FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16 | **IMPLEMENTED** |
| 统一过账 / PostingCommand 幂等 / 并发安全 / 余额重建 | **IMPLEMENTED** |
| 追加只读（流水、审计） | **IMPLEMENTED** |
| 结构化日志 / 关联 ID / 错误分类 / 配置校验 / 健康检查 / 审计同事务 | **IMPLEMENTED**（见 `observability.md`、`error-handling.md`） |
| InventoryIdentity（owner/status/HU/serial 维度） | **PLANNED**（P0004.1） |
| Zone / LocationType / Capacity / Uom / Lot / Serial / PackagingSpec | **PLANNED**（P0004.1） |
| HandlingUnit / `hu_relation` / Carrier（**无 `HUContent` 权威表**，内容由流水推导） | **PLANNED**（P0004.1） |
| StockReservation / StockHold / `rebuild_reserved()` | **PLANNED**（P0004.1） |
| 业务单据与仓储任务 | **PLANNED**（P0004.2） |

历史已生效的技术选型（D0005：Python 3.12/FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16；
D0006：幂等命令与流水分层）**不在 P0004 中修改**。

## 2. 工程结构

```text
backend/
├── pyproject.toml / alembic.ini / .env.example / README.md
├── alembic/versions/
│   ├── 0001_initial.py                       # 表 + 追加只读触发器
│   ├── 0002_idempotency_command.py            # PostingCommand + ledger.command_id，移除 external_ref
│   └── 0003_location_warehouse_code_unique.py # 库位在仓库内唯一
├── src/factoryflow/
│   ├── config.py / db.py / main.py
│   ├── testing.py                             # 测试库名安全校验
│   ├── domain/{models,errors,posting}.py      # Core
│   ├── plugins/base.py                        # Plugin 契约
│   ├── adapters/base.py                       # Adapter 契约
│   └── api/routes.py
└── tests/{conftest,test_posting,test_testing_guard}.py
```

根目录 `Makefile` 提供 `make venv/install/migrate/test/lint/check/ci`，与 CI 使用同一套命令。

## 3. 依赖方向（强制）

```text
api ──> domain(posting) ──> domain(models) ──> db
            ▲                    ▲
plugins ────┘（只调用公开用例，不得直接写余额）
adapters ───┘（只做协议转换/事件，不得直接写核心库）
```

## 4. 幂等与流水分离（P0003.1 §A）

`stock_ledger` 不再承担全局唯一幂等键。幂等由独立实体承担：

| 实体 | 语义 |
|------|------|
| `posting_command.command_ref` | 一次业务操作的唯一标识（UNIQUE） |
| `posting_command.payload_hash` | 请求内容的规范化哈希（SHA-256，行序无关） |
| `stock_ledger.command_id` | 流水归属的业务命令；**一个命令可关联多条流水** |

行为：

- 相同 `(command_ref, payload_hash)` → **重放**，返回既有命令与既有流水（`PostingResult.replayed=True`），不重复过账。
- 相同 `command_ref`、不同 `payload_hash` → **`IdempotencyConflict`**。
- 命令记录、流水、余额更新处于**同一数据库事务**（`post()` 内单一 session 事务；异常即整体回滚）。
- 外部失败重试：调用方以相同 `command_ref` 重试即可，不会重复过账。

## 5. 多行库存事务（P0003.1 §B）

- `post(lines=[...], conserving=<bool>)` 支持任意多行，一次事务内全部成功或全部回滚。
- `move(...)` 为数量守恒的便捷封装：来源 `-qty`、目标 `+qty` 两条流水，`conserving=True`。
- **确定性加锁顺序**：`_prepare_lines()` 按 `(location_id, product_id, batch)` 排序后依次加锁，
  避免 A→B / B→A 并发死锁（有并发测试）。
- **死锁/序列化失败**：捕获 SQLSTATE `40001` / `40P01`，回滚并抛 `PostingConflict`（可重试，重试安全因幂等）。
- **区分调整与移动**：`conserving=True` 时要求净零，否则 `ValueError`；独立调整使用默认 `conserving=False`。
- 超时不作为业务完成边界：可用 `statement_timeout` 作为故障保护，业务结论只来自事务结果与回执。

## 6. 库存模型约束（P0003.1 §C）

| 约束 | 实现 |
|------|------|
| 库位在仓库内唯一 | `uq_location_warehouse_code (warehouse_id, code)`（迁移 0003） |
| 余额键唯一 | `uq_stock_balance_key (location_id, product_id, batch)`，`NULLS NOT DISTINCT` |
| 同一余额键的计量单位唯一且明确 | 过账校验 `line.uom == product.uom`，否则 `UomMismatch`；`rebuild_balances` 校验/回填 `uom`，测试断言历史 UOM 集合 == 余额 UOM == 产品 UOM |
| 批次边界 | `batch` ≤ 64 字符（模型 + 过账校验） |
| 数量精度 | `Numeric(20,4)`；过账校验 scale ≤ 4，超出 `ValueError` |
| Balance 与 Ledger 键一致 | 二者均以 `(location_id, product_id, batch)` 为键；`rebuild_balances` 按同键分组重建（`warehouse_id` 由库位派生，与 `StockBalance.warehouse_id` 一致） |
| 预占重建独立且不得静默清零 | `rebuild_balances()` 仅重建 `on_hand` 并**保留既有 `reserved`**；`rebuild_reserved()` 在预占来源未建立前显式 `NotImplementedError` |

历史迁移：`0001_initial` 未被改写；P0003.1 的新增约束与结构均通过后续迁移 `0002` / `0003` 引入。

## 7. 测试数据库安全（P0003.1 §D）

`src/factoryflow/testing.py::assert_safe_test_database(name)`：

1. 名称必须是合法 SQL 标识符 `^[a-z_][a-z0-9_]*$`。
2. 名称必须以 `factoryflow_test` 开头，否则拒绝。
3. 被拒绝的名称**绝不会**拼接进任何 SQL。

`tests/conftest.py` 在执行任何 `DROP SCHEMA` / `CREATE DATABASE` 之前调用该校验；
因此 `mydb`、`postgres`、`factoryflow_dev`、`template0` 等一律被拒绝（有自动化测试）。

## 7.1 相关工程基线引用

- 可观测性（日志/关联/健康）：`docs/architecture/observability.md`
- 错误分类与脱敏规范：`docs/architecture/error-handling.md`
- 可靠性待办（RB-001..RB-006 均已有结论）：`docs/architecture/reliability-backlog.md`
- 目标领域结构（设计态）：`docs/domain/wms-domain-model.md`、`docs/domain/wms-lifecycles.md`

## 8. 产品约束落地

- Core 可不连 MES/ERP/RCS 运行（无 adapter 依赖）。
- 库存只经 `posting.post()`（唯一写 `stock_ledger` / `stock_balance` 的入口）。
- 领域标识厂商无关（`task_ref` 为中性引用，不含 RCS/MES 字段）。
- 无按客户名称分支的业务规则。
