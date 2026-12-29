# 业务能力覆盖与验收矩阵（Business Capability Coverage Matrix）

> 状态：P0004 交付物，**R06 重置口径**。所有状态反映当前真实实现，不因设计完成而提升。
>
> **三条强制规则**（P0004 §6.2）：
> 1. 不得用 pytest 通过数量推导业务完成百分比。
> 2. 不得用函数覆盖率代替业务场景覆盖率。
> 3. 状态为 `DESIGNED` / `NOT_IMPLEMENTED` 的能力，即使其"原语"有测试，也不得标记 PASS。

## 0. 口径定义（消除历史 74/43/68 矛盾）

此前文档出现过 74 / 43 / 68 三个数字，原因是**统计边界不同且未声明**。现固定如下：

### 0.1 能力范围（Scope）——每一行必须且只能属于一个

| Scope | 含义 | 是否计入「标准 WMS 业务完成度」 |
|-------|------|--------------------------------|
| `BASELINE` | 工程基座（过账/幂等/并发/审计/可观测/健康/配置/协议 Mock） | ❌ 不计入 |
| `STANDARD` | 标准仓储业务（主数据、资源、HU、库存语义、出入库、盘点、逆向、任务、审计业务面） | ✅ **计入** |
| `PLUGIN` | Business Plugin 契约与行业编排 | ❌ 不计入（非 Core） |
| `ADAPTER` | Integration Adapter 契约与协议 | ❌ 不计入（非 Core） |

### 0.2 实现状态（Status）——四态，互斥

`IMPLEMENTED` / `PARTIAL` / `DESIGNED` / `NOT_IMPLEMENTED`

### 0.3 三个覆盖度必须分开报

| 指标 | 公式 | 含义 |
|------|------|------|
| **设计覆盖率** | `(IMPLEMENTED+PARTIAL+DESIGNED) / 总数` | 是否"想清楚了" |
| **实现覆盖率** | `IMPLEMENTED / 总数` | 代码是否已落地 |
| **场景验收率** | `已通过场景 / 总场景` | 端到端业务是否可重放 |

### 0.5 可执行 Capability Contract 数量（与业务能力分开统计）

契约是"可以被调用的一次操作"，能力是"一类业务功能"。二者不是同一单位，
不得互相换算，也不得用契约数量抬高业务覆盖率。

**当前可执行契约：222 个**（P0009 受控报表 6 个，P0008 值守 5 个，P0008 产品知识 3 个，P0008 助手模型 4 个，P0008 期初切换 3 个，P0008 补货 2 个，P0008 波次接续 1 个，P0008 增值 4 个，P0008 组拆套 2 个，P0008 越库 3 个，P0008 策略独立写入新增 2 个，标准化集成 4 个，岗位预警 4 个，经营情报新增 21 个，执行人查询 1 个，作业打印 2 个，逆向执行新增 4 个，P0007 盘点闭环 4 个：`CAP-CNT-012` 盲盘工作台、`CAP-CNT-013` 进度与准确率、`CAP-CNT-014` 分派、`CAP-CNT-015` 认领；P0007 库存保护查询 1 个，P0007 库存异常 4 个，P0007 生产需求及审批 12 个，P0007 到货预约 2 个，P0007 短收 2 个，P0007 退拣 2 个，P0007 装卸复核 1 个，P0007 余量处置 2 个，P0007 出库履约 2 个，P0007 单据审批 8 个，P0007 基础配置专项新增 9 个 `CAP-CFG-*` 契约，独立计数；
P0006.3 新增 17 个 `CAP-WEB-*` 控制台契约；P0005.5 检查点 A/B 新增 7 个：`CAP-IE-002`、`CAP-IE-003` 等，见 §八；
P0006.1 新增 `CAP-RPT-001`；**P0006.2 新增 Designer 产品契约 8 个 `CAP-DSN-001..008`**
——Designer 是实施工具，其契约**独立计数**，不并入 75 项标准业务能力分母）
（`make capabilities` 输出，另见 `docs/contracts/capability-manifest.json`）。
| 控制台：Inbound document console | `CAP-WEB-001` | CAP-WEB-001（P0006.3 控制台面） |
| 控制台：Outbound document console | `CAP-WEB-002` | CAP-WEB-002（P0006.3 控制台面） |
| 控制台：Stock workbench | `CAP-WEB-003` | CAP-WEB-003（P0006.3 控制台面） |
| 控制台：Task centre | `CAP-WEB-004` | CAP-WEB-004（P0006.3 控制台面） |
| 控制台：Counting console | `CAP-WEB-005` | CAP-WEB-005（P0006.3 控制台面） |
| 控制台：Returns console | `CAP-WEB-006` | CAP-WEB-006（P0006.3 控制台面） |
| 控制台：Movement and transfer console | `CAP-WEB-007` | CAP-WEB-007（P0006.3 控制台面） |
| 控制台：Business object picker | `CAP-WEB-008` | CAP-WEB-008（P0006.3 控制台面） |
| 控制台：Operational reports | `CAP-WEB-009` | CAP-WEB-009（P0006.3 控制台面） |
| 控制台：Create shipment from staged bindings | `CAP-WEB-010` | CAP-WEB-010（P0006.3 控制台面） |
| 控制台：结束本批收货或正常关闭 | `CAP-WEB-011` | CAP-WEB-011（P0006.3 控制台面） |
| 控制台：Close a shipped outbound order | `CAP-WEB-012` | CAP-WEB-012（P0006.3 控制台面） |
| 控制台：Dispatch an inbound order | `CAP-WEB-013` | CAP-WEB-013（P0006.3 控制台面） |
| 控制台：Create a pick task from reserved allocations | `CAP-WEB-014` | CAP-WEB-014（P0006.3 控制台面） |
| 控制台：Create a transfer order (internal move or cross-warehouse) | `CAP-WEB-015` | CAP-WEB-015（P0006.3 控制台面） |
| 控制台：Handling-unit lifecycle | `CAP-WEB-016` | CAP-WEB-016（P0006.3 控制台面） |
| 控制台：Create a receiving dock or staging position | `CAP-WEB-017` | CAP-WEB-017（P0006.3 控制台面） |
| 基础配置：定义查询（只读） | `CAP-CFG-001` | CAP-CFG-001（P0007 基础配置面） |
| 基础配置：定义维护 | `CAP-CFG-002` | CAP-CFG-002（P0007 基础配置面） |
| 基础配置：主数据查询（只读） | `CAP-CFG-003` | CAP-CFG-003（P0007 基础配置面） |
| 基础配置：配置影响预览（只读） | `CAP-CFG-004` | CAP-CFG-004（P0007 基础配置面） |
| 基础配置：初始化模板与检查（只读） | `CAP-CFG-005` | CAP-CFG-005（P0007 基础配置面） |
| 基础配置：应用初始化模板 | `CAP-CFG-006` | CAP-CFG-006（P0007 基础配置面） |
| 基础配置：业务伙伴维护 | `CAP-CFG-007` | CAP-CFG-007（P0007 基础配置面） |
| 基础配置：批量导入预览（只读） | `CAP-CFG-008` | CAP-CFG-008（P0007 基础配置面） |
| 基础配置：批量导入应用 | `CAP-CFG-009` | CAP-CFG-009（P0007 基础配置面） |
| 单据审批 · 业务审批待办与已处理记录 | `CAP-DOC-001` | CAP-DOC-001（P0007 业务审批） |
| 单据审批 · 入库单送审、撤回和催办 | `CAP-DOC-002` | CAP-DOC-002（P0007 业务审批） |
| 单据审批 · 出库单送审、撤回和催办 | `CAP-DOC-003` | CAP-DOC-003（P0007 业务审批） |
| 单据审批 · 当前步骤的本人签核 | `CAP-DOC-004` | CAP-DOC-004（P0007 业务审批） |
| 单据审批 · 审批岗位、条件及规则变更预览 | `CAP-DOC-005` | CAP-DOC-005（P0007 业务审批） |
| 单据审批 · 按已核对的影响应用审批规则 | `CAP-DOC-006` | CAP-DOC-006（P0007 业务审批） |
| 单据审批 · 入库单签核进度与历史 | `CAP-DOC-007` | CAP-DOC-007（P0007 业务审批） |
| 单据审批 · 出库单签核进度与历史 | `CAP-DOC-008` | CAP-DOC-008（P0007 业务审批） |
| 保护与释放记录 | `CAP-INV-017` | CAP-INV-017（P0007 库存保护） |
| 可退来源与逆向追溯 | `CAP-RET-007` | CAP-RET-007（P0007 逆向） |
| 退货拒收与关闭 | `CAP-RET-008` | CAP-RET-008（P0007 逆向） |
| 退供拣发及反馈 | `CAP-RET-009` | CAP-RET-009（P0007 逆向） |
| 原实收检验与处置 | `CAP-RET-010` | CAP-RET-010（P0007 逆向） |
| 扫描与预览 | `CAP-OPS-001` | CAP-OPS-001（P0007 库内） |
| 收发集成消息 | `CAP-IGW-001` | CAP-IGW-001（P0007） |
| 查询集成及映射预览 | `CAP-IGW-002` | CAP-IGW-002（P0007） |
| 发布集成路由 | `CAP-IGW-003` | CAP-IGW-003（P0007） |
| 处理业务消息 | `CAP-IGW-004` | CAP-IGW-004（P0007） |
| 查询预警 | `CAP-ALR-001` | CAP-ALR-001（P0007） |
| 发布规则或分派 | `CAP-ALR-002` | CAP-ALR-002（P0007） |
| 检查预警 | `CAP-ALR-003` | CAP-ALR-003（P0007） |
| 登记处置与复查 | `CAP-ALR-004` | CAP-ALR-004（P0007） |
| 标签与业务单据打印登记 | `CAP-OPS-002` | CAP-OPS-002（P0007 库内） |
| 任务执行人检索 | `CAP-OPS-003` | CAP-OPS-003（P0007 库内） |
| 库存异常 · 查询库存异常与处置历史 | `CAP-INC-001` | CAP-INC-001（P0007 库存异常） |
| 库存异常 · 登记隔离、调查、恢复、实物处置与结案 | `CAP-INC-002` | CAP-INC-002（P0007 库存异常） |
| 库存异常 · 按异常判定实际装入或更换容器 | `CAP-INC-004` | CAP-INC-004（P0007 库存异常） |
| 库存异常 · 独立判定异常恢复、换装、报废或退回重查 | `CAP-INC-003` | CAP-INC-003（P0007 库存异常） |
| 生产物流 · 生产需求送审、撤回和催办 | `CAP-DOC-009` | CAP-DOC-009（P0007 生产物流） |
| 生产物流 · 生产需求签核进度与历史 | `CAP-DOC-010` | CAP-DOC-010（P0007 生产物流） |
| 生产物流 · 按仓库货主查询工单与展开物料需求 | `CAP-PROD-001` | CAP-PROD-001（P0007 生产物流） |
| 生产物流 · 登记、修订、取消草稿及下达工单需求 | `CAP-PROD-002` | CAP-PROD-002（P0007 生产物流） |
| 生产物流 · 工单齐套与突发物料需求只读测算 | `CAP-PROD-003` | CAP-PROD-003（P0007 生产物流） |
| 生产物流 · 按工单预占、补占及释放未执行占用 | `CAP-PROD-004` | CAP-PROD-004（P0007 生产物流） |
| 生产物流 · 按工单备料、送达、交接、消耗与退料 | `CAP-PROD-005` | CAP-PROD-005（P0007 生产物流） |
| 生产物流 · 核对生产可备实物与任务交接记录 | `CAP-PROD-006` | CAP-PROD-006（P0007 生产物流） |
| 生产物流 · 登记完工或制造退回并关联入库草稿 | `CAP-PROD-007` | CAP-PROD-007（P0007 生产物流） |
| 生产物流 · 按工单核实完工与退料入库进度 | `CAP-PROD-008` | CAP-PROD-008（P0007 生产物流） |
| 生产物流 · 预览生产停供与结单影响及处置历史 | `CAP-PROD-009` | CAP-PROD-009（P0007 生产物流） |
| 生产物流 · 停止生产供料、撤销未实作需求或核清结单 | `CAP-PROD-010` | CAP-PROD-010（P0007 生产物流） |
| 出库履约 · 订单行履约与占用分析 | `CAP-OUT-015` | CAP-OUT-015（P0007 出库履约） |
| 出库履约 · 登记或解除订单未发原因 | `CAP-OUT-016` | CAP-OUT-016（P0007 出库履约） |
| 余量处置 · 核对出库剩余处置影响 | `CAP-OUT-017` | CAP-OUT-017（P0007 余量处置） |
| 余量处置 · 处理出库剩余需求或未预占计划 | `CAP-OUT-018` | CAP-OUT-018（P0007 余量处置） |
| 装卸复核 · 发运实物复核与装卸交接 | `CAP-OUT-019` | CAP-OUT-019（P0007 装卸复核） |
| 退拣 · 核对退拣实物和原货位 | `CAP-OUT-020` | CAP-OUT-020（P0007 退拣） |
| 退拣 · 退拣回原货位并保留原单预占 | `CAP-OUT-021` | CAP-OUT-021（P0007 退拣） |
| 预约 · 安排到货、调整预约、撤销或登记实到 | `CAP-IN-014` | CAP-IN-014（P0007 到货预约） |
| 预约 · 到货计划及月台预约进度 | `CAP-IN-015` | CAP-IN-015（P0007 到货预约） |
| 短收 · 批准后短收并关闭入库需求 | `CAP-IN-012` | CAP-IN-012（P0007 短收） |
| 短收 · 核对原单短收影响与本人申请 | `CAP-IN-013` | CAP-IN-013（P0007 短收） |

