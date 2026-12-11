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
