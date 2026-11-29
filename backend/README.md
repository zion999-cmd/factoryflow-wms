# FactoryFlow WMS — Backend（工程基线）

Standard WMS Core（FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16）。
本阶段只建立可运行的工程基线，不含完整 WMS 功能与工业集成。

## 结构

```
src/factoryflow/
  config.py       配置（FFWMS_* 环境变量，凭据不入库）
  db.py           引擎 / 会话 / Base
  domain/         Core：模型 + 统一过账服务（唯一写库存处）
  plugins/        Business Plugin 契约（无实现）
  adapters/       Integration Adapter 契约（无实现）
  api/            FastAPI 路由
  main.py         应用工厂
```

## 本地运行

```bash
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
export FFWMS_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@localhost:5433/factoryflow_dev"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn factoryflow.main:app --host 127.0.0.1 --port 8000
```

健康检查：`GET /health`；只读库存查询：`GET /v1/stock/balances`。

仓库根目录提供统一入口：`make install` / `make migrate` / `make test` / `make lint` / `make ci`。

## 测试

```bash
export FFWMS_TEST_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@localhost:5433/factoryflow_test"
make test          # 或 cd backend && .venv/bin/pytest
```

测试使用真实 PostgreSQL（复用开发机共享实例），并实际执行 Alembic 迁移与追加只读触发器。
测试库名称必须以 `factoryflow_test` 开头，否则 `tests/conftest.py` 在 `DROP SCHEMA` 前直接拒绝
（见 `src/factoryflow/testing.py`）。

## 核心约束

- 库存变更只经 `factoryflow.domain.posting.post()` / `move()`（统一过账服务）。
- 幂等以 `PostingCommand(command_ref, payload_hash)` 表达，一个命令可关联多条 `StockLedger`（D0006）。
- 多行过账在一个事务内原子提交；确定性锁序避免死锁；死锁/序列化冲突抛可重试的 `PostingConflict`。
- `stock_ledger` 追加只读（DB 触发器禁止 UPDATE/DELETE）。
- 过账校验计量单位与产品一致，数量精度 ≤ 4 位小数。
- Plugin / Adapter 不得绕过过账服务直接改余额（见 `plugins/base.py`、`adapters/base.py`）。
- 复用来源：Q7 Simple WMS（MIT，commit d0b1cbe），见 `docs/research/q7-reuse-manifest.md`。

## 工程基础能力（P0003.2）

后续业务模块直接复用，不必自行设计：

| 能力 | 入口 | 说明 |
|------|------|------|
| 结构化日志 | `factoryflow.observability.get_logger(component)` | JSON Lines → stdout，UTC ISO-8601，字段稳定 |
| 请求关联 | `factoryflow.observability.current_context()` / `bind_business(...)` | contextvars 隔离；trace / request / correlation / command_ref 互不混用 |
| 统一异常 | `factoryflow.errors.AppError` 及子类 | 稳定 code + HTTP 映射 + retryable |
| 配置与脱敏 | `factoryflow.config.Settings` / `factoryflow.observability.redaction` | 启动校验；凭证自动 `[REDACTED]` |
| 健康检查 | `/health/live`、`/health/ready`、`/health`（兼容） | ready 检库，失败返回 503 且不宣称任务结论 |
| 业务审计 | `factoryflow.audit.record_audit(...)` | 追加只读；与过账同事务，失败整体回滚 |

文档：`docs/architecture/observability.md`、`docs/architecture/error-handling.md`。

运行：

```bash
export FFWMS_ENVIRONMENT=development
export FFWMS_LOG_FORMAT=json
export FFWMS_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@localhost:5433/factoryflow_dev"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn factoryflow.main:app --port 8000
curl -s localhost:8000/health/live
curl -s localhost:8000/health/ready
```

> 生产环境（`FFWMS_ENVIRONMENT=production`）会拒绝使用开发库默认值，并要求
> `FFWMS_LOG_FORMAT=json`。