| 业务操作 | Capability Contract | 归属业务能力组 |
|----------|--------------------|----------------|
| 查询物料库存 | `CAP-MD-001` | CAP-MD-001 |
| 查询可用量 | `CAP-INV-014` | CAP-INV-014 |
| 查询 HU 内容 | `CAP-HU-007` | CAP-HU-007 |
| HU 类型主数据维护（P0005.2） | `CAP-HU-008` | CAP-HU-002（HUType/混装配置） |
| 物理载具生命周期（P0005.2） | `CAP-HU-009` | CAP-HU-005（载具建模） |
| 包装规格与换算（P0005.2） | `CAP-MD-009` | CAP-MD-007（包装规格） |
| 计量单位换算维护（P0005.2） | `CAP-MD-010` | CAP-MD-004（UOM 与换算） |
| 批次/序列号主数据（P0005.2） | `CAP-MD-011` | CAP-MD-005 / CAP-MD-006 |
| 包装单元与换装（P0005.2） | `CAP-OUT-012` | CAP-OUT-006（包装/装箱） |
| 仓储层级主数据（P0005.2） | `CAP-MD-012` | CAP-MD-002 / CAP-MD-003（仓储结构） |
| 物料主数据（P0005.2） | `CAP-MD-013` | CAP-MD-001（物料维护） |
| 资源层级与物理属性（P0005.3） | `CAP-RES-008` | CAP-RES-001 / CAP-RES-003（层级与工作站） |
| 库位可用性与合法候选（P0005.3） | `CAP-RES-009` | CAP-RES-002（容量校验） |
| 物理堆叠配置与占用（P0005.3） | `CAP-RES-010` | CAP-RES-005 / CAP-RES-007（堆叠与承重） |
| 可达性与前置重排（P0005.3） | `CAP-RES-011` | CAP-RES-006 / CAP-IE-004（可达性、重排） |
| 空间模型与距离（P0005.4） | `CAP-RES-012` | CAP-RES-003（站点/工作站解耦）扩展 |
| ABC 分类与周转分析（P0005.4） | `CAP-ANA-001` | CAP-ANA-001（查询） |
| 计算分级与人工覆盖 | `CAP-ANA-002` | CAP-ANA-001（新增产品能力；不计入 75 分母，见 §2.4） |
| 上架推荐与评分（P0005.4） | `CAP-RES-013` | CAP-RES-002（推荐与策略查询） |
| 增值作业与实绩 | `CAP-VAS-001` | CAP-TASK-002（增值作业，P0008 扩展） |
| 下达或取消增值任务 | `CAP-VAS-002` | CAP-TASK-002（增值作业，P0008 扩展） |
| 认领、报告异常或登记贴标检查 | `CAP-VAS-003` | CAP-TASK-005（增值作业，P0008 扩展） |
| 同位换装或简单组合 | `CAP-VAS-004` | CAP-TASK-005（增值作业，P0008 扩展） |
| 模型登记、版本及运行诊断 | `CAP-AIM-001` | CAP-AIM-001（P0008 助手治理） |
| 检测模型连接及工具兼容性 | `CAP-AIM-002` | CAP-AIM-002（P0008 助手治理） |
| 发布模型或停用推理 | `CAP-AIM-003` | CAP-AIM-003（P0008 助手治理） |
| 核对本人模型与发送范围 | `CAP-AIM-004` | CAP-AIM-004（P0008 助手治理） |
| 检索产品规则、岗位与操作手册 | `CAP-KB-001` | CAP-KB-001（P0008 产品知识） |
| 核实知识包与发布历史 | `CAP-KB-002` | CAP-KB-002（P0008 产品知识） |
| 发布已核实的知识包 | `CAP-KB-003` | CAP-KB-003（P0008 产品知识） |
| 查看值守排程与发布影响 | `CAP-SCH-001` | CAP-SCH-001（P0008 值守） |
| 发布、暂停或补跑值守 | `CAP-SCH-002` | CAP-SCH-002（P0008 值守） |
| 领取到期值守票据 | `CAP-SCH-003` | CAP-SCH-003（P0008 值守） |
| 确认整位盘点建议并冻结 | `CAP-SCH-005` | CAP-SCH-005（P0008 值守） |
| 按票据执行到期值守 | `CAP-SCH-004` | CAP-SCH-004（P0008 值守） |
| 期初预演 | `CAP-OPEN-001` | CAP-INV-001（库存建账，P0008 扩展） |
| 期初建账 | `CAP-OPEN-002` | CAP-INV-001（经审并核清保护，P0008 扩展） |
| 期初凭证 | `CAP-OPEN-003` | CAP-AUD-004（来源与流水，P0008 扩展） |
| 组合批次追溯 | `CAP-KIT-001` | CAP-AUD-004（批次转换，P0008 扩展） |
| 组拆套转换 | `CAP-KIT-002` | CAP-INV-001（经审组合转换，P0008 扩展） |
| 收货越库选单 | `CAP-XD-001` | CAP-OUT-002（收货直通分配，P0008 扩展） |
| 收货越库绑定及预占 | `CAP-XD-002` | CAP-OUT-002（收货直通分配，P0008 扩展） |
| 解除越库及恢复待上架 | `CAP-XD-003` | CAP-OUT-002（收货直通分配，P0008 扩展） |
| 上架策略与库区路由写入 | `CAP-RES-015` | CAP-RES-002（推荐与策略） |
| 补货策略和交接任务查询 | `CAP-IE-006` | CAP-IE-001（补货查询，P0008 扩展） |
| 确认补货或退回储备位的实物移交 | `CAP-IE-007` | CAP-IE-001（补货交接，P0008 扩展） |
| 补货与退料（P0005.4） | `CAP-IE-001` | CAP-IE-001 |
| 波次接续与拣选实绩 | `CAP-OUT-022` | CAP-OUT-001 / CAP-OUT-004（波次查询，P0008 扩展） |
| 波次与分区拣选（P0005.4） | `CAP-OUT-014` | CAP-OUT-001 / CAP-OUT-004（波次组织与分区拣选） |
| 布局优化与重排（P0005.4） | `CAP-RES-014` | CAP-IE-004（重排任务）扩展 |
| 库存冻结与解冻（P0005.5） | `CAP-IE-002` | CAP-IE-002 |
| 质量状态转换（P0005.5） | `CAP-IE-003` | CAP-IE-003 |
| 序列号管控（P0005.5） | `CAP-MD-006` | CAP-MD-006 |
| 业务来源追溯（P0005.5） | `CAP-INV-001` | CAP-INV-001 |
| 位置不符对账（P0005.5） | `CAP-INV-012` | CAP-INV-012 |
| 序列号管控（P0005.5） | `CAP-MD-006` | CAP-MD-006 |
| 库存流水业务追溯（P0005.5） | `CAP-INV-001` | CAP-INV-001 |
| 业务状态与执行历史（P0005.5） | `CAP-AUD-003` | CAP-AUD-003 |
| 原始与补偿命令追溯（P0005.5） | `CAP-AUD-004` | CAP-AUD-004 |
| 跨仓接收与余量实返回源（P0005.5、P0007） | `CAP-IE-005` | CAP-IE-005 |
| 预占随货移动（P0005.5） | `CAP-INV-008` | CAP-INV-008 |
| 在途库存管理（P0005.5） | `CAP-INV-011` | CAP-INV-011 |
| 任务与单据生命周期（P0005.5） | `CAP-TASK-002` | CAP-TASK-002 |
| 执行证据、接管与丢失处置（P0005.5） | `CAP-TASK-005` | CAP-TASK-005 |
| 运营概览（P0006.1） | `CAP-RPT-001` | CAP-AUD-001（运营只读视图，不计入 75 项） |
| 生产交换 | `CAP-RPT-016` | CAP-RPT-016（P0007） |
| 供应交换 | `CAP-RPT-017` | CAP-RPT-017（P0007） |
| 库存对账 | `CAP-RPT-018` | CAP-RPT-018（P0007） |
| 设备反馈 | `CAP-RPT-019` | CAP-RPT-019（P0007） |
| 载具流转 | `CAP-RPT-020` | CAP-RPT-020（P0007） |
| 货主空载具记录 | `CAP-RPT-021` | CAP-RPT-021（P0007） |
| 受控报表设计与查询 | `CAP-RPT-023` | CAP-RPT-023（P0009） |
| 报表模板、运行证据与排程预演 | `CAP-RPT-024` | CAP-RPT-024（P0009） |
| 维护报表、生成文件与管理排程 | `CAP-RPT-025` | CAP-RPT-025（P0009） |
| 企业对账查询、预览及导出 | `CAP-RPT-026` | CAP-RPT-026（P0009） |
| 发布对账模板与导入对账单 | `CAP-RPT-027` | CAP-RPT-027（P0009） |
| 独立复核对账批次 | `CAP-RPT-028` | CAP-RPT-028（P0009） |
| 物料综合档案 | `CAP-RPT-022` | CAP-RPT-022（P0007） |
| 库存健康与载具绑定 | `CAP-RPT-015` | CAP-RPT-015（P0007） |
| 入库与收货达成 | `CAP-RPT-005` | CAP-RPT-005（P0007） |
| 出库履约 | `CAP-RPT-006` | CAP-RPT-006（P0007） |
| 任务与人员效率 | `CAP-RPT-007` | CAP-RPT-007（P0007） |
| 盘点准确率 | `CAP-RPT-008` | CAP-RPT-008（P0007） |
| 异常与损耗 | `CAP-RPT-009` | CAP-RPT-009（P0007） |
| 质量转换 | `CAP-RPT-010` | CAP-RPT-010（P0007） |
| 客户与供应商退回 | `CAP-RPT-011` | CAP-RPT-011（P0007） |
| 生产工单供料 | `CAP-RPT-012` | CAP-RPT-012（P0007） |
| 制造退料与完工 | `CAP-RPT-013` | CAP-RPT-013（P0007） |
| 本人业务审批时效 | `CAP-RPT-014` | CAP-RPT-014（P0007） |
| 突发订单和生产供需测算 | `CAP-RPT-004` | CAP-RPT-004（P0007） |
| 历史收发存与库龄 | `CAP-RPT-002` | CAP-RPT-002（P0007） |
| 实际消耗分期 | `CAP-RPT-003` | CAP-RPT-003（P0007） |
| 仓库结构读取（P0006.2 Designer） | `CAP-DSN-001` | CAP-RES-001（设计器产品契约，独立计数） |
| 设计预览与校验（P0006.2） | `CAP-DSN-002` | CAP-RES-001（独立计数） |
| 设计应用（P0006.2） | `CAP-DSN-003` | CAP-RES-001（独立计数） |
| 草稿与底图读取（P0006.2） | `CAP-DSN-004` | CAP-RES-001（独立计数） |
| 草稿保存/丢弃、底图持久化与配置撤回（P0006.2） | `CAP-DSN-009` | CAP-RES-001（独立计数） |
| Excel 模板/导出/导入（P0006.2） | `CAP-DSN-005` | CAP-RES-001（独立计数） |
| DXF 底图解析（P0006.2） | `CAP-DSN-006` | CAP-RES-001（独立计数） |
| 运营占用视图（P0006.2） | `CAP-DSN-007` | CAP-RES-001（独立计数） |
| 库位条码标签（P0006.2） | `CAP-DSN-008` | CAP-RES-001（独立计数） |
| 创建库区 | `CAP-MD-008` | CAP-MD-008 |
| 预占重建（dry-run） | `CAP-INV-015` | CAP-INV-015 |
| 预占重建（授权 apply，high_risk） | `CAP-INV-016` | CAP-INV-016 |
| 查询入库单据 | `CAP-IN-005` | CAP-IN-001 |
| 创建入库单 | `CAP-IN-006` | CAP-IN-001 |
| 到货登记 | `CAP-IN-007` | CAP-IN-001 |
| 收货确认 | `CAP-IN-008` | CAP-IN-001 / CAP-IN-002 |
| 差异查询 | `CAP-IN-009` | CAP-IN-003 |
| 差异裁决（拒收） | `CAP-IN-010` | CAP-IN-003 |
| 超收接受（授权，high_risk） | `CAP-IN-011` | CAP-IN-003 |
| 创建上架任务 | `CAP-PA-004` | CAP-PA-004 |
| 分配任务 | `CAP-TASK-008` | CAP-TASK-008 |
| 确认任务行（现场事实） | `CAP-TASK-010` | CAP-TASK-010 |
| 上架过账（守恒移库） | `CAP-PA-005` | CAP-PA-004 |
| 取消任务 | `CAP-TASK-009` | CAP-TASK-009 |
| 查询任务与上架状态 | `CAP-PA-006` | CAP-TASK-001 |
| 创建移库任务 | `CAP-MV-003` | CAP-MV-001 |
| 开始位移（在途保护） | `CAP-TASK-011` | CAP-TASK-006 |
| 移库过账（守恒） | `CAP-MV-001` | CAP-MV-001 |
| 移库补偿（撤销已过账，high_risk） | `CAP-MV-002` | CAP-MV-002 |
| 暂停/恢复/异常/接管 | `CAP-TASK-004` | CAP-TASK-004 |
| 在途停滞诊断 | `CAP-TASK-012` | CAP-TASK-007 |
| 创建出库单 | `CAP-OUT-001` | CAP-OUT-001 |
| 分配出库需求 | `CAP-OUT-002` | CAP-OUT-002 |
| 预占已分配库存 | `CAP-OUT-003` | CAP-OUT-003 |
| 拣货确认与过账 | `CAP-OUT-004` | CAP-OUT-004 |
| 发运过账 | `CAP-OUT-005` | CAP-OUT-005 |
| 取消出库单 | `CAP-OUT-008` | CAP-OUT-008 |
| 查询出库单与暂存绑定 | `CAP-OUT-009` | CAP-OUT-009 |
| 开立盘点计划（冻结） | `CAP-CNT-001` | CAP-CNT-001 |
| 录入实盘结果 | `CAP-CNT-002` | CAP-CNT-002 |
| 差异复核 | `CAP-CNT-003` | CAP-CNT-003 |
| 审批通过调整（high_risk） | `CAP-CNT-009` | CAP-CNT-005 |
| 调整过账 | `CAP-CNT-010` | CAP-CNT-004 |
| 关闭/取消盘点计划 | `CAP-CNT-011` | CAP-CNT-007 |
| 查询盘点与证据 | `CAP-CNT-008` | CAP-CNT-001 |
| 盘点执行工作台（盲盘，P0007 盘点闭环） | `CAP-CNT-012` | CAP-CNT-012 |
| 盘点进度与准确率（P0007 盘点闭环） | `CAP-CNT-013` | CAP-CNT-013 |
| 分派盘点任务（P0007 盘点闭环） | `CAP-CNT-014` | CAP-CNT-014 |
| 认领盘点任务（P0007 盘点闭环） | `CAP-CNT-015` | CAP-CNT-015 |
| 创建客户退货单 | `CAP-RET-001` | CAP-RET-001 |
| 供应商退货（high_risk） | `CAP-RET-002` | CAP-RET-002 |
| 退货物入库（隔离） | `CAP-RET-003` | CAP-RET-003 |
| 报废（high_risk） | `CAP-RET-004` | CAP-RET-004 |
| 质检处置 | `CAP-RET-005` | CAP-RET-005 |
| 查询退货与逆向单据 | `CAP-RET-006` | CAP-RET-003 |

