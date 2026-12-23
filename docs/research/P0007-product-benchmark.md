# P0007 产品对标与现有实现审查

状态：研究记录 / DRAFT；不是编码任务书，不构成 P0007 实施批准。
审查基线：bc5a44c80676287b7f04395d325496a1b3d27126（p0006.3）。
P0006.3 USER ACCEPTANCE PENDING；P0006.4/5 冻结；Pi STANDBY。
责任：ChatGPT 负责外部研究、专项设计及文档；Pi 仅执行正式工程任务。

## 1. 研究方法
分别检查业务模型、后端执行、用户操作闭环、运营决策价值。不得以 Core 75/75 或契约102项推导产品完成率。现有 standard-wms-capability-gap.md 的部分历史统计和文字与 IMPLEMENTED 标记不一致，不作为本次产品成熟度的权威结论；保留历史记录，不直接改写。以下为重点源码审查和前期官方资料对标的累积记录，非全仓审计或运行验收。

## 2. 外部参考与取舍
以下链接为继续核实的官方入口，具体版本和功能限制在专项设计时锁定，不宣称所有商业产品功能均已逐项验证。
- SAP EWM： https://help.sap.com/ （检索 Extended Warehouse Management、Production Material Request、MES-driven staging、Warehouse Management Monitor、Decentralized EWM）。参考生产备料与消耗分离、仓储监控、交货单及过账反馈。
- Dynamics 365： https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-management-overview ；独立 WMS 模式：https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-overview 。参考初始化、作业模板、库位指令、循环盘点、来源系统、交运单据、库存对账。独立模式存在制造业务覆盖限制，不能直接替代生产物流设计。
- Oracle WMS：https://docs.oracle.com/en/cloud/saas/warehouse-management/ 。参考收发货核验、批次效期、库存调整及审批。
- Manhattan：https://www.manh.com/ ；Infor：https://www.infor.com/ 。高级人力、堆场、空间优化等为补充审查方向，尚未完成详细功能对照。
- OAGi：https://oagi.org/ ；ISA-95：https://www.isa.org/ ；MCP：https://modelcontextprotocol.io/ 。分别作为企业业务语义、制造集成、能力发现参考，不等于选定全部标准或采用 MCP 作为可靠消息协议。
- 开源复用：先查仓库既有 docs/research/wms-reuse-provenance.md 与 wms-reuse-decisions.md；后续锁定许可证、版本、具体源码及适配差异。当前尚未完成本轮新增开源源码复用调查，不批准引入新依赖。
- DIRECT_REUSE → ADAPT → DESIGN_REUSE → BUILD。商业产品文档用于业务设计参考，不复制专有实现。

## 3. 产品能力差距矩阵（初版）
证据级别：S=重点源码已读取；H=历史验收/状态记录；U=尚待查证。S 不表示运行验证或全模块覆盖。新增范围属于设计候选，不是全部已确认缺失项。

| 领域 | 已有基础与证据 | 产品缺口/待验证 | 优先方向 |
|---|---|---|---|
| 用户、角色、权限 | S AdminPage.tsx 159 行 prompt 授角色；277–290 角色表；459 权限文本域；H 身份及委托 | 角色选择、权限目录、角色维护及最小权限模板；组织岗位需核实 | 复用身份服务，完善可视化管理 |
| 字典与参数 | S entities.ts 202/227 库区 kind 文本，235–237/266–269 混放和单位文本；domain/masterdata.py Zone、LocationType | 统一定义来源、名称、合法选项、启停、引用保护；区分枚举与业务字典 | 先建立字段清册，再确定配置模型 |
| 主数据 | S entities.ts 及 domain/masterdata.py：Owner、Uom、UomConversion、PackagingSpec、Lot、Serial | 物料分类、业务伙伴、完整属性、导入；核实已存在接口 | 复用现有实体及维护能力 |
| 实施初始化 | H Designer 已验收；试用脚本有种子 | 正式初始化模板、权限模板、默认值、配置检查；不以演示播种替代 | 保留 Designer，初始化可重入 |
| 单据流转 | S domain/inbound.py、domain/outbound.py；H 现有业务状态 | 草稿、提交、审核、下达、变更、关闭、待办的适用范围逐单据核实 | 不强制所有单据采用相同状态机 |
| 审批 | H 持久化强制审批、职责分离、绑定批准事实 | 业务单据审批、待办及流程规则；不能绕过强制授权 | 双层审批协同 |
| 入库 | S domain/inbound.py 68–120 入库单/行/收货，supplier_ref、supplier/transfer/production/return | 预计到货、供应计划、交接、差异与待检完整产品闭环；字段全量待核实 | 复用收货上架 |
| 库存检索 | H 身份、余额、冻结、流水、预占 | SKU 综合档案、按需求来源占用、历史时点、收发存 | 统一查询及指标口径 |
| 出库 | S outbound_service.py create/allocate/reserve/pick/ship/close/cancel；domain/outbound.py OutboundOrder、Allocation、StagingBinding、Shipment | 交期、优先级、未发原因、占用时长、履约风险、复核；字段与事件全量待查 | 复用分配及过账，管理需求及交期 |
| 包装 | S packing_unit_service.py open/seal/reopen/unpack/repack/link_shipment/assert_shipment_packaging_consistent | H P0006.3 装箱与预占冲突，不能将空箱或未包装发运作为完整包装验收 | 设计原子身份/预占/暂存/包装一致性 |
| 库内补货 | S replenishment_service.py create_rule/evaluate/create_task/confirm_task/return_to_reserve；189–191、286 来源安全库存语义 | 与仓级安全库存、采购需求区分；完整操作验证 | 复用执行，不重用错误层级的阈值 |
| 调拨 | H 跨仓、在途、差异、回源、核销及恢复 | 部分到达后残量处置完整产品闭环 | 两端授权和数量守恒保持 |
| 盘点 | S count_service.py create_count_plan/add_count_scope/record_count/review_variance/approve_adjustment/post_adjustment/close/cancel | 循环/阈值触发、盲盘/复盘、人员及任务组织、差异分析 | 复用冻结和过账 |
| 质量与效期 | S Lot.expiry_date/manufactured_on/batch_blocked；outbound_service.py reserve_order 注释提及 FEFO；H 质量转换 | 核实实际 FEFO 执行与拣货发运复验、客户剩余效期、临期、召回；不能凭注释断言完整支持 | 策略及质量闭环 |
| 异常与损耗 | S return_service.py reverse_document_facts/create_reverse_document/approve/post、release_quarantine；H 位置异常及核销 | 独立异常登记、证据、调查、冻结、处置、损耗分析 | 复用守恒转换和审批，不把损毁直接当报废 |
| 逆向 | S return_service.py create_return_order/receive_return/record_return_variance | H 客户退货真实浏览器证据不足；处置完整性待核实 | 原发运关联及退货上限 |
| 生产物流 | S 入库 production 类型和补货原语；H 移库/预占 | 工单、物料需求、齐套、线边交接、实际消耗、退料、完工；尚未确认专用数据模型覆盖 | 单一业务需求权威来源，防双扣 |
| 任务资源 | H 任务生命周期、接管、确认/过账分离、物理约束 | 人员/设备分派、负荷、时效、复核、异常升级 | 复用现有任务 |
| 仓储策略 | H ABC、波次、上架、补货、优化 | 配置编辑完整性、作业模板、库位指令、策略优先级 | 确定性规则，避免任意脚本 |
| 标签交接 | H Designer Code128 | HU/业务单据打印、装车复核、月台、车辆交接 | 标准基础能力；完整堆场后置 |
| 报表 | S ReportsPage.tsx 21–28 七类入口：余额、流水、单据、任务、过账、审批、质量 | 收发存、历史、消耗、供需、损耗、库龄、周转、履约、效率；数据来源先核实 | 共用经营情报服务 |
| 看板预警 | S DashboardPage.tsx 107–121 八项状态计数；overview_service.py overview | 岗位看板、缺料、积压、供给风险、处理闭环 | 统一指标及可执行待办 |
| 集成 | H Trusted Capability、身份、契约、幂等、审计 | 规范业务对象、版本化消息、映射、来源、可靠交互、对账；未验证既有集成实现全量 | 配置优先，插件兜底 |
| 高级能力 | U 越库、kitting、VAS、人力优化、堆场、危险品、冷链、3PL | 逐项判断制造型客户价值，不默认全部实施 | 核心/可选/行业扩展/范围外分类 |

