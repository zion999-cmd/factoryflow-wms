# Standard WMS 产品总体蓝图（P0005-C5）

> 基线 `defd393`。整合三份已批准设计：P0005-A（产品功能与能力基线）、
> P0005-B（Copilot 架构与安全边界，**AI READY = 0**）、P0005-C（操作面与统一入口）。
> 权威统计仍以 `docs/domain/wms-capability-coverage.md` 与
> `docs/product/ai-capability-eligibility.md` 为准，本文件不另立数字。

## 一、逻辑分层（产品责任划分，非微服务要求）

```text
┌──────────────────────────────────────────────────────────────┐
│ Product Interaction Layer                                    │
│ Web 管理端 · PDA/RF · 设备接入 · AI Copilot · 外部 Agent       │
└───────────────────────┬──────────────────────────────────────┘
                        │ 只经统一能力入口（P0005-C §5）
┌───────────────────────▼──────────────────────────────────────┐
│ Capability & Governance Layer                                │
│ Registry · Schema · Permission · Approval · Idempotency       │
│ Evidence · Audit · Version                                    │
└───────────────────────┬──────────────────────────────────────┘
┌───────────────────────▼──────────────────────────────────────┐
│ Standard WMS Core                                            │
│ 主数据 · 仓库资源 · HU · 库存身份/余额/流水 · 单据 · 任务      │
│ 预占 · 冻结 · 在途保护 · 生命周期 · 对账                      │
└──────────┬────────────────────────────┬──────────────────────┘
           ▼                            ▼
   Business Plugins             Integration Adapters
   行业/客户编排（未实现）         MES/SAP/RCS（仅 Mock）
```

五层是**产品责任**：可以部署在同一进程内，也可以按需拆分；拆分不改变语义。

## 二、已交付 vs 规划中（按层）

| 层 | 已交付 | 规划中 / 缺口 |
|----|--------|---------------|
| Core | 库存身份/余额/流水、出入库/移库/盘点/逆向单据、HU、任务、预占、冻结、在途、审计、对账工具 | 堆叠/承重/可达（C-03）、HUType 混装（C-01）、Carrier/IBC（C-02/缺口）、补货（C-04）、跨仓到达（A-F7） |
| Capability & Governance | 45 项契约、schema 校验、权限串校验、`ApprovalGrant` 核验、幂等、审计、manifest | **可信身份与作用域（G-6）**、生产审批平台（G-5）、行级授权、版本策略、限流 |
| Interaction | —（本包仅设计） | Web 管理端、PDA 作业端、设备接入（C-07） |
| Core（标准策略，**未实现，属 Core 缺口**） | 补货与波次本身尚缺 | **标准补货策略**（水位/安全库存/储备位/缓存，F10，候选 C-04）、**标准波次与分区拣货**（F09，候选 C-05）、通用库位策略引擎（F06，C-06）、`CAP-IE-001` DESIGNED |
| Plugins | — | **行业工单触发**（如 MES 工单节拍补料）、客户特殊流程、行业仓储策略编排；**不得把标准补货/波次作为 Plugin 的前置** |
| Adapters | RCS **Mock**（83 项契约测试） | MES/SAP/RCS **协议集成**（数据映射、签名、联调）、HMAC 验签（RC-12c NOT_IMPLEMENTED） |
| AI | — | 只读 Copilot（依赖 G-6 + T-01～T-05）、提案层 P-01/P-02、写路径（依赖审批平台） |

## 三、五项独立运行证明（设计约束，均可由现状核对）

| 主张 | 依据 | 结论 |
|------|------|------|
| **无 MES/SAP/RCS 可独立运行** | 全部业务能力经 `post()` 与本地服务完成；RCS 仅 `tools/rcs-mock`；`docs/architecture/boundaries.md` 明确 Adapter 不拥有库存事实 | ✅ 成立（已有测试证明，不依赖外部系统） |
| **无 AI Runtime 仍可完成人工仓储业务** | 业务链路无 AI 依赖；527 项 backend 测试与 15/19 场景均在无 AI 条件下通过 | ✅ 成立 |
| **Web/PDA 不直接写 `StockBalance`** | 设计约束：界面只调能力入口；库存变更唯一入口为 `domain/posting.py::post()` | ✅ 设计成立（实现时须校验；当前无 UI 代码） |
| **AI 不直接写库或绕过业务服务** | P0005-B §2：AI 只经能力入口；`_approval_grant` 由服务端注入；`authorised_by` 不被采信 | ✅ 设计成立；**当前 `READY = 0`**（G-6 未解） |
| **Adapter 不拥有库存事实** | Adapter 只做协议/映射/执行通道；不建独立账本（D0004） | ✅ 成立（RCS Mock 已验证协议层） |

## 四、跨操作面统一语义（不可分裂）

| 事实 | 唯一来源 | 各操作面如何得到 |
|------|----------|------------------|
| 库存余额/流水 | `stock_balance` / `stock_ledger`（`post()` 唯一写入） | 只读契约查询 |
| 任务状态 | `warehouse_task` / `task_line` | 任务契约 + 执行记录 |
| 在途保护 | `task_transit`（`quantity_source` 三态） | 通过可用量计算反映 |
| 冻结 | `stock_hold` + `stock_hold_allocation` | 可用量与任务校验反映 |
| 审批 | `ApprovalGrant`（服务端核验，非请求体） | 能力入口注入 |
| 证据 | `task_evidence` / `audit_event` | 查询与追溯 |

## 五、产品路线与前置依赖（供 P0005-D 排序）

