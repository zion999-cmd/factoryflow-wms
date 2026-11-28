# 架构总览（Architecture Overview）

> 状态：基线文档。技术栈未定，本文件描述目标逻辑架构与原则，不描述具体实现。

## 原则

见根目录 `README.md` 与 [boundaries.md](boundaries.md)。

## 逻辑分层

采用 Modular Monolith First，暂不拆分微服务。

- `apps/api`：WMS API 服务（业务闭环的对外接口）。
- `apps/web`：最小化前端（业务闭环与接口验证用，非早期重点）。
- `packages/domain`：领域模型与库存规则（不依赖具体厂商）。
- `packages/application`：应用服务、用例与事务编排。
- `packages/adapters`：外部系统适配器（隔离厂商协议）。
  - `hikrobot-rcs`：海康机器人 RCS-2000 适配器（规划）。
  - `mes`：MES 适配器（接口文档未取得）。
  - `erp`：ERP/SAP 适配器（规划）。
- `packages/shared`：共享基础设施（通用工具、值对象等）。
- `tests/contract`：契约测试（含外部系统双向合同测试）。
- `tests/integration`：集成测试。
- `tests/scenarios`：业务场景/端到端测试。
- `tools/rcs-mock`：RCS 模拟服务（协议验证用）。
- `infra`：部署与运行基础设施（后置）。

## 依赖方向

```text
apps (api / web)
   └── application
           ├── domain
           └── adapters (接口抽象)  ←── 具体厂商适配器实现
                  └── shared
```

核心业务（domain / application）只依赖 Adapter 抽象，不依赖厂商协议实现。

## 关键决策

技术栈、二开底座或自研 Kernel 均待决策，见 `docs/decisions.md` 与
`docs/research/wms-candidates.md`。
