# 工程状态（Status）

> 本文件是当前工程事实的唯一汇总入口。更新时间以最后一次提交为准。

## 项目概览

- 项目：FactoryFlow WMS
- 仓库：`zion999-cmd/factoryflow-wms`（Public，见 D0003）
- 架构形态：Standard WMS Core + Business Plugins + Integration Adapters（D0004）
- 技术路线：Python 3.12 / FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic；前端 React+TS（D0005）
- 数据库环境：复用既有 PostgreSQL 16（localhost:5433），专用库 `factoryflow_q7_test` / `factoryflow_inventree_test` / `factoryflow_test`
- 当前阶段：P0003 已完成（技术路线决策与工程基线），等待项目负责人批准选型
- 开源许可证：未添加（待决策）

## 任务状态

| 任务 | 标题 | 状态 | 验证 | 说明 |
|------|------|------|------|------|
| P0000 | 项目初始化与工程治理基线 | DONE | PASS | 见 `docs/handoffs/P0000.md` |
| P0001 | 开源 WMS 候选工程验证与证据采集 | REVIEWED | PASS | 见 `docs/handoffs/P0001.md`；InvenTree 运行验证由 P0001.1 补充 |
| P0001.1 | WMS 核心复用验证与架构决策落地 | DONE | PASS | 见 `docs/handoffs/P0001.1.md` |
| P0003 | 技术路线决策与工程基线 | DONE | PASS | 见 `docs/handoffs/P0003.md` |
| P0002 | Hikrobot RCS Protocol & Mock | PROPOSED | NOT_APPLICABLE | 未授权（用户待补） |
| P0004 | Warehouse Minimal Vertical Slice | PROPOSED | NOT_APPLICABLE | 未授权 |

## 状态与验证术语

- 任务状态：`PROPOSED` / `TODO` / `DOING` / `BLOCKED` / `DONE` / `REVIEWED` / `REWORK`
- 验证结果：`PASS` / `FAIL` / `NOT_TESTED` / `NOT_APPLICABLE`
- `DONE` ≠ `PASS`；`DONE` 不代表已通过审核。

## 待决策事项

- FactoryFlow 自身开源许可证与商业化策略。
- MES 接口契约（待接口文档取得后）。
- 前端/PDA 正式启动范围。

## 生产就绪阻断项（来自 P0001.1 验证，P0003 已登记）

- Q7 并发「首次创建库存余额」竞态：本基线已在统一过账服务中修复（见 `docs/architecture/reliability-backlog.md`）。
- Q7 HTTP 出站投递头大小写断言失败：本基线尚未构建出站事件层，登记为阻断项与验收标准（同上）。
