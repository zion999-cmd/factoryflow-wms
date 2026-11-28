# FactoryFlow WMS

面向制造型企业的仓储及厂内物流管理平台。

> 当前阶段：工程初始化与治理基线（P0000）。技术选型尚未确定，仓库暂不包含业务实现。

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

## 技术选型

尚未确定。候选研究对象（GreaterWMS、OpenWMS、Odoo/OCA）登记于
[docs/research/wms-candidates.md](docs/research/wms-candidates.md)，均处于候选状态，未形成最终选型。

## 许可证

本仓库初始为 Private，暂不添加产品开源许可证，待商业化与开源策略正式决策
（见 `docs/decisions.md`）。
