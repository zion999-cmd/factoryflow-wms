# 全产品复审 · 契约与入口索引

以 docs/contracts/capability-manifest.json 为分母，逐项与资格表和源码引用核对。模块名指 web/src 下直接引用或共用客户端，动态报表由 metricBooks 选择。其余标注业务等效入口或边界，不能据此推断所有动作都可操作。测试列仅列源码定位样例（backend/tests/test_*.py），不代表通过，动态调用另查场景矩阵。AI 全部维持 NOT_READY。

| 契约 | 操作 | 权限 | AI 分类 | 入口或承接 | 专项测试定位 |
|---|---|---|---|---|---|
| CAP-ALR-001 | 查询岗位风险与预警 | alert.read | READ_ONLY_ELIGIBLE | riskCatalog | p0007_integration |
| CAP-ALR-002 | 发布预警规则与重新分派 | alert.read, alert.configure | HUMAN_ONLY | AlertsPage | 查场景矩阵 |
| CAP-ALR-003 | 检查已发布规则并通知责任人 | alert.read, alert.scan | HUMAN_ONLY | AlertsPage | 查场景矩阵 |
| CAP-ALR-004 | 登记处置和复查解除 | alert.read, alert.handle | HUMAN_ONLY | AlertsPage | 查场景矩阵 |
| CAP-ANA-001 | ABC classification and turnover analysis | stock.read | HUMAN_ONLY | StrategyPage | 查场景矩阵 |
| CAP-AUD-003 | Business status and execution history | stock.read | READ_ONLY_ELIGIBLE | 报表 / 单据、任务、命令 | p00055_serial_trace |
| CAP-AUD-004 | Original and compensating command trace | stock.read | READ_ONLY_ELIGIBLE | 报表 / 命令与冲销证据 | p00055_serial_trace、p00055_cross_warehouse |
| CAP-CFG-001 | Business definitions (read) | masterdata.read | READ_ONLY_ELIGIBLE | config | p0007_foundation |
| CAP-CFG-002 | Business definitions (maintain) | config.manage | HUMAN_ONLY | DefinitionsPage | p0007_foundation |
| CAP-CFG-003 | Master data query | masterdata.read | READ_ONLY_ELIGIBLE | config、entities | p0007_foundation、p0007_config_fields |
| CAP-CFG-004 | Configuration impact preview | masterdata.write | READ_ONLY_ELIGIBLE | config | p0007_config_fields、p0007_review_guards |
| CAP-CFG-005 | Initialisation templates and checks | masterdata.read | READ_ONLY_ELIGIBLE | config | 查场景矩阵 |
| CAP-CFG-006 | Apply an initialisation template | config.manage, masterdata.write | HUMAN_ONLY | OnboardingPage | 查场景矩阵 |
| CAP-CFG-007 | Business partners (maintain) | masterdata.write | HUMAN_ONLY | PartnersPage | 查场景矩阵 |
| CAP-CFG-008 | Master data import preview | masterdata.write | READ_ONLY_ELIGIBLE | MasterImport | p0007_master_import |
| CAP-CFG-009 | Master data import apply | masterdata.write | HUMAN_ONLY | MasterImport | p0007_master_import |
| CAP-CNT-001 | Open count plan (freezes the area) | count.write | HUMAN_ONLY | CountingPage | p0007_incidents、p0007_incident_repack |
| CAP-CNT-002 | Record a count result | count.execute | HUMAN_ONLY | CountingPage | p0007_counting_closure、p0007_stock_dimensions |
| CAP-CNT-003 | Review a variance | count.review | HUMAN_ONLY | CountingPage | p0007_counting_closure、w4_4_1_count_chain |
| CAP-CNT-008 | Query count plan and evidence | count.read | READ_ONLY_ELIGIBLE | 盘点 / WEB-005 | p0007_counting_closure、count_integrity |
| CAP-CNT-009 | Approve an adjustment (authorised) | count.approve | APPROVAL_REQUIRED | CountingPage | p0007_counting_closure、count_integrity |
| CAP-CNT-010 | Post a count adjustment | count.post | APPROVAL_REQUIRED | CountingPage | p0007_counting_closure、w4_4_1_count_chain |
| CAP-CNT-011 | Close or cancel a count plan | count.write | HUMAN_ONLY | CountingPage | p0007_combined、p0007_incidents |
| CAP-CNT-012 | Count worklist (blind execution view) | count.execute | READ_ONLY_ELIGIBLE | CountingPage、console | p0007_count_evidence、p0007_counting_closure |
| CAP-CNT-013 | Count progress and accuracy | count.read | READ_ONLY_ELIGIBLE | console | p0007_counting_closure、count_integrity |
| CAP-CNT-014 | Assign a count task | count.write | HUMAN_ONLY | CountingPage | p0007_combined、p0007_counting_closure |
| CAP-CNT-015 | Claim a count task | count.execute | HUMAN_ONLY | CountingPage | p0007_combined、p0007_counting_closure |
| CAP-DOC-001 | 业务审批待办与已处理记录 | approval.read | READ_ONLY_ELIGIBLE | DocumentReview | p0007_fulfilment、p0007_shelf_life |
| CAP-DOC-002 | 入库单送审、撤回和催办 | inbound.write | HUMAN_ONLY | DocumentReview | p0007_metrics、p0007_shelf_life |
| CAP-DOC-003 | 出库单送审、撤回和催办 | outbound.write | HUMAN_ONLY | DocumentReview | p0007_dispatch、p0007_fulfilment |
| CAP-DOC-004 | 当前步骤的本人签核 | approval.decide | HUMAN_ONLY | DocumentReview | p0007_metrics、p0007_dispatch |
| CAP-DOC-005 | 审批岗位、条件及规则变更预览 | config.manage | READ_ONLY_ELIGIBLE | ReviewRules | p0007_document_review |
| CAP-DOC-006 | 按已核对的影响应用审批规则 | config.manage | HUMAN_ONLY | ReviewRules | p0007_document_review |
| CAP-DOC-007 | 入库单签核进度与历史 | inbound.read | READ_ONLY_ELIGIBLE | DocumentReview | p0007_document_review |
| CAP-DOC-008 | 出库单签核进度与历史 | outbound.read | READ_ONLY_ELIGIBLE | DocumentReview | p0007_document_review |
| CAP-DOC-009 | 生产需求送审、撤回和催办 | production.write | HUMAN_ONLY | DocumentReview | p0007_production |
| CAP-DOC-010 | 生产需求签核进度与历史 | production.read | READ_ONLY_ELIGIBLE | DocumentReview | p0007_production |
| CAP-DSN-001 | Warehouse structure read | designer.read | READ_ONLY_ELIGIBLE | Capacity、designer | p00062_designer |
| CAP-DSN-002 | Design preview | designer.read | READ_ONLY_ELIGIBLE | designer | p00062_designer |
| CAP-DSN-003 | Design apply | designer.write | HUMAN_ONLY | DesignerPage | p00062_designer |
| CAP-DSN-004 | Design drafts and underlays (read) | designer.read | READ_ONLY_ELIGIBLE | designer | p00062_designer |
| CAP-DSN-005 | Designer spreadsheet exchange | designer.write | HUMAN_ONLY | designer | p00062_designer |
| CAP-DSN-006 | DXF underlay parsing | designer.read | READ_ONLY_ELIGIBLE | designer | p00062_designer |
| CAP-DSN-007 | Designer occupancy view | designer.read | READ_ONLY_ELIGIBLE | Capacity、designer | p00062_designer |
| CAP-DSN-008 | Location labels | designer.read | READ_ONLY_ELIGIBLE | designer | p00062_designer |
| CAP-DSN-009 | Design drafts, underlays and withdrawal (write) | designer.write | HUMAN_ONLY | DesignerPage | p00062_designer |
| CAP-HU-007 | Query HU contents | stock.read | READ_ONLY_ELIGIBLE | InventoryPage | object_authorization、p00051_http_masterdata |
| CAP-HU-008 | Maintain HU types | hu.write | HUMAN_ONLY | InventoryPage、MasterDataPage、entities | p00052_final、p00052_rework |
| CAP-HU-009 | Carrier lifecycle | carrier.write | HUMAN_ONLY | InventoryPage、entities | p0007_carriers、p00052_rework |
| CAP-IE-001 | Replenishment and put-back | task.write | HUMAN_ONLY | ReplenishmentWorkbench | p0007_replenishment、p00054_ops |
| CAP-IE-002 | Stock freeze and unfreeze | count.write | HUMAN_ONLY | InspectionPage、ProtectionWorkbench | p0007_incidents、p0007_inventory_protection |
| CAP-IE-003 | Quality-status conversion | return.quality | APPROVAL_REQUIRED | SerialTrace | p0007_putaway、p00055_serial_trace |
| CAP-IE-005 | Cross-warehouse receipt and return to source | task.execute, task.post | APPROVAL_REQUIRED | OperationsPage | p0007_supply、p0007_reports |
| CAP-IGW-001 | 接收外部意图、投递结果和登记回执 | integration.exchange | HUMAN_ONLY | 外部服务主体，管理端 IntegrationPage | 查场景矩阵 |
| CAP-IGW-002 | 查询集成运行、查看消息和测试映射 | integration.read | READ_ONLY_ELIGIBLE | model | 查场景矩阵 |
| CAP-IGW-003 | 发布或回退路由版本 | integration.read, integration.configure | HUMAN_ONLY | Configuration | 查场景矩阵 |
| CAP-IGW-004 | 执行业务消息、重试、拒绝或复核结果 | integration.read, integration.process | HUMAN_ONLY | IntegrationPage | 查场景矩阵 |
| CAP-IN-005 | Query inbound documents | inbound.read | READ_ONLY_ELIGIBLE | 入库 / WEB-001 | domain_hardening、inbound_capabilities |
| CAP-IN-006 | Create inbound order (demand) | inbound.write | HUMAN_ONLY | InboundPage | p0007_arrival、p0007_metrics |
| CAP-IN-007 | Register arrival | inbound.receive | HUMAN_ONLY | InboundPage | p0007_receipt、p0007_reports |
| CAP-IN-008 | Confirm receipt line | inbound.receive | APPROVAL_REQUIRED | InboundPage | p0007_putaway、p0007_receipt |
| CAP-IN-009 | Query receipt variances | inbound.read | READ_ONLY_ELIGIBLE | InboundPage、useCapabilityRead | inbound_capabilities、w4_read_authorization |
| CAP-IN-010 | Decide a receipt variance | inbound.decide | HUMAN_ONLY | InboundPage | p0007_receipt、inbound_receiving |
| CAP-IN-011 | Accept over-receipt (authorised) | inbound.decide.over_receipt | APPROVAL_REQUIRED | InboundPage | p0007_receipt、counting |
| CAP-IN-012 | 批准后短收并关闭入库需求 | inbound.receive | APPROVAL_REQUIRED | ApprovalListPage、ShortClose | p0007_receipt |
| CAP-IN-013 | 核对原单短收影响与本人申请 | inbound.receive | READ_ONLY_ELIGIBLE | ShortClose | p0007_arrival、p0007_receipt |
| CAP-IN-014 | 安排到货、调整预约、撤销或登记实到 | inbound.receive | HUMAN_ONLY | ArrivalBoard | p0007_supply、p0007_arrival |
| CAP-IN-015 | 到货计划及月台预约进度 | inbound.read | READ_ONLY_ELIGIBLE | ArrivalBoard | p0007_arrival、p0007_combined |
| CAP-INC-001 | 查询库存异常与处置历史 | incident.read, stock.read | READ_ONLY_ELIGIBLE | IncidentsPage | p0007_incidents |
| CAP-INC-002 | 登记隔离、调查、恢复、实物处置与结案 | incident.read, stock.read, incident.write, count.write | HUMAN_ONLY | IncidentsPage | p0007_alerts、p0007_metrics |
| CAP-INC-003 | 独立判定异常恢复、换装、报废或退回重查 | incident.read, stock.read, incident.decide | HUMAN_ONLY | IncidentsPage | p0007_incidents |
| CAP-INC-004 | 按异常判定实际装入或更换容器 | incident.read, stock.read, incident.write, count.write, hu.write | APPROVAL_REQUIRED | IncidentsPage | p0007_incident_repack |
| CAP-INV-001 | Business trace of stock facts | stock.read | READ_ONLY_ELIGIBLE | LotTrace、SerialTrace | p0007_lot_trace、p00055_serial_trace |
| CAP-INV-008 | Reservations follow the stock | stock.read, stock.reconcile | READ_ONLY_ELIGIBLE | 库存保护与对账 | p00055_cross_warehouse |
| CAP-INV-011 | In-transit stock management | task.read | READ_ONLY_ELIGIBLE | InventoryPage | p00055_cross_warehouse |
| CAP-INV-012 | Position discrepancy reconciliation | stock.reconcile | HUMAN_ONLY | InventoryPage | p00055_cross_warehouse |
| CAP-INV-014 | Query available quantity | stock.read | READ_ONLY_ELIGIBLE | 库存 / 可分配量 | security_context、w5_trusted_layer |
| CAP-INV-015 | Rebuild reserved (dry run) | stock.read, stock.reconcile | HUMAN_ONLY | InventoryPage | w4_5_high_risk、domain_hardening |
| CAP-INV-016 | Rebuild reserved (authorised apply) | stock.reconcile, stock.reconcile.apply | APPROVAL_REQUIRED | InventoryPage | w4_5_high_risk、domain_hardening |
| CAP-INV-017 | 按库存身份和实际来源查询保护及释放历史 | stock.read, count.write | READ_ONLY_ELIGIBLE | ProtectionWorkbench | p0007_inventory_protection |
| CAP-MD-001 | Query product stock | stock.read | READ_ONLY_ELIGIBLE | 库存 / SKU 档案 | domain_hardening、security_context |
| CAP-MD-006 | Serial-number control | masterdata.write, stock.read | HUMAN_ONLY | 物料、收货与拣选，旧多件仅历史。单件流水用 INV-001 | p00055_serial_trace、p00055_cross_warehouse |
| CAP-MD-008 | Create inventory zone | masterdata.write | HUMAN_ONLY | 主数据 / MD-012 | domain_foundation、p00051_http_masterdata |
| CAP-MD-009 | Packaging specs and package conversion | masterdata.write | HUMAN_ONLY | entities | p00052_masterdata_packaging |
| CAP-MD-010 | UoM conversion maintenance | masterdata.write | HUMAN_ONLY | entities | p00052_masterdata_packaging |
| CAP-MD-011 | Batch and serial master data | masterdata.write | HUMAN_ONLY | InboundPage | p0007_shelf_life、p00052_masterdata_packaging |
| CAP-MD-012 | Warehouse structure maintenance | masterdata.write | HUMAN_ONLY | entities、lookups | p0007_combined、p0007_foundation |
| CAP-MD-013 | Product master data | masterdata.write | HUMAN_ONLY | entities、lookups | p0007_combined、p0007_shelf_life |
| CAP-MV-001 | Post transfer (conserving movement) | task.post | APPROVAL_REQUIRED | PutawayPage | p0007_supply、p0007_reports |
| CAP-MV-002 | Compensate a posted movement | task.compensate | APPROVAL_REQUIRED | ApprovalListPage、MovementApproval | w4_5_high_risk、p00051_approvals |
| CAP-MV-003 | Create transfer task | task.write | HUMAN_ONLY | OperationsPage | p0007_production_reservation、p00055_serial_trace |
| CAP-OPS-001 | 扫描、查询和预览业务标签及单据 | task.read | READ_ONLY_ELIGIBLE | PrintWorkbench | p0007_printing |
| CAP-OPS-002 | 登记业务打印及补打 | task.read, task.print | HUMAN_ONLY | PrintWorkbench | p0007_printing |
| CAP-OPS-003 | 查询任务可选执行人 | task.read | READ_ONLY_ELIGIBLE | TaskExecutor | p0007_task_roster |
| CAP-OUT-001 | Create outbound order | outbound.write | HUMAN_ONLY | OutboundPage | p0007_packing、p0007_dispatch |
| CAP-OUT-002 | Allocate outbound demand | outbound.allocate | HUMAN_ONLY | OutboundPage | p0007_packing、p0007_dispatch |
| CAP-OUT-003 | Reserve allocated stock | outbound.reserve | APPROVAL_REQUIRED | OutboundPage | p0007_packing、p0007_remaining |
| CAP-OUT-004 | Confirm and post a pick | task.execute, task.post | APPROVAL_REQUIRED | PickConfirmation、PutawayPage | p0007_packing、p0007_putback |
| CAP-OUT-005 | Ship staged stock | outbound.ship | APPROVAL_REQUIRED | DispatchOperations | p0007_packing、p0007_putback |
| CAP-OUT-008 | Cancel outbound order | outbound.cancel | APPROVAL_REQUIRED | OutboundPage | p0007_packing、p0007_remaining |
| CAP-OUT-009 | Query outbound order and bindings | outbound.read | READ_ONLY_ELIGIBLE | 出库及装箱 / WEB-002 | p00052_rework、p00054_rework |
| CAP-OUT-012 | Packing unit lifecycle | outbound.write | HUMAN_ONLY | PackingUnits | p0007_packing、p0007_putback |
| CAP-OUT-014 | Wave planning and zone picking | outbound.write | HUMAN_ONLY | StrategyPage | p00054_ops、p00054_rework |
| CAP-OUT-015 | 订单行履约与占用分析 | outbound.read | READ_ONLY_ELIGIBLE | Fulfilment | p0007_fulfilment、p0007_disposition |
| CAP-OUT-016 | 登记或解除订单未发原因 | outbound.write | HUMAN_ONLY | Fulfilment | p0007_fulfilment |
| CAP-OUT-017 | 核对出库剩余处置影响 | outbound.read, outbound.cancel | READ_ONLY_ELIGIBLE | Disposition | p0007_disposition、p0007_depallet_pack_chain |
| CAP-OUT-018 | 处理出库剩余需求或未预占计划 | outbound.read, outbound.cancel | APPROVAL_REQUIRED | Disposition | p0007_putback、p0007_disposition |
| CAP-OUT-019 | 发运实物复核与装卸交接 | outbound.read, outbound.ship | HUMAN_ONLY | DispatchOperations | p0007_dispatch |
| CAP-OUT-020 | 核对退拣实物和原货位 | outbound.read, outbound.cancel, task.execute, task.post | READ_ONLY_ELIGIBLE | Putback | p0007_putback、p0007_hu_pick_split |
| CAP-OUT-021 | 退拣回原货位并保留原单预占 | outbound.read, outbound.cancel, task.execute, task.post | APPROVAL_REQUIRED | Putback | p0007_putback、p0007_hu_pick_split |
| CAP-PA-004 | Create putaway task from demand | task.write | HUMAN_ONLY | PutawayPage | p0007_putaway、p0007_shelf_life |
| CAP-PA-005 | Post putaway task (stock movement) | task.post | APPROVAL_REQUIRED | PutawayPage | p0007_putaway、p0007_combined |
| CAP-PA-006 | Query task and placement state | task.read | READ_ONLY_ELIGIBLE | useCapabilityRead | p0007_production_execution、task_capabilities |
| CAP-PROD-001 | 按仓库货主查询工单与展开物料需求 | production.read | READ_ONLY_ELIGIBLE | ProductionPage | p0007_production |
| CAP-PROD-002 | 登记、修订、取消草稿及下达工单需求 | production.write | HUMAN_ONLY | ProductionPage | p0007_production |
| CAP-PROD-003 | 工单齐套与突发物料需求只读测算 | production.read, stock.read, inbound.read, outbound.read | READ_ONLY_ELIGIBLE | ProductionPage | p0007_production、p0007_production_reservation |
| CAP-PROD-004 | 按工单预占、补占及释放未执行占用 | production.write, stock.read | HUMAN_ONLY | ProductionPage | p0007_production_reservation |
| CAP-PROD-005 | 按工单备料、送达、交接、消耗与退料 | production.write, stock.read, task.execute, task.write, task.post | APPROVAL_REQUIRED | FeedPanel | p0007_production_notice、p0007_production_execution |
| CAP-PROD-006 | 核对生产可备实物与任务交接记录 | production.read, stock.read, task.read | READ_ONLY_ELIGIBLE | FeedPanel | p0007_production_execution |
| CAP-PROD-007 | 登记完工或制造退回并关联入库草稿 | production.write, inbound.write, stock.read, task.read | HUMAN_ONLY | NoticePanel | p0007_production_notice |
| CAP-PROD-008 | 按工单核实完工与退料入库进度 | production.read, inbound.read, stock.read | READ_ONLY_ELIGIBLE | NoticePanel | p0007_production_notice |
| CAP-PROD-009 | 预览生产停供与结单影响及处置历史 | production.read, stock.read, inbound.read, task.read | READ_ONLY_ELIGIBLE | Settlement | p0007_production_settlement |
| CAP-PROD-010 | 停止生产供料、撤销未实作需求或核清结单 | production.read, stock.read, inbound.read, task.read, production.close | HUMAN_ONLY | Settlement | p0007_production_settlement |
| CAP-RES-008 | Warehouse resource hierarchy and physical attributes | masterdata.write | HUMAN_ONLY | 主数据与布局设计 | p0007_config_fields、p0007_review_guards |
| CAP-RES-009 | Location availability and legal storage candidates | stock.read | READ_ONLY_ELIGIBLE | 布局、入位与库存查询 | p00053_resources、p00053_business_paths |
| CAP-RES-010 | Physical stacking configuration and occupancy | hu.write | HUMAN_ONLY | InventoryPage | p00053_stacking |
| CAP-RES-011 | Accessibility and removal tasks | task.write | HUMAN_ONLY | OperationsPage | p00053_stacking、p00053_business_paths |
| CAP-RES-012 | Warehouse space model and distances | masterdata.write | HUMAN_ONLY | 布局设计与距离策略 | p00054_space_abc_slotting |
| CAP-RES-013 | Putaway recommendation with scoring | stock.read | READ_ONLY_ELIGIBLE | StrategyPage | p00054_acceptance、p00054_space_abc_slotting |
| CAP-RES-014 | Layout optimisation and relocation planning | task.write | HUMAN_ONLY | StrategyPage | p00054_ops、p00054_acceptance |
| CAP-RET-001 | Create customer return (against a shipment) | return.write | HUMAN_ONLY | Execution | p0007_metrics、p0007_packing |
| CAP-RET-002 | Create and post a supplier return | return.supplier | APPROVAL_REQUIRED | Execution、ReversePage | p0007_metrics、p0007_reverse |
| CAP-RET-003 | Receive a customer return into quarantine | return.receive | APPROVAL_REQUIRED | Execution | p0007_metrics、p0007_packing |
| CAP-RET-004 | Scrap stock (authorised) | return.scrap | APPROVAL_REQUIRED | ApprovalExecutePage、Execution、IncidentsPage、ReversePage | p0007_reverse、p0007_incidents |
| CAP-RET-005 | Quality decision (quarantine → available/blocked) | return.quality | APPROVAL_REQUIRED | InspectionForm、InspectionPage、ReversePage | p0007_putaway、p0007_inspection |
| CAP-RET-006 | Query return and reverse documents | return.read | READ_ONLY_ELIGIBLE | 逆向 / RET-007 | w4_read_authorization、p00051_http_returns_inventory |
| CAP-RET-007 | 查询可退来源、占用额度与逆向凭证 | return.read | READ_ONLY_ELIGIBLE | Execution | p0007_reverse |
| CAP-RET-008 | 客户退货拒收、取消余量和关闭 | return.write | HUMAN_ONLY | Execution | p0007_reverse |
| CAP-RET-009 | 按原批准数量执行退供拣发与反馈 | return.supplier | APPROVAL_REQUIRED | Execution | p0007_reverse |
| CAP-RET-010 | 客户实收检验、恢复或转不合格 | return.quality | APPROVAL_REQUIRED | Execution | p0007_reverse |
| CAP-RPT-001 | Operations overview | stock.read, task.read, inbound.read, outbound.read | READ_ONLY_ELIGIBLE | ApprovalExecutePage、DashboardPage | 查场景矩阵 |
| CAP-RPT-002 | 历史时点、收发存和模拟库龄 | stock.read | READ_ONLY_ELIGIBLE | History | p0007_stock_history |
| CAP-RPT-003 | 按期间统计生产实耗 | stock.read, production.read | READ_ONLY_ELIGIBLE | History | p0007_stock_history |
| CAP-RPT-004 | 突发订单和生产供需测算 | stock.read, production.read, inbound.read, outbound.read, task.read | READ_ONLY_ELIGIBLE | Supply | p0007_supply、p0007_combined |
| CAP-RPT-005 | 入库达成、收货实绩 | inbound.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-006 | 出库履约 | outbound.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-007 | 任务与人员效率 | task.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-008 | 盘点准确率 | count.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-009 | 异常与损耗 | incident.read, stock.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics、p0007_combined |
| CAP-RPT-010 | 质量转换 | stock.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | 查场景矩阵 |
| CAP-RPT-011 | 客户退回、供应商退回 | return.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-012 | 工单供料 | production.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-013 | 制造退料与完工 | production.read, inbound.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-014 | 单据审批时效 | approval.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_metrics |
| CAP-RPT-015 | 库存健康与载具绑定 | stock.read | READ_ONLY_ELIGIBLE | History | p0007_stock_history |
| CAP-RPT-016 | 生产交换 | integration.read, production.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_integration |
| CAP-RPT-017 | 供应交换 | integration.read, inbound.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | 查场景矩阵 |
| CAP-RPT-018 | 库存对账 | integration.read, stock.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | 查场景矩阵 |
| CAP-RPT-019 | 设备反馈 | integration.read, task.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | 查场景矩阵 |
| CAP-RPT-020 | 载具流转 | stock.read | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_carriers |
| CAP-RPT-021 | 货主空载具记录 | carrier.write | READ_ONLY_ELIGIBLE | Metrics / metricBooks | p0007_carriers |
| CAP-RPT-022 | 物料综合档案 | stock.read, production.read, inbound.read, outbound.read, task.read | READ_ONLY_ELIGIBLE | MaterialProfile | p0007_profile |
| CAP-TASK-002 | Task and document lifecycle | task.read | READ_ONLY_ELIGIBLE | 任务中心与单据详情 | p00055_cross_warehouse |
| CAP-TASK-004 | Pause / resume / exception / takeover | task.execute | HUMAN_ONLY | PutawayPage | p0007_putaway、p0007_task_roster |
| CAP-TASK-005 | Execution evidence, takeovers and loss handling | task.execute, task.read | APPROVAL_REQUIRED | ApprovalListPage、MovementApproval | p0007_reports、p0007_transfer_remainder |
| CAP-TASK-008 | Assign a warehouse task | task.write | HUMAN_ONLY | PutawayPage | p0007_packing、p0007_putaway |
| CAP-TASK-009 | Cancel a warehouse task | task.write | HUMAN_ONLY | PutawayPage | p0007_putaway、p0007_transfer_remainder |
| CAP-TASK-010 | Confirm task line (field fact) | task.execute | HUMAN_ONLY | PutawayPage | p0007_putaway、p0007_shelf_life |
| CAP-TASK-011 | Start movement (in-transit protection) | task.execute | HUMAN_ONLY | OperationsPage | p0007_production_reservation、p00055_serial_trace |
| CAP-TASK-012 | Diagnose a stalled movement | task.read | READ_ONLY_ELIGIBLE | OperationsPage、TaskCenterPage | w4_read_authorization、p00051_capability_http_matrix |
| CAP-WEB-001 | Inbound document console | inbound.read | READ_ONLY_ELIGIBLE | InboundPage、PutawayPage、console | p0007_putaway、p0007_receipt |
| CAP-WEB-002 | Outbound document console | outbound.read | READ_ONLY_ELIGIBLE | OutboundPage、console | p0007_putback、p0007_dispatch |
| CAP-WEB-003 | Stock workbench | stock.read | READ_ONLY_ELIGIBLE | IdentityPicker、console | p0007_inspection、p0007_shelf_life |
| CAP-WEB-004 | Task centre | task.read | READ_ONLY_ELIGIBLE | console | p0007_putaway、p0007_reports |
| CAP-WEB-005 | Counting console | count.read | READ_ONLY_ELIGIBLE | console | p0007_count_evidence、p0007_counting_closure |
| CAP-WEB-006 | Returns console | return.read | READ_ONLY_ELIGIBLE | console | 查场景矩阵 |
| CAP-WEB-007 | Movement and transfer console | task.read | READ_ONLY_ELIGIBLE | console | 查场景矩阵 |
| CAP-WEB-008 | Business object picker | stock.read | READ_ONLY_ELIGIBLE | InventoryPage、console | p00063_query |
| CAP-WEB-009 | Operational reports | stock.read | READ_ONLY_ELIGIBLE | console | p0007_putaway、p0007_reports |
| CAP-WEB-010 | Create shipment from staged bindings | outbound.ship | HUMAN_ONLY | OutboundPage | p0007_packing、p0007_putback |
| CAP-WEB-011 | 结束本批收货或正常关闭 | inbound.receive | HUMAN_ONLY | InboundPage | p0007_arrival、p0007_receipt |
| CAP-WEB-012 | Close a shipped outbound order | outbound.write | HUMAN_ONLY | OutboundPage | p0007_remaining |
| CAP-WEB-013 | Dispatch an inbound order | inbound.write | HUMAN_ONLY | InboundPage | p0007_shelf_life、p0007_document_review |
| CAP-WEB-014 | Create a pick task from reserved allocations | task.write | HUMAN_ONLY | OutboundPage | p0007_remaining、p0007_disposition |
| CAP-WEB-015 | Create a transfer order (internal move or cross-warehouse) | task.write | HUMAN_ONLY | OperationsPage | p00063_authz |
| CAP-WEB-016 | Handling-unit lifecycle | hu.write | APPROVAL_REQUIRED | InventoryPage | p0007_packing、p0007_putback |
| CAP-WEB-017 | Create a receiving dock or staging position | masterdata.write | HUMAN_ONLY | 主数据库位与布局设计 | 查场景矩阵 |