> 契约 ID 与能力组 ID 同前缀但语义不同：`CAP-IN-001` 是"入库通知→收货→待上架"
> 这一**能力**，`CAP-IN-005`…`CAP-IN-011` 是它所包含的**操作**。
> `docs-check` C23 会核对本表的契约数量与注册表一致。

### 0.4 权威统计（脚本逐行统计，非手工累加）

统计脚本：按本文件全部 `| CAP-` 行解析 `Scope` 列与行内首个状态词，逐行累加。
**同一能力只登记一次**（避免早期版本 `rebuild_balances`、`并发扣减`、`审计追加只读` 被重复计数）。

**P0004.2-A 交付后（脚本重算）**：

> **统计口径：业务能力 ≠ 可执行契约数量。**
> P0004.2-A 新增了 7 个**可执行 Capability Contract**（每个都是一次具体业务操作），
> 但它们是既有业务能力组 `CAP-IN-001 … CAP-IN-004` 的**操作入口**，不是新的业务能力项。
> 因此 `STANDARD` 分母**保持 75 不变**，历史数字仍可比；契约数量单独在
> §0.5 报告。此规则对后续所有工作包生效：新增操作入口不得修改业务能力分母。
>
> A 包真正改变的只有能力状态：`CAP-IN-001/002/003` 由 `DESIGNED` → `IMPLEMENTED`，
> `CAP-IN-004` 由 `DESIGNED` → `PARTIAL`。

