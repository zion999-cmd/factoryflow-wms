# AGENTS.md — FactoryFlow WMS 工程协作规范（面向 Agent Runtime）

本文件是所有协作 Agent（含人类与 AI Runtime）必须遵守的工程契约。规则与
`docs/proposals/P0000.md` 保持一致，冲突时以 P0000 及其后续正式 Decision 为准。

## 1. 核心原则

- **Proposal 驱动**：每一项实质性工程任务必须先有 Proposal（`docs/proposals/PXXXX.md`），
  获得明确授权后才能执行。
- **Evidence First**：任何「已完成」声明必须附带代码、测试与验证证据。禁止「应该没问题」式陈述。
- **最小闭环**：以最小可验证业务闭环为开发单位，禁止无任务依据的大规模重构与提前引入复杂 UI。
- **先验证后决策**：技术选型必须先验证（代码级审计、协议验证），再通过 Decision 正式决策。

## 2. 文档治理

- Proposal：`docs/proposals/PXXXX.md` — 任务契约，不得把待完成工作预先标记为已完成。
- Handoff：`docs/handoffs/PXXXX.md` — 每次完成任务后必须交付，含目标、实际完成、文件改动、
  验证命令与结果、未解决问题、与 Proposal 的偏差、Commit SHA、Push 情况、下一步建议。
- Status：`docs/status.md` — 当前工程事实的唯一汇总入口。
- Decision：`docs/decisions.md` — 每项重要架构/产品决定必须有唯一编号（DXXXX），
  替代旧决策时标记 `SUPERSEDED`，禁止删除原始记录。

## 2.5 成熟实现优先复用（强制）

- 每项新增功能按 **DIRECT_REUSE → ADAPT → DESIGN_REUSE → BUILD** 顺序选择实现方式；
  自研需在 Handoff 中写明为何前三者不成立。
- 必读既有复用研究：`docs/research/wms-reuse-gap-matrix.md`、`wms-reuse-decisions.md`、
  `wms-reuse-provenance.md`、`q7-reuse-manifest.md`；不得从零重做已被研究过的标准功能。
- 通用基础能力（认证、密码哈希、会话、RBAC、令牌、REST/参数校验）优先用成熟库，
  **禁止自研通用认证协议、密码学算法、权限框架或工作流引擎**。
- 复用必须符合已批准领域模型、统一 Posting Core、可信 Capability 机制与库存不变量；
  保留来源/版本/许可证/版权声明并登记到复用来源记录；不得引入第二套库存账本。
- 未经批准不得引入限制商业发行方式的许可证依赖。
- 复用研究融入实施过程，不另设独立研究阶段；每项复用须在 `wms-reuse-provenance.md`
  标注类别与依据。

## 3. 状态与验证术语

任务状态：`PROPOSED` / `TODO` / `DOING` / `BLOCKED` / `DONE` / `REVIEWED` / `REWORK`

验证结果：`PASS` / `FAIL` / `NOT_TESTED` / `NOT_APPLICABLE`

- `DONE` ≠ `PASS`；`DONE` 不代表已通过审核。

## 4. Git 协作规范

- `main` 为集成主分支；禁止对已共享 main 执行 force push。
- 每个 Commit 必须关联 Proposal，格式：`PXXXX: summary`。
- 不得提交与任务无关的临时文件。
- 执行完成必须：核对工作树 → 验证 → 更新 Handoff → 更新 Status → 记录 Decision（如有）
  → Commit → Push → 核对本地与远程 main 一致。
- 禁止重写共享历史、删除远程分支等破坏性操作。

## 5. 命名与语言

- 业务说明、Proposal、Handoff 使用中文。
- API 字段、事件名称、核心领域对象使用稳定的英文标识。
- 外部系统协议字段不得污染核心领域模型（经 Adapter 隔离）。

## 6. 库存与数据安全（强制）

- 禁止无业务事务依据地直接修改库存余额。
- 库存预占/释放/提交必须具有明确状态。
- 同一外部事件重复送达不得造成重复库存变动。
- 外部请求失败/超时/重试不得被直接推断为任务成功或失败。
- 对账差异必须可发现、可追踪、可处理。
- 关键库存事件保留关联业务编号与发生时间。
- 并发库存操作必须提供对应测试。

## 7. 外部系统集成（强制）

- WMS 内部任务编号与厂商任务编号分开管理。
- 同步请求成功 ≠ 异步业务完成。
- 回调处理必须幂等，考虑重复、乱序、延迟、丢失。
- 状态修复以对账和可验证业务事实为依据。
- 不允许用增加超时时间替代故障诊断。
- RCS/MES 外部接口字段不得污染核心领域模型。

## 8. 测试规范

按适用性提供 Unit / Integration / Contract / Scenario / Failure-Recovery 测试。
验证必须包含正常路径与关键异常路径。Mock 通过 ≠ 真实设备联调通过，必须分别记录。

## 9. 机密与许可证

- 海康 RCS 文档、MES 接口文档、工厂 CAD、现场照片、客户业务数据、密钥等严禁提交，
  统一放入被忽略的 `vendor/`、`docs/vendor/`、`site/` 等目录。
- 不提交真实 API Key/Secret/Token，使用脱敏或虚构测试数据。
- 第三方源码未审查许可证前不得复制到产品核心。
- 仓库保持 Private；开源许可证待正式决策。

## 10. 任务交接

任务执行结束后不得自动进入下一 Proposal，等待明确授权。

## 任务治理流程（自 P0005-A 起）

正式编号任务统一采用：**对话下达 → Proposal 归档（`docs/proposals/Pxxxx.md`）→ 实施 →
Handoff（`docs/handoffs/`）→ Commit/Push → 独立复审**。

- 归档只做任务记录，不改变授权范围、不重复设计、不需单独批准。
- 已交付但未归档的历史任务（如 P0005-A）允许事后补归档，仅补文件，不重新实施或验收。
