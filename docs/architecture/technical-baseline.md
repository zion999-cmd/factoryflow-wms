# 技术基线（Technical Baseline）

> 状态：P0003 已确立的技术基线与模块契约。对应决策 D0005。

## 1. 技术栈

| 层 | 选型 | 说明 |
|----|------|------|
| 后端 | Python 3.12 / FastAPI | 首选复用来源 Q7 同为 FastAPI 技术栈 |
| 数据库 | PostgreSQL 16 | 复用开发机既有实例（localhost:5433） |
| ORM | SQLAlchemy 2 | 与 Q7 一致，`with_for_update`/`on_conflict` 用于并发 |
| 迁移 | Alembic | 与 Q7 一致 |
| 前端 | React + TypeScript | 本阶段不开发（P0004 及以后） |
| PDA | Web / PWA | 本阶段不开发 |
| 复用来源 | Q7 Simple WMS @ `d0b1cbe…` | MIT；见 `docs/research/q7-reuse-manifest.md` |
| 设计参考 | InvenTree | MIT；插件/设备集成/并发/审计模式 |

## 2. 目录骨架（实际工程，替代 P0000 逻辑目录）

```text
backend/
├── pyproject.toml           # 依赖与项目元数据
├── alembic.ini              # 迁移入口
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/            # 迁移脚本
├── .env.example             # 开发数据库配置模板（凭据不入库）
├── README.md
├── src/factoryflow/
│   ├── config.py            # 环境变量配置
│   ├── db.py                # engine / session 工厂
│   ├── main.py              # FastAPI 应用工厂 + /health
│   ├── domain/              # Core：领域模型与规则
│   │   ├── models.py        #   Warehouse/Location/Product/StockLedger/StockBalance
│   │   ├── errors.py        #   InsufficientStock 等
│   │   └── posting.py       #   统一过账服务（唯一写库存处）
│   ├── plugins/             # Business Plugins（仅契约，无实现）
│   │   └── base.py
│   ├── adapters/            # Integration Adapters（仅契约，无实现）
│   │   └── base.py
│   └── api/                 # 对外 API
│       └── routes.py
└── tests/
    ├── conftest.py
    └── test_posting.py      # 并发/首建余额/追加只读/重建
```

`tools/rcs-mock/`（P0002）与 `infra/` 保留；`apps/`、`packages/`、旧 `tests/` 已移除。

## 3. 依赖方向（强制）

```text
api ──> domain(services) ──> domain(models) ──> db
            ▲                    ▲
plugins ────┘（只调用公开用例，不得直接写余额）
adapters ───┘（只产生业务事件，不得直接写核心库）
```

- **Core（domain）**：不依赖 plugins / adapters / 任何厂商。
- **Plugin**：只能调用 Core 公开用例/过账服务，**不得绕过统一过账直接修改余额**。
- **Adapter**：只做协议转换与事件收发，**不得直接修改核心业务数据库**。

## 4. 最小接口契约

### 4.1 Core 统一过账服务（`domain/posting.py`）

```python
def post(session, lines: list[PostingLine]) -> list[StockLedger]:
    """唯一写库存入口。追加流水 + 同事务更新余额；越界抛 InsufficientStock；
    并发首建余额通过 INSERT ... ON CONFLICT DO NOTHING + SELECT FOR UPDATE 处理。"""

def rebuild_balances(session) -> int:
    """仅从流水重建余额（证明流水是唯一事实源）。"""
```

约束：`StockLedger` 为追加只读（数据库触发器禁止 UPDATE/DELETE）；任何扣减不得使余额为负；
`PostingLine.external_ref` 提供幂等去重依据。

### 4.2 Plugin 契约（`plugins/base.py`）

Plugin 为 `Protocol`：`name`、`handle(event, context) -> None`。约束：Plugin 收到的 `context`
仅暴露只读查询与用例入口，**无直接写余额能力**；违反该边界的 Plugin 不得合并。

### 4.3 Adapter 契约（`adapters/base.py`）

Adapter 为 `ABC`：`inbound(...)` / `outbound(...)` 只做协议映射；约束：**不得直接修改核心业务数据库**，
且「RCS 任务完成 ≠ 库存过账完成」（过账只由 Core 统一过账服务基于业务单据执行）。

## 5. 产品约束落地

- Core 可不连 MES/ERP/RCS 运行：本阶段无任何 adapter 依赖。
- 核心库存事务只经统一过账服务：`posting.post()` 是唯一写 `stock_ledger`/`stock_balance` 的入口。
- HU/库位/批次/任务采用厂商无关领域标识：`StockLedger` 等不含任何厂商字段。
- 不允许按客户名称分支实现业务规则：代码中无客户名判断。

## 6. 关键决策

见 `docs/decisions.md`（D0004、D0005）。复用边界见 `docs/research/q7-reuse-manifest.md`。
