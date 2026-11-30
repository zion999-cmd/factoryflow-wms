# Standard WMS 产品功能目录（P0005-A2，F01～F20）

> F01～F20 是**产品分类框架**，不是 20 项 STANDARD 能力（权威能力统计仍在
> `docs/domain/wms-capability-coverage.md`，75 项）。本目录只把"产品需要什么"
> 与"哪些 CAP 已有 / 哪些是候选"对齐。

| 域 | 已实现的 CAP（证据见 capability-gap.md） | 候选新增 | 产品归属 | 验收要求 |
|----|------------------------------------------|----------|----------|----------|
| **F01 主数据**<br>货主/物料/批次/序列号/UOM/包装 | `CAP-MD-003/004/005/007` IMPLEMENTED；`CAP-MD-001/006` PARTIAL | 批量维护与导入校验（C-未登记，属产品化） | Core | 主数据 CRUD + 批次/序列号校验 + UOM 不做隐式换算 |
| **F02 仓库资源**<br>仓库/库区/库位/巷道/货架/工作站 | `CAP-MD-001/002`、`CAP-RES-001` PARTIAL；`CAP-RES-003` DESIGNED | 巷道/货架层级、工作站（C-06 相关） | Core | 库位类型与可分配性、库位编码唯一性 |
| **F03 HU 与载具**<br>HUType/Carrier/PackingUnit/混装 | `CAP-HU-001/003/004/006` IMPLEMENTED；`CAP-HU-002` **PARTIAL**；`CAP-RES-004` PARTIAL；`CAP-HU-005` DESIGNED | `HUType` 主数据 + `mixing_policy`（C-01）、`PackingUnit` 装箱（C-02） | Core | 多身份同托守恒、混装策略校验、载具与 HU 分离 |
| **F04 动态位置与堆叠**<br>随机仓/堆叠/可达性/承重/重排 | `CAP-RES-005/006/007` PARTIAL | 层数/承重校验、可达性与重排任务（C-03） | Core | 过账前校验容量/层数/可达性；不可达必须受控拒绝 |
| **F05 入库**<br>通知/收货/差异/待检/拒收 | `CAP-IN-001/002/003` IMPLEMENTED；`CAP-IN-004` PARTIAL | 待检→可用转换的场景化验收 | Core | S-01/S-02/S-17 真值；差异独立成记录 |
| **F06 上架**<br>库位策略/容量/建议/确认 | `CAP-PA-001/002/003` IMPLEMENTED | 可配置库位策略引擎（C-06） | Core | 建议≠实际、确认≠过账、整托校验 |
| **F07 库存**<br>余额/流水/预占/冻结/质量/追溯 | `CAP-INV-*` 多数 IMPLEMENTED；`CAP-INV-001/008` PARTIAL、`CAP-INV-011/012` DESIGNED | 在途对账报表与 PositionMismatch 记录 | Core | 逐键流水=余额；预占/冻结/在途不重复扣减 |
| **F08 库内作业**<br>移库/整理/换装/合托/临时存储 | `CAP-MV-001/002/003` IMPLEMENTED；`CAP-IE-004/005` DESIGNED | 重排任务、在途回源编排 | Core | 守恒移动；整托内容一致；补偿不删历史 |
| **F09 出库**<br>分配/波次/拣货/暂存/复核/发运 | `CAP-OUT-001~011` IMPLEMENTED | 波次与分区拣货（C-05） | Core | S-05/S-06/S-18；只从 STAGE 扣减 |
| **F10 补货**<br>安全库存/储备位/缓存/退料 | `CAP-IE-001` DESIGNED | 补货策略与任务生成（C-04） | Core | 补货任务走同一任务/过账引擎 |
| **F11 盘点**<br>循环盘点/差异/复核/调整 | `CAP-CNT-001~007` IMPLEMENTED | — | Core | S-08/S-19；冻结归属与作用域互斥 |
| **F12 逆向**<br>客户退货/供应商退货/报损/报废 | `CAP-RET-001~006` IMPLEMENTED | — | Core | S-09/S-12/S-17；退货引用原发运，报废需授权 |
| **F13 仓储任务**<br>人工执行/优先级/接管/恢复 | `CAP-TASK-001/003/004/006/007` IMPLEMENTED；`CAP-TASK-002/005` PARTIAL | 接管升级策略 | Core | 执行中立、确认≠过账、超时不判终态 |
| **F14 标识与识别**<br>条码/二维码/RFID/标签/扫码证据 | 部分：`TaskEvidence(scan)`、`Location.barcode`、`Product.sku` | 标识体系与标签打印（C-08） | Core/Product | 扫码值可作为证据；不得作为库存事实 |
| **F15 用户与审批**<br>身份/角色/权限/关键操作审批 | 部分：`ApprovalGrant` 核验式授权、`permissions()` 声明 | 生产审批平台（C-09） | Core | 高风险能力无 grant 不可达；请求体不得自称授权 |
| **F16 人机操作**<br>Web/PDA/移动端/作业确认 | 无 | Web 管理端、PDA 作业端（C-07） | Product | 与设备/AI 共用同一能力入口；不得旁路 Core |
| **F17 运营分析**<br>库存/库位/效率/异常/报表 | 部分：`audit_event`、对账工具、`acceptance_report` | 报表与看板（C-10） | Product | 只读；不成为第二事实源 |
| **F18 集成与事件**<br>标准 API/事件/设备抽象/Adapter 契约 | 部分：Capability Manifest、RCS Mock、`docs/contracts/*` | MES/SAP/RCS 正式 Adapter | Adapter | 适配器不得决定库存真值 |
| **F19 产品运维**<br>安装/配置/升级/备份/恢复/诊断 | 部分：健康检查、迁移链、`reconcile`、`acceptance` | 安装包/升级/备份（C-11） | Product | 迁移可回滚或明确阻断；不执行 M5 |
| **F20 AI Copilot**<br>知识/查询/诊断/建议/受控调用/审计 | 部分：45 项 Capability Contract 为调用基础 | Copilot 能力域（C-12） | AI | 待 P0005-B 定义准入与安全边界 |

## 追溯约定（与 capability-gap.md 互相可查）

- 能力差距文档每行给出 **Primary F Domain（唯一）** 与 **Related F Domains**，
  本目录每域列出的 CAP 与该表的 **Primary 归属**一一对应；跨域引用只出现在 Related 列，**不重复计数**。
- 因此：`CAP-RES-004`（Carrier）只在 F03 计数，F07 仅作关联；
  `CAP-RES-005/006/007` 只在 F04 计数，F08/F13 仅作关联；
  `CAP-IE-001` 只在 F10 计数，F07/F08/F13 仅作关联；
  `CAP-MD-002` 只在 F02 计数，F04 仅作关联。

## 说明

1. 表中"已实现的 CAP"均指向 `standard-wms-capability-gap.md` 的逐项证据，不重复列出源码路径。
2. F16/F17/F19 属**产品面**，其实现不改变 Core 能力口径；F18 属 Adapter；F20 待 B 包。
3. 候选能力**不进入** 75 项 STANDARD 分母（口径要求见 P0005 §五 E2）。
