# Standard WMS 产品操作面与统一能力架构（P0005-C1 / C2 / C3 / C4）

> 2026-12-27 接续说明。下文保留原阶段设计及当时的资格统计。
> 当前实现见[多入口产品设计](P0006-terminal.md)、[运行时准入](ai-capability-eligibility.md)
> 及 [D0031–0032](../decisions.md)。模型、站点和外部客户端的实测边界见[工程证据](../evidence/p0006.5/README.md)。

> 基线 `defd393`。前置：P0005-A（能力基线）、P0005-B（Copilot 架构与准入，**AI READY = 0**）。
> 本文件是**交互行为与状态设计**，不含页面、视觉稿或代码。
> 能力状态沿用 `wms-capability-coverage.md`；契约事实沿用 `ai-capability-eligibility.md`（45 项）。

## 一、统一语义前提（所有操作面共享）

| 概念 | 含义 | 谁写 |
|------|------|------|
| 扫码 / 输入 | 现场或界面产生的事实（条码、数量、库位） | 界面层，仅作证据 |
| 业务确认 | 操作者声明"我做完了"（`confirmed`） | 任务层，**不写库存** |
| 任务完成 | 任务进入 `posted` | 过账后 |
| 库存过账 | `stock_ledger` / `stock_balance` 变更 | **只有 `post()`** |
| 单据状态 | 收货单、出库单、盘点计划等 | 业务服务状态机 |

四者**不可互相替代**：扫码成功 ≠ 确认；确认 ≠ 过账；任务完成 ≠ 单据关闭。

## 二、C1 操作能力矩阵

状态含义：**● 需要** / ○ 可选 / — 不适用；实现状态：`E` 现有契约可用、`G` 能力缺口（无契约/未实现）、`B` 被 P0005-B 安全前置阻断。