**P0004.1 交付后（脚本重算，2026-11-30）**：

| Scope | 能力数 | IMPLEMENTED | PARTIAL | DESIGNED | 设计覆盖 | 实现覆盖 |
|-------|--------|-------------|---------|----------|----------|----------|
| `BASELINE` | 12 | 12 | 0 | 0 | 100% | **100%** |
| `STANDARD` | 75 | **75** | **0** | 0 | 100% | **100.0%** |（P0005.5 检查点 D 验收）
| `PLUGIN` | 3 | 0 | 1 | 2 | 100% | 0% |
| `ADAPTER` | 4 | 1 | 1 | 2 | 100% | 25%（仅协议 Mock） |
| **合计** | **94** | **62** | **19** | **13** | 100% | 66.0% |

> **P0004.1 之前**：`STANDARD` 实现覆盖为 **0.0%**（0/75）。
> **P0004.1 之后**：**20.0%**（15/75），另有 13 项 PARTIAL。
> 增量来自：主数据服务、`InventoryIdentity`、HU 全套操作、预占两层模型 + 重建、
> 冻结、可用量计算、质量/HU 转换过账。**仍未实现**：入库/上架/出库/盘点/逆向单据与任务、
> 在途保护（`TaskTransit`）、堆叠服务、容量校验。

> **P0004.2-A 之后**：`STANDARD` 实现覆盖 **30.5%**（25/82）。增量来自收货与入库全链路
> （单/行/收货/差异/待上架 + 7 项契约能力）。**仍未实现**：上架任务、出库五步、盘点、逆向、
> `TaskTransit` 在途保护、堆叠服务、容量/混放校验。

**场景验收**：**15 / 19**（业务场景；S-13 为工程基线，单独统计不计入）。