源码路径基准：前端 web/src/pages/{admin/AdminPage.tsx,masterdata/entities.ts,dashboard/DashboardPage.tsx,reports/ReportsPage.tsx}；后端 backend/src/factoryflow/{domain/masterdata.py,domain/inbound.py,domain/outbound.py,services/overview_service.py,services/outbound_service.py,services/replenishment_service.py,services/count_service.py,services/return_service.py,services/packing_unit_service.py}。历史证据参见 docs/status.md、docs/proposals/P0006.3.md、docs/handoffs/P0006.3.md、P0007 §13。

## 4. 必须保留的业务边界
- 实际库存、计划库存、可分配、预占、冻结及在途不得混算；同一数量多属性可能重叠。不同 SKU/UOM 不直接汇总为同一数量。
- 备料不等于消耗；发运预占不等于发货；损毁不等于报废；业务审核不等于强制授权；来源库位安全库存不等于仓库供需阈值。
- ERP 管企业订单、账务、采购及计划；MES 管生产执行及约定的实际消耗；WMS 管实物、仓储执行及物料保障；WCS/RCS 管设备执行。具体权威系统及交接点按客户确认。缺失 BOM、到货承诺或真实消耗时明确未知。
- 统一字典/Schema/能力调用不消灭语义映射；业务消息必须有来源、外部单据及行标识、版本、幂等与冲销关联。可靠反馈需持久化、重试及对账；设备完成回调不能直接过账。
- 经营情报由统一服务提供给报表、检索、看板、预警和 Copilot；真实、计划及预测明确分离；不得因超期自动释放库存。
- 原有锁内刷新授权重判、整项拒绝、幂等前授权、审批事实绑定及同事务审计不得退化。

## 5. 下一设计顺序与完成门槛
先完成基础配置与实施专项设计，之后单据审批、标准仓储闭环、生产供需、经营情报及集成，最终产品综合验收。各领域详细研究、字段清册、默认值、规则、页面、契约、迁移、安全、测试及复用决策由技术负责人完成后，才向 Pi 下发完整任务；不拆成零碎任务。
第一批研究尚未关闭：剩余服务/契约/迁移与页面核查、开源复用证据、外部资料具体章节与版本、各能力的必需/可选分类、可验证验收场景仍需完善。不得把本记录当作最终矩阵或开发授权。

## 6. 交接
本文件由 ChatGPT 直接归档，后续研究与专项设计亦直接提交 Git；工程实现和现场测试才由 Pi 执行。后续读取 P0007、AGENTS.md §2.6、本文件及 docs/status.md 恢复主线。P0007 仍 DRAFT；不改变既有验收状态，不合并 main。

## 7. 2026-12-15 续查（Codex，任务书 §八）

§6 保留原交接语境。现行授权见 [任务书](../proposals/P0007-codex.md)。下表接续 §3，按产品场景判断，独立于 D0011 的 Core 目录。链接访问日均为 2026-12-15。仅参考业务语义，未复制商业实现、引入 SDK 或再发行资料。

