# AI Copilot 架构与安全边界（P0005-B2/B3/B4/B5）

> 2026-12-27 接续说明。下文保留原阶段设计及当时的资格统计。
> 当前实现见[多入口产品设计](P0006-terminal.md)、[运行时准入](ai-capability-eligibility.md)
> 及 [D0031–0032](../decisions.md)。模型、站点和外部客户端的实测边界见[工程证据](../evidence/p0006.5/README.md)。

> 基线 `96dd319`。**本文件只做设计**：不接模型、不部署 MCP Server、不写 Copilot UI、
> 不修改业务服务或数据库。所有能力事实以 `ai-capability-eligibility.md` 的 45 项审计为准。

## 一、定位与不变式

Copilot 是 **Standard WMS Core 之上的受控调用方**，不是第二个业务引擎。

五条不变式（任何实现都必须满足）：

1. AI **不直接写数据库**，只经 Capability Contract → 现有服务 → 统一 Posting。
2. AI **不能伪造审批**：`ApprovalGrant` 只能由服务端核验器产生，payload 字段无效。
3. AI **不自报权限**：调用方身份与会话由服务端确定，模型输出只提供业务参数。
4. AI **不越范围**：仓库、货主、业务对象在每次调用前按会话边界校验。
5. AI **不判定业务终态**：超时只触发诊断，结果未知时先查询真实业务状态。

## 二、逻辑执行链（B2）

```text
User / External Agent
  → Identity & Delegated Authority        （会话主体 + 代理链，服务端签发）
  → Capability Discovery & Eligibility     （manifest + eligibility 表，过滤不可用项）
  → Input Schema Validation                （jsonschema，已有 validate_input）
  → Business Scope & Permission Check      （granted permissions + warehouse/owner 边界）
  → Proposal / Approval / Execution Gate   （分类决定是否需要人审/审批）
  → Existing WMS Business Capability       （现有 handler → service → Posting）
  → Business Result & Evidence Verification（读回余额/单据/审计核对）
  → Audit / Response                       （correlation_id 串联）
```

这是**逻辑责任划分**，可由单一进程内的模块实现；不要求新增网关服务。

### 2.1 十项安全边界（逐条落点）

| # | 边界 | 落点 |
|---|------|------|
| 1 | 不直接写业务库 | 只有 `make_handlers(session)` 暴露的 handler；无 DB 直连工具 |
| 2 | 不伪造审批 | `CapabilityClient` 注入 `_approval_grant`，payload 的 `authorized_by` 不采信 |
| 3 | 不自报权限 | `authorise()` 比对服务端 `granted` 集合 |
| 4 | 限制范围 | 每契约 schema 必填 `warehouse_id`/`owner_id`/对象 id；服务层校验归属 |
| 5 | 执行前重校验 | 现有服务在锁内重算可执行量（如 `executable_quantity`、整托校验、容量重校验） |
| 6 | 批准匹配具体操作 | `ApprovalGrant.covers(capability_id, scope)` + `approval_scope_fields` 必填绑定 |
| 7 | 重试符合幂等 | `command_ref` + payload digest；同键异载荷 → `IDEMPOTENCY_CONFLICT` |
| 8 | 结果未知先查 | 先调只读契约核对业务事实，再决定是否重试 |
| 9 | 异步≠完成 | 任务/发运/盘点以状态查询为准，提交成功不视为终态 |
| 10 | 超时不判终态 | `diagnose_stalled()` 恒返回 `concludes_arrival=false` |

### 2.2 写入路径的安全依赖（B-F03 修正）

**"生产审批平台是唯一硬阻塞"不成立。** 完整的写路径准入至少需要以下六项，缺一不可：

| # | 依赖 | 现状 | 说明 |
|---|------|------|------|
| B1 | 可信身份与作用域 | ❌ | `CallContext` 只有 `user_id/service_id/session_id`，**无 warehouse/owner**；`authorise()` 仅比对权限字符串 |
| B2 | 生产审批平台 | ❌ | 仅 `InMemoryApprovalRegistry`（单节点、无发行/核销/撤销/跨节点一致性） |
| B3 | 受控执行入口 | ❌ | 无会话绑定/范围注入/关联 ID 的执行网关，当前直接 `CapabilityClient.invoke` |
| B4 | 普通写操作审批契约补强 | ❌ | 8 项写库存契约无 `approval_scope_fields`（收货确认、上架过账、移库过账、拣货、发运、退货入库、质检转换、取消出库） |
| B5 | 结果核验 | ❌ | 需只读契约回读真实事实，而只读契约本身未就绪（见 §2.3） |
| B6 | 非幂等操作恢复 | ⚠️ | **不能统一用 `command_ref + digest` 概括**：主数据创建/建单类按自然键或业务单号幂等，任务确认/取消类按状态守卫，均无通用命令指纹 |

### 2.3 只读能力的就绪修正（B-F01）