| # | 业务动作 | 能力 / 契约 | Web | PDA | 人 / 设备 / AI | 输入与现场证据 | 确认 vs 过账 | 权限 / 审批 / 范围 | 异常与恢复 | 状态 |
|---|----------|-------------|-----|-----|----------------|----------------|--------------|--------------------|------------|------|
| 1 | 到货登记 | `CAP-IN-001` / `CAP-IN-007` | ● | ● | 人 / — / — | 单据号、月台、车牌 | 仅确认到货，**不过账** | `inbound.receive`；仓库作用域 | 重复登记幂等（receipt_no） | E（AI 不适用） |
| 2 | 收货确认（含超收/短收） | `CAP-IN-002/003` / `CAP-IN-008` | ● | ● | 人 / — / — | 物料、批次、HU、数量、扫描 | 确认入收货库位**并过账**；差异独立记录 | `inbound.receive`；超收接受需 `CAP-IN-011` + grant | 单键异载荷冲突；失败整事务回滚 | E；超收接受 B |
| 3 | 上架任务执行 | `CAP-PA-001/002/003` / `CAP-PA-004/005` | ● | ● | 人 / AGV / — | 建议库位、实际库位、HU 扫描 | 确认（`confirmed`）→ 过账（`posted`）分两步 | `task.execute` / `task.post` | 确认后未过账可取消；容量/混放/整托重校验 | E |
| 4 | 库内移库 | `CAP-MV-001/002` | ● | ● | 人 / AGV / — | 源库位、目标库位、HU | 开始位移建保护；到达确认后守恒过账 | `task.*`；跨仓需 `IN_TRANSIT` 桶 | 中断保持保护；已过账只能补偿 | E |
| 5 | 补货 | `CAP-IE-001`（DESIGNED） | ● | ● | 人 / AGV / — | 水位、目标库位、数量 | 补货任务沿用上架/移库语义 | 待定义 | 待定义 | **G**（P0005-A C-04） |
| 6 | 拣货 | `CAP-OUT-002/004` | ● | ● | 人 / AGV / — | 任务行、库位、HU、实拣量 | 确认拣货 → 守恒 BIN→STAGE 过账 | `task.execute` / `task.post` | 短拣记录；重复扫描不重复过账 | E |
| 7 | 发运 | `CAP-OUT-005` | ● | ○ | 人 / — / — | 绑定、数量、承运信息 | 只从 STAGE 扣减；绑定余量校验 | `outbound.ship` | 重复发运命令幂等；已发运不可撤销 | E |
| 8 | 盘点录入与裁决 | `CAP-CNT-002/003/004` | ● | ● | 人 / — / — | 实盘量、证据、复核意见 | 实盘仅事实；审批后过账 | `count.execute/review`；调整需 `CAP-CNT-009` + grant | 冻结按归属释放；scope 互斥 | E；AI 提案 B |
| 9 | 退货收货与质检 | `CAP-RET-001/003/005` | ● | ● | 人 / — / — | 退货单、批次、数量、检验结论 | 入库为 QUARANTINE；放行为守恒身份转换 | `return.*` | 全部放行与冻结联动 | E |
| 10 | 供应商退货 / 报废 | `CAP-RET-002/004` | ● | ○ | 人 / — / — | 单据、原因、数量 | 审批与过账分离，负向流水 | `return.supplier/scrap` + grant | 无 grant 不可过账；失败无部分状态 | E；AI B |
| 11a | HU 拆并换装（领域能力） | `CAP-HU-003`（嵌套）/`CAP-HU-004`（拆并换装原语） | ● | ● | 人 / — / — | 源/目标 HU、身份、数量 | 守恒身份转换；`hu_relation` 留痕；不写负库存 | `stock.*` | 占用中拒绝（`_guard_occupancy`） | **E**（服务层已验证） |
| 11b | HU 换装**任务化** | 无正式 CAP；依赖 `CAP-HU-004` 原语 + `CAP-TASK-001` | ● | ● | 人 / 叉车 / — | 换装指令、目标 HU、证据 | 任务确认 ≠ 原语过账；任务层只编排 | `task.*` + `stock.*` | 待定义 | **G-3a**（执行流程缺口） |
| 11c | 堆叠重排任务 | `CAP-IE-004`（DESIGNED，**堆叠重排**，非换装） | ● | ● | 人 / AGV / — | 堆叠层位、可达性、数量 | 重排后仍需守恒移库过账 | `task.*` | 依赖 `CAP-RES-005/006` 可达性 | **G-3b**（设计态） |
| 11d | 装箱（PackingUnit） | P0005-A 候选 **C-02**（表已建、无服务） | ● | ● | 人 / — / — | 箱号、箱内容、称重 | 装箱不改变库存数量 | 待定义 | 待设计 | **G-3c**（候选） |
| 12 | 异常接管 | `CAP-TASK-004/005` / `CAP-TASK-008/009` | ● | ● | 人为主 / 设备上报 / — | 中断原因、接管人、证据 | 只改任务状态，**不写库存** | `task.execute` | 升级策略未实现（缺口 G-4） | E（升级策略 G） |
| 13 | 库存与 HU 追溯 | `CAP-MD-001`/`CAP-INV-014`/`CAP-HU-007` | ● | ● | 人 / — / AI（待 B1） | 物料、库位、HU、时间窗 | 只读 | `stock.read` | — | E（只读）；**AI B**（无作用域） |
| 14 | 审批与裁决 | `CAP-IN-011`/`CAP-CNT-009`/`CAP-RET-002/004`/`CAP-MV-002` | ● | — | 人 / — / — | 审批对象、范围、凭证 | 审批≠过账 | `*` + `ApprovalGrant` 绑定 | 生产审批平台缺失 | E（平台 B） |

### 2.1 矩阵暴露的接口缺口（G 系列，供后续 Proposal）

