# FactoryFlow WMS

> 本机开发、体验与回归优先使用[统一 DEV 与 TEST](infra/local.md)。历史验收站保留原版本。正式发布前不建立 PROD。

面向制造型企业的仓储及厂内物流管理平台。

> [V1 候选安装与恢复](infra/README.md) · [工厂上线与交班](docs/help/P0008-operations.md) · [产品地图](docs/product/FactoryFlow-product-map.md) · [当前岗位矩阵](docs/product/P0008-permissions.md)
> [当前状态](docs/status.md) · [现场、CLI 与助手验收指南](docs/help/P0006-terminal.md) · [CLI 和外部代理](docs/help/ffwms.md) · [旧版部署](docs/help/P0007-acceptance.md) · [P0007 历史岗位](docs/evidence/p0007/combined/capability-paths.md)
> 已交付 Web、库存事务、生产物流、经营情报及通用集成。现场设备与客户系统须另行联调。

## 项目定位

FactoryFlow WMS 面向制造型企业，负责物料与库存状态、仓库/库区/库位、Handling Unit（HU）与载具、批次与可用性、出入库与移库、库存事务与追溯、人工与自动化物流任务，以及 ERP/MES/WCS-RCS-AGV 集成。

### 核心职责

- 物料与库存状态管理
- 仓库、库区、库位管理
- Handling Unit（HU）与载具管理
- 批次、数量及库存可用性管理
- 入库、出库、移库、退料
- 库存事务和追溯
- 人工与自动化物流任务
- ERP/MES 集成
- WCS/RCS/AGV 集成

### 非目标

- ERP 财务、采购及销售主流程
- MES 排产和生产执行
- PLC 控制
- AGV 运动规划与机器人路径调度
- 完整 WCS 功能

## 架构原则

- **Domain First**：领域模型不依赖具体 ERP/MES/AGV 厂商。
- **Integration First**：外部系统通过独立 Adapter 隔离，核心业务不依赖厂商协议字段。
- **Transaction First**：库存变化必须经过有业务依据、可追踪、可核对的库存事务。
- **Execution Neutral**：同一物流任务可由人工叉车、AGV 或其他执行设备完成。
- **Evidence First**：任何能力完成声明必须提供代码、测试与验证证据。
- **Modular Monolith First**：无真实部署与扩展需求前不拆分微服务。
- **Minimal UI**：优先业务闭环与接口验证，不以 Dashboard / 3D 可视化为早期目标。

## 仓库结构

详见 [docs/architecture/overview.md](docs/architecture/overview.md)。

## 治理

- 提案：`docs/proposals/PXXXX.md`
- 交付：`docs/handoffs/PXXXX.md`
- 状态：`docs/status.md`
- 决策：`docs/decisions.md`
- 协作规范（面向 Agent Runtime）：`AGENTS.md`

## 技术路线（D0005）

- 后端：Python 3.12 / FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic
- 前端：React + TypeScript，见 `web/`。PDA 和 Copilot Runtime 仍冻结
- 首选源码复用来源：Q7 Simple WMS（MIT，固定 commit `d0b1cbe`）；领域与工程设计参考：InvenTree（MIT）
- 工程骨架见 `backend/`；复用清单见 [docs/research/q7-reuse-manifest.md](docs/research/q7-reuse-manifest.md)；
  技术基线与契约见 [docs/architecture/technical-baseline.md](docs/architecture/technical-baseline.md)。
- 候选研究对象（GreaterWMS、OpenWMS、Odoo/OCA）登记于
  [docs/research/wms-candidates.md](docs/research/wms-candidates.md)。

## 许可证

仓库访问按项目负责人授权。D0003 记录历史安排，未授予再发行许可。FactoryFlow 自身产品开源许可证待商业化与开源策略正式决策
（见 `docs/decisions.md`）；复用第三方代码保留 MIT 声明。
