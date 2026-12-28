# P0008 · 制造仓可交付能力对标

[产品主地图](../product/FactoryFlow-product-map.md) 的来源表。访问日 2026-12-28（执行机 UTC+8）。版本随页面列出。在线帮助未给出补丁版本时不推断安装包版本。官方产品资料证明设计语义，公开仓库证明所阅分支的实现或模块存在，均未在本轮部署对标产品。没有引入第三方代码、依赖或授权。

|索引|来源、版本和性质|用来检验什么|FactoryFlow 取舍与可验证结果|
|---|---|---|---|
|路由|Odoo Community 18.0 公开 [stock_rule.py](https://raw.githubusercontent.com/odoo/odoo/18.0/addons/stock/models/stock_rule.py)、[stock_orderpoint.py](https://raw.githubusercontent.com/odoo/odoo/18.0/addons/stock/models/stock_orderpoint.py)，[18.0 路由帮助](https://www.odoo.com/documentation/18.0/applications/inventory_and_mrp/inventory/warehouses_storage/inventory_management/use_routes.html)仅核到官方检索摘要|推式由到达驱动，拉式由需求反推，补货点另有触发方式|核对“一次收货何时产生下一任务”；先给出单步、待检后上架、暂存发运的受控配方，禁止自动代签。多段路由与越库单独裁决。未把商业版条码应用算作社区版能力|
|社区|[OCA stock-logistics-warehouse 18.0](https://github.com/OCA/stock-logistics-warehouse/tree/18.0)，社区扩展，非 Odoo 核心|目录有 stock_inventory_lockdown 18.0.1.0.1、stock_inventory_preparation_filter 18.0.1.0.0、stock_inventory_verification_request 18.0.1.2.0|把范围准备、冻结、查证拆开验收。沿用本项目盘点范围锁、独立审批。模块授权须逐包核查，不借整个仓库名推断|
|建账|ERPNext [Stock Reconciliation](https://docs.frappe.io/erpnext/stock-reconciliation)，官方滚动版，适用章节 Opening Stock 与表格导入|初始数量有明确用途和截止时间，批量工作表与库存对账相连|取截止、导入、逐行拒绝和复核；初始库存须有来源、不可重复，成本和会计凭证留给 ERP|
|复盘|OpenBoxes [Perform Cycle Count](https://help.openboxes.com/article/485-perform-cycle-count)，帮助页更新 2026-05-07，[公开项目](https://github.com/openboxes/openboxes)|复盘差异归因、解决及调整证据，盘点期间仍有变动须提示|保留盲盘、实际作业与调整分权。验证跨班盘点、复盘前后有效记录。不能由此推断它按某个日期自动排程|
|制造|InvenTree [Build Allocation](https://docs.inventree.org/en/stable/manufacturing/allocate/)、[Stock Traceability](https://docs.inventree.org/en/stable/stock/traceability/)，stable 滚动文档；历史源码基线 4ec5758|从指定来源分配零件、回收未用占用，拆分后追溯前身|按工单及切片核对相同批次和序列，实物退回、释放承诺分开。组装或产品结构主数据不因此归 WMS|
|账本|[Q7 Simple WMS](https://github.com/q7-technology/simple-wms) 项目介绍与[历史固定版本](q7-reuse-manifest.md) d0b1cbe，MIT|流水、余额、报表、HU 和生产供料的起点|沿用追加流水、幂等和锁；坚持单一 Posting Core。项目历史已适配首建余额并发。公开介绍未作为运行结论|
|仓储参照|[GreaterWMS](https://github.com/GreaterWMS/GreaterWMS) 8344f38 [存量研究](greaterwms-engineering-evidence.md)；[ModernWMS](https://github.com/fjykTec/ModernWMS) 1837e17 [存量研究](modernwms-engineering-notes.md)|前者以库位和作业数量区分在途状态，后者仓区层级、货主和冻结单据可作对照。此轮复访公开项目页，细节取固定版本旧证据|保留多维身份和因果流水，不将重叠状态按计数器相减。GreaterWMS 前后端许可不同，详见[版本及来源](wms-reuse-gap-matrix.md)|
|增值|[SAP EWM 9.0 VAS](https://help.sap.com/saphelp_ewm900/helpdata/en/4c/b48fea25d1664ce10000000a15822b/content.htm?no_cache=true)，商业产品公开帮助|VAS 有订单、交货和包装规范关联，另有组套与拆套场景|换装、打印、齐套分析均不能证明已执行 VAS。若批准，验收原料与成套品转换、损耗、撤销和追溯。无需在首版扩张完整服务计费|
|生产交接|SAP S/4HANA On-Premise [生产 HU](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/25a41481f62e469ba0e61015a0d39d20/a08cbf53f106b44ce10000000a174cb4.html?locale=en-US)、[撤销拣选](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/9832125c23154a179bfa1784cdc9577a/4f414373dd89535be10000000a421937.html)，门户页面未取得具体版号，仅用官方索引摘要作问题线索|生产关联 HU 与原始凭据，撤拣后如何处置库存|以本项目 D0020–22 为准。核对同桶身份、实际消耗、撤拣预占，不假设送达统一出账。对照历史 [P0007](P0007-product-benchmark.md) SAP 资料|
|触发|Microsoft Dynamics 365 SCM 在线版 [循环盘点](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/cycle-counting)、[补货模式](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/replenishment)，商业产品|盘点计划可周期运行或阈值触发。Min/Max、波次及装载需求触发时机各异|建议分离建议、下达、作业和确认。上次完成时间、在办任务、停机补跑和去重须可验证。不能把“周期”文本枚举视为调度器|
|直通|[Dynamics 365 SCM 计划越库](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/planned-cross-docking)，官方在线帮助|订单需要的数量直接从收货引向发运区域，可有剩余正常上架|必须能说明供需绑定、短收改派及撤销后的归属。暂存位本身不证明越库能力|
|事件|Oracle WMS Cloud 25D [Cycle Count Triggers](https://docs.oracle.com/en/cloud/saas/warehouse-management/25d/owmim/cycle-count-triggers.html)、[ASN 收货](https://docs.oracle.com/en/cloud/saas/warehouse-management/25d/owmol/receiving-asns-without-the-rf.html)（后者仅核官方摘要）|短拣可触发复盘任务；整单便捷收货有装箱信息前提|先提供差异建议及责任人，计划冲突不得重复冻结。ASN 与实际逐行接收分开，不能因外部有包装号便宣称实收|
|标识|[GS1 Application Identifiers](https://ref.gs1.org/ai/)，公开动态目录|00 物流单元、01 商品、10 批次、17 效期、21 序列、310n 千克净重含小数位|由样标约定符号、字段分隔、单位与精度。SSCC 校验或 Code128 标签只是部分能力。错误编码、批次/重量冲突应提示复核，扫码不产生实作|
|本地|[架构](../architecture/overview.md)、[D0004–33](../decisions.md)、[历史复用记录](wms-reuse-provenance.md)、[复用决定](wms-reuse-decisions.md)|责任边界、历史事实、权限与持久化执行；适用于外部产品不能替代项目决定的项|资格与动作分层、人机共用、现场责任、独立裁决和按来源重放作为本产品专有验收条件|

检索限制：Odoo 19 在线补货帮助与部分跨库直通页面、SAP 旧组套深链直开失败；结论改用可读的 18.0 核心源码及 EWM 9.0 的 VAS 目录。未将搜索摘要当成端到端验证。对部署、压力和恢复，建议按目标客户数据和故障容忍度制定指标，不从同行宣传推导性能门槛。