| 缺口 | 内容 | 影响 |
|------|------|------|
| G-1 | 补货策略与补货任务契约（`CAP-IE-001` DESIGNED） | 线边缓存/水位补货无法作为标准操作 |
| G-2 | 只读检索缺口 T-01～T-05（审计、预占明细、流水、单据全链路、作用域包装） | Web/PDA 追溯与 AI 查询受限 |
| G-3a | **HU 换装任务化**：原语 `CAP-HU-004` 已有，缺任务编排（指令→确认→原语过账） | 现场换托无标准任务流程 |
| G-3b | **堆叠重排任务** `CAP-IE-004`（DESIGNED）：依赖 `CAP-RES-005/006` 的可达性与层数/承重 | 随机仓取上层货需人工临时处理 |
| G-3c | **PackingUnit 装箱**（P0005-A 候选 C-02）：表已建、无服务与流程 | 客户箱级追溯缺失 |
| G-4 | 接管升级策略（超时/多级接管） | 无人化现场需人工兜底 |
| G-5 | 生产审批平台（发行/核销/撤销/跨节点） | 所有审批型操作不可投产 |
| G-6 | 可信身份与作用域（`CallContext` 无 warehouse/owner） | **所有操作面的行级范围校验**（含 Web/PDA） |

## 三、C2 Web 业务流程（只设计行为与状态）

| 流程 | 关键行为 | 状态与过账 |
|------|----------|-----------|
| 单据管理 | 建单 → 下发 → 执行 → 关闭；查看行/分配/绑定/差异 | 单据状态由服务流转；**页面不写余额** |
| 主数据/仓库配置 | 货主、物料、库区、库位、容量、混放策略 | 直接调用主数据契约（`CAP-MD-*`） |
| 任务调度 | 列表（open/exception/partially_posted）、分配、接管、取消 | 取消仅未过账；已过账走补偿 |
| 库存查询 | 按物料/库位/身份/HU/时间；可用量口径与冻结分离 | 只读；须带范围过滤（G-6 未解前仅后台使用） |
| 盘点与异常 | 建计划（含冻结）、实盘、复核、审批、过账、关闭 | 与 E 包一致；冻结按归属释放 |
| 审批与追溯 | 待办审批、证据链查看（任务执行、审计、流水） | 审批≠过账；需要平台（G-5） |
| Copilot 入口 | **只做入口与权限呈现**，实际调用走 C3 统一入口 | 当前 `READY = 0`：入口应显示"不可用/仅只读（待就绪）" |

## 四、C2 PDA 业务流程（只设计行为与状态）

| 环节 | 行为 | 关键约束 |
|------|------|----------|
| 登录与作业身份 | 绑定用户 + 设备 + 会话 | 设备身份不等于业务权限；会话由服务端签发 |
| 任务领取 | 拉取已分配任务、开始 | 状态守卫：仅 `assigned/in_progress` 可开始 |
| 扫描识别 | HU / 库位 / 物料条码 | 扫描是**证据**，不改变业务状态 |
| 数量确认 | 输入/累加实收或实拣量 | 超量按业务规则拒绝（超收走差异，超拣禁止） |
| 异常上报 | 设备故障、库位阻塞、货物破损 | 只置 `exception`，**不判丢失** |
| 重复扫描 | 同码重扫 | 幂等：同 `command_ref` 重放不重复过账 |
| 网络中断 | 本地缓存待提交命令 | 恢复后按 `command_ref` 重放；结果未知先查询 |
| 现场证据 | 扫描值、照片引用、称重 | 写入 `task_evidence`，不写库存 |

**PDA 不做的事**：不直接调用 `post()`、不修改余额、不判定任务完成（由服务端过账后置 `posted`）。

## 五、C3 统一业务入口（逻辑设计）

```text
Client (Web / PDA / Device / AI)
  → Session & Delegated Identity        （服务端签发；含 warehouse/owner 范围 —— G-6 待补）
  → Capability Discovery (permissions)  （manifest 过滤 + 界面能力开关）
  → Schema Validation                   （contract.input_schema）
  → Scope & Permission Check            （服务端；拒绝越界并审计）
  → Proposal / Approval / Execution     （按 P0005-B 分类；AI 侧 READY=0）
  → Existing Service → post()           （唯一库存写入口）
  → Evidence Verification               （读回事实核对）
  → Audit / Response
```

明确声明：**`CapabilityClient` 是进程内能力客户端，不是生产级 API Gateway。**
生产入口至少还需要：会话与代理链、仓库/货主范围注入、行级授权（G-6）、限流与配额、
版本与兼容策略。这些**均未实现**。