| 场景 | 状态 | 说明 |
|------|------|------|
| S-02 部分收货/超收/短收/差异关闭 | ✅ **PASSED** | 案例 A–E + 性质测试；全部业务结果与设计真值一致 |
| S-01 收货入库（含上架） | ✅ **PASSED** | 收货（A 包）+ 上架（B 包）全链路：需求 200 → 两个 HU 各 100 → DOCK 归零、BIN 200、全仓守恒 200、HU 在 BIN、任务 `posted` |
| S-04 库内移动（正常/取消/部分/异常/补偿） | ✅ **PASSED** | 5 个子场景全部实测 |
| S-10 中断→接管→恢复→过账 | ✅ **PASSED** | 接管链可在 `task_execution` 复原 |
| S-15 预占移位 | ✅ **PASSED** | 源 0/0、目标 100/40、全仓 allocatable 60 不变 |
| S-16 在途中断 | ✅ **PASSED** | 保护 50、可用 0、超时不判到达/丢失 |
| S-05 完整出库（分配→预占→拣货→发运） | ✅ **PASSED** | 100/0→100（预占后可用 60）→60/40→60/0，单据 closed |
| S-06 异常与并发（短分配/幂等/竞争/暂存不可再分配） | ✅ **PASSED** | 缺口 50 独立记录；两次分配只产生一次预占；两单不超卖 |
| S-18 部分发运 | ✅ **PASSED** | 发 25 后 STAGE 15、绑定余 15；重复指令不再扣减；余量续发 15 |
| S-08 差异调整（50→47） | ✅ **PASSED** | 冻结 50 → 实盘 47（仅事实）→ 复核 → 审批 → 过账 −3 → 关闭无遗留冻结 |
| S-19 并发盘点冲突 | ✅ **PASSED** | 两会话争同一库位：仅一个成功，另一个由 PG 唯一索引拒绝，无孤立任务/冻结 |
| S-09 补偿与撤销 | ✅ **PASSED** | 流水只追加；上架撤销守恒回移；已发运只能走退货 |
| S-12 客户退货 | ✅ **PASSED** | 原发运 40 保留；退 10 入 QUARANTINE；质检后转 AVAILABLE |
| S-17 拒收及差异 | ✅ **PASSED** | 拒收事实保留、未接受数量不入库、供应商退货有负向流水 |
| S-07 冻结库存不可分配、解冻恢复 | ✅ **PASSED** | 100 现存／冻结 30 → 可用 70 → **80 需求仅分配 70（short 10）** → 解冻（held 0）→ 可用 100 → **新的 80 需求分配 80（short 0）**。全程仅为**业务分配**，`reserved` 恒为 0（未做预占，不声明已预留） |
| S-03 混装 HU 与批次追溯 | 🟡 PARTIAL | 一个托盘三身份（P1/L-A 50、P1/L-B 30、P2 20）记账与查询已 PASSED；**单品托混装拒绝未实现**（CAP-HU-002 已下调为 PARTIAL） |
| S-11 司能参考实施扩展 | ❌ 未实现 | 需补货/堆叠/非标准载具/插件编排（PLUGIN 层） |
| S-13 工程基线 | ⚙️ 基线成立（**单独统计，不计入 19 个业务场景**） | 统一过账/幂等/并发/重建/追加只读/审计/日志/健康/RCS Mock 均有证据；**不等于业务场景通过** |
| S-14 HU 换装与装箱追溯 | 🟡 PARTIAL | 拆分/合并/换装与守恒身份转换（`hu_service`）已实现并有测试；**换装任务与装箱（PackingUnit）流程未实现** |

> **S-02 的实施差异（须复审）**：设计写"接受超收 → 过账 +55 全额"。实现为
> **分两笔**：到货时先按需求余量入库 40（`movement_type=receipt`），裁决接受后再入 15
> （`movement_type=receipt_over_accepted`）。最终库存 115、单据 `closed`、审计
> `variance.accept` 均符合真值，但流水是两行而非一行。理由：不让"需求内的部分"滞留未入库。
P0004.1 另有**领域基础场景** `test_domain_foundation.py` 14 项全部通过（S1–S11，
覆盖 owner/quality 隔离、跨库位分配、generation 重分配、重放释放、并发不超发、
HU 五种操作守恒、内容对账、重建授权、契约校验），它们验证的是**领域基础**，
不等于任何标准业务场景已交付。

> **关键结论**：`STANDARD` 实现覆盖率 = **0.0%**。13 项 IMPLEMENTED 中
> 12 项属 `BASELINE`、1 项属 `ADAPTER`（RCS 协议 Mock）。
> 因此"标准 WMS 业务能力完成度"当前为 **0 / 75**。
> 这与 backend 237 + contract 83 的测试通过数**没有任何推导关系**。

### 0.4b 复用决策（P0004-R00 补充，不改变上表状态）

逐能力的成熟实现复用结论见 `docs/research/wms-reuse-gap-matrix.md`，
汇总见 `docs/research/wms-reuse-decisions.md`。

**重要**：复用决策决定"如何实现"，**不改变**本矩阵的"是否已实现"。
即 `ADAPT` 的能力仍然是 `DESIGNED`（代码未落地）；`BUILD` 也不等于已实现。

| 决策 | 影响 |
|------|------|
| `DIRECT_REUSE` / `ADAPT` | 减少从零开发量，但**仍需编写代码与测试** |
| `DESIGN_REUSE` | 复用语义与验收场景，实现自研 |
| `BUILD` | 无成熟参考（堆叠/可达性、UOM 换算等），风险最高 |

### 0.5 为什么数字从 74 变成 94（口径变更记录）

| 版本 | 数字 | 原因 |
|------|------|------|
| P0004 初版 | 74 | R01~R07 前的能力集合 |
| 整改期中间值 | 43 / 68 | 曾出现"仅统计业务域"与"含工程基座"两种口径混用而**未声明**，属口径错误 |
| **本版（R06 重置）** | **94 = 12 BASELINE + 75 STANDARD + 3 PLUGIN + 4 ADAPTER** | 单一口径：每行一个 Scope，脚本统计 |

R06 新增能力（14 项）：`CAP-RES-005/006/007`（堆叠与可达性）、`CAP-HU-006`（HU 位置对账）、
`CAP-INV-010/011/012/013`（身份转换/在途/位置对账/质量隔离）、`CAP-IE-004/005`（重排/在途位移）、
`CAP-OUT-009/010/011`（暂存绑定/不可分配/部分发运收口）、`CAP-CNT-011/007`（并发盘点互斥/冻结过账同事务）、
`CAP-TASK-006/007`（在途保护/超时不判完成）、`CAP-PLG-003`、`CAP-INT-004`。

---

## 1. BASELINE — 工程基座（12 项，全部 IMPLEMENTED）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 | 证据 |
|--------|-------|----|------|------|----------|------|------|------|
| CAP-ENG-001 | BASELINE | 工程 | 统一过账（追加流水+余额，同事务） | S-13 | 立即过账 | IMPLEMENTED | PASS | `domain/posting.py` |
| CAP-ENG-002 | BASELINE | 工程 | 幂等命令（command_ref + payload_hash） | S-13 | 不重复 | IMPLEMENTED | PASS | 迁移 `0002` |
| CAP-ENG-003 | BASELINE | 工程 | 余额重建 `rebuild_balances()` | S-13 | 修复 | IMPLEMENTED | PASS | `test_balances_rebuild_*` |
| CAP-ENG-004 | BASELINE | 工程 | 追加只读（流水/审计触发器） | S-13 | 不可变更 | IMPLEMENTED | PASS | DB 触发器 |
| CAP-ENG-005 | BASELINE | 工程 | 审计与过账同事务 | S-13 | 一致 | IMPLEMENTED | PASS | `test_audit_failure_rolls_back_*` |
| CAP-ENG-006 | BASELINE | 工程 | 关联 ID（trace/request/correlation 分离+信任边界） | S-13 | 无 | IMPLEMENTED | PASS | `test_correlation.py` 37 项 |
| CAP-ENG-007 | BASELINE | 工程 | 结构化日志 + 脱敏（含 SQL 字面量） | S-13 | 无 | IMPLEMENTED | PASS | `test_logging.py` 33 项 |
| CAP-ENG-008 | BASELINE | 工程 | 错误分类 + 对外/内部双通道 | S-13 | 无 | IMPLEMENTED | PASS | `test_errors.py` 46 项 |
| CAP-ENG-009 | BASELINE | 工程 | 配置校验 + 生产环境防回退 | S-13 | 无 | IMPLEMENTED | PASS | `test_config.py` 63 项 |
| CAP-ENG-010 | BASELINE | 工程 | 健康检查（live/ready/兼容） | S-13 | 无 | IMPLEMENTED | PASS | `test_health.py` 9 项 |
| CAP-ENG-011 | BASELINE | 工程 | 守恒移库 `posting.move()` + 确定性锁序 | S-04a | 守恒 | IMPLEMENTED | PASS | `test_multi_line_move_conserves` |
| CAP-ENG-012 | BASELINE | 工程 | 测试库安全守卫（前缀+标识符校验） | S-13 | 无 | IMPLEMENTED | PASS | `test_testing_guard.py` 16 项 |