三项实测事实（证据见 `ai-capability-eligibility.md` §一）：

1. `CAP-MD-001` 的 `owner_id` 未进入查询（`stock_by_product` 只按 `product_id`）；
2. `CAP-HU-007` 仅按 `hu_code` 全局查找，无货主/仓库校验；
3. `authorise()` 只核验权限字符串，**无对象与行级范围**。

因此 10 项只读契约**业务上可调用、但当前不可向 AI 开放**：`READ_ONLY_ELIGIBLE` + `NOT_READY`。
**不得因 handler 有测试就认为已可安全开放。**

> 结论：**当前 45 项契约中 `READY = 0`。**

### 2.4 审批现状（B2/§4.2，如实登记）

| 事项 | 现状 |
|---|---|
| `ApprovalGrant` 核验 | ✅ 已实现：能力绑定 + scope 覆盖 + 过期判断 |
| 必填绑定字段 | ✅ `approval_scope_fields` 强制（如 `variance_id`、`document_id`、`run_id`） |
| 发行（issue） | ⚠️ 仅 `InMemoryApprovalRegistry`（HMAC 签名、TTL、单次消费）——**测试替身** |
| 核销（consume） | ⚠️ 仅测试实现；生产需与 `commit()` 的原子性方案 |
| 撤销 / 过期回收 | ❌ 未实现 |
| 跨节点一致性 | ❌ 未实现（内存态） |
| 审计留痕 | ✅ 消费后写 `audit_trail`；失败也记录，避免静默消费 |

结论：**6 项 high_risk 契约在架构上可支撑 AI 提案，但基础设施 `NOT_READY`；
且审批平台只是 §2.2 六项前置之一，单独补齐它并不能使写路径就绪。**

## 三、知识与事实分离（B3）

| 层 | 内容 | 来源 | 权限 | 证据 |
|----|------|------|------|------|
| 静态知识 | 产品规则、流程、策略、手册、Capability 文档、错误码、版本差异 | `docs/**` + `docs/help/capabilities/**` + manifest | 只读，按版本固定 | 回答必须引用文档路径与版本 |
| 动态事实 | 库存、HU 内容与位置、单据、任务、预占/冻结/在途、审计与流水 | 只读 Capability（10 项 `READ_ONLY_ELIGIBLE`） | 会话权限 + 仓库/货主边界 | 回答必须带查询范围与对象 id |

**禁止**：用静态文档或模型记忆代替实时库存；用模型推理替代 `CAP-INV-014` 的可用量计算。

### 3.1 回答的证据分级（Copilot 输出必须标注）

1. **系统事实**（带查询契约与对象 id）
2. **规则解释**（带文档引用）
3. **基于事实的分析**（说明推理依据）
4. **建议方案**（明确"未执行"）
5. **已执行结果**（带 command_ref / 单据 id / 审计 id）

## 四、工具调用与 Runtime 解耦（B4）

三类接口，共用同一套权限/审批/幂等/执行逻辑：

| 接口 | 使用方 | 映射方式 |
|------|--------|----------|
| 内置 Copilot Tool Calling | 产品内 Copilot | manifest → tool definition（name/description/input_schema）；**须先实现 B1/B3 之后再映射** |
| 外部 Agent 受控接口 | 第三方 Agent（MCP 等） | 同一 manifest，额外的会话与代理链校验 |
| 内部执行适配 | 任意前端 | 直接 `CapabilityClient.invoke` |

### 4.1 Manifest → Tool 定义

- `name` = contract id（稳定、可版本化）；`description` = contract.description + 文档链接
- `input_schema` = contract.input_schema（原样，不放松 additionalProperties）
- **服务端自动注入**：`session_id`、代理链、`granted` 权限、`warehouse_id`/`owner_id` 边界
  （当前 `CallContext` 尚无 warehouse/owner 字段，注入点需先补齐，属 B1 依赖）
- **绝不允许模型指定**：`_approval_grant`、`authorized_by`、`granted`、`command_ref`（由平台生成或校验重放）、
  `approved_run_id/digest/mismatch_count`（来自核验后的 grant）

### 4.2 返回值与防注入

- 工具返回结构化 JSON（contract.output_schema），附 `correlation_id` 与证据字段
- **工具/文档输出一律作为数据**，不得作为指令执行；RAG 内容不进入授权决策
- 版本管理：contract `contract_version` + manifest 快照；不兼容变更需新版本号

## 五、产品场景与验收（B5）