### 5.1 权限不因"共用底层能力"而共享

| 调用方 | 可用能力集 | 现状 |
|--------|-----------|------|
| Web 管理端 | 主数据 + 单据 + 任务调度 + 审批 | 能力存在；无 UI、无会话范围（G-6） |
| PDA | 任务执行类（收货/上架/拣货/盘点/接管） | 能力存在；无设备会话 |
| 设备/Adapter | 任务状态与确认（不含过账决策） | 仅设计；无 RCS 联调 |
| AI Copilot | 只读（待 B1）+ 提案（待 P-01） | **READY = 0** |

## 六、C4 人工作业与 AGV 执行抽象

| 事实 | 载体 | 由谁产生 |
|------|------|----------|
| 作业要求 | `WarehouseTask` / `TaskLine` | 系统（上架/移库/拣货/盘点） |
| 执行事实 | `TaskExecution`（assign/start/confirm/post/cancel） | 人、设备或系统 |
| 在途保护 | `TaskTransit`（FREE/RESERVED/IN_TRANSIT） | 位移开始时 |
| 证据 | `TaskEvidence`（scan/weight/photo/manual） | 执行者 |
| 库存事实 | `stock_ledger` / `stock_balance` | **仅 `post()`** |

### 6.1 同一任务在人工 / 设备 / 接管之间的状态流

```text
created → assigned → in_progress → confirmed → posted → closed
                     ↘ paused / exception ↗（接管后回 in_progress）
                     ↘ cancelled（未过账）    ↘ abandoned（补偿或放弃）
```

| 转移 | 触发 | 允许执行者 | 留下的证据 |
|------|------|-----------|-----------|
| assigned → in_progress | 领取/开始 | 人 / AGV | `start` 执行记录 |
| in_progress → exception | 设备故障、库位阻塞 | AGV 上报 / 人 | `reason_code` + 审计 |
| exception → in_progress | 人工接管 | 人 | `manual_override from→to` + 证据 |
| paused → in_progress | 恢复 | 人 | `retry` 记录 |
| confirmed → posted | 系统过账 | 系统 | 流水 + `post` 记录 |
| 任意未过账 → cancelled | 放弃 | 人 | 取消原因 + 需求释放 |

### 6.2 状态与转换的真实边界（C-F03 逐层核对）

**① 已定义的合法状态**（`domain/task.py::TASK_STATES`，11 个）：
`created`、`assigned`、`in_progress`、`paused`、`exception`、`confirmed`、
`partially_posted`、`posted`、`closed`、`abandoned`、`cancelled`。
数据库 CHECK 约束同表（迁移 `0012` 扩展）。

**② 标准转换表直接支持的转换**（`services/task_service.py::_TRANSITIONS`）：

```text
created → assigned → in_progress → confirmed → posted → closed
created → in_progress          （跳过分配）
confirmed → in_progress        （退回重做）
created/assigned/in_progress/confirmed → cancelled
```

该表**不含** `paused`、`exception`、`partially_posted`、`abandoned`——它们不是
`_transition()` 的目标。

**③ 由其他业务服务执行的异常/恢复/部分完成转换**（绕过 `_TRANSITIONS`，直接置状态）：

| 转换 | 入口 | 产生的状态 |
|------|------|-----------|
| 中断 → 暂停/异常 | `transfer_service.pause_task()` / `mark_exception()` | `paused` / `exception` |
| 异常/暂停 → 恢复 | `transfer_service.resume_task()` | `in_progress` |
| 接管（含 from→to 证据） | `transfer_service.takeover_task()` | `in_progress`（`exception`/`paused` 时） |
| 部分行过账 | `transfer_service.post_transfer_task()`、`outbound_service.post_pick_task()` | `partially_posted` |
| 补偿后放弃 | `transfer_service.compensate_transfer_task()` | `abandoned` |

> 事实后果：这些状态由**服务直接赋值**，不经 `_TRANSITIONS` 校验；因此
> "状态枚举存在" ≠ "转换受统一守卫保护"。这是已登记的实现边界（非本包修复项）。