## 2. STANDARD — 主数据（7 项，5 实现）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-MD-001 | STANDARD | 主数据 | 仓库/库区/库位/物料维护 | S-01 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-MD-002 | STANDARD | 主数据 | 库区/巷道/货架层级 | S-01 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-MD-003 | STANDARD | 主数据 | 货主（Owner） | S-01 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-MD-004 | STANDARD | 主数据 | UOM 与换算（可逆） | — | 无 | **IMPLEMENTED** | **PASS** |
| CAP-MD-005 | STANDARD | 主数据 | 批次 Lot（有效期/质量属性） | S-03 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-MD-006 | STANDARD | 主数据 | 序列号管控（唯一、单件） | — | 无 | **IMPLEMENTED** | **PASS** |
| CAP-MD-007 | STANDARD | 主数据 | 包装规格（1 单元 = N 基本单位） | S-01 | 无 | **IMPLEMENTED** | **PASS** |

## 3. STANDARD — 仓储资源与堆叠（7 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-RES-001 | STANDARD | 资源 | 库位类型（含发运暂存位） | S-01, S-05 | 过账前校验 | **IMPLEMENTED** | **PASS** |
| CAP-RES-002 | STANDARD | 资源 | 容量校验（过账前） | S-01 | 过账前校验 | **IMPLEMENTED** | **PASS** |
| CAP-RES-003 | STANDARD | 资源 | 站点/工作站与库位解耦 | S-11 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-RES-004 | STANDARD | 资源 | Carrier（物理器具）与 HU 分离 | S-11 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-RES-005 | STANDARD | 资源 | **StorageStack / StackPosition**（物理堆叠） | S-11 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-RES-006 | STANDARD | 资源 | **Accessibility**（可达性 + 重排要求） | S-11 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-RES-007 | STANDARD | 资源 | 承重/层数校验 | S-11 | 过账前校验 | **IMPLEMENTED** | **PASS** |