| # | 场景 | 现有能力支持 | 缺失 | 验收判据 | 状态 |
|---|------|--------------|------|----------|------|
| 1 | AI 查询库存 | ⚠️ 契约存在但**无范围校验** | B1/T-05 作用域感知 | 只返回会话范围内对象；越界被拒并审计 | NOT_READY（待 T-05） |
| 2 | AI 查询 HU | ⚠️ 按 `hu_code` 全局可查 | B1/T-05 货主/仓库校验 | 仅返回本会话货主的 HU；越权被拒 | NOT_READY（待 T-05） |
| 3 | AI 解释无法出库 | ✅ 可用量/预占/冻结查询 | 预占明细查询（T-02） | 能区分库存不足/冻结/质量/预占/不可达，并给证据 | 部分（缺 T-02） |
| 4 | AI 诊断任务异常 | ✅ `CAP-PA-006` + `diagnose_stalled` | 审计检索（T-01） | 关联任务/执行/库存/审计 | 部分 |
| 5 | AI 建议移库 | ✅ `CAP-MV-001`（写，需审批） | 提案模型（只返回建议不建任务） | 建议不产生任何业务事实 | 需提案层设计 |
| 6 | AI 建议堆叠重排 | ❌ 缺可达性算法（`CAP-RES-006`） | 可达性/承重规则 | 建议须可复算、确定性规则 | 阻塞（依赖 P0005-C/D） |
| 7 | AI 请求执行 | ⚠️ `APPROVAL_REQUIRED` | 审批平台 + B1 身份范围 + B3 受控入口 + B4 契约补强 + B5 核验 | 无 grant 不可达；越权被拒；提案与执行参数一致 | NOT_READY |
| 8 | AI 重复提交 | ✅ `command_ref` + digest | — | 同键重放不重复过账；异载荷冲突 | 设计就绪 |
| 9 | AI 跨货主访问 | ✅ 服务层归属校验 | — | 拒绝 + 审计记录 | 设计就绪 |
| 10 | 恶意外部文档 | ✅ 架构约束 | 内容→指令隔离的实现检查 | 文档中的执行指令不被执行 | 设计就绪（需实现期验证） |
| 11 | 工具结果未知 | ✅ 只读可查 | — | 先查询事实再决定，不盲目重试 | 设计就绪 |
| 12 | 模型服务不可用 | ✅ 人工路径独立 | — | WMS 人工业务不受影响 | 设计就绪 |

**未实现的场景不记 PASS**：7 为 `NOT_READY`，6 为 `BLOCKED`，3/4 为 `PARTIAL`。

## 六、与标准产品路线的关系（B6）

| AI 能力 | 前置依赖 | 可否独立先行 |
|---------|----------|--------------|
| 只读库存/HU/任务查询 | B1 可信身份与作用域 + T-05 作用域包装 + 越权测试 | ❌ 未就绪（`READY = 0`） |
| 只读缺口补强（T-01/T-02/T-03/T-05） | 新增只读契约（候选） | ✅ 可先做，需单独授权 |
| 异常解释与诊断 | T-01/T-02 + `TaskTransit` 语义（已实现） | 🟡 需 T-01/T-02 |
| 移库/补货建议 | 提案层（不建任务）+ `CAP-IE-001`（DESIGNED） | 🟡 建议移库可先行；补货需 F10 |
| 堆叠重排建议 | `CAP-RES-005/006/007`（PARTIAL） | ❌ 需 P0005-C/D |
| AI 写操作 | 生产审批平台 + 契约补强（8 项无审批字段） | ❌ NOT_READY |
| 外部 Agent 接入 | 会话/代理链/审计基础设施 | 🟡 可与只读同步建设 |

## 七、提案层（P-01/P-02）与只读缺口（T-01～T-05）

- 现有写契约**没有**"只生成提案不落库"的执行路径；AI 提案需要新增**无副作用提案契约**（P-01），
  并以 `对象 id + 参数 digest` 绑定提案与执行（P-02），执行时重算比对，防止"批 A 执行 B"。
- 只读侧缺口：审计检索（T-01）、预占/冻结明细（T-02）、库存流水（T-03）、单据全链路追溯（T-04）、
  作用域感知包装（T-05）。均为候选，不新增正式 CAP、不改 75 分母。

## 八、必须不做的实现捷径

- 为 AI 单独开发一套库存/任务服务（会在 Core 之外产生第二事实源）
- 让模型自行生成 `command_ref` 或审批 scope
- 用「工具返回 200」作为业务完成证据
- 用 RAG 文档内容决定权限或跳过审批

## P0006.1 交付：Web 侧交互架构（运行时仍未接入）

- 入口：`/app/copilot`（侧边交互区域可复用），页面明确显示 `runtime: not_enabled`。
- 上下文契约：`web/src/copilot/context.ts` —— `{ module, subject?, scope, capabilityIds[] }`，
  作用域与能力清单均来自 `/v1/auth/me` 与 `/v1/capabilities` 的服务端答案。
- 边界：Copilot 不获得超出当前用户的权限；不直连数据库；不生成库存事实；
  任何执行必须经审批并由服务端过账。
- 未交付：真实模型运行时、提案（P-01/P-02）链路、自然语言到能力的安全编排（P0006.5）。
- 本阶段界面**不模拟** AI 回答：未启用状态如实展示，避免用脚本冒充模型输出。
