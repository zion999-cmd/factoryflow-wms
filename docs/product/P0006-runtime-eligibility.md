# P0006.5 运行时逐项资格（0083）

按 D0033、D0059 与实际注册表核对。222 项中查询 88、数字提案 36、独立审批 2、人工或值守专用 96。此表覆盖内部助手和委托代理。权限列为必要条件，代理权限与范围取交集。具体业务授权、整单范围、原契约校验和审批仍生效。人工类包含值守专用服务，不注册为模型工具。新能力默认拒绝。

查询允许直接读取，数字提案由本人或有效委托人按不可改写的计划确认。独立审批在原审批入口执行，不能用计划确认代替。原始 MCP 工具只提供查询和审批申请路径，数字提案经 plan_catalog 发现、生成计划后继续。混合接口只开放表中动词，其他动词仍属人工。

| 能力 | 业务 | 必要权限 | 运行方式 | 边界或原因 |
|---|---|---|---|---|
| CAP-VAS-001 | 增值作业与实绩 | task.read, stock.read | 查询 | 授权任务与现场证据 |
| CAP-VAS-002 | 下达或取消增值任务 | task.read, stock.read, task.write | 人工 | 按实物计划组织 |
| CAP-VAS-003 | 认领、报告异常或登记贴标检查 | task.read, stock.read, task.execute | 人工 | 本人核实，换装认领另查过账与容器权限 |
| CAP-VAS-004 | 同位换装或简单组合 | task.read, stock.read, task.execute, task.post, hu.write | 人工 | 实际转换，仅限认领人 |
| CAP-AIM-001 | 模型登记、版本及运行诊断 | admin.model, admin.identity | 人工 | 全局管理，匿名统计 |
| CAP-AIM-002 | 检测模型连接及工具兼容性 | admin.model, admin.identity | 人工 | 全局本人，固定探测 |
| CAP-AIM-003 | 发布模型或停用推理 | admin.model, admin.identity | 人工 | 全局本人，启用须核对检测版本 |
| CAP-AIM-004 | 核对本人模型与发送范围 | copilot.use | 人工 | 使用人核对，远程另需逐次授权 |
| CAP-KB-001 | 检索产品规则、岗位与操作手册 | copilot.use | 查询 | 授权参考，不提供实时事实 |
| CAP-KB-002 | 核实知识包与发布历史 | admin.knowledge, admin.identity | 人工 | 全局本人，核对来源与适用版本 |
| CAP-KB-003 | 发布已核实的知识包 | admin.knowledge, admin.identity | 人工 | 全局本人，核对版本和知识包摘要 |
| CAP-SCH-001 | 查看值守排程与发布影响 | schedule.read | 人工 | 本人主管按来源授权 |
| CAP-SCH-002 | 发布、暂停或补跑值守 | schedule.manage | 人工 | 责任签发需本人 |
| CAP-SCH-003 | 领取到期值守票据 | schedule.run | 人工 | 限值守服务 |
| CAP-SCH-005 | 确认整位盘点建议并冻结 | count.read, count.write, outbound.read, schedule.manage, schedule.read, stock.read | 人工 | 由盘点主管本人确认 |
| CAP-SCH-004 | 按票据执行到期值守 | schedule.run | 人工 | 限值守服务，禁止现场执行 |
| CAP-OPEN-001 | 期初预演 | stock.read, opening.post | 人工 | 完整旧账凭证与两份原始表 |
| CAP-OPEN-002 | 期初建账 | stock.read, opening.post | 人工 | 独立审批后本人确认停写，冻结另需 count.write，销售另需 outbound.read、allocate、reserve |
| CAP-OPEN-003 | 期初凭证与流水 | stock.read, opening.post | 查询 | 按本仓货主读取原始回执 |
| CAP-KIT-001 | 组合批次追溯 | stock.read | 查询 | 授权成套及组件批次 |
| CAP-KIT-002 | 组拆套转换 | stock.read, kit.execute | 人工 | 现场实作，另需独立审批 |
| CAP-XD-001 | 按实收查询可匹配出库需求 | inbound.read, outbound.read, stock.read | 查询 | 按收货份额和授权核对 |
| CAP-XD-002 | 绑定越库与预占 | inbound.read, outbound.read, stock.read, outbound.allocate, outbound.reserve | 人工 | 按实收和订单核对占用 |
| CAP-XD-003 | 解除越库预占 | inbound.read, outbound.read, stock.read, outbound.cancel | 人工 | 核实任务、实物及未发数量 |
| CAP-ALR-001 | 查询岗位风险与预警 | alert.read | 查询 | 按授权只读 |
| CAP-ALR-002 | 发布预警规则与重新分派 | alert.read, alert.configure | 人工 | 责任分派、通知或解除告警须岗位核实 |
| CAP-ALR-003 | 检查已发布规则并通知责任人 | alert.read, alert.scan | 人工 | 责任分派、通知或解除告警须岗位核实 |
| CAP-ALR-004 | 登记处置和复查解除 | alert.read, alert.handle | 人工 | 责任分派、通知或解除告警须岗位核实 |
| CAP-ANA-001 | 查询 ABC 分类与周转依据 | stock.read | 查询 | class_of, list |
| CAP-ANA-002 | 计算 ABC 分类或维护人工分级 | stock.read, strategy.manage | 人工 | 策略管理须本人核实 |
| CAP-AUD-003 | Business status and execution history | stock.read | 查询 | 按授权只读 |
| CAP-AUD-004 | Original and compensating command trace | stock.read | 查询 | 按授权只读 |
| CAP-CFG-001 | Business definitions (read) | masterdata.read | 查询 | 按授权只读 |
| CAP-CFG-002 | Business definitions (maintain) | config.manage | 人工 | 安全配置、权限或系统治理，必选策略只允许全局配置人员本人变更 |
| CAP-CFG-003 | Master data query | masterdata.read | 查询 | 按授权只读 |
| CAP-CFG-004 | Configuration impact preview | masterdata.write | 查询 | 按授权只读 |
| CAP-CFG-005 | Initialisation templates and checks | masterdata.read | 查询 | 按授权只读 |
| CAP-CFG-006 | Apply an initialisation template | config.manage, masterdata.write | 人工 | 安全配置、权限或系统治理 |
| CAP-CFG-007 | Business partners (maintain) | masterdata.write | 数字提案 | create |
| CAP-CFG-008 | Master data import preview | masterdata.write | 人工 | 安全配置、权限或系统治理 |
| CAP-CFG-009 | Master data import apply | masterdata.write | 人工 | 安全配置、权限或系统治理 |
| CAP-CNT-001 | Open count plan (freezes the area) | count.write | 数字提案 | 开盘会冻结整个范围，须明确确认 |
| CAP-CNT-002 | Record a count result | count.execute | 人工 | 现场确认、实际过账或实物处置 |
| CAP-CNT-003 | Review a variance | count.review | 人工 | 独立判断或本人签核，不可代决 |
| CAP-CNT-008 | Query count plan and evidence | count.read | 查询 | 按授权只读 |
| CAP-CNT-009 | Approve an adjustment (authorised) | count.approve | 人工 | 独立判断或本人签核，不可代决 |
| CAP-CNT-010 | Post a count adjustment | count.post | 人工 | 现场确认、实际过账或实物处置 |
| CAP-CNT-011 | Close or cancel a count plan | count.write | 人工 | 混合治理、终止或撤销，保留原岗位入口 |
| CAP-CNT-012 | Count worklist (blind execution view) | count.execute | 查询 | 按授权只读 |
| CAP-CNT-013 | Count progress and accuracy | count.read | 查询 | 按授权只读 |
| CAP-CNT-014 | Assign a count task | count.write | 数字提案 | 确认计划后执行 |
| CAP-CNT-015 | Claim a count task | count.execute | 人工 | 现场确认、实际过账或实物处置 |
| CAP-DOC-001 | 业务审批待办与已处理记录 | approval.read | 查询 | 按授权只读 |
| CAP-DOC-002 | 入库单送审、撤回和催办 | inbound.write | 数字提案 | remind, submit, withdraw |
| CAP-DOC-003 | 出库单送审、撤回和催办 | outbound.write | 数字提案 | remind, submit, withdraw |
| CAP-DOC-004 | 当前步骤的本人签核 | approval.decide | 人工 | 独立判断或本人签核，不可代决 |
| CAP-DOC-005 | 审批岗位、条件及规则变更预览 | config.manage | 人工 | 安全配置、权限或系统治理 |
| CAP-DOC-006 | 按已核对的影响应用审批规则 | config.manage | 人工 | 安全配置、权限或系统治理 |
| CAP-DOC-007 | 入库单签核进度与历史 | inbound.read | 查询 | 按授权只读 |
| CAP-DOC-008 | 出库单签核进度与历史 | outbound.read | 查询 | 按授权只读 |
| CAP-DOC-009 | 生产需求送审、撤回和催办 | production.write | 数字提案 | remind, submit, withdraw |
| CAP-DOC-010 | 生产需求签核进度与历史 | production.read | 查询 | 按授权只读 |
| CAP-DSN-001 | Warehouse structure read | designer.read | 查询 | 按授权只读 |
| CAP-DSN-002 | Design preview | designer.read | 查询 | 按授权只读 |
| CAP-DSN-003 | Design apply | designer.write | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-DSN-004 | Design drafts and underlays (read) | designer.read | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-DSN-005 | Designer spreadsheet exchange | designer.write | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-DSN-006 | DXF underlay parsing | designer.read | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-DSN-007 | Designer occupancy view | designer.read | 查询 | 按授权只读 |
| CAP-DSN-008 | Location labels | designer.read | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-DSN-009 | Design drafts, underlays and withdrawal (write) | designer.write | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-HU-007 | Query HU contents | stock.read | 查询 | 按授权只读 |
| CAP-HU-008 | Maintain HU types | hu.write | 数字提案 | create |
| CAP-HU-009 | Carrier lifecycle | carrier.write | 数字提案 | register |
| CAP-IE-006 | 补货策略和交接任务查询 | task.read, stock.read | 查询 | 原单策略及移交记录 |
| CAP-IE-007 | 确认补货或退回储备位的实物移交 | task.read, stock.read, task.execute, task.post | 人工 | 本人确认实物交接 |
| CAP-IE-001 | Replenishment and put-back | task.write | 数字提案 | create_task, evaluate |
| CAP-IE-002 | Stock freeze and unfreeze | count.write | 人工 | 占用、冻结或解除保护须岗位复核 |
| CAP-IE-003 | Quality-status conversion | return.quality | 人工 | 现场确认、实际过账或实物处置 |
| CAP-IE-005 | Cross-warehouse receipt and return to source | task.execute, task.post | 人工 | 现场确认、实际过账或实物处置 |
| CAP-IGW-001 | 接收外部意图、投递结果和登记回执 | integration.exchange | 人工 | 安全配置、权限或系统治理 |
| CAP-IGW-002 | 查询集成运行、查看消息和测试映射 | integration.read | 人工 | 安全配置、权限或系统治理 |
| CAP-IGW-003 | 发布或回退路由版本 | integration.read, integration.configure | 人工 | 安全配置、权限或系统治理 |
| CAP-IGW-004 | 执行业务消息、重试、拒绝或复核结果 | integration.read, integration.process | 人工 | 安全配置、权限或系统治理 |
| CAP-IN-005 | Query inbound documents | inbound.read | 查询 | 按授权只读 |
| CAP-IN-006 | Create inbound order (demand) | inbound.write | 数字提案 | 确认计划后执行 |
| CAP-IN-007 | Register arrival | inbound.receive | 人工 | 现场确认、实际过账或实物处置 |
| CAP-IN-008 | Confirm receipt line | inbound.receive | 人工 | 现场确认、实际过账或实物处置 |
| CAP-IN-009 | Query receipt variances | inbound.read | 查询 | 按授权只读 |
| CAP-IN-010 | Decide a receipt variance | inbound.decide | 人工 | 独立判断或本人签核，不可代决 |
| CAP-IN-011 | Accept over-receipt (authorised) | inbound.decide.over_receipt | 人工 | 现场确认、实际过账或实物处置 |
| CAP-IN-012 | 批准后短收并关闭入库需求 | inbound.receive | 独立审批 | 短收影响摘要、原因及原申请必须有效 |
| CAP-IN-013 | 核对原单短收影响与本人申请 | inbound.receive | 查询 | 按授权只读 |
| CAP-IN-014 | 安排到货、调整预约、撤销或登记实到 | inbound.receive | 数字提案 | cancel, create, revise |
| CAP-IN-015 | 到货计划及月台预约进度 | inbound.read | 查询 | 按授权只读 |
| CAP-INC-001 | 查询库存异常与处置历史 | incident.read, stock.read | 查询 | 按授权只读 |
| CAP-INC-002 | 登记隔离、调查、恢复、实物处置与结案 | incident.read, stock.read, incident.write, count.write | 人工 | 现场确认、实际过账或实物处置 |
| CAP-INC-003 | 独立判定异常恢复、换装、报废或退回重查 | incident.read, stock.read, incident.decide | 人工 | 独立判断或本人签核，不可代决 |
| CAP-INC-004 | 按异常判定实际装入或更换容器 | incident.read, stock.read, incident.write, count.write, hu.write | 人工 | 现场确认、实际过账或实物处置 |
| CAP-INV-001 | Business trace of stock facts | stock.read | 查询 | 按授权只读 |
| CAP-INV-008 | Reservations follow the stock | stock.read, stock.reconcile | 查询 | 按授权只读 |
| CAP-INV-011 | In-transit stock management | task.read | 查询 | 按授权只读 |
| CAP-INV-012 | Position discrepancy reconciliation | stock.reconcile | 人工 | 现场确认、实际过账或实物处置 |
| CAP-INV-014 | Query available quantity | stock.read | 查询 | 按授权只读 |
| CAP-INV-015 | Rebuild reserved (dry run) | stock.read, stock.reconcile | 人工 | 安全配置、权限或系统治理 |
| CAP-INV-016 | Rebuild reserved (authorised apply) | stock.reconcile, stock.reconcile.apply | 人工 | 安全配置、权限或系统治理 |
| CAP-INV-017 | 按库存身份和实际来源查询保护及释放历史 | stock.read, count.write | 查询 | 按授权只读 |
| CAP-MD-001 | Query product stock | stock.read | 查询 | 按授权只读 |
| CAP-MD-006 | Serial-number control | masterdata.write, stock.read | 人工 | 安全配置、权限或系统治理 |
| CAP-MD-008 | Create inventory zone | masterdata.write | 人工 | 安全配置、权限或系统治理 |
| CAP-MD-009 | Packaging specs and package conversion | masterdata.write | 数字提案 | create |
| CAP-MD-010 | UoM conversion maintenance | masterdata.write | 数字提案 | create |
| CAP-MD-011 | Batch and serial master data | masterdata.write | 数字提案 | create_lot |
| CAP-MD-012 | Warehouse structure maintenance | masterdata.write | 数字提案 | create |
| CAP-MD-013 | Product master data | masterdata.write | 数字提案 | create |
| CAP-MV-001 | Post transfer (conserving movement) | task.post | 人工 | 现场确认、实际过账或实物处置 |
| CAP-MV-002 | Compensate a posted movement | task.compensate | 人工 | 现场确认、实际过账或实物处置 |
| CAP-MV-003 | Create transfer task | task.write | 数字提案 | 确认计划后执行 |
| CAP-OPS-001 | 扫描、查询和预览业务标签及单据 | task.read | 人工 | 现场确认、实际过账或实物处置 |
| CAP-OPS-002 | 登记业务打印及补打 | task.read, task.print | 人工 | 现场确认、实际过账或实物处置 |
| CAP-OPS-003 | 查询任务可选执行人 | task.read | 查询 | 按授权只读 |
| CAP-OUT-001 | Create outbound order | outbound.write | 数字提案 | 确认计划后执行 |
| CAP-OUT-002 | Allocate outbound demand | outbound.allocate | 数字提案 | 仅生成分配，不代替确认预占 |
| CAP-OUT-003 | Reserve allocated stock | outbound.reserve | 人工 | 占用、冻结或解除保护须岗位复核 |
| CAP-OUT-004 | Confirm and post a pick | task.execute, task.post | 人工 | 现场确认、实际过账或实物处置 |
| CAP-OUT-005 | Ship staged stock | outbound.ship | 人工 | 现场确认、实际过账或实物处置 |
| CAP-OUT-008 | Cancel outbound order | outbound.cancel | 人工 | 占用、冻结或解除保护须岗位复核 |
| CAP-OUT-009 | Query outbound order and bindings | outbound.read | 查询 | 按授权只读 |
| CAP-OUT-012 | Packing unit lifecycle | outbound.write | 人工 | 现场确认、实际过账或实物处置 |
| CAP-OUT-022 | 波次接续与拣选实绩 | outbound.read, task.read | 查询 | 授权范围内波次与任务 |
| CAP-OUT-014 | Wave planning and zone picking | outbound.write, outbound.read | 数字提案 | add_orders, create, preview, remove_order |
| CAP-OUT-015 | 订单行履约与占用分析 | outbound.read | 查询 | 按授权只读 |
| CAP-OUT-016 | 登记或解除订单未发原因 | outbound.write | 数字提案 | 确认计划后执行 |
| CAP-OUT-017 | 核对出库剩余处置影响 | outbound.read, outbound.cancel | 查询 | 按授权只读 |
| CAP-OUT-018 | 处理出库剩余需求或未预占计划 | outbound.read, outbound.cancel | 人工 | 占用、冻结或解除保护须岗位复核 |
| CAP-OUT-019 | 发运实物复核与装卸交接 | outbound.read, outbound.ship | 人工 | 现场确认、实际过账或实物处置 |
| CAP-OUT-020 | 核对退拣实物和原货位 | outbound.read, outbound.cancel, task.execute, task.post | 查询 | 按授权只读 |
| CAP-OUT-021 | 退拣回原货位并保留原单预占 | outbound.read, outbound.cancel, task.execute, task.post | 人工 | 现场确认、实际过账或实物处置 |
| CAP-PA-004 | Create putaway task from demand | task.write | 数字提案 | 确认计划后执行 |
| CAP-PA-005 | Post putaway task (stock movement) | task.post | 人工 | 现场确认、实际过账或实物处置 |
| CAP-PA-006 | Query task and placement state | task.read | 查询 | 按授权只读 |
| CAP-PROD-001 | 按仓库货主查询工单与展开物料需求 | production.read | 查询 | 按授权只读 |
| CAP-PROD-002 | 登记、修订、取消草稿及下达工单需求 | production.write | 数字提案 | create, release, revise，委托人逐计划确认，仍核本版审批 |
| CAP-PROD-003 | 工单齐套与突发物料需求只读测算 | production.read, stock.read, inbound.read, outbound.read | 查询 | 按授权只读 |
| CAP-PROD-004 | 按工单预占、补占及释放未执行占用 | production.write, stock.read | 人工 | 占用、冻结或解除保护须岗位复核 |
| CAP-PROD-005 | 按工单备料、送达、交接、消耗与退料 | production.write, stock.read, task.execute, task.write, task.post | 数字提案 | 仅 prepare，不代送达、领用或消耗 |
| CAP-PROD-006 | 核对生产可备实物与任务交接记录 | production.read, stock.read, task.read | 查询 | 按授权只读 |
| CAP-PROD-007 | 登记完工或制造退回并关联入库草稿 | production.write, inbound.write, stock.read, task.read | 人工 | 现场确认、实际过账或实物处置 |
| CAP-PROD-008 | 按工单核实完工与退料入库进度 | production.read, inbound.read, stock.read | 查询 | 按授权只读 |
| CAP-PROD-009 | 预览生产停供与结单影响及处置历史 | production.read, stock.read, inbound.read, task.read | 查询 | 按授权只读 |
| CAP-PROD-010 | 停止生产供料、撤销未实作需求或核清结单 | production.read, stock.read, inbound.read, task.read, production.close | 人工 | 占用、冻结或解除保护须岗位复核 |
| CAP-RES-008 | Warehouse resource hierarchy and physical attributes | masterdata.write | 数字提案 | create_aisle, create_rack, create_workstation |
| CAP-RES-009 | Location availability and legal storage candidates | stock.read | 查询 | 按授权只读 |
| CAP-RES-010 | Physical stacking configuration and occupancy | hu.write | 人工 | 现场确认、实际过账或实物处置 |
| CAP-RES-011 | Accessibility and removal tasks | task.write | 数字提案 | create_removal_task, plan |
| CAP-RES-012 | Warehouse space model and distances | masterdata.write | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-RES-013 | 查询上架策略、路由、工位及推荐合法库位 | stock.read | 查询 | get_config, recommend, route, stations |
| CAP-RES-014 | Layout optimisation and relocation planning | task.write | 人工 | 设计资源、图纸或文件需人工核验 |
| CAP-RES-015 | 按版本修改上架评分和库区路由 | stock.read, strategy.manage | 人工 | 配置变更须本人核实，本人按原方案发布，启用企业流程时另须独立审批 |
| CAP-RET-001 | Create customer return (against a shipment) | return.write | 数字提案 | 确认计划后执行，确认执行时重新核实企业原因要求及所选版本 |
| CAP-RET-002 | Create and post a supplier return | return.supplier | 人工 | 现场确认、实际过账或实物处置 |
| CAP-RET-003 | Receive a customer return into quarantine | return.receive | 人工 | 现场确认、实际过账或实物处置 |
| CAP-RET-004 | Scrap stock (authorised) | return.scrap | 独立审批 | 仅 post=false，不报废过账 |
| CAP-RET-005 | Quality decision (quarantine → available/blocked) | return.quality | 人工 | 独立判断或本人签核，不可代决 |
| CAP-RET-006 | Query return and reverse documents | return.read | 查询 | 按授权只读 |
| CAP-RET-007 | 查询可退来源、占用额度与逆向凭证 | return.read | 查询 | 按授权只读 |
| CAP-RET-008 | 客户退货拒收、取消余量和关闭 | return.write | 人工 | 混合治理、终止或撤销，保留原岗位入口 |
| CAP-RET-009 | 按原批准数量执行退供拣发与反馈 | return.supplier | 人工 | 现场确认、实际过账或实物处置 |
| CAP-RET-010 | 客户实收检验、恢复或转不合格 | return.quality | 人工 | 独立判断或本人签核，不可代决 |
| CAP-RPT-001 | Operations overview | stock.read, task.read, inbound.read, outbound.read | 查询 | 按授权只读 |
| CAP-RPT-002 | 历史时点、收发存和模拟库龄 | stock.read | 查询 | 按授权只读 |
| CAP-RPT-003 | 按期间统计生产实耗 | stock.read, production.read | 查询 | 按授权只读 |
| CAP-RPT-004 | 突发订单和生产供需测算 | stock.read, production.read, inbound.read, outbound.read, task.read | 查询 | 按授权只读 |
| CAP-RPT-005 | 入库达成、收货实绩 | inbound.read | 查询 | 按授权只读 |
| CAP-RPT-006 | 出库履约 | outbound.read | 查询 | 按授权只读 |
| CAP-RPT-007 | 任务与人员效率 | task.read | 查询 | 按授权只读 |
| CAP-RPT-008 | 盘点准确率 | count.read | 查询 | 按授权只读 |
| CAP-RPT-009 | 异常与损耗 | incident.read, stock.read | 查询 | 按授权只读 |
| CAP-RPT-010 | 质量转换 | stock.read | 查询 | 按授权只读 |
| CAP-RPT-011 | 客户退回、供应商退回 | return.read | 查询 | 按授权只读 |
| CAP-RPT-012 | 工单供料 | production.read | 查询 | 按授权只读 |
| CAP-RPT-013 | 制造退料与完工 | production.read, inbound.read | 查询 | 按授权只读 |
| CAP-RPT-014 | 单据审批时效 | approval.read | 查询 | 按授权只读 |
| CAP-RPT-015 | 库存健康与载具绑定 | stock.read | 查询 | 按授权只读 |
| CAP-RPT-016 | 生产交换 | integration.read, production.read | 查询 | 按授权只读 |
| CAP-RPT-017 | 供应交换 | integration.read, inbound.read | 查询 | 按授权只读 |
| CAP-RPT-018 | 库存对账 | integration.read, stock.read | 查询 | 按授权只读 |
| CAP-RPT-019 | 设备反馈 | integration.read, task.read | 查询 | 按授权只读 |
| CAP-RPT-020 | 载具流转 | stock.read | 查询 | 按授权只读 |
| CAP-RPT-021 | 货主空载具记录 | carrier.write | 查询 | 按授权只读 |
| CAP-RPT-022 | 物料综合档案 | stock.read, production.read, inbound.read, outbound.read, task.read | 查询 | 按授权只读 |
| CAP-RPT-023 | 受控报表设计与查询 | stock.read | 查询 | 视数据集追加原主题全部权限 |
| CAP-RPT-024 | 报表模板、运行证据与排程预演 | stock.read | 查询 | 仅 library。按数据集追加全部业务权限 |
| CAP-RPT-025 | 维护报表、生成文件与管理排程 | report.design, stock.read | 数字提案 | 仅 save 新个人模板，版本 0，非共享非归档，须本人确认。其他动作限原岗位 |
| CAP-RPT-026 | 企业对账查询、预览及导出 | masterdata.read, report.statement, return.read, stock.read | 查询 | 仅查伙伴、模板、批次和明细，按方向验读权 |
| CAP-RPT-027 | 发布对账模板与导入对账单 | masterdata.read, report.statement, return.read, stock.read | 人工 | 按方向验读权，发布需共享权，导入需文件权 |
| CAP-RPT-028 | 独立复核对账批次 | masterdata.read, report.statement, report.verify, return.read, stock.read | 人工 | 按方向验读权，导入人不得复核 |
| CAP-TASK-002 | Task and document lifecycle | task.read | 查询 | 按授权只读 |
| CAP-TASK-004 | Pause / resume / exception / takeover | task.execute | 人工 | 现场确认、实际过账或实物处置 |
| CAP-TASK-005 | Execution evidence, takeovers and loss handling | task.execute, task.read | 人工 | 现场确认、实际过账或实物处置 |
| CAP-TASK-008 | Assign a warehouse task | task.write | 数字提案 | 另需 task.read，仅整单合格人员和未分派任务 |
| CAP-TASK-009 | Cancel a warehouse task | task.write | 人工 | 混合治理、终止或撤销，保留原岗位入口 |
| CAP-TASK-010 | Confirm task line (field fact) | task.execute | 人工 | 现场确认、实际过账或实物处置 |
| CAP-TASK-011 | Start movement (in-transit protection) | task.execute | 人工 | 现场确认、实际过账或实物处置 |
| CAP-TASK-012 | Diagnose a stalled movement | task.read | 查询 | 按授权只读 |
| CAP-WEB-001 | Inbound document console | inbound.read | 查询 | 按授权只读 |
| CAP-WEB-002 | Outbound document console | outbound.read | 查询 | 按授权只读 |
| CAP-WEB-003 | Stock workbench | stock.read | 查询 | 按授权只读 |
| CAP-WEB-004 | Task centre | task.read | 查询 | 按授权只读 |
| CAP-WEB-005 | Counting console | count.read | 查询 | 按授权只读 |
| CAP-WEB-006 | Returns console | return.read | 查询 | 按授权只读 |
| CAP-WEB-007 | Movement and transfer console | task.read | 查询 | 按授权只读 |
| CAP-WEB-008 | Business object picker | stock.read | 查询 | 按授权只读 |
| CAP-WEB-009 | Operational reports | stock.read | 查询 | 按授权只读 |
| CAP-WEB-010 | Create shipment from staged bindings | outbound.ship | 数字提案 | 确认计划后执行 |
| CAP-WEB-011 | 结束本批收货或正常关闭 | inbound.receive | 人工 | 现场确认、实际过账或实物处置 |
| CAP-WEB-012 | Close a shipped outbound order | outbound.write | 数字提案 | 确认计划后执行 |
| CAP-WEB-013 | Dispatch an inbound order | inbound.write | 数字提案 | 确认计划后执行 |
| CAP-WEB-014 | Create a pick task from reserved allocations | task.write | 数字提案 | 确认计划后执行 |
| CAP-WEB-015 | Create a transfer order (internal move or cross-warehouse) | task.write | 数字提案 | 确认计划后执行 |
| CAP-WEB-016 | Handling-unit lifecycle | hu.write | 数字提案 | create |
| CAP-WEB-017 | Create a receiving dock or staging position | masterdata.write | 数字提案 | 确认计划后执行 |