- [Dynamics 365 Finance and Operations 审批配置](https://learn.microsoft.com/en-gb/dynamics365/fin-ops-core/fin-ops/organization-administration/configure-approval-process-workflow)（在线版）支持审批步骤、通知、末级审批与禁止申请人自批。这里固定职责分离，采用有限顺序角色，不引入通用流程建模。
- [SAP S/4HANA EWM 2025 FPS02 工作中心包装](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/9832125c23154a179bfa1784cdc9577a/ec54c1ceebe744d788aa4800750aa4e0.html)按 HU 装拆、换装。订单减量与拣货撤销须协调。
- [Dynamics 365 SCM 装箱](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/packing-containers)（在线版）将拣入包装区、实物核对、装入容器、关箱和放行分开。[Oracle WMS Cloud 26A](https://docs.oracle.com/en/cloud/saas/warehouse-management/26a/owmol/combine-one-source-to-another.html)支持出库容器间组合及分拆。两者均不能直接替代本地七维身份与预占切片。
- [SAP EWM 9.5 FPS02 生产备料与消耗](https://help.sap.com/docs/SAP_EXTENDED_WAREHOUSE_MANAGEMENT/3d97bec9bf1649099384bb8167df3cf2/a39aeb535cbb5d1ee10000000a441470.html)以生产物料请求组织备料与发料，结合 §7 的权威归属分别记录交接与消耗。
- Dynamics 365 SCM 在线版的[补货](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/replenishment)、[循环盘点](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/cycle-counting)与[跨系统数据交换](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-exchange-data)分别提供水位和需求驱动、盘点工作与差异复核、主数据和业务消息分层的参照。未对任何品牌系统实测。

### 持续能力矩阵与 §12 场景索引

初始产品代码 38c4416。证据列的字母对应 [P0006.3 场景](../evidence/p0006.3/README.md)，历史证据仅证明该列所述操作。每次交付补充当前代码、命令、事实和状态。待核实行继续保留在交付范围。

|目标与 Proposal|参照|现有对象、接口与岗位入口|已有证据和差距|复用方案、依赖与风险|必须证明的结果|当前状态|
|---|---|---|---|---|---|---|
|新厂实施与最小授权 §5.1–5.5|§2 和 Foundation 规则|AppRole、CFG-001…009、初始化向导、Designer|[终验](../handoffs/P0007-foundation.md) §12，未做多实例压测及停用弹窗自动断言|直接复用，禁止重置已用配置|空库两岗位收货上架、2400 库位回读及受限导出|已实现且已验证（历史终验）|
|业务单据与审批 §5.6–5.7|Dynamics 审批|InboundOrder、OutboundOrder、ApprovalRequest、审批中心|[入出库签核、岗位待办及并发](../evidence/p0007/review/README.md)，I/H2 核销、[工单](../evidence/p0007/production/README.md)和[退供](../evidence/p0007/reverse/README.md)|复用角色、审计及单据，下达前版本校验，防旁路|直发、条件多级、拒绝自批、驳回重提、撤回、催办、冲突失效、独立核销|入出库与工单路径已验证，盘点、退供、处置沿用独立审批|
|拣后包装发运 §5.10、5.18|EWM、Dynamics、Oracle 装箱|StagingBinding、ReservationAllocation、PackingUnit、OUT-012/005、出库抽屉|D、[E 部分执行和补分配](../evidence/p0007/remaining/README.md)|适配 HU 过账及本单切片，防身份错配、重复扣减|同源两单、分箱、实装、封箱、整箱绑定、发运、取消回退、退货追溯|[装箱](../evidence/p0007/packing/README.md)、[脱托及退拣](../evidence/p0007/hu-split/README.md)、装车已验|
|批次召回辅助 §5.9、5.13|[Dynamics 365 正反向追踪](../product/P0007-lot-trace.md)|INV-001、库存追溯、原单、实物流水、发运和预占切片|[部分与清零发运](../evidence/p0007/lot-trace/README.md)，原需预知批次键|按历史授权实物定位，适配收货确认和出库分配|同名区分、历史清零仍可追、无权单据拒绝|在库、收发、出库占用及生产任务去向已验，外部处置依赖客户|
|仓储抽检 §5.8、5.13|[Dynamics 365 取样与隔离](../product/P0007-inspection.md)|RET-005、IE-003、WEB-003/009、质量转换及待检队列|[抽检验证](../evidence/p0007/inspection/README.md)，旧记录无抽样量且收货判定未检查站点收窄规则|复用成对过账及上架份额，记录取样、结论及凭据|不良不可放行、分量实作、锁内撤权、历史不可臆测|已通过专项验证，外部质量结果同步另验|
|补货与退料 §5.11、5.17–19|[Dynamics 365 水位与需求补货](../product/P0007-replenishment.md)|ReplenishmentRule、StrategyRun、WarehouseTask、IE-001 及库内作业页|[实测](../evidence/p0007/replenishment/README.md)，原异主可读、过期可搬、Web 无法下达|复用库存可用量及 HU 移库，补充任务承诺和锁内重校验|跨主拒绝、并发不超量、单批、批量、安全库存、实作及取消守恒|水位、安全量和工单追加补料已在[同厂复核](../evidence/p0007/combined/README.md)|
|批次、效期与分配 §5.8–10、5.13、5.19|[SAP EWM 收货、Dynamics 限期与库位 FIFO](../product/P0007-shelf-life.md)|Lot、StockLedger、MD-011/013、IN-006/008、OUT-001、WEB-003、签核和收发明细|[批次实测](../evidence/p0007/shelf-life/README.md)，原先仅排序未排除失效|适配批次主表、需求行与分配门禁，受站点日期和原流水约束|签核绑定、指定预占、过期不发、库存及跨仓合计、先到期优先|收发、补货门禁、效期及召回追溯已专项验证，外部召回需现场|
|预计到货、月台预约与实到 §5.8、5.20|下文 SAP EWM 与 Dynamics 365 预约|原 IN-007 直接实到，新增 ArrivalNotice、IN-014/015、到货预约和收货单联查|[原单车次追踪和 PG](../evidence/p0007/arrival/README.md)，原先无计划窗口|适配原单和收货，按仓库锁及版本核对|同位冲突、跨货主、失效版本、原单预算、签到无库存与实际入账|已实现且已验证|
|分车到货、余量与短收 §5.7、5.8、5.13|下文入库部分收货与差异|Receipt、Variance、CAP-WEB-011、IN-012/013、入库和审批中心|[双账号及 PG](../evidence/p0007/receipt/README.md)，原先无合法短收许可|适配原强制审批及累计实收，核对序列和载重|跨车建议量、差异拒收、独立核销、过期拒绝及实收对账|已实现且已验证|
|实收入位、部分放行与未作余量 §5.8、5.13|下文收货后上架与现场确认|PutawayDemand、TaskLine、QualityTransition、PA-004/005、TASK-010、WEB-001/004/009、上架与待检页|[实测](../evidence/p0007/putaway/README.md)，旧版部分结清与命令重复|适配任务锁、整托约束、受控质量转换和过账引用|多行分次入位、两种质量、锁竞争、失败原子性、按授权分页|已实现且已验证|
|收货检验与上架 §5.8、5.13|下文收货与上架对标|Receipt、PutawayDemand、IN/PA/IE、入库与质量页|A/B、分车核收、原单短收与质检后上架|复用差异审批、批序及质量转换，避免混算|多行部分收货、拒收、超收、短收、检验、上架、关闭逐项核对|[分车余量](../evidence/p0007/receipt/README.md)、[抽检](../evidence/p0007/inspection/README.md)与同厂上架已验|
|库存及 SKU §5.9、6.1|§2 监控|InventoryIdentity、StockLedger、WEB-003、库存页、报表 RPT-002/003/004/015/022|[时点、期间、健康及档案](../evidence/p0007/intelligence/README.md)|授权 SQL、真实供需与任务，缺失历史显示未知，已离仓不可再分配|时点、区间、占用和在途下钻，多页导出与账实一致|已专项验证，待独立验收|
|移库、补货、调拨 §5.11|Dynamics 补货|WarehouseTask、TaskTransit、MV、库内作业|[部分交接、余量实返和损失](../evidence/p0007/operations/README.md)|复用物理校验和在途事实，防双计|需求与水位补货、到达、返回及损失总量相符|跨仓实返、随货预占和补货组合验证完成|
|标签、打印与扫码 §5.20|[Dynamics 365 标签](../product/P0007-operations.md)|原库位打印、HU、包装及单据，新增 OPS-001/002 及库内作业打印入口|[查询、盲盘、实收首印和补打](../evidence/p0007/operations/README.md)|复用对象权限、审计和二维码，防过期重复请求|扫码不越仓、补打留因、无库存影响|岗位验证完成，实体设备待现场核对|
|任务、策略、交接及打印 §5.17–20|Dynamics 作业模板、EWM HU|TASK、RES、DSN、任务和策略页|C/J/K，[人员设备及打印](../evidence/p0007/operations/README.md)、[推荐](../evidence/p0007/combined/README.md)|复用 Designer、设备与任务约束|岗位接管、重排、承重拒绝、月台复核、标签补打可追溯|专项已验证，物理打印需现场验证|
|盘点调整 §5.12|Dynamics 循环盘点|CountPlan、CNT、盘点页|[0065–0066 岗位与存量升级](../evidence/p0007/counting/README.md)|复用冻结、审批、过账，防先泄露账面数|盲盘、复盘、差异原因、独立调整、关闭或取消解冻|技术验收通过，CLOSED（6ba7188）|
|在库异常 §5.14|[Dynamics 不合格、SAP 仓内报废](../product/P0007-incidents.md)|StockIncident、StockHold、ReverseDocument、INC-001–003、RET-004、库存与异常页|[三账户、实物及审批反例](../evidence/p0007/incidents/README.md)|原案隔离、退回、独立判定、恢复或强制审批后核销，不绕过盘点|损毁登记不扣账，恢复仅解本案，核销后实物另确认|已实现且已验证（可完整冻结实物的两条路径）|
|库存保护 §5.9、§5.14|[Dynamics 365 库存冻结](../product/P0007-incidents.md)|StockHold、分配切片、INV-017、IE-002、库存保护页|[分页与解冻](../evidence/p0007/incidents/README.md)|授权先于分页，剩余以切片为准，业务冻结按原案处理|部分及全部释放、陈旧拒绝、异常关联、整范围越权拒绝|已实现且已验证|
|异常扩展及损耗 §5.14、§6|[专项](../product/P0007-incidents.md)|原案、在途丢失、盘点、逆向、HU|现有分散保护，异常其他来源待衔接|核实既有保护，避免重复扣减，按真实来源衔接|换装、维修、异常退货、找回冲销、损耗分析与积压|损耗、换装和独立退供已验证，原案直转维修、退供及找回仍需按来源区分|
|退货退料 §5.15|[Dynamics 销售及采购退货](../product/P0007-reverse.md)|ShipmentLine、ReturnOrder、ReverseStep、RET-001…010、生产通知、逆向与工单页|[0067 证据](../evidence/p0007/reverse/README.md)|发运行限额、独立审批与实收凭证、原工单占用和制造退回共享余额。禁止从存量余额推断质检|分批、拒绝超退、隔离、实发扣账、部分拆托、升级接续|专项工程验证完成，待独立技术验收|
|工单意图及测算 §5.7、§5.16、§6.2|[SAP EWM、Dynamics 生产释放](../product/P0007-production.md)|PROD-001–003、DOC-009/010、ProductionOrder、工单及审核工作台|[工单实测](../evidence/p0007/production/README.md)，原无已展开需求|复用签核、统一可分配量、出库占用和分车到货|版本失效、整单限域、供给分层、突发需求只读|工单、审批及[分时供需](../evidence/p0007/intelligence/README.md)已验，交期不代上游承诺|
|生产预占 §5.16、§6.2|[EWM PMR、Dynamics](../product/P0007-production.md)|PROD-004、INV-001、ReservationGroup、工单详情与批次追溯|[分次保障与释放实测](../evidence/p0007/production/README.md)，原无工单行来源|复用真实预占切片，约束在途、跨仓、供料日期和失效|不得复扣争用、盗用其他订单或提前出账|已实现且已验证|
|工单实作 §5.16、§6.2、§7|[SAP EWM 备料与消耗](../product/P0007-production.md)|PROD-005/006、任务、ProductionEvent、工单现场作业和批次实作|[两种交接责任](../evidence/p0007/production/README.md)，原未绑定工单任务|按批次使用原预占，以 D0021 确定实际出账点|部分送料、回退、交接和消费有凭据，批次可回查，不重复扣减|两种交接及制造退回实收已验，外部生产现场未联调|
|完工与制造退回 §5.8、5.16、7|[SAP EWM 生产入库与 Dynamics 分批完工](../product/P0007-production.md)|PROD-007/008、ProductionNotice、InboundOrder、工单的关联入库单|[实测](../evidence/p0007/production/README.md)，此前通知无原工单任务依据|复用收货与上架，制造退料和消耗共用剩余量|通知不入账、审批、分次实收、序列件退回、不良隔离、并发互斥|已实现且已验证，真实制造系统另验|
|工单余量 §5.6、5.16|[SAP EWM PMR 停止备料与结束](../product/P0007-production.md)|PROD-009/010、ProductionDisposition、工单详情|[停供和核清实测](../evidence/p0007/production/README.md)|按版本和实际任务、实收及预占预览，保留历史|停供不解占，未清实作不能关闭，不冲销历史|已实现且已验证|
|生产物料保障 §5.16、§6.2、§7|EWM PMR|既有移动、预占及收货服务|PROD-001–010、供料实绩及结单|复用库存事务，明确线边权威，防重复消耗|需求、齐套、备料、补料、交接、消耗、退料及成品收货可追溯|[同厂两班](../evidence/p0007/combined/README.md)和[通用对端](../evidence/p0007/integration/README.md)已验|
|发运现场复核与装卸 §5.10、5.18|Oracle 25D、SAP EWM 装卸|发运要求、ShipmentCheck、OUT-019/005、单据与审批页|[箱内实物、换车与并发](../evidence/p0007/dispatch/README.md)|沿用发运整批校验，现场版本绑定交接与过账|逐行匹配、重复装车被拒、卸车失效、仅最终发运扣减|已实现且已验证|
|未发实物退拣 §5.10、5.18|SAP EWM 取消拣货|OUT-020/021、原单暂存绑定、处置历史和出库详情|[退拣及释放](../evidence/p0007/putback/README.md)|复用整托移动、原预占组与双边过账，防止带走他单库存|实发不回退，退回后仍由原单占用，重放和跨单冲突不会再次搬运|已实现且已验证|
|拣货实绩 §5.10、5.18|SAP 部分拣货、Dynamics 短拣|OUT-004、TaskExecution、任务中心和出库页|[真实经办人、多行与序列回归](../evidence/p0007/picking/README.md)|复用行确认和过账，防通用任务旁路|未拣预占不丢，逐行可追溯，部分过账可续拣|已实现且已验证|
|余量处置 §5.10、§6.3|SAP 数量缩减、Oracle 欠交|OUT-017/018、OutboundDisposition、原单处置|[部分终止、误完结恢复、抢占及回滚](../evidence/p0007/disposition/README.md)|按意图和实际占用摘要确认，禁止回滚实发|未发量可终止或继续处理，释放不扣减|终止、重开与[退拣](../evidence/p0007/putback/README.md)已验|
|出货占用 §6.3|本节 SAP、Dynamics 交期与履约|出库履约页、OUT-015/016、出库单、活动切片、跟进历史|[实装、部分发运、交期、处理及撤权](../evidence/p0007/fulfilment/README.md)|同一 SQL 快照，重叠上限不改变占用，后续接岗位预警|无重复扣减、历史未知、跨域隔离、回读原单|实际占用、积压时长、物料保障及[争用](../evidence/p0007/alerts/README.md)已验|
|任务接管及作业组合 §5.11、5.16–20|本节调拨、补货、PMR|TaskExecution、OPS-003、TASK-004/008、任务中心和生产工单|[按仓库、货主及岗位筛选与接班](../evidence/p0007/operations/README.md)|D0004 设备引用与人员权限分离，任务不能代替过账|受限接班人登录执行，原班次证据保留|工程组合验证，待独立验收|
|历史与消耗 §5.9、§6|§2、D365 库龄|stock_history、RPT-002/003、报表页|[实测](../evidence/p0007/intelligence/README.md)，不推定历史冻结|按过账净额和位置两侧分层，独立统计实耗|期初期末可对账，未知显式，双责任不重复|已实现且已验证，待独立验收|
|突发客户与生产测算 §6.2|D365 净需求|material_coverage、RPT-004 与分时供需页|[实测](../evidence/p0007/intelligence/README.md)，集成按来源识别同一请求，跨源主键需实施映射|分开现货、已占用、承诺和预告|核对插单影响、预约齐套、在途与无写入|已验证仓内情景，待独立验收|
|运营报表 §6.4|§2 监控|WEB-009、报表页|[分页与授权实测](../evidence/p0007/intelligence/README.md)|统一单据页，按实取数导出，跨仓任务审批按整单|受限岗位与完整导出|七类运营报表及标准指标目录已回归|
|经营指标 §6.4|D365 仓库绩效|metric_facts、metric_report、RPT-005 至 014、016 至 021、标准经营指标|[实测](../evidence/p0007/intelligence/README.md)，实收、履约、作业、盘点、异常、质量、退货、生产、审批|按原业务权限及版本口径分组|授权内汇总、趋势、明细、导出可对平|18 个主题已接入，待独立验收|
|库存健康与库容 §6.4|Oracle 26B 用量分类、原 Designer|RPT-002、015、020、021、DSN-007、报表页|[实测](../evidence/p0007/intelligence/README.md)，历史载具绑定不得按当前补推|同单位同级、临期按仓库日、当前绑定与可见占用|单物料保持排名、不可见不等于空闲|库存健康、空间与 0070 起载具观测已验证，缺失历史不补造|
|履约与经营情报 §6.1–4|§2 监控、PMR|物料档案 RPT-022、分时供需与履约跟进|[同单实际占用与风险](../evidence/p0007/combined/README.md)|统一指标目录，按单位分组，不重扣预占|突发订单与生产测算只读，缺口、积压、历史和损耗可解释|[专项验证](../evidence/p0007/intelligence/README.md)及持续经营已复核|
|岗位工作台与预警 §6.5–6|D365 条件通知|ALR-001–004、risk_facts、RiskDesk、预警中心|[实测](../evidence/p0007/alerts/README.md)，已接集成差异|复用指标、原业务与账号，按来源去重|发现、分派、处理、复查、解除，风险不自动改账|仓内、订单齐套争用及集成风险已专项验证，待独立验收|
|通用集成 §7–8|Dynamics 跨系统数据交换|CapabilityClient、API、RCS 合同工具、[双格式规范化](../product/P0007-integration.md)|[映射、生产与供应、设备观察、快照及业务回执已验](../evidence/p0007/integration/README.md)，通用对端和实施、生产岗位已验|适配规范信封、映射、事务消息、对账，防重复记账|多格式、乱序、丢响应、离线、变更、取消及差异处置|4 类在线、22 类离线样本验证，未接真实厂商|
|共享授权与恢复 §9–10|D0010、D0013、D0016|API 命令、DataScope、submission|M 与 RP-01、新增领域反例见[综合矩阵](../evidence/p0007/combined/README.md)|复用网关与真实账号|收窄权限后重放拒绝，跨域越权整体失败，未知结果可查询|专项覆盖撤权、并发、重试与跨域反例，待独立验收|
|司能及品牌对端 §14|需版本和客户接口|Adapter 边界|无现场授权|取得正式样本、测试环境及过账分工后再验证|真实联调需另行授权|外部依赖|
|PDA 与 Copilot Runtime §9、15|共享契约|能力目录与对象上下文|P0006.4/5 未启动|保留发现及可解释性|无独立运行时变更|已冻结|
|越库、组包、VAS、行业和大型平台 §5.21、15|按原范围归类|保留扩展边界|未另获批准|越库候选，组包及增值按需求，监管行业插件另决|不扩展为 ERP/MES、通用工作流或设备控制|暂缓或范围外|

### 续查及代码核对（2026-12-15）

|业务|正式产品参考与适用版本|现有事实、复用边界与还需验证的差异|
|---|---|---|
|超收及质检|[SAP SCM 7.0 EHP3 超收容差](https://help.sap.com/docs/SAP_SUPPLY_CHAIN_MANAGEMENT/7a6fc3d598d140b0988065937035fff6/80cbcb53ad377114e10000000a174cb4.html)按行校验。[Dynamics 365 SCM 在线版收货质检](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/quality-check)对未通过的容器转入后续检验|沿用 ReceiptLine.arrived_qty、accepted_qty、ReceiptVariance 及 PutawayDemand。差额不能一概当作拒收，待决超收、已拒收与短收须分别核实。待检数量来自质量身份和转换，转为可用后再看实际作业状态|
|时点、库龄与流转|[Dynamics 365 SCM 在线版库龄示例](https://learn.microsoft.com/en-us/dynamics365/supply-chain/cost-management/inventory-aging-report)区分维度、日期与收发|按已授权 StockLedger.at、location_id、identity_id 和业务单位取时点余额。期初为开始前累计，期间用左闭右开，期末等于期初加净变动。仓内移动不能算生产消耗。received_at 可空，不能以最后移库日充当入库日。无法还原的历史预占、分类、库区与载具关系标记未知。query_service.stock_query 已复用 inventory_service.available，继续共用|
|盘点复核|[Oracle WMS Cloud 26A 差异状态](https://docs.oracle.com/en/cloud/saas/warehouse-management/26a/owmol/cycle-count-adjustment-screen-statuses.html)区分无差异、待决与批准|CountResult、CountVariance、CountAdjustment 已分离，须验证权限、盲盘、复盘、复核结论与实际过账的先后。准确率按最终已决盘点项计算，同一项复盘不增加分母，零分母显示数据不足|
|客户退货|[Dynamics 365 SCM 在线版销售退货](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/sales-returns)保留原销售引用并按检验作处置|WMS 用真实 ShipmentLine 作来源，同一发运行并发部分退回不能超量，检验、恢复和报废追溯到原批序。未接财务流程。客户退货与供应商退货方向相反|
|补货与调拨|§7 补货参照|replenishment_service.evaluate 已扣在途任务并保护来源，且会写 StrategyRun，不可被只读测算直接调用。场景 G 在 6 件中只证明原仓 2、在途 1、到达 3；尚须各自验证剩余到达、返回与损失|
|集成|[Dynamics 365 SCM 在线版外部 ERP 仓储模式](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-external-erp)分别观察外部库存及仓库实物|现有 adapters/base.py 提供抽象，tests/contract 对应 RCS 测试合同。需要跨系统业务键、状态回执、事件与快照对账；保留 transport-execution 的标识分离与 reliability-backlog 的 RB-002 请求头检查|
|契约标准|[OpenAPI 3.1.0](https://spec.openapis.org/oas/v3.1.0)、[JSON Schema 2020-12](https://json-schema.org/draft/2020-12)、[MESA B2MML V7 发布记录](https://github.com/MESAInternational/B2MML-BatchML/releases)|现有 OpenAPI 快照为 3.1.0，后端已有 jsonschema。优先复用现有校验库和独立业务 Schema。B2MML 仅核对版本与制造语义方向，未引入其模板、Schema 或源码，许可与互操作性未认定|

## 装箱阻断复现（产品基线 38c4416，隔离测试设施 c794e02）

以原场景 D 实测所得浏览器库只读回查，开箱记录仍为 open，shipment_id 为空，箱内流水净量 0。实际发运行为 shipped、数量 4，发运行 hu_id 与暂存绑定 packing_unit_id 均为空。D 成功只证明散件发运。

另在专用库 factoryflow_test_codex_pack 复用真实登录、收货、上架、预占、拣货和包装能力。收货 10、预占并拣 4，开空箱后以现有 WEB-016 load 提交暂存身份、4 件和 allow_held，得到 HTTP 409，原因为 4 件已预占。操作前后实存 4、预占 4、流水总行数 5，源切片仍为 4，无 HU 归属，箱内为空，库存不变量无违规。应保留此反例，正例走单据绑定的受控操作。

### 短拣与余量（2026-12-16）

[ SAP SCM 7.0 EHP2 的 EWM 部分拣货](https://help.sap.com/docs/SAP_SUPPLY_CHAIN_MANAGEMENT/81fc2f0699e14940918a410a336257af/c5cbcb53ad377114e10000000a174cb4.html?version=7.0.2)允许部分建任务，原始交货数量保留。[Dynamics 365 SCM 在线版短拣重新分配](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/tasks/set-up-short-picking-item-reallocation)以工作异常区分默认不重分、自动或人工选择其他可用位置。采用设计复用。沿用本项目确认实拣、独立过账、原单预占与暂停异常机制，缺口按后续授权补分配处理，不自动换位或推断损失。未引入第三方代码或依赖。详见[余量规则](../product/P0007-documents-and-fulfilment.md)。

### 履约口径（2026-12-16）

[Dynamics 365 SCM 在线版订单承诺](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/delivery-dates-available-promise-calculations)区分需求日期、库存与计划可承诺量。[SAP EWM 在线文档的出库交货单](https://help.sap.com/docs/SAP_EXTENDED_WAREHOUSE_MANAGEMENT/3d97bec9bf1649099384bb8167df3cf2/60cbcb53ad377114e10000000a174cb4.html?locale=en-us)描述由仓储计划到实物发出的执行过程。仅采纳业务区分，WMS 记录仓储承诺与履行，不据发运推断客户收货。复用本项目原分配、预占组、暂存和发运实绩，新建出货原因轨迹，见[履约口径](../product/P0007-documents-and-fulfilment.md)。

### 部分发运与数量缩减（2026-12-16）

[SAP EWM 9.5 FPS02 Order Reduction](https://help.sap.com/docs/SAP_EXTENDED_WAREHOUSE_MANAGEMENT/3d97bec9bf1649099384bb8167df3cf2/7c39fab4cc9e440e8b6b1e100b29c642.html)区分仓内处理开始前后的缩量和任务影响。[SAP EWM 7.0 拣货差异](https://help.sap.com/docs/SAP_SUPPLY_CHAIN_MANAGEMENT/f41048b9ca054326bb9774db1d46e866/88cdcb53ad377114e10000000a174cb4.html?version=7.0)将实拣与交货数量调整分离。[Oracle WMS Cloud 26A](https://docs.oracle.com/en/cloud/saas/warehouse-management/26a/owmol/determine-back-order-quantity-as-order-details-are-shipped.html)向上游区分原需求、发出和未履行。采用业务设计，不复制实现或增加依赖。保留原需求，已发不回退，未发部分保留续履行或据明确依据终止。未引入 ERP 自动变更或自动再下单。详见[余量处置](../product/P0007-documents-and-fulfilment.md)。

### 复核、装车与确认（2026-12-16）

[Oracle WMS Cloud 25D Outbound Audit](https://docs.oracle.com/en/cloud/saas/warehouse-management/25d/owmol/outbound-audit.html)按条件选取需要人工复核的物流单元。[Oracle 25D 装载校验](https://docs.oracle.com/en/cloud/saas/warehouse-management/25d/owmap/important-validations.html)可阻止待审单元装车或重复装车。[SAP EWM 7.0 EHP1 装卸](https://help.sap.com/docs/SAP_SUPPLY_CHAIN_MANAGEMENT/dc8e3ce481cc493aad2145b99e6c53eb/14c8cb53ad377114e10000000a174cb4.html)区分装车、卸车和发货过账。采用业务设计，复用任务执行、序列扫描、实物暂存、封箱及现有发运过账，不接入运输调度，不引入第三方依赖。短拣差异依据见本节前文。

### 已拣实物退回（2026-12-16）

[SAP EWM 2025 FPS02 取消拣货](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/9832125c23154a179bfa1784cdc9577a/4f414373dd89535be10000000a421937.html)将取消拣货、释放和退回仓库作业区分，支持按请求行或 HU 核实实物。采用设计复用。本项目原取消已使用 pick_reverse，但只允许未发整单。已发余量需保留原预占直至明确终止，不能把退拣误作解除订单占用。沿用既有移库约束、过账与预占切片迁移，无新增依赖。

### 入库部分收货与差异（2026-12-16）

[SAP EWM 2025 FPS02 入库交货](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/9832125c23154a179bfa1784cdc9577a/137a56665d27496185af54b47769936b.html)区分到达、入库过账、数量调整与上架完成。[Dynamics 365 SCM 在线版入库载荷](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/inbound-load-handling)以载荷登记部分到货并区分未收足处理。沿用前文超收及质检研究。设计复用分批实绩与原需求分离，保留项目对短收和超收接受的独立审批。直接复用原确认、差异和上架模型，适配关闭入口及跨收货单剩余量，无第三方代码或新依赖。[专项规则](../product/P0007-inbound.md)。

### 收货后上架与现场确认（2026-12-16）

[SAP S/4HANA EWM 按仓库订单上架](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/9832125c23154a179bfa1784cdc9577a/7c74fb53a544ef1ae10000000a441470.html)区分按产品和按载具核实来源及目标库位。[Dynamics 365 Supply Chain Management 库位指令](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/create-location-directive)支持将同一载具内容指向同一目标。采用设计复用，保留已有整托实际移动、逐行执行与过账规则。在界面明确实际行及原位，散件余量继续等待上架。没有新增依赖。

### 到货预约与实到分离（2026-12-17）

- [SAP EWM 2025 FPS02，Dock Appointment Scheduling](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/9832125c23154a179bfa1784cdc9577a/b01229f30240482f9a1acd4ac553bb8a.html) 按装卸点安排收发车时段并识别负荷。此处采用独立月台按时间窗校验冲突的业务语义。
- [Dynamics 365 Supply Chain Management，2025-12-30 修订](https://learn.microsoft.com/en-us/dynamics365/supply-chain/transportation/tasks/register-driver-check-check-out-appointment) 区分预先安排和实际签到，能够比较约定与实到。适配原下达、到达及差异服务，补独立预计数量、预约版本和原单关联。仅设计复用，无外部代码和依赖。原 InboundOrder 只有需求，CAP-IN-007 直接生成已到收货单，不能回答预计哪车何时到达。

## 盘点调整实施状态更新（2026-12-21）

§7 表中「盘点调整 §5.12」一行的闭环部分已按 [盘点专项设计](../product/P0007-counting.md) 实施并验收：
全仓/库区/指定库位/指定物料范围与循环/抽盘策略、应盘项目（含空库位核实）、分派与认领、服务端盲盘、
项目级复盘与旧审批失效、独立审批与过账守卫、关闭/取消条件与进度准确率，证据见
[盘点实测](../evidence/p0007/counting/README.md)。设计复用依据仍为 Dynamics 365 循环盘点与 Oracle WMS
差异复核模式（未对品牌系统实测）。

§6.4 对账报告补充。按 §7 外部权威划分，IGW 四通道接入 RPT-016 至 019，
区分签收、匹配、数量争议与复查，见[实测](../evidence/p0007/integration/README.md)。待综合验收。

§6.4 容器与载具。继承 D0008 和既有 HU 生命周期，直接复用实际绑定与库存健康，补旧解绑审计缺失的
位置及离仓观测。RPT-020/021 [升级与实测](../evidence/p0007/intelligence/README.md)已验证，
仅从 0070 起有连续观测，异货主历史不可猜测。待独立技术验收。

§8.9–10 在途对账复用实际移库库区和 RPT-015 判定。发布预览依据扩至待签收与差异反馈，
[回归证据](../evidence/p0007/integration/README.md)覆盖实发后部分到达及过期预览拒绝。

§8.4 按既有 OAGi 业务对象、独立消息和 JSON Schema 研究设计复用。[实施包](../product/P0007-integration.md)
四类网关协议与 22 类只作适配校验的契约，[样本验证](../evidence/p0007/integration/README.md)通过。
客户协议与现场对接为外部依赖。

§11.5、§12 [同仓与部署实测](../evidence/p0007/combined/README.md)。供应通知、实收、生产备料、
消耗退回、成品入库、实装发运、逆向、隔离、报废、盘点、插单及跨系统对账已验证连续数量关系。
0043、0045 原上架任务升级后可办，恢复副本同结果。全量与累计浏览器另核。

§5.11、§5.17、§6.5 跨仓损失处置接续。沿用调拨实绩、强制审批和补偿流水。
任务中心登记、审批、核销及分批找回、跨岗返回申请、单仓拒绝和旧批准接续已[工程验证](../evidence/p0007/operations/README.md)，待独立验收。

## §12 工程交付核对（3439a0b，0070）

上文按阶段登记的差距由[最终业务场景矩阵](../evidence/p0007/combined/README.md)逐项关联实际用例。
逆向、库内作业与生产、经营情报、岗位预警、标准化集成和综合场景均已完成工程验证，待独立验收。
[交接](../handoffs/P0007.md)列明复用边界、四类在线通道、离线契约、外部依赖和未实际验证的环境条件。
早期调研状态保留为当时的判断。技术验收已关闭的 Foundation、0061 至 0066 维持原结论。

### 0070 后 §6.2、§7、§8 技术复审修正

上文生产与供需场景未证明同一需求经过多个来源时的唯一性。9b89183 复现重复下达、预占和供需缺口。
0071 复用实施权威矩阵、规范映射和受控发布，补充[主报与参照关联](../product/P0007-integration.md)。
[定向证据](../evidence/p0007/integration/README.md)覆盖不同真实需求、重复投递、并发、越权、存量升级和接续。
既有客户数据需按实施依据确认归属，不能用字段相似性推定。

## 511841c 验收后复核

2026-12-24 对照在线 [Dynamics 365 SCM 循环盘点](https://learn.microsoft.com/dynamics365/supply-chain/warehousing/cycle-counting)、
[SAP EWM 差异分析](https://help.sap.com/docs/SAP_EXTENDED_WAREHOUSE_MANAGEMENT/3d97bec9bf1649099384bb8167df3cf2/4cb4e7d24c1f1921e10000000a15822b.html)
和 [Dynamics 数据管理](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/data-entities/data-entities-data-packages)。
以差异可核清、数据分步校验为参照，按本站原业务执行和审批。未引入厂商财务过账或新增依赖。

### 验收后全产品审查矩阵（511841c 起，p0007-astra-final）

下表覆盖本阶段业务目标，替代上文旧版的缺口状态判断。保留原需求、决策和历史证据。
[逐契约定位](../evidence/p0007/combined/capability-paths.md)列权限、资格、入口与测试定位，
[问题单与复验](../evidence/p0007/combined/README.md#全产品复审)区分已执行与待执行。
路径按 backend/src/factoryflow 和 web/src/pages，相应测试在 backend/tests、web/e2e。
表中测试名是核查路径。2026-12-24 复验以产品 026ba32、测试提交 2b5a9ac 的
[实际执行记录](../evidence/p0007/combined/README.md#本轮送审结果)为准。
标准仓储对照本文件的 EWM、Dynamics 365 和 Oracle 业务场景。自主设计另核对制造用料责任、
身份和实物分离、事实追溯、解释与受控调用、现场观测分责及配置驱动实施。
通用对端、标准契约、AI 资格与客户现场和运行时分别记载。

| 要求与对标 | 实现与岗位入口 | 应能核对的事实与自主设计 | 验证定位 | 当前缺口或边界 |
|---|---|---|---|---|
| P0000–3.2 工程及恢复 | config、db、main，wms-ops | 版本、事务、审计、真实备份 | demand_continuity、migration、consistency | 已更新安装路径，实测空库、备份与在办接续 |
| P0004 系列、P0005 A–D 核心 | domain/posting、reservation_service，库存及对账 | 不可变身份、流水、保护与同命令重放 | posting、domain_hardening、stock_dimensions | 已加身份守恒、重放与精度校验 |
| P0005.1、P0006.1、§5.1/7 身份与审批 | identity、security、approvals、document_review，系统管理及待办 | 业务版本、职责分离、强制许可与真实操作者 | p00051、review_guards、review_concurrency | 已保护查询到重发的整个窗口 |
| §5.2–5.5 配置实施，Dynamics 数据管理 | onboarding、config_guard、master_workbook，初始化、物料、标准定义与伙伴 | 预览、版本、全批事务、受控字典 | master_import、foundation | 已补导入向导和列表翻页 |
| P0005.2、P0006.2、§5.18 物理资源 | designer、hu、space、stack，布局与库存容器 | 在库身份和实物载具分离、真实承重、位置 | designer、hu_pick_split、carriers | 防止提交跨位容器 |
| §5.6–8、13 入库，EWM 收货质检 | arrival、inbound、inspection、putaway，入库、待检、上架 | 到货、收货、待检、放行、上架与剩余各有凭据 | receipt、inspection、putaway、shelf_life | 整件与小数精度，序列旧策略兼容 |
| §5.9 库存档案 | material_profile、stock_history、lot_trace，库存、报表 | 占用来源、在途、历史、批次与序列，缺失留未知 | profile、stock_history、lot_trace | 已补单序列追溯入口 |
| §5.10 出库，EWM 拣配包装 | outbound、staging_pack、putback、dispatch，出库与发运 | 预占、部分脱托、封箱、余量、实际扣账 | depallet_pack_chain、remaining、dispatch | 已按两实际事务取证，争用同一库存未超卖 |
| §5.11 库内与跨仓 | transfer、transfer_remainder、replenishment，库内作业 | 源仓、在途、实到、损失与返源守恒 | transfer_transit、transfer_remainder、replenishment | 计量和整托移动回归 |
| §5.12 盘点，Dynamics 循环盘点、EWM 差异 | count、counting，盲盘和管理详情 | 计划应盘、实盘、复盘、独立审批、调整与解冻 | count_evidence、counting_closure | 已补完整范围与盲盘实物查找 |
| §5.13–14 在库质量及事故 | quality、incident、incident_repack，待检及异常 | 隔离、判定、处置、过账、结案分离 | freeze_quality、incident_repack、incidents | 已补在库转待检和数量校验 |
| §5.15 逆向 | reverse_execution、return，逆向管理 | 原发运及累计量、实收、质量、退供实际扣减 | reverse、serial_trace | 复用领域专用入口 |
| §5.16、§6.2 制造保障 | production_execution、production_settlement、supply_projection，生产与供需 | 线边及接管分责、单次消耗、余料和完工 | production_execution、production_notice、combined | 不建 MRP |
| §5.17、19–20 任务策略、波次、交接 | task、wave、slotting、printing，任务中心、策略、打印 | 资源、实际执行、波次选单、补打记录 | task_roster、console-strategy、printing | 已按仓库和货主筛选波次选单 |
| §6.1–4 经营分析 | metric_report、metric_facts、sales_readiness，经营报表与情景 | 标准目录、同口径下钻、时间、单位、授权导出 | metrics、sales_readiness、supply | 16 项由 metricBooks 动态选择 |
| §6.5–6 工作台 | risk_facts、alert，岗位风险及预警 | 持续风险去重、分派、复查、解除 | alerts、combined | 不代用户处置库存 |
| §7–8 集成 | integration_gateway、integration_demand、integration_execution，集成管理和服务主体 | 主报、消息与业务版本、结果回执、对账、设备观测 | integration、demand_authority、exchange_transit | 22 类保持离线 |
| §9–10 能力与控制台 | capabilities、audit、api/submission、copilot/page-context | 共享受控调用、只读解释、未知结果、原引用恢复 | validate_capabilities、submission、web-console | 资格不授予执行权，运行时冻结 |

P0001、P0001.1 和 P0002 的早期候选、P0003 的开发占位、P0004-R00 系列和 RP-01 的治理记录
按后续决策及真实落地解释。P0005.3–5.5 的库内策略、拣配执行和序列追溯按领域接续。
P0006.3 保留产品裁决。新阶段的 PDA、Copilot Runtime、客户现场和品牌连接器不实施。
越库、组包、VAS、动态盘点扩展需范围决定。完整运输、人力、财务与行业监管不在本期。
可选增强为多实例压力曲线和更多实施模板，不以此替代当前并发、回滚与空仓验证。
