# 决策记录（Decisions）

每项重要架构或产品决定必须有唯一编号。替代旧决策时标记 `SUPERSEDED`，禁止删除原始记录。

## 决策清单

### D0001 — 项目初始仓库采用 Private

- 决策编号与日期：D0001，2026-11-28
- 决策事项：FactoryFlow WMS 项目仓库初始可见性
- 备选方案：(a) Private；(b) Public
- 最终决定：Private。执行 P0000 时发现远程仓库初始为 Public，已通过仓库 Owner 的
  GitHub Token（`repo` scope）调用 API 调整为 Private（`private: true`）。
- 决策依据：P0000 §8「仓库初始保持 Private」；厂商资料、客户数据与密钥存在机密风险；
  开源许可证策略未定。
- 影响范围：远程仓库可见性与访问控制。
- 当前状态：**SUPERSEDED**（被 D0003 替代）
- 后续复审条件：—

### D0002 — 目录结构采用 P0000 逻辑目录（技术栈未定）

- 决策编号与日期：D0002，2026-11-28
- 决策事项：仓库目录结构及 `apps/`、`packages/` 的含义
- 备选方案：(a) 按 P0000 §4 建立逻辑目录；(b) 先确定技术栈再建目录
- 最终决定：按 P0000 §4 建立逻辑目录；`apps/`、`packages/` 仅为目标架构的逻辑目录，
  不代表已选定 TypeScript、Python 或其他最终技术栈。
- 决策依据：P0000 §4「仓库目录规范」。
- 影响范围：仓库目录结构。
- 当前状态：**SUPERSEDED**（被 D0005 替代：技术栈确定后改为实际工程骨架）
- 后续复审条件：—

### D0003 — 项目仓库调整为 Public

- 决策编号与日期：D0003，2026-11-28
- 决策事项：FactoryFlow WMS 项目仓库可见性调整
- 备选方案：(a) 保持 Private；(b) 调整为 Public
- 最终决定：Public。按用户最新决定（P0001 §二），将远程仓库由 Private 调整为 Public。
  调整前已审计全部 Git 历史，确认无厂商受限资料、客户机密或凭据；厂商 PDF 已移入被忽略的 `docs/vendor/`。
- 决策依据：用户最新决定 + P0001 §二「前置治理」。
- 影响范围：远程仓库可见性与访问控制；取代 D0001。
- 当前状态：ACTIVE
- 后续复审条件：若后续出现机密资料入库风险或商业化/开源策略变化，复审是否恢复 Private。

### D0004 — FactoryFlow 采用 Standard WMS Core + Business Plugins + Integration Adapters

- 决策编号与日期：D0004，2026-11-28
- 决策事项：FactoryFlow WMS 目标架构形态
- 备选方案：(a) 直接二开某底座并修改其核心；(b) Standard WMS Core + Business Plugins + Integration Adapters
- 最终决定：(b)。**Core 不依赖 MES、ERP、RCS**；业务扩展经 Plugin，外部系统经 Adapter 隔离；
  **司能只是首个参考实施项目**，不构成核心系统的业务边界。
- 决策依据：P0001.1 §二；P0000 §3.2 架构约束（Domain First / Integration First / Transaction First / Execution Neutral）。
- 影响范围：整体架构形态、目录结构语义、后续开发与复用边界。
- 当前状态：ACTIVE
- 后续复审条件：P0003 确定二开底座或自研 Kernel 后复审。

### D0005 — FactoryFlow 技术路线与工程基线

- 决策编号与日期：D0005，2026-11-28
- 决策事项：技术栈与源码复用路线
- 备选方案：(a) 二开 GreaterWMS；(b) 二开 InvenTree；(c) 自研 Core + 复用 Q7/InvenTree 设计
- 最终决定：(c)。**Standard WMS Core + Business Plugins + Integration Adapters**。
  后端 **Python 3.12 / FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic**；前端 **React + TypeScript**（本阶段不开发）；PDA 为 Web/PWA。
  首选源码复用来源 **Q7 Simple WMS**（固定 Commit `d0b1cbe76ea5dc1ba0ebb68ac444522263cd075f`）；
  领域与工程设计参考 **InvenTree**。保留所有复用代码适用的版权与 MIT 许可声明；FactoryFlow 自身许可证另行决定。
  禁止将 Q7 原仓库整体复制后更名。
- 决策依据：P0001/P0001.1 证据（Q7 追加流水/统一任务/HU/并发与幂等最贴合 FactoryFlow 原则；InvenTree 插件/设备集成/测试成熟；二者均 MIT）；
  P0003 §1。
- 影响范围：技术栈、目录结构（替代 D0002 逻辑目录为实际工程骨架）、后续开发方式与复用边界。
- 当前状态：ACTIVE
- 后续复审条件：若 Q7 上游重大变更、或商业化/开源策略变化，复审复用来源与许可证。

### D0006 — 幂等记录与库存流水分层

- 决策编号与日期：D0006，2026-11-28
- 决策事项：库存过账的业务幂等如何表达
- 备选方案：
  (a) 在 `stock_ledger` 上使用全局唯一 `external_ref`（一笔命令只能产生一条流水）；
  (b) 引入独立 `PostingCommand`（`command_ref` + `payload_hash`），`stock_ledger.command_id` 多对一关联
- 最终决定：(b)。幂等记录与库存流水分层：一个业务命令可关联多条流水；
  相同 `(command_ref, payload_hash)` 重放返回既有结果，相同 ref 不同 hash 报冲突；
  命令、流水、余额更新同一事务。
- 决策依据：标准 WMS 的一笔业务操作（如移库、批量拣货）天然产生多条流水；
  单条流水的全局唯一键无法支撑，且不得仅删除 `unique` 而不提供替代幂等机制（P0003.1 §A）。
- 影响范围：`posting_command` 表、`stock_ledger.command_id`、统一过账服务 API、测试库结构。
- 当前状态：ACTIVE
- 后续复审条件：引入跨系统分布式事务或外部事件去重需求时复审。

## 待决策（不得由执行 Agent 擅自确定）

- FactoryFlow 自身开源许可证与商业化策略。
- MES 接口契约（待接口文档取得后）。
- 前端与 PDA 的正式启动范围（P0004 及以后）。