## 4. STANDARD — HU 管理（6 项，5 实现）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-HU-001 | STANDARD | HU | 建 HU / 装载 / 封箱 / 上架（内容由流水推导，ADJ-3） | S-01 | 数量不变，归属改变 | **IMPLEMENTED** | **PASS** |
| CAP-HU-002 | STANDARD | HU | 混装（受 HUType.mixing_policy） | S-03 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-HU-003 | STANDARD | HU | 容器嵌套（箱⊂托，深度受限） | S-03 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-HU-004 | STANDARD | HU | 拆分/合并/**换装** + 双向追溯 | S-14 | 守恒转换过账 | **IMPLEMENTED** | **PASS** |
| CAP-HU-005 | STANDARD | HU | 非标准载具（IBC/桶） | S-11 | 无 | **IMPLEMENTED** | **PASS** |
| CAP-HU-006 | STANDARD | HU | HU 位置与内容位置一致性对账 | S-16 | 冻结 | **IMPLEMENTED** | **PASS** |

## 5. STANDARD — 库存语义（13 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-INV-001 | STANDARD | 库存 | 现存与流水（**业务单据来源**） | S-01 | 过账写入 | **IMPLEMENTED** | **PASS** |
| CAP-INV-003 | STANDARD | 库存 | **InventoryIdentity**（7 属性身份键） | S-03 | 键定义 | **IMPLEMENTED** | **PASS** |
| CAP-INV-004 | STANDARD | 库存 | 补偿过账（不删流水） | S-09 | 负向过账 | IMPLEMENTED | PASSED（质量状态守恒转换） |
| CAP-INV-006 | STANDARD | 库存 | 冻结 StockHold（独立事实） | S-07 | held+ | **IMPLEMENTED** | **PASS** |
| CAP-INV-007 | STANDARD | 库存 | **allocatable 计算式**（质量前置门槛） | S-07 | 派生 | **IMPLEMENTED** | **PASS** |
| CAP-INV-008 | STANDARD | 库存 | 预占重建 + 预占随库存移动 | S-15 | 修复 | **IMPLEMENTED** | **PASS**（`CAP-INV-008` list/verify；跨仓随货移动有 HTTP 证据） |
| CAP-INV-009 | STANDARD | 库存 | 质量状态转换（身份转换过账） | S-17 | 守恒转换 | **IMPLEMENTED** | **PASS** |
| CAP-INV-010 | STANDARD | 库存 | 身份转换通用机制（质量/HU/合并） | S-14, S-17 | 守恒转换 | **IMPLEMENTED** | **PASS** |
| CAP-INV-011 | STANDARD | 库存 | **TaskTransit 在途记录** + `quantity_source` 区分 + 保护量（ADJ-4） | S-16 | 派生 protected_free | **IMPLEMENTED** | **PASS**（`CAP-INV-011` list/detail/diagnose） |
| CAP-INV-012 | STANDARD | 库存 | 在途/位置对账（PositionMismatch + 在途双计检查，ADJ-5） | S-16 | 冻结 | **IMPLEMENTED** | **PASS**（登记/核实/处理 + HU 位置一致性 + 在途不变量） |
| CAP-INV-013 | STANDARD | 库存 | 质量状态按身份隔离（待检不参与可用） | S-17 | 键隔离 | **IMPLEMENTED** | **PASS** |

> **去重说明**：`rebuild_balances()`（余额重建）与"并发扣减不超卖"的**原语**已在
> BASELINE 中作为 `CAP-ENG-003` / `CAP-ENG-011` 登记，**不在本域重复计数**。
> 本域只统计"业务语义层"能力（身份、预占、冻结、质量状态、在途），实现数 = 0。

## 6. STANDARD — 入库（4 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-IN-001 | STANDARD | 入库 | 入库通知 → 收货 → 待上架 | S-01 | 收货过账 + 待上架需求 | IMPLEMENTED | PASSED（A 包收货段；上架待 B） |
| CAP-IN-002 | STANDARD | 入库 | 部分收货 | S-02 | 按实收、需求余量 | IMPLEMENTED | PASSED（S-02 案例 A/B） |
| CAP-IN-003 | STANDARD | 入库 | 差异记录与裁决 | S-02 | 按裁决（超收接受需授权） | IMPLEMENTED | PASSED（案例 B/C/D） |
| CAP-IN-004 | STANDARD | 入库 | 收货后待检/可用 | S-02, S-17 | 收货按质量状态入库 + 待检→可用转换过账 | **IMPLEMENTED** | **PASS**（`inspection_required` 首次收货即 QUARANTINE、不可分配、部分审批放行、余量保持待检） |

## 7. STANDARD — 上架（3 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-PA-001 | STANDARD | 上架 | 上架任务 + 建议 + 确认 + 过账 | S-01 | 守恒移库（`putaway`） | IMPLEMENTED | PASSED（S-01 全链路） |
| CAP-PA-002 | STANDARD | 上架 | 建议与实际分离 | S-01 | 无（两列并存） | IMPLEMENTED | PASSED |
| CAP-PA-003 | STANDARD | 上架 | 容量/混放/堆叠可达性校验 | S-01, S-11 | 确认+过账双校验 | IMPLEMENTED | PASSED（容量/混放/停用堆叠反例） |

## 8. STANDARD — 库内作业与在途（7 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-MV-001 | STANDARD | 库内 | 移库守恒（同 command）+ 预占携带 | S-04, S-15 | 守恒过账 + 预占迁移 | IMPLEMENTED | PASSED（S-04a/c、S-15） |
| CAP-MV-002 | STANDARD | 库内 | 取消/补偿/部分完成 | S-04b/c/e | 补偿过账（不删改历史） | IMPLEMENTED | PASSED（S-04b/c/e） |
| CAP-IE-001 | STANDARD | 库内 | 补货（水位策略） | S-11 | 移库过账 | **IMPLEMENTED** | **PASS**（P0005.4 水位/安全库存/在途去重/预占保护/整托与拆零） |
| CAP-IE-002 | STANDARD | 库内 | 冻结/解冻 | S-07 | held 变化 | **IMPLEMENTED** | **PASS**（检查点 A，含 HU/库位范围冻结） |
| CAP-IE-003 | STANDARD | 库内 | 质量状态转换 | S-17 | 转换过账 | **IMPLEMENTED** | **PASS**（检查点 A，真实审批闭环） |
| CAP-IE-004 | STANDARD | 库内 | **重排任务**（堆叠取货前置） | S-11 | 移库过账 | **IMPLEMENTED** | **PASS** |
| CAP-IE-005 | STANDARD | 库内 | 在途位移与回源 | S-16 | 确认才过账 | **IMPLEMENTED** | **PASS**（部分/全部接收、短量、回源、关闭） |

## 9. STANDARD — 出库（11 项，R01 固定模型）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-OUT-001 | STANDARD | 出库 | 出库需求单 | S-05 | 无 | IMPLEMENTED | PASSED（S-05） |
| CAP-OUT-002 | STANDARD | 出库 | 分配 Allocation（**不改变现存**） | S-05 | 无过账 | IMPLEMENTED | PASSED（业务分配不改库存） |
| CAP-OUT-003 | STANDARD | 出库 | 预占 Reserve（来源作用域） | S-05, S-15 | 无过账，allocatable− | IMPLEMENTED | PASSED（钉住预占，可用量 60） |
| CAP-OUT-004 | STANDARD | 出库 | 拣货确认（**守恒** BIN→STAGE） | S-05, S-18 | 守恒过账 | IMPLEMENTED | PASSED（守恒 BIN→STAGE） |
| CAP-OUT-005 | STANDARD | 出库 | 发运确认（**仅从 STAGE** 扣减） | S-05, S-18 | −q 全仓 | IMPLEMENTED | PASSED（仅从 STAGE 扣减） |
| CAP-OUT-006 | STANDARD | 出库 | 短拣显式记录 | S-06, S-18 | 按实拣 | IMPLEMENTED | PASSED（短拣按实拣记录） |
| CAP-OUT-007 | STANDARD | 出库 | 重复分配/扫描幂等 | S-06b, S-06c | 不重复 | IMPLEMENTED | PASSED（重复分配/扫描幂等） |
| CAP-OUT-008 | STANDARD | 出库 | 取消释放预占 | S-05, S-18 | 回源补偿 | IMPLEMENTED | PASSED（取消/回源） |
| CAP-OUT-009 | STANDARD | 出库 | **StagingBinding**（暂存归属 + 不可再分配） | S-05, S-06g | 绑定 | IMPLEMENTED | PASSED（绑定+余量） |
| CAP-OUT-010 | STANDARD | 出库 | 暂存区不可分配（`Zone.promisable=false`，ADJ-7） | S-06g | 分配过滤 | IMPLEMENTED | PASSED（staging zone 不可承诺） |
| CAP-OUT-011 | STANDARD | 出库 | 部分发运收口（再发/回源/报废） | S-18 | 按路径 | IMPLEMENTED | PASSED（部分发运保留余额） |

## 10. STANDARD — 盘点（7 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-CNT-001 | STANDARD | 盘点 | 盘点计划 + 显式冻结策略 | S-08 | 冻结 | IMPLEMENTED | PASSED（含并发唯一占用） |
| CAP-CNT-002 | STANDARD | 盘点 | 实盘录入**不过账** | S-08 | 无 | IMPLEMENTED | PASSED（不改余额） |
| CAP-CNT-003 | STANDARD | 盘点 | 差异复核 + 审批 | S-08 | 无 | IMPLEMENTED | PASSED（正/负/零差） |
| CAP-CNT-004 | STANDARD | 盘点 | 调整过账（仅审批后） | S-08 | 差异过账 | IMPLEMENTED | PASSED（阈值/复核证据） |
| CAP-CNT-005 | STANDARD | 盘点 | 审批 ≠ 过账 | S-08 | — | IMPLEMENTED | PASSED（真实 ApprovalGrant） |
| CAP-CNT-006 | STANDARD | 盘点 | 同一库位并发盘点互斥（DB 约束） | S-19 | 冻结 | IMPLEMENTED | PASSED（重放不重复） |
| CAP-CNT-007 | STANDARD | 盘点 | 冻结释放与过账同事务 | S-19 | — | IMPLEMENTED | PASSED（无遗留冻结） |

## 11. STANDARD — 逆向（3 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-RET-001 | STANDARD | 逆向 | 客户退货入待检 | S-12 | 入库过账 | IMPLEMENTED | PASSED（S-12 引用原发运） |
| CAP-RET-002 | STANDARD | 逆向 | 供应商退货/拒收 | S-12 | 负向过账 | IMPLEMENTED | PASSED（S-17 真实负向流水） |
| CAP-RET-003 | STANDARD | 逆向 | 报废（审批 + 原因码） | S-12 | 报废过账 | IMPLEMENTED | PASSED（退货入隔离） |

## 12. STANDARD — 仓储任务（7 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 库存影响 | 实现 | 验收 |
|--------|-------|----|------|------|----------|------|------|
| CAP-TASK-001 | STANDARD | 任务 | 执行中立的任务模型 | S-01, S-05 | 无 | IMPLEMENTED | PASSED（人/AGV 同一任务） |
| CAP-TASK-002 | STANDARD | 任务 | 任务状态与单据状态分离 | S-04, S-05 | 无 | **IMPLEMENTED** | **PASS**（`CAP-TASK-002` task/document + 一致性比对） |
| CAP-TASK-003 | STANDARD | 任务 | `confirmed` ≠ `posted` | S-04 | 两状态 | IMPLEMENTED | PASSED（确认后库存未动） |
| CAP-TASK-004 | STANDARD | 任务 | 暂停/异常/人工接管/恢复 | S-10, S-16 | 无（不动库存） | IMPLEMENTED | PASSED（S-10、S-16） |
| CAP-TASK-005 | STANDARD | 任务 | 执行证据 + 接管留痕 | S-09, S-10 | 无 | **IMPLEMENTED** | **PASS**（证据/接管链 + 疑似丢失/核销/找回三态） |
| CAP-TASK-006 | STANDARD | 任务 | 在途保护（`protected_free`，仅 FREE 来源） | S-16 | 派生（TaskTransit） | IMPLEMENTED | PASSED（S-16；RESERVED 不重复扣减） |
| CAP-TASK-007 | STANDARD | 任务 | 超时不判完成/丢失 | S-16 | 无 | IMPLEMENTED | PASSED（`concludes_arrival=false`） |

## 13. STANDARD — 业务审计（4 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 实现 | 验收 |
|--------|-------|----|------|------|------|------|
| CAP-AUD-003 | STANDARD | 审计 | 业务状态转换留痕（含接管链） | S-04, S-10 | **IMPLEMENTED** | **PASS**（`task_history`/`identity_history`/`document_history`，按对象作用域判定） |
| CAP-AUD-004 | STANDARD | 审计 | 补偿过账引用原 `command_ref` | S-09 | **IMPLEMENTED** | **PASS**（`posting_command.compensates_command_id` 双向追溯 + 审批关联） |

> **去重说明**：审计的"追加只读"与"与过账同事务"机制属 BASELINE
> （已登记为 `CAP-ENG-004` / `CAP-ENG-005`），**不在本域重复计数**。
> 本域只统计"业务审计面"能力（状态转换留痕、补偿引用），实现数 = 0。

## 14. PLUGIN（3 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 实现 | 验收 |
|--------|-------|----|------|------|------|------|
| CAP-PLG-001 | PLUGIN | 插件 | Plugin 契约（不得绕过过账） | S-11 | PARTIAL | NOT_TESTED |
| CAP-PLG-002 | PLUGIN | 插件 | 生产线节拍补料编排 | S-11 | DESIGNED | NOT_TESTED |
| CAP-PLG-003 | PLUGIN | 插件 | 行业专有校验（如石化批号） | — | DESIGNED | NOT_TESTED |

## 15. ADAPTER（4 项）

| CAP ID | Scope | 域 | 能力 | 场景 | 实现 | 验收 |
|--------|-------|----|------|------|------|------|
| CAP-INT-001 | ADAPTER | 集成 | Adapter 契约（不写核心库） | — | PARTIAL | NOT_TESTED |
| CAP-INT-002 | ADAPTER | 集成 | RCS 协议 Mock + 合同测试 | — | IMPLEMENTED | PASS（仅协议层，未含 HMAC 验签） |
| CAP-INT-003 | ADAPTER | 集成 | 正式 RCS/SAP/MES Adapter | — | DESIGNED | NOT_TESTED |
| CAP-INT-004 | ADAPTER | 集成 | 运输执行 ≠ 库存过账（契约约束） | — | DESIGNED | NOT_TESTED |

## 16. 验收维度分离（P0004 §6.2）

| 维度 | 证据 | 结论 |
|------|------|------|
| 领域完整性 | 94 项能力 + 11 份生命周期/19 个场景设计 | DESIGN 覆盖 100%（待审核） |
| 功能完整性 | STANDARD 实现覆盖 **0.0%**（0/75） | 标准业务功能**未交付** |
| 业务闭环 | 0 / 19 场景可重放 | NOT_ACHIEVED |
| 数据一致性 | 过账层（流水↔余额）已一致；业务层无单据可核 | 部分 |
| 工程可靠性 | 237 backend + 83 contract | PASS（仅工程层） |

> **再次强调**：237 + 83 证明工程基座与协议 Mock 可靠，**不证明任何标准 WMS 业务能力**。
> 业务完成度以 §0.4 的 `STANDARD 0.0%` 为准。

## 17. 与其他文档的关系

- 能力归属 → `wms-business-capabilities.md`
- 实体与约束 → `wms-domain-model.md`
- 生命周期 → `wms-lifecycles.md`
- 场景细节 → `wms-business-scenarios.md`
- 实施阶段 → `docs/architecture/wms-implementation-roadmap.md`


## 十一、准入状态（RP-01 CLOSED，45/45）

> 本节只登记**契约准入**事实，不改动 §0.4 的业务状态统计，也不新增业务能力行。

- 已准入契约 45 项，与 `factoryflow.capabilities.contracts.build_registry()` 完全一致（逐项通过
  `require_admission()`）；准入集合不可由请求载荷、客户端参数或构造参数扩展。
- 其中 17 项落在本文件 STANDARD 能力行内，28 项为操作级/单据级契约（C23 已禁止用它们抬高 75 的分母）。
  逐项清单见 `docs/product/standard-wms-capability-gap.md` §二。
- RP-01 未新增业务能力，也未改变任何 STANDARD 行的状态（当时 49/17/9）；P0005.2 结案后重估为 53/14/8（见 §六）。
- 生产身份认证与生产审批平台**未交付**（缺口登记于差距矩阵 §2.5 与路线图 §零），
  不得以"45/45 准入"推断产品可发行。

## 六、P0005.2 结案记录（REVIEWED / PASS / CLOSED）

- 契约：45 → **53**（新增 `CAP-HU-008`、`CAP-HU-009`、`CAP-MD-009`、`CAP-MD-010`、`CAP-MD-011`、
  `CAP-MD-012`、`CAP-MD-013`、`CAP-OUT-012`）；全部经 `require_admission` 准入并有 HTTP 证据。
- 75 项标准业务能力分母不变，按实际交付重估为 **53 IMPLEMENTED / 14 PARTIAL / 8 DESIGNED（70.7%）**，
  逐项依据见 `docs/product/standard-wms-capability-gap.md` §2.2。
- 新增可实现路径：HU 类型主数据与混装策略、载具生命周期（含 `departed`/`recover`）、包装规格与精确换算、
  批号/序列号主数据、仓储层级与物料主数据、包装单元（装箱/封箱/重开/拆箱/换装/发运关联/追溯）、
  换装任务（`WarehouseTask` kind=`repack`）。
- 迁移链：`0001` → **`0030`**。
## 七、P0005.3 结案记录（REVIEWED / PASS / CLOSED）

- 契约：53 → **57**（新增 `CAP-RES-008` 资源层级与物理属性、`CAP-RES-009` 可用性与合法候选、
  `CAP-RES-010` 物理堆叠、`CAP-RES-011` 可达性与前置重排）。
- 迁移：`0030` → **`0035`**（`0031` 层级/物理属性、`0032` `removal`、`0033` 类别/承载/位置唯一、`0034` 历史容量单位、`0035` 载具限值与实测摘要）。
- 75 项分母不变，结案重估 **61 IMPLEMENTED / 8 PARTIAL / 6 DESIGNED（81.3%）**（已由独立复审确认），
  逐项依据见 `docs/product/standard-wms-capability-gap.md` §2.3。
- 只读查询面（供 P0005.4/未来 Copilot）：`CAP-RES-009`（可用性/判定/候选）与 `CAP-RES-011`
  的 `reachability`/`plan`；推荐与规划不改变库存事实。
## 八、P0005.4 结案记录（REVIEWED / PASS / CLOSED）

- 契约：57 → **63**（新增 `CAP-RES-012`、`CAP-ANA-001`、`CAP-RES-013`、`CAP-IE-001`、
  `CAP-OUT-014`、`CAP-RES-014`），全部经 `require_admission` 准入并有真实 HTTP 证据。
- 标准能力：`CAP-IE-001`（补货水位策略）由 DESIGNED → **IMPLEMENTED**，即
  **62 IMPLEMENTED / 8 PARTIAL / 5 DESIGNED = 82.7%**（分母仍为 75，结案确认值）。
- 新增智能策略产品能力（空间/ABC/评分/波次/优化）不属于 75 项口径，单独记录于
  `docs/product/standard-wms-acceptance.md` §P0005.4，**未计入上表任何一行**。
- 迁移链：`0001` → **`0038`**。

## 九、P0005.5 检查点 B 记录（序列号、追溯与审计历史）

- 契约：63 → **70**（`CAP-IE-002` 冻结/解冻、`CAP-IE-003` 质量转换、`CAP-MD-006` 序列号管控、
  `CAP-INV-001` 业务追溯、`CAP-INV-012` 位置对账、`CAP-AUD-003` 状态与执行历史、
  `CAP-AUD-004` 原始/补偿命令追溯），全部经 `require_admission` 准入。
- 标准能力升级 **4 项**：`CAP-MD-006`、`CAP-INV-001`、`CAP-AUD-003`、`CAP-AUD-004` 由 PARTIAL → IMPLEMENTED；
  `CAP-INV-012` 由 DESIGNED → PARTIAL（契约与差异持久化已交付，在途双计验收归入检查点 C）。
- 结果：**66 IMPLEMENTED / 5 PARTIAL / 4 DESIGNED = 88.0%**（75 分母不变，未宣布 75/75）。
- 迁移链：`0001` → **`0041`**（`0039` 质量/位置/序列号、`0040` 收货待检策略、`0041` 命令的
  补偿关联与审批关联）。
- 证据：`tests/test_p00055_serial_trace.py`（13 项，含两个独立事务并发收货同一序列号）。

## 十、P0005.5 检查点 C 记录（跨仓、在途与异常恢复）

- 契约：70 → **75**（`CAP-IE-005`、`CAP-INV-008`、`CAP-INV-011`、`CAP-TASK-002`、`CAP-TASK-005`）。
- 标准能力升级：`CAP-IE-005` DESIGNED → **IMPLEMENTED**；`CAP-INV-008`/`CAP-INV-011`/`CAP-TASK-002`/
  `CAP-TASK-005` 由 PARTIAL → **IMPLEMENTED**（`CAP-INV-012` 仍在途双计部分留待检查点 D 复核）。
- 结果：**75 IMPLEMENTED / 0 PARTIAL / 0 DESIGNED = 100.0%**（75 分母不变；检查点 D 逐项验收）。
- 迁移链：`0001` → **`0042`**。
- 证据：`tests/test_p00055_cross_warehouse.py`（14 项）+ `tests/test_p00055_serial_trace.py`（24 项）。

## 十一、P0005.5 检查点 D 最终验收（Standard WMS Core）

75 项标准能力分母不变：**75 IMPLEMENTED / 0 PARTIAL / 0 DESIGNED = 100.0%**。
证据与逐项判定见 `docs/handoffs/P0005.5.md` §12；全量 `make ci`：backend **1502 passed**、
contract **83 passed**、lint、docs-check C1–C26、capabilities（75 契约）、OpenAPI 快照一致。

> 口径提醒：75 项**标准业务能力** ≠ 75 个**可执行契约**。二者数量相同是巧合，不互相换算；
> 智能策略能力（空间/ABC/槽位/波次/优化）与界面、部署完成度均不在本次 75 项口径内。

## 十二、P0005.5 结案（CLOSED / PASS）

- 复审：PASS，APPROVED_SHA `595cef5`；`main` 以 fast-forward-only 合并（17 提交线性）。
- 标准能力分母固定 75：**75 IMPLEMENTED / 0 PARTIAL / 0 DESIGNED = 100.0%**。
- 可信契约 75 / 准入 75；Alembic head `0042`。
- 验证对应提交：全量 CI `db2321c`（backend 1509 / contract 83）；最终增量回归 `595cef5`（119）。
- Standard WMS Core 建设阶段结束；下一阶段为 WMS 产品交互层（未启动）。