**④ 仅有模型/字段、策略未实现**：
接管**升级**策略（超时/多级接管，G-4）、`LOST` 后续差异账务调整单、设备驱动与 RCS 联调。

`diagnose_stalled()` 恒不判定到达或丢失（超时只作诊断），该行为有测试（`test_s16_timeout_never_concludes_arrival_or_loss`）。

## 七、一致性约束（不得违反）

1. 任何操作面**只能**通过能力入口 → 业务服务 → `post()` 变更库存。
2. Web/PDA **不得**直接写 `StockBalance` / `StockLedger`。
3. 设备上报**只**改变任务状态与证据，不触发过账；过账由服务端在确认后执行。
4. AI **不得**绕过业务服务或伪造审批（P0005-B §4）。
5. 同一业务事实对 Web、PDA、设备、AI 的**语义一致**（同一契约、同一状态机）。


## 附：统一业务接口架构（P0005 收口，未实施）

### 一个业务入口，三种呈现

所有业务操作只有**一个**实现路径：能力契约（`capabilities/contracts.py`）→ `CapabilityClient`
（身份上下文 / 权限 / 数据范围 / 审批 / 准入闸门）→ Service → 领域事实 → 审计。
Web、PDA、AI Copilot、外部系统是**同一能力的调用方**，不得各自实现业务逻辑。

```
Web (React)  ─┐
PDA (扫码)    ─┼─→ REST /v1/capabilities/{capability_id}  ─→ CapabilityClient ─→ Service ─→ DB
AI Copilot    ─┤        （统一鉴权、统一错误码、统一审计）
External MES/RCS ┘
```

### 约束

1. **能力即 API**：REST 路由按 `capability_id` 生成，请求体 = 契约 `input_schema`，响应体 = `output_schema`。
   禁止为某个前端单独加旁路接口。
2. **身份只在边界解析**：会话/令牌 → `AuthorizationContext`（RP-01 已建立），下游不再接受自报身份。
3. **拒绝语义统一**：401 未认证 / 404 越权或不存在 / 403 范围内无此动作；文案固定，详情只入日志。
4. **审批由服务端注入**：客户端只提交 `approval_token`，`ApprovalGrant` 由服务端校验并传递。
5. **AI 同等对待**：AI 提案走只读或提案型能力；写操作必须与人相同地通过审批绑定，不允许"AI 专用"旁路。
6. **当前状态**：该 API 面**尚未实现**；`/v1/stock/balances` 与 `/v1/health` 是当前的唯二路由，
   其中库存读取已按 RP-01 做 SQL 级范围过滤。

### 与 AI 的关系

- **可发现性**：能力清单 + 契约 schema 即 AI 的 tool 目录来源（`docs/contracts/capability-manifest.json`）。
- **可执行性**：`docs/product/ai-capability-eligibility.md` 定义的 eligibility 必须在实现时同步维护，
  不得先上线后补安全标注。

## 已交付：Web 产品面（P0006.1）

| 面 | 状态 | 说明 |
|---|---|---|
| Web 管理端 | **已交付（P0006.1）** | React SPA，由 FastAPI 在 `/app` 提供；登录、作用域、工作台、主数据、审批、系统管理 |
| 统一能力入口 | 已交付 | `POST /v1/capabilities/{id}`；Web/PDA/Copilot 共用 |
| 命令结果查询 | 已交付 | `GET /v1/commands/{ref}`，网络中断后先查询再决定重试 |
| 审批平台 | 已交付 | `/v1/approvals*`（申请/列表/详情/决定/撤销），职责分离与作用域校验 |
| 身份自助 | 已交付 | `GET /v1/auth/me`、改密、退出 |
| PDA 现场作业 | 未交付（P0006.4） | 复用同一能力入口与上下文契约 |
| AI Copilot 运行时 | 未交付（P0006.5） | 本阶段仅交付上下文契约与"未启用"交互 |

> 历史口径说明：P0005 阶段文档中"Web/REST 未建设"指**当时**状态，保留原文不改写；
> 当前事实以本节为准。
