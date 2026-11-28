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
- 当前状态：ACTIVE
- 后续复审条件：若选定现有 WMS 二开，可通过正式 Decision 调整目录结构。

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
- 影响范围：整体架构形态、目录结构语义、后续开发与复用边界（见 `docs/architecture/overview.md`、`docs/architecture/boundaries.md`）。
- 当前状态：ACTIVE
- 后续复审条件：P0003 确定二开底座或自研 Kernel 后复审。

## 待决策（不得由执行 Agent 擅自确定）

- 技术栈：语言与运行时版本、依赖管理器与锁文件、格式化与静态检查、数据库与迁移、
  自动化测试框架、CI 验证命令、版本升级策略。
- WMS 路线：二开 Q7 Simple WMS / 二开 InvenTree / 自研 Kernel（P0003，等待 ChatGPT 审核 P0001/P0001.1 证据）。
- 开源许可证与商业化策略（注意 GreaterWMS 前端 `app/` 为 AGPL-3.0）。