| 顺序 | 工作 | 前置 | 主要缺口 |
|------|------|------|----------|
| 1 | 可信身份与作用域（G-6） | 无 | 会话模型、`CallContext` 扩展、行级授权、越权测试 |
| 2 | 只读检索补强（T-01～T-05） | G-6 | 审计/预占/流水/单据追溯只读契约 |
| 3 | Web 管理端（只读 + 单据/任务操作） | G-6、T-* | UI 实现 |
| 4 | PDA 作业端（收货/上架/拣货/盘点/接管） | G-6、任务契约 | 设备会话、离线重放 |
| 5 | 生产审批平台（G-5） | G-6 | 发行/核销/撤销/跨节点 |
| 6 | 标准业务缺口（C-01 HUType、C-03 堆叠、C-04 补货、跨仓到达） | — | 见 P0005-A 候选 |
| 7 | AI 只读 Copilot | 1 + 2 | `READY` 从 0 提升 |
| 8 | AI 提案层（P-01/P-02） | 1 + 2 | 无副作用提案契约 |
| 9 | AI 写路径 | 5 + 契约补强（10 项） | 审批绑定 + 平台 |
| 10 | Plugin / Adapter（MES/SAP/RCS 正式） | Core 稳定 | 协议、签名、联调 |

## 五之二、能力归属三分（C-F02）

| 类别 | 内容 | 归属 | 依赖方向 |
|------|------|------|----------|
| 标准补货策略 | 水位、安全库存、储备位补货、线边缓存补货 | **Standard WMS Core**（F10，候选 C-04） | 只依赖 Core（库存/移库/任务） |
| 标准波次与分区拣货 | 波次合并、分区/路径、拣货批次 | **Standard WMS Core**（F09，候选 C-05） | 只依赖 Core（出库/任务） |
| 通用仓储策略 | 上架/拣选库位策略、容量与混放策略 | **Standard WMS Core**（F06，候选 C-06） | 只依赖 Core（资源/库存） |
| 行业工单触发 | MES 工单节拍驱动补料、客户专属规则 | **Business Plugins** | 依赖 Core 的标准能力，**不反向依赖** |
| 客户特殊流程 | 客户自有审批链、专属单据字段 | **Business Plugins** | 同上 |
| 协议集成 | MES/SAP/RCS 的接口、映射、签名、设备通道 | **Integration Adapters** | 依赖 Core 契约，**不拥有库存事实** |

**硬约束**：Core 的补货/波次/策略**不得**声明"需要 MES 工单"或"需要 Plugin 提供策略"；
插件只能**调用** Core 的标准能力，不能成为其运行前提。
（与 P0005-A 的 F09/F10 及候选 C-04/C-05 口径一致。）

## 六、边界声明（与 D0004 一致）

- 不建立第二套库存账本、预占或冻结引擎。
- Core 不知道 MES 工单、RCS 协议或 AI 模型；这些属 Plugin/Adapter/AI 层。
- 执行者中立：人、叉车、AGV 只是不同执行者，任务模型不分支。
- 产品交互层（Web/PDA）不承载业务规则；规则在 Core 服务中。

## 七、与既有文档的关系

| 主题 | 权威文档 |
|------|----------|
| 能力状态与统计 | `docs/domain/wms-capability-coverage.md` |
| 产品功能域 F01～F20 与差距 | `docs/product/standard-wms-feature-catalog.md`、`standard-wms-capability-gap.md` |
| AI 准入与就绪 | `docs/product/ai-capability-eligibility.md` |
| AI 架构与安全 | `docs/product/ai-copilot-architecture.md` |
| 操作面与统一入口 | `docs/product/standard-wms-execution-surfaces.md` |
| 领域模型/生命周期 | `docs/domain/wms-domain-model.md`、`wms-lifecycles.md` |
| 架构边界 | `docs/architecture/boundaries.md` |


## 附：当前实现基线（RP-01 结案后，P0005 收口）

| 维度 | 事实 |
|---|---|
| 领域功能 | STANDARD 能力 **49/75（65.3%）**；17 PARTIAL、9 DESIGNED（分母与状态见权威覆盖矩阵） |
| 生命周期 | 收货→上架→存储→移库→拣货→发运、盘点、退货、逆向单据均已闭环；跨仓到达接收、补货、波次、重排未见实现 |
| 契约 | 45 项可执行契约，45/45 正式准入，与注册表一致 |
| 可信执行 | 身份上下文、数据范围、行级授权、高风险审批绑定、准入闸门、审计已建立（RP-01） |
| 标准 REST API | 未建设（仅 `/v1/health`、`/v1/stock/balances`） |
| 产品操作面 | Web / PDA / AI Copilot 运行时均未建设；统一业务接口架构已定义 |
| 生产身份与审批平台 | 未建设（进程内 Verifier/Registry） |
| 发行形态 | 未建设（安装、备份恢复、诊断、OS 支持未裁决） |

**结论**：FactoryFlow WMS 目前是**可信的仓储核心后端**，不是可交付销售的产品；
F01–F20 的产品蓝图与阶段划分不变，执行顺序见路线图 §零。

## P0006.1 实施结果（产品交互层起点）

- 已交付：Web 管理端骨架与首批真实功能（运营工作台、主数据、系统管理、审批中心、
  报废闭环、Copilot 交互架构）。
- 未交付：Warehouse Designer、完整业务操作页、PDA、Copilot 运行时。
- 技术形态：React SPA（`/app`）+ 既有 FastAPI Capability 入口；静态资源同进程提供。
- 页面与契约映射见 `docs/product/p0006.1-page-capability-map.md`；
  架构见 `docs/architecture/web-product-layer.md`；决策见 D0015 / D0016。
