# 架构总览（Architecture Overview）

> 状态：P0003 已确立技术基线与工程骨架（D0005）。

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

## 关键决策

- 架构形态：Standard WMS Core + Business Plugins + Integration Adapters（D0004）。
- 技术路线：Python 3.12/FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic；复用 Q7 + 参考 InvenTree（D0005）。
- 生产就绪阻断项登记：见 [reliability-backlog.md](reliability-backlog.md)。
