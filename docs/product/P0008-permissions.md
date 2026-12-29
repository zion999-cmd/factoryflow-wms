# 岗位与动作授权对照

[产品主地图](FactoryFlow-product-map.md)附表。用 backend/.venv/bin/python tools/wms-ops/permission_matrix.py 更新，make capabilities 核对。依据当前模板生成，存量同名角色以实际授权为准。

## 岗位与职责

普通岗位可组合。操作权限取有效角色并集，仓库与货主范围在账号上指定。组合会扩大同一账号的有效权能，尤其不得把平台岗的全局范围误带给业务岗位。非只读授权及敏感账号变更按 D0035 复核，授权复核人独岗、本人及受益方不得自签。业务审批另走审批待办，身份复核不能替代。账实差异、异常独立判定、业务单据审批仍检查实际人员及业务状态。盲盘须用独立实盘身份，避免另授库存查询。集成通信岗位由限定范围的服务主体使用。

|岗位|职责|账号范围|权限|
|---|---|---|---|
|access-reviewer 授权复核人|独立核对敏感授权|无业务范围|admin.authorize|
|alert-coordinator 预警协调员|风险巡检与处置跟踪|指定仓及货主|alert.handle alert.read alert.scan masterdata.read|
|alert-manager 预警配置员|预警规则维护|指定仓及货主|alert.configure alert.read masterdata.read|
|auditor 审计员|只读查看业务事实|指定仓及货主|count.read inbound.read masterdata.read outbound.read return.read stock.read task.read|
|carrier-operator 载具管理员|载具台账与实物登记|指定仓及货主|carrier.write masterdata.read stock.read|
|configuration-manager 配置管理员|共享基础配置、模板与容器/载具分类|指定仓及货主|carrier.type.manage config.manage hu.type.manage hu.write masterdata.read masterdata.write|
|count-approver 盘差审批人|独立审批差异|指定仓及货主|count.approve count.read masterdata.read|
|count-posting 盘差过账员|已批准差异过账|指定仓及货主|count.post count.read masterdata.read stock.read|
|counter 实盘员|盲盘及复盘|指定仓及货主|count.execute masterdata.read|
|cycle-manager 周期盘点主管|核实盘点建议与整位冻结，实盘和差异审批另行分工|指定仓及货主|count.read count.write masterdata.read outbound.read schedule.manage schedule.read stock.read|
|cycle-service 盘点值守服务|按当前分级及短拣事实建议盘点，无开盘权限|指定仓及货主|count.read outbound.read schedule.run stock.read|
|dispatch-recovery 出库余量处理员|取消及退拣组织，实物退拣另配执行过账|指定仓及货主|masterdata.read outbound.cancel outbound.read stock.read|
|dock-planner 越库计划员|核对实收及供需绑定，解除另需出库余量处理权|指定仓及货主|inbound.read masterdata.read outbound.allocate outbound.read outbound.reserve stock.read task.read task.write|
|duty-manager 补货值守主管|限定仓库及货主，预览、发布和接管补货值守|指定仓及货主|masterdata.read schedule.manage schedule.read stock.read strategy.manage task.read task.write|
|duty-service 补货值守服务|仅用于独立服务主体，读取和执行已发布的到期票据|指定仓及货主|schedule.run stock.read task.read task.write|
|inbound-clerk 收货员|到货、收货与上架作业|指定仓及货主|inbound.read inbound.receive inbound.write masterdata.read task.read|
|incident-clerk 异常处理员|登记与调查|指定仓及货主|incident.read incident.write masterdata.read stock.read|
|incident-reviewer 异常判定员|独立判定异常|指定仓及货主|incident.decide incident.read masterdata.read stock.read|
|independent-approver 独立审批人|处理待办审批；不含业务写与平台管理|指定仓及货主|approval.decide approval.read masterdata.read|
|integration-exchange 集成通信|对端交换消息|指定仓及货主|integration.exchange|
|integration-manager 集成配置员|路由和映射管理|指定仓及货主|integration.configure integration.read masterdata.read|
|integration-operator 集成操作员|处理、重试与对账|指定仓及货主|integration.process integration.read masterdata.read|
|inventory-controller 库存管理员|盘点计划、实盘与复核|指定仓及货主|count.read count.review count.write masterdata.read stock.read task.read|
|kit-operator 组套作业员|申请转换、核实现场与追溯组合批次|指定仓及货主|approval.read kit.execute masterdata.read stock.read|
|knowledge-manager 产品知识发布附加授权|与全局平台管理员组合，核实公开资料适用性后发布|指定仓及货主|admin.knowledge|
|label-operator 标签打印员|打印与补打登记|指定仓及货主|masterdata.read task.print task.read|
|masterdata-manager 主数据管理员|物料、包装、单位等主数据维护|指定仓及货主|masterdata.read masterdata.write stock.read|
|model-manager 模型发布附加授权|与全局平台管理员组合使用，单独不授予系统和业务权限|指定仓及货主|admin.model|
|model-remote 远程模型用户|按已发布范围授权发送当前任务|指定仓及货主|copilot.remote copilot.use|
|model-user 本地模型用户|使用助手组织已获授权的业务|指定仓及货主|copilot.use|
|movement-posting 作业执行过账员|现场执行及库存移动过账|指定仓及货主|masterdata.read stock.read task.execute task.post task.read|
|movement-recovery 搬运补偿员|已过账搬运的补偿|指定仓及货主|masterdata.read stock.read task.compensate task.read|
|opening-operator 期初建账员|核对旧账与凭证，申请并执行经独立批准的仓货主切换|指定仓及货主|approval.read masterdata.read opening.post stock.read|
|outbound-planner 出库计划员|出库需求、分配与预占|指定仓及货主|masterdata.read outbound.allocate outbound.read outbound.reserve outbound.write stock.read task.read task.write|
|platform-admin 平台管理员|身份、角色、会话与委托；不含业务写与审批|全局|*.global admin.identity masterdata.read|
|production-clerk 生产物流员|生产需求与执行|指定仓及货主|masterdata.read production.read production.write stock.read task.read|
|production-supervisor 生产物流主管|核实生产余量与关闭|指定仓及货主|masterdata.read production.close production.read stock.read|
|quality-controller 质量人员|待检、隔离与质量处置|指定仓及货主|inbound.read masterdata.read return.quality return.read stock.read|
|receiving-reviewer 收货差异复核员|差异判定与超收申请|指定仓及货主|inbound.decide inbound.decide.over_receipt inbound.read masterdata.read|
|report-designer 报表设计员|维护个人模板并生成本人的报表文件，按数据集另授业务读权|指定仓及货主|masterdata.read report.design stock.read|
|report-manager 报表值守主管|预演并安排本人模板的受控生成|指定仓及货主|masterdata.read report.design schedule.manage schedule.read stock.read|
|report-publisher 共享报表发布员|在指定仓库与货主发布模板，不授予访问他人文件的权限|指定仓及货主|masterdata.read report.design report.publish stock.read|
|report-service 报表值守服务|限定仓库、货主与数据集执行已签发计划|指定仓及货主|schedule.run stock.read|
|reservation-recovery 预占恢复员|执行预占重建|指定仓及货主|masterdata.read stock.read stock.reconcile stock.reconcile.apply|
|returns-clerk 退货员|客户退货与实收|指定仓及货主|masterdata.read return.read return.receive return.write stock.read|
|risk-scheduler 巡检排程主管|按预警主题补授来源读权，只排程已发布规则|指定仓及货主|alert.configure alert.read alert.scan masterdata.read schedule.manage schedule.read stock.read|
|risk-service 巡检值守服务|专用服务主体，按主题另授来源读权，不处理或解除风险|指定仓及货主|alert.read alert.scan schedule.run stock.read|
|scrap-requester 报废经办人|申请报废，须另人审批|指定仓及货主|masterdata.read return.read return.scrap stock.read|
|shipping-clerk 发运员|复核、包装与发运|指定仓及货主|hu.write masterdata.read outbound.read outbound.ship stock.read task.read|
|statement-import 对账经办员|导入客户与供应商文件并核实差异|指定仓及货主|inbound.read masterdata.read outbound.read report.import report.statement return.read stock.read|
|statement-publish 对账模板管理员|配置双方编码与映射，具有报表共享发布权|指定仓及货主|inbound.read masterdata.read outbound.read report.publish report.statement return.read stock.read|
|statement-verify 对账复核员|独立核实客户和供应商对账单|指定仓及货主|inbound.read masterdata.read outbound.read report.statement report.verify return.read stock.read|
|stock-reconciler 库存对账员|位置对账与预占重建预览|指定仓及货主|masterdata.read stock.read stock.reconcile|
|strategy-manager 策略管理员|上架评分、ABC 分级与人工调整|指定仓及货主|masterdata.read stock.read strategy.manage|
|supplier-return 退供专员|供应商退货|指定仓及货主|masterdata.read return.read return.supplier return.write stock.read|
|supply-analyst 供需分析员|跨单据核对物料保障|指定仓及货主|inbound.read masterdata.read outbound.read production.read stock.read task.read|
|vas-operator 增值作业员|认领与现场作业，含容器转换|指定仓及货主|hu.write masterdata.read stock.read task.execute task.post task.read|
|vas-planner 增值计划员|登记和取消同位增值任务|指定仓及货主|masterdata.read stock.read task.read task.write|
|warehouse-designer 仓库设计员|仓库结构与库位设计|指定仓及货主|designer.read designer.write masterdata.read masterdata.write stock.read|
|warehouse-operator 仓管作业员|执行已分派的仓储任务|指定仓及货主|masterdata.read stock.read task.execute task.read|
|warehouse-supervisor 仓库主管|仓库业务查看与任务管理|指定仓及货主|count.read inbound.read masterdata.read outbound.read return.read stock.read task.read task.write|

## 网关与入口

每一行需同时具备所列权限。列出可单岗发现的模板，组合时按上表核对所缺权限。发现只代表入口准入，仍须核对参数、作用域、版本、生命周期、审计与实际岗位资格。W、O 表示直接仓、货主字段，关联对象由服务端解析，部分共享配置另有管理约束。高风险凭证按列出的字段绑定，领域判定仍须单独满足。

Web 列为源码引用路径，PDA 列为现场模块复用线索，均不能当作该动作已在界面验收。CLI 以本人走同一网关，预览仅限 read。模型列为 Copilot 与受托 MCP 的上限，查询需授权，提案需人确认，强审需独立批准，岗位动作不委托。受托写入必须匹配获准的步骤或强审令牌。RET-004 仅允许提案报废申请（post=false）并强审。TASK-008 模型另需 task.read 核实候选人。IGW-001 仅外部服务。

|能力|动作|权限|可发现岗位|范围字段|风险与审批绑定|Web|PDA|CLI|模型|
|---|---|---|---|---|---|---|---|---|---|
|CAP-AIM-001 模型登记、版本及运行诊断|直接|admin.model admin.identity|需组合|对象/账号|read|pages/admin/ModelSettings|—|本人|岗位|
|CAP-AIM-002 检测模型连接及工具兼容性|直接|admin.model admin.identity|需组合|对象/账号|write|pages/admin/ModelSettings|—|本人|岗位|
|CAP-AIM-003 发布模型或停用推理|直接|admin.model admin.identity|需组合|对象/账号|write|pages/admin/ModelSettings|—|本人|岗位|
|CAP-AIM-004 核对本人模型与发送范围|直接|copilot.use|model-remote model-user|对象/账号|read|copilot/Assistant|—|本人|岗位|
|CAP-ALR-001 查询岗位风险与预警|live|alert.read|alert-coordinator alert-manager risk-scheduler risk-service|WO|read|pages/dashboard/riskCatalog|—|本人|查询|
|CAP-ALR-001 查询岗位风险与预警|queue|alert.read|alert-coordinator alert-manager risk-scheduler risk-service|WO|read|pages/dashboard/riskCatalog|—|本人|查询|
|CAP-ALR-001 查询岗位风险与预警|inbox|alert.read|alert-coordinator alert-manager risk-scheduler risk-service|WO|read|pages/dashboard/riskCatalog|—|本人|查询|
|CAP-ALR-001 查询岗位风险与预警|history|alert.read|alert-coordinator alert-manager risk-scheduler risk-service|WO|read|pages/dashboard/riskCatalog|—|本人|查询|
|CAP-ALR-001 查询岗位风险与预警|people|alert.read|alert-coordinator alert-manager risk-scheduler risk-service|WO|read|pages/dashboard/riskCatalog|—|本人|查询|
|CAP-ALR-001 查询岗位风险与预警|preview|alert.read|alert-coordinator alert-manager risk-scheduler risk-service|WO|read|pages/dashboard/riskCatalog|—|本人|查询|
|CAP-ALR-002 发布预警规则与重新分派|publish|alert.read alert.configure|alert-manager risk-scheduler|WO|write|pages/dashboard/AlertsPage|—|本人|岗位|
|CAP-ALR-002 发布预警规则与重新分派|assign|alert.read alert.configure|alert-manager risk-scheduler|WO|write|pages/dashboard/AlertsPage|—|本人|岗位|
|CAP-ALR-003 检查已发布规则并通知责任人|scan|alert.read alert.scan|alert-coordinator risk-scheduler risk-service|WO|write|pages/dashboard/AlertsPage|—|本人|岗位|
|CAP-ALR-004 登记处置和复查解除|handle|alert.read alert.handle|alert-coordinator|WO|write|pages/dashboard/AlertsPage|—|本人|岗位|
|CAP-ALR-004 登记处置和复查解除|verify|alert.read alert.handle|alert-coordinator|WO|write|pages/dashboard/AlertsPage|—|本人|岗位|
|CAP-ANA-001 查询 ABC 分类与周转依据|list|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/StrategyPage|—|本人|查询|
|CAP-ANA-001 查询 ABC 分类与周转依据|class_of|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/StrategyPage|—|本人|查询|
|CAP-ANA-002 计算 ABC 分类或维护人工分级|compute|stock.read strategy.manage|duty-manager strategy-manager|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-ANA-002 计算 ABC 分类或维护人工分级|set_manual_class|stock.read strategy.manage|duty-manager strategy-manager|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-AUD-003 Business status and execution history|task_history|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/EventCenter|—|本人|查询|
|CAP-AUD-003 Business status and execution history|identity_history|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/EventCenter|—|本人|查询|
|CAP-AUD-003 Business status and execution history|document_history|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/EventCenter|—|本人|查询|
|CAP-AUD-003 Business status and execution history|events|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/EventCenter|—|本人|查询|
|CAP-AUD-004 Original and compensating command trace|command_pair|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-AUD-004 Original and compensating command trace|task_compensations|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-CFG-001 Business definitions (read)|list_groups|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|对象/账号|read|api/config components/console/BusinessReason pages/config/DefinitionHistory pages/config/DefinitionsPage|—|本人|查询|
|CAP-CFG-001 Business definitions (read)|list_items|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|对象/账号|read|api/config components/console/BusinessReason pages/config/DefinitionHistory pages/config/DefinitionsPage|—|本人|查询|
|CAP-CFG-001 Business definitions (read)|describe|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|对象/账号|read|api/config components/console/BusinessReason pages/config/DefinitionHistory pages/config/DefinitionsPage|—|本人|查询|
|CAP-CFG-001 Business definitions (read)|my_uses|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|对象/账号|read|api/config components/console/BusinessReason pages/config/DefinitionHistory pages/config/DefinitionsPage|—|本人|查询|
|CAP-CFG-002 Business definitions (maintain)|create|config.manage|configuration-manager|对象/账号|write|pages/config/DefinitionsPage|—|本人|岗位|
|CAP-CFG-002 Business definitions (maintain)|update|config.manage|configuration-manager|对象/账号|write|pages/config/DefinitionsPage|—|本人|岗位|
|CAP-CFG-002 Business definitions (maintain)|disable|config.manage|configuration-manager|对象/账号|write|pages/config/DefinitionsPage|—|本人|岗位|
|CAP-CFG-002 Business definitions (maintain)|enable|config.manage|configuration-manager|对象/账号|write|pages/config/DefinitionsPage|—|本人|岗位|
|CAP-CFG-002 Business definitions (maintain)|set_requirement|config.manage|configuration-manager|对象/账号|write|pages/config/DefinitionsPage|—|本人|岗位|
|CAP-CFG-003 Master data query|list|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/config components/console/PartnerPicker pages/masterdata/entities|—|本人|查询|
|CAP-CFG-003 Master data query|describe|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/config components/console/PartnerPicker pages/masterdata/entities|—|本人|查询|
|CAP-CFG-003 Master data query|by_ids|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/config components/console/PartnerPicker pages/masterdata/entities|—|本人|查询|
|CAP-CFG-004 Configuration impact preview|直接|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|read|api/config|—|本人|查询|
|CAP-CFG-005 Initialisation templates and checks|list_templates|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/config pages/config/ConfigurationCenter pages/config/OnboardingPage|—|本人|查询|
|CAP-CFG-005 Initialisation templates and checks|preview|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/config pages/config/ConfigurationCenter pages/config/OnboardingPage|—|本人|查询|
|CAP-CFG-005 Initialisation templates and checks|check|masterdata.read|alert-coordinator alert-manager auditor carrier-operator configuration-manager count-approver count-posting counter cycle-manager dispatch-recovery dock-planner duty-manager inbound-clerk incident-clerk incident-reviewer independent-approver integration-manager integration-operator inventory-controller kit-operator label-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner platform-admin production-clerk production-supervisor quality-controller receiving-reviewer report-designer report-manager report-publisher reservation-recovery returns-clerk risk-scheduler scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/config pages/config/ConfigurationCenter pages/config/OnboardingPage|—|本人|查询|
|CAP-CFG-006 Apply an initialisation template|直接|config.manage masterdata.write|configuration-manager|W|write|pages/config/OnboardingPage pages/config/SiteProfileCard|—|本人|岗位|
|CAP-CFG-007 Business partners (maintain)|create|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/config/PartnersPage|—|本人|提案|
|CAP-CFG-007 Business partners (maintain)|update|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/config/PartnersPage|—|本人|岗位|
|CAP-CFG-007 Business partners (maintain)|enable|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/config/PartnersPage|—|本人|岗位|
|CAP-CFG-007 Business partners (maintain)|disable|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/config/PartnersPage|—|本人|岗位|
|CAP-CFG-007 Business partners (maintain)|attach_owner|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/config/PartnersPage|—|本人|岗位|
|CAP-CFG-007 Business partners (maintain)|detach_owner|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/config/PartnersPage|—|本人|岗位|
|CAP-CFG-008 Master data import preview|直接|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|read|pages/config/MasterImport|—|本人|岗位|
|CAP-CFG-008 Master data import preview|直接|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|read|pages/config/MasterImport|—|本人|岗位|
|CAP-CFG-008 Master data import preview|直接|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|read|pages/config/MasterImport|—|本人|岗位|
|CAP-CFG-009 Master data import apply|直接|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/config/MasterImport|—|本人|岗位|
|CAP-CNT-001 Open count plan (freezes the area)|直接|count.write|cycle-manager inventory-controller|W|write|pages/counting/CountingPage|CountingPage|本人|提案|
|CAP-CNT-002 Record a count result|直接|count.execute|counter|对象/账号|write|pages/counting/CountingPage|CountingPage|本人|岗位|
|CAP-CNT-003 Review a variance|直接|count.review|inventory-controller|对象/账号|write|pages/counting/CountingPage|CountingPage|本人|岗位|
|CAP-CNT-008 Query count plan and evidence|直接|count.read|auditor count-approver count-posting cycle-manager cycle-service inventory-controller warehouse-supervisor|对象/账号|read|待核|—|本人|查询|
|CAP-CNT-009 Approve an adjustment (authorised)|直接|count.approve|count-approver|对象/账号|high_risk variance_id|pages/approvals/operation pages/counting/CountingPage|CountingPage|本人|岗位|
|CAP-CNT-010 Post a count adjustment|直接|count.post|count-posting|对象/账号|write|pages/counting/CountingPage|CountingPage|本人|岗位|
|CAP-CNT-011 Close or cancel a count plan|直接|count.write|cycle-manager inventory-controller|对象/账号|write|pages/counting/CountingPage|CountingPage|本人|岗位|
|CAP-CNT-012 Count worklist (blind execution view)|直接|count.execute|counter|对象/账号|read|api/console pages/counting/CountingPage|CountingPage|本人|查询|
|CAP-CNT-013 Count progress and accuracy|直接|count.read|auditor count-approver count-posting cycle-manager cycle-service inventory-controller warehouse-supervisor|对象/账号|read|api/console|—|本人|查询|
|CAP-CNT-014 Assign a count task|直接|count.write|cycle-manager inventory-controller|对象/账号|write|pages/counting/CountingPage|CountingPage|本人|提案|
|CAP-CNT-015 Claim a count task|直接|count.execute|counter|对象/账号|write|pages/counting/CountingPage|CountingPage|本人|岗位|
|CAP-DOC-001 业务审批待办与已处理记录|直接|approval.read|independent-approver kit-operator opening-operator|对象/账号|read|pages/approvals/DocumentReview|—|本人|查询|
|CAP-DOC-002 入库单送审、撤回和催办|submit|inbound.write|inbound-clerk|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-002 入库单送审、撤回和催办|withdraw|inbound.write|inbound-clerk|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-002 入库单送审、撤回和催办|remind|inbound.write|inbound-clerk|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-003 出库单送审、撤回和催办|submit|outbound.write|outbound-planner|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-003 出库单送审、撤回和催办|withdraw|outbound.write|outbound-planner|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-003 出库单送审、撤回和催办|remind|outbound.write|outbound-planner|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-004 当前步骤的本人签核|approve|approval.decide|independent-approver|对象/账号|write|pages/approvals/DocumentReview pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-DOC-004 当前步骤的本人签核|reject|approval.decide|independent-approver|对象/账号|write|pages/approvals/DocumentReview pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-DOC-004 当前步骤的本人签核|handover|approval.decide|independent-approver|WO|write|pages/approvals/DocumentReview pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-DOC-005 审批岗位、条件及规则变更预览|read|config.manage|configuration-manager|WO|read|pages/approvals/ReviewRules pages/config/flows/model|—|本人|岗位|
|CAP-DOC-005 审批岗位、条件及规则变更预览|preview|config.manage|configuration-manager|WO|read|pages/approvals/ReviewRules pages/config/flows/model|—|本人|岗位|
|CAP-DOC-005 审批岗位、条件及规则变更预览|flow_read|config.manage|configuration-manager|对象/账号|read|pages/approvals/ReviewRules pages/config/flows/model|—|本人|岗位|
|CAP-DOC-005 审批岗位、条件及规则变更预览|flow_choices|config.manage|configuration-manager|对象/账号|read|pages/approvals/ReviewRules pages/config/flows/model|—|本人|岗位|
|CAP-DOC-005 审批岗位、条件及规则变更预览|flow_preview|config.manage|configuration-manager|对象/账号|read|pages/approvals/ReviewRules pages/config/flows/model|—|本人|岗位|
|CAP-DOC-005 审批岗位、条件及规则变更预览|flow_simulate|config.manage|configuration-manager|对象/账号|read|pages/approvals/ReviewRules pages/config/flows/model|—|本人|岗位|
|CAP-DOC-006 按已核对的影响应用审批规则|直接|config.manage|configuration-manager|WO|write|pages/approvals/ReviewRules pages/config/flows/Designer|—|本人|岗位|
|CAP-DOC-006 按已核对的影响应用审批规则|flow_save|config.manage|configuration-manager|对象/账号|write|pages/approvals/ReviewRules pages/config/flows/Designer|—|本人|岗位|
|CAP-DOC-006 按已核对的影响应用审批规则|flow_publish|config.manage|configuration-manager|对象/账号|write|pages/approvals/ReviewRules pages/config/flows/Designer|—|本人|岗位|
|CAP-DOC-006 按已核对的影响应用审批规则|flow_retire|config.manage|configuration-manager|对象/账号|write|pages/approvals/ReviewRules pages/config/flows/Designer|—|本人|岗位|
|CAP-DOC-007 入库单签核进度与历史|直接|inbound.read|auditor dock-planner inbound-clerk quality-controller receiving-reviewer statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|对象/账号|read|pages/approvals/DocumentReview|—|本人|查询|
|CAP-DOC-007 入库单签核进度与历史|直接|inbound.read|auditor dock-planner inbound-clerk quality-controller receiving-reviewer statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|对象/账号|read|pages/approvals/DocumentReview|—|本人|查询|
|CAP-DOC-008 出库单签核进度与历史|直接|outbound.read|auditor cycle-manager cycle-service dispatch-recovery dock-planner outbound-planner shipping-clerk statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|对象/账号|read|pages/approvals/DocumentReview|—|本人|查询|
|CAP-DOC-008 出库单签核进度与历史|直接|outbound.read|auditor cycle-manager cycle-service dispatch-recovery dock-planner outbound-planner shipping-clerk statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|对象/账号|read|pages/approvals/DocumentReview|—|本人|查询|
|CAP-DOC-009 生产需求送审、撤回和催办|submit|production.write|production-clerk|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-009 生产需求送审、撤回和催办|withdraw|production.write|production-clerk|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-009 生产需求送审、撤回和催办|remind|production.write|production-clerk|对象/账号|write|pages/approvals/DocumentReview|—|本人|提案|
|CAP-DOC-010 生产需求签核进度与历史|直接|production.read|production-clerk production-supervisor supply-analyst|对象/账号|read|pages/approvals/DocumentReview|—|本人|查询|
|CAP-DOC-010 生产需求签核进度与历史|直接|production.read|production-clerk production-supervisor supply-analyst|对象/账号|read|pages/approvals/DocumentReview|—|本人|查询|
|CAP-DSN-001 Warehouse structure read|直接|designer.read|warehouse-designer|W|read|api/designer pages/reports/Capacity|—|本人|查询|
|CAP-DSN-002 Design preview|直接|designer.read|warehouse-designer|W|read|api/designer|—|本人|查询|
|CAP-DSN-003 Design apply|直接|designer.write|warehouse-designer|W|write|pages/designer/DesignerPage|—|本人|岗位|
|CAP-DSN-004 Design drafts and underlays (read)|list|designer.read|warehouse-designer|W|read|api/designer|—|本人|岗位|
|CAP-DSN-004 Design drafts and underlays (read)|get|designer.read|warehouse-designer|W|read|api/designer|—|本人|岗位|
|CAP-DSN-004 Design drafts and underlays (read)|list_backgrounds|designer.read|warehouse-designer|W|read|api/designer|—|本人|岗位|
|CAP-DSN-005 Designer spreadsheet exchange|template|designer.write|warehouse-designer|W|write|api/designer|—|本人|岗位|
|CAP-DSN-005 Designer spreadsheet exchange|export|designer.write|warehouse-designer|W|write|api/designer|—|本人|岗位|
|CAP-DSN-005 Designer spreadsheet exchange|import_preview|designer.write|warehouse-designer|W|write|api/designer|—|本人|岗位|
|CAP-DSN-005 Designer spreadsheet exchange|import_apply|designer.write|warehouse-designer|W|write|api/designer|—|本人|岗位|
|CAP-DSN-006 DXF underlay parsing|直接|designer.read|warehouse-designer|W|read|api/designer|—|本人|岗位|
|CAP-DSN-007 Designer occupancy view|直接|designer.read|warehouse-designer|WO|read|api/designer pages/reports/Capacity|—|本人|查询|
|CAP-DSN-008 Location labels|直接|designer.read|warehouse-designer|W|read|api/designer|—|本人|岗位|
|CAP-DSN-009 Design drafts, underlays and withdrawal (write)|save|designer.write|warehouse-designer|W|write|pages/designer/DesignerPage|—|本人|岗位|
|CAP-DSN-009 Design drafts, underlays and withdrawal (write)|discard|designer.write|warehouse-designer|W|write|pages/designer/DesignerPage|—|本人|岗位|
|CAP-DSN-009 Design drafts, underlays and withdrawal (write)|save_background|designer.write|warehouse-designer|W|write|pages/designer/DesignerPage|—|本人|岗位|
|CAP-DSN-009 Design drafts, underlays and withdrawal (write)|withdraw|designer.write|warehouse-designer|W|write|pages/designer/DesignerPage|—|本人|岗位|
|CAP-HU-007 Query HU contents|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|对象/账号|read|pages/inventory/InventoryPage|InventoryPage|本人|查询|
|CAP-HU-008 Maintain HU types|create|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage pages/masterdata/MasterDataPage pages/masterdata/entities|InventoryPage|本人|提案|
|CAP-HU-008 Maintain HU types|list|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage pages/masterdata/MasterDataPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-008 Maintain HU types|update|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage pages/masterdata/MasterDataPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-008 Maintain HU types|disable|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage pages/masterdata/MasterDataPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-008 Maintain HU types|enable|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage pages/masterdata/MasterDataPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-009 Carrier lifecycle|register|carrier.write|carrier-operator|O|write|pages/inventory/InventoryPage pages/masterdata/entities|InventoryPage|本人|提案|
|CAP-HU-009 Carrier lifecycle|bind|carrier.write|carrier-operator|O|write|pages/inventory/InventoryPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-009 Carrier lifecycle|unbind|carrier.write|carrier-operator|O|write|pages/inventory/InventoryPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-009 Carrier lifecycle|retire|carrier.write|carrier-operator|O|write|pages/inventory/InventoryPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-009 Carrier lifecycle|recover|carrier.write|carrier-operator|O|write|pages/inventory/InventoryPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-009 Carrier lifecycle|list|carrier.write|carrier-operator|O|write|pages/inventory/InventoryPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-HU-009 Carrier lifecycle|update|carrier.write|carrier-operator|O|write|pages/inventory/InventoryPage pages/masterdata/entities|InventoryPage|本人|岗位|
|CAP-IE-001 Replenishment and put-back|create_rule|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-001 Replenishment and put-back|set_rule_enabled|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-001 Replenishment and put-back|list_rules|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-001 Replenishment and put-back|evaluate|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|提案|
|CAP-IE-001 Replenishment and put-back|create_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|提案|
|CAP-IE-001 Replenishment and put-back|confirm_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-001 Replenishment and put-back|cancel_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-001 Replenishment and put-back|return_to_reserve|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-001 Replenishment and put-back|cancel_put_back|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-001 Replenishment and put-back|list_tasks|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IE-002 Stock freeze and unfreeze|freeze|count.write|cycle-manager inventory-controller|WO|write|pages/inbound/InspectionPage pages/inventory/ProtectionWorkbench|InspectionPage|本人|岗位|
|CAP-IE-002 Stock freeze and unfreeze|release|count.write|cycle-manager inventory-controller|WO|write|pages/inbound/InspectionPage pages/inventory/ProtectionWorkbench|InspectionPage|本人|岗位|
|CAP-IE-002 Stock freeze and unfreeze|list|count.write|cycle-manager inventory-controller|WO|write|pages/inbound/InspectionPage pages/inventory/ProtectionWorkbench|InspectionPage|本人|岗位|
|CAP-IE-003 Quality-status conversion|convert|return.quality|quality-controller|WO|write identity_id location_id qty from_status to_status|pages/config/QualityRules pages/inventory/SerialTrace|—|本人|岗位|
|CAP-IE-003 Quality-status conversion|history|return.quality|quality-controller|WO|write identity_id location_id qty from_status to_status|pages/config/QualityRules pages/inventory/SerialTrace|—|本人|岗位|
|CAP-IE-003 Quality-status conversion|get_rules|return.quality|quality-controller|WO|write identity_id location_id qty from_status to_status|pages/config/QualityRules pages/inventory/SerialTrace|—|本人|岗位|
|CAP-IE-003 Quality-status conversion|preview_rule|return.quality|quality-controller|WO|write identity_id location_id qty from_status to_status|pages/config/QualityRules pages/inventory/SerialTrace|—|本人|岗位|
|CAP-IE-003 Quality-status conversion|set_rule|return.quality|quality-controller|WO|write identity_id location_id qty from_status to_status|pages/config/QualityRules pages/inventory/SerialTrace|—|本人|岗位|
|CAP-IE-005 Cross-warehouse receipt and return to source|receive|task.execute task.post|movement-posting vas-operator|W|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-IE-005 Cross-warehouse receipt and return to source|declare_short|task.execute task.post|movement-posting vas-operator|W|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-IE-005 Cross-warehouse receipt and return to source|close|task.execute task.post|movement-posting vas-operator|W|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-IE-005 Cross-warehouse receipt and return to source|variances|task.execute task.post|movement-posting vas-operator|W|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-IE-005 Cross-warehouse receipt and return to source|return_remaining|task.execute task.post|movement-posting vas-operator|W|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-IE-006 补货策略和交接任务查询|list_rules|task.read stock.read|auditor dock-planner duty-manager duty-service inventory-controller movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|pages/operations/ReplenishmentWorkbench|—|本人|查询|
|CAP-IE-006 补货策略和交接任务查询|list_tasks|task.read stock.read|auditor dock-planner duty-manager duty-service inventory-controller movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|pages/operations/ReplenishmentWorkbench|—|本人|查询|
|CAP-IE-007 确认补货或退回储备位的实物移交|直接|task.read stock.read task.execute task.post|movement-posting vas-operator|对象/账号|write|pages/operations/ReplenishmentWorkbench|—|本人|岗位|
|CAP-IGW-001 接收外部意图、投递结果和登记回执|accept|integration.exchange|integration-exchange|WO|write|待核|—|服务|岗位|
|CAP-IGW-001 接收外部意图、投递结果和登记回执|poll|integration.exchange|integration-exchange|WO|write|待核|—|服务|岗位|
|CAP-IGW-001 接收外部意图、投递结果和登记回执|ack|integration.exchange|integration-exchange|WO|write|待核|—|服务|岗位|
|CAP-IGW-001 接收外部意图、投递结果和登记回执|compare|integration.exchange|integration-exchange|WO|write|待核|—|服务|岗位|
|CAP-IGW-002 查询集成运行、查看消息和测试映射|services|integration.read|integration-manager integration-operator|WO|read|pages/integration/model|—|本人|岗位|
|CAP-IGW-002 查询集成运行、查看消息和测试映射|templates|integration.read|integration-manager integration-operator|WO|read|pages/integration/model|—|本人|岗位|
|CAP-IGW-002 查询集成运行、查看消息和测试映射|routes|integration.read|integration-manager integration-operator|WO|read|pages/integration/model|—|本人|岗位|
|CAP-IGW-002 查询集成运行、查看消息和测试映射|releases|integration.read|integration-manager integration-operator|WO|read|pages/integration/model|—|本人|岗位|
|CAP-IGW-002 查询集成运行、查看消息和测试映射|messages|integration.read|integration-manager integration-operator|WO|read|pages/integration/model|—|本人|岗位|
|CAP-IGW-002 查询集成运行、查看消息和测试映射|detail|integration.read|integration-manager integration-operator|WO|read|pages/integration/model|—|本人|岗位|
|CAP-IGW-002 查询集成运行、查看消息和测试映射|preview|integration.read|integration-manager integration-operator|WO|read|pages/integration/model|—|本人|岗位|
|CAP-IGW-003 发布或回退路由版本|publish|integration.read integration.configure|integration-manager|WO|write|pages/integration/Configuration|—|本人|岗位|
|CAP-IGW-004 执行业务消息、重试、拒绝或复核结果|process|integration.read integration.process|integration-operator|WO|write|pages/integration/IntegrationPage|—|本人|岗位|
|CAP-IGW-004 执行业务消息、重试、拒绝或复核结果|reject|integration.read integration.process|integration-operator|WO|write|pages/integration/IntegrationPage|—|本人|岗位|
|CAP-IGW-004 执行业务消息、重试、拒绝或复核结果|refresh|integration.read integration.process|integration-operator|WO|write|pages/integration/IntegrationPage|—|本人|岗位|
|CAP-IGW-004 执行业务消息、重试、拒绝或复核结果|resolve|integration.read integration.process|integration-operator|WO|write|pages/integration/IntegrationPage|—|本人|岗位|
|CAP-IGW-004 执行业务消息、重试、拒绝或复核结果|verify|integration.read integration.process|integration-operator|WO|write|pages/integration/IntegrationPage|—|本人|岗位|
|CAP-IN-005 Query inbound documents|直接|inbound.read|auditor dock-planner inbound-clerk quality-controller receiving-reviewer statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|W|read|待核|—|本人|查询|
|CAP-IN-006 Create inbound order (demand)|直接|inbound.write|inbound-clerk|WO|write|pages/inbound/InboundPage|InboundPage|本人|提案|
|CAP-IN-007 Register arrival|直接|inbound.receive|inbound-clerk|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|岗位|
|CAP-IN-008 Confirm receipt line|直接|inbound.receive|inbound-clerk|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|岗位|
|CAP-IN-009 Query receipt variances|直接|inbound.read|auditor dock-planner inbound-clerk quality-controller receiving-reviewer statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|对象/账号|read|components/console/useCapabilityRead pages/inbound/InboundPage|InboundPage|本人|查询|
|CAP-IN-010 Decide a receipt variance|直接|inbound.decide|receiving-reviewer|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|岗位|
|CAP-IN-011 Accept over-receipt (authorised)|直接|inbound.decide.over_receipt|receiving-reviewer|对象/账号|high_risk variance_id|pages/inbound/InboundPage|InboundPage|本人|岗位|
|CAP-IN-012 批准后短收并关闭入库需求|直接|inbound.receive|inbound-clerk|对象/账号|high_risk receipt_id digest reason|pages/approvals/ApprovalListPage pages/approvals/operation pages/inbound/ShortClose|—|本人|强审|
|CAP-IN-013 核对原单短收影响与本人申请|直接|inbound.receive|inbound-clerk|对象/账号|read|pages/inbound/ShortClose|—|本人|查询|
|CAP-IN-014 安排到货、调整预约、撤销或登记实到|create|inbound.receive|inbound-clerk|对象/账号|write|pages/inbound/ArrivalBoard|—|本人|提案|
|CAP-IN-014 安排到货、调整预约、撤销或登记实到|revise|inbound.receive|inbound-clerk|对象/账号|write|pages/inbound/ArrivalBoard|—|本人|提案|
|CAP-IN-014 安排到货、调整预约、撤销或登记实到|cancel|inbound.receive|inbound-clerk|对象/账号|write|pages/inbound/ArrivalBoard|—|本人|提案|
|CAP-IN-014 安排到货、调整预约、撤销或登记实到|arrive|inbound.receive|inbound-clerk|对象/账号|write|pages/inbound/ArrivalBoard|—|本人|岗位|
|CAP-IN-015 到货计划及月台预约进度|直接|inbound.read|auditor dock-planner inbound-clerk quality-controller receiving-reviewer statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|WO|read|pages/inbound/ArrivalBoard|—|本人|查询|
|CAP-INC-001 查询库存异常与处置历史|直接|incident.read stock.read|incident-clerk incident-reviewer|WO|read|pages/inventory/IncidentsPage|IncidentsPage|本人|查询|
|CAP-INC-002 登记隔离、调查、恢复、实物处置与结案|report|incident.read stock.read incident.write count.write|需组合|WO|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-002 登记隔离、调查、恢复、实物处置与结案|take|incident.read stock.read incident.write count.write|需组合|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-002 登记隔离、调查、恢复、实物处置与结案|investigate|incident.read stock.read incident.write count.write|需组合|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-002 登记隔离、调查、恢复、实物处置与结案|recover|incident.read stock.read incident.write count.write|需组合|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-002 登记隔离、调查、恢复、实物处置与结案|dispose|incident.read stock.read incident.write count.write|需组合|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-002 登记隔离、调查、恢复、实物处置与结案|close|incident.read stock.read incident.write count.write|需组合|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-003 独立判定异常恢复、换装、报废或退回重查|restore|incident.read stock.read incident.decide|incident-reviewer|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-003 独立判定异常恢复、换装、报废或退回重查|scrap|incident.read stock.read incident.decide|incident-reviewer|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-003 独立判定异常恢复、换装、报废或退回重查|reject|incident.read stock.read incident.decide|incident-reviewer|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-003 独立判定异常恢复、换装、报废或退回重查|repack|incident.read stock.read incident.decide|incident-reviewer|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INC-004 按异常判定实际装入或更换容器|直接|incident.read stock.read incident.write count.write hu.write|需组合|对象/账号|write|pages/inventory/IncidentsPage|IncidentsPage|本人|岗位|
|CAP-INV-001 Business trace of stock facts|ledger|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/inventory/LotTrace pages/inventory/SerialTrace|—|本人|查询|
|CAP-INV-001 Business trace of stock facts|command|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/inventory/LotTrace pages/inventory/SerialTrace|—|本人|查询|
|CAP-INV-001 Business trace of stock facts|task_chain|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/inventory/LotTrace pages/inventory/SerialTrace|—|本人|查询|
|CAP-INV-001 Business trace of stock facts|lot_trace|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/inventory/LotTrace pages/inventory/SerialTrace|—|本人|查询|
|CAP-INV-008 Reservations follow the stock|list|stock.read stock.reconcile|reservation-recovery stock-reconciler|WO|read|待核|—|本人|查询|
|CAP-INV-008 Reservations follow the stock|verify|stock.read stock.reconcile|reservation-recovery stock-reconciler|WO|read|待核|—|本人|查询|
|CAP-INV-011 In-transit stock management|list|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|pages/inventory/InventoryPage|InventoryPage|本人|查询|
|CAP-INV-011 In-transit stock management|detail|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|pages/inventory/InventoryPage|InventoryPage|本人|查询|
|CAP-INV-011 In-transit stock management|diagnose|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|pages/inventory/InventoryPage|InventoryPage|本人|查询|
|CAP-INV-012 Position discrepancy reconciliation|detect|stock.reconcile|reservation-recovery stock-reconciler|W|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-012 Position discrepancy reconciliation|list|stock.reconcile|reservation-recovery stock-reconciler|W|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-012 Position discrepancy reconciliation|verify|stock.reconcile|reservation-recovery stock-reconciler|W|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-012 Position discrepancy reconciliation|resolve|stock.reconcile|reservation-recovery stock-reconciler|W|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-012 Position discrepancy reconciliation|reject|stock.reconcile|reservation-recovery stock-reconciler|W|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-012 Position discrepancy reconciliation|protect|stock.reconcile|reservation-recovery stock-reconciler|W|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-012 Position discrepancy reconciliation|unprotect|stock.reconcile|reservation-recovery stock-reconciler|W|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-014 Query available quantity|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|对象/账号|read|待核|—|本人|查询|
|CAP-INV-015 Rebuild reserved (dry run)|直接|stock.read stock.reconcile|reservation-recovery stock-reconciler|W|draft|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-016 Rebuild reserved (authorised apply)|直接|stock.reconcile stock.reconcile.apply|reservation-recovery|W|high_risk run_id digest mismatch_count|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-INV-017 按库存身份和实际来源查询保护及释放历史|直接|stock.read count.write|cycle-manager inventory-controller|WO|read|pages/inventory/ProtectionWorkbench|—|本人|查询|
|CAP-KB-001 检索产品规则、岗位与操作手册|直接|copilot.use|model-remote model-user|对象/账号|read|copilot/Handbook|—|本人|查询|
|CAP-KB-002 核实知识包与发布历史|直接|admin.knowledge admin.identity|需组合|对象/账号|read|pages/admin/Knowledge|—|本人|岗位|
|CAP-KB-003 发布已核实的知识包|直接|admin.knowledge admin.identity|需组合|对象/账号|write|pages/admin/Knowledge|—|本人|岗位|
|CAP-KIT-001 组拆套批次与流水追溯|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/inventory/Kitting|—|本人|查询|
|CAP-KIT-002 实际组套、拆套或完整撤销|assemble|stock.read kit.execute|kit-operator|WO|high_risk action warehouse_id owner_id kit components basis|pages/approvals/ApprovalListPage pages/approvals/operation pages/inventory/Kitting|—|本人|岗位|
|CAP-KIT-002 实际组套、拆套或完整撤销|disassemble|stock.read kit.execute|kit-operator|WO|high_risk action warehouse_id owner_id kit components basis|pages/approvals/ApprovalListPage pages/approvals/operation pages/inventory/Kitting|—|本人|岗位|
|CAP-KIT-002 实际组套、拆套或完整撤销|reverse|stock.read kit.execute|kit-operator|WO|high_risk action warehouse_id owner_id kit components basis|pages/approvals/ApprovalListPage pages/approvals/operation pages/inventory/Kitting|—|本人|岗位|
|CAP-MD-001 Query product stock|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|O|read|待核|—|本人|查询|
|CAP-MD-006 Serial-number control|set_policy|masterdata.write stock.read|masterdata-manager warehouse-designer|WO|write|待核|—|本人|岗位|
|CAP-MD-006 Serial-number control|list|masterdata.write stock.read|masterdata-manager warehouse-designer|WO|write|待核|—|本人|岗位|
|CAP-MD-006 Serial-number control|trace|masterdata.write stock.read|masterdata-manager warehouse-designer|WO|write|待核|—|本人|岗位|
|CAP-MD-008 Create inventory zone|直接|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|draft|待核|—|本人|岗位|
|CAP-MD-009 Packaging specs and package conversion|create|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/masterdata/entities|—|本人|提案|
|CAP-MD-009 Packaging specs and package conversion|list|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/masterdata/entities|—|本人|岗位|
|CAP-MD-009 Packaging specs and package conversion|retire|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/masterdata/entities|—|本人|岗位|
|CAP-MD-009 Packaging specs and package conversion|enable|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/masterdata/entities|—|本人|岗位|
|CAP-MD-009 Packaging specs and package conversion|convert|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/masterdata/entities|—|本人|岗位|
|CAP-MD-010 UoM conversion maintenance|create|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/masterdata/entities|—|本人|提案|
|CAP-MD-010 UoM conversion maintenance|list|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/masterdata/entities|—|本人|岗位|
|CAP-MD-011 Batch and serial master data|create_lot|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|提案|
|CAP-MD-011 Batch and serial master data|create_serial|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|岗位|
|CAP-MD-011 Batch and serial master data|list_lots|masterdata.write|configuration-manager masterdata-manager warehouse-designer|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|岗位|
|CAP-MD-012 Warehouse structure maintenance|create|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|提案|
|CAP-MD-012 Warehouse structure maintenance|list|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MD-012 Warehouse structure maintenance|update|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MD-012 Warehouse structure maintenance|disable|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MD-012 Warehouse structure maintenance|enable|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MD-013 Product master data|create|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|提案|
|CAP-MD-013 Product master data|list|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MD-013 Product master data|update|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MD-013 Product master data|disable|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MD-013 Product master data|set_flags|masterdata.write|configuration-manager masterdata-manager warehouse-designer|O|write|pages/masterdata/entities pages/masterdata/lookups|—|本人|岗位|
|CAP-MV-001 Post transfer (conserving movement)|直接|task.post|movement-posting vas-operator|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-MV-002 Compensate a posted movement|直接|task.compensate|movement-recovery|对象/账号|high_risk task_id task_no action digest|pages/approvals/ApprovalListPage pages/approvals/operation pages/tasks/MovementApproval|—|本人|岗位|
|CAP-MV-003 Create transfer task|直接|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/operations/OperationsPage|OperationsPage|本人|提案|
|CAP-OPEN-001 预演期初库存与未结责任|直接|stock.read opening.post|opening-operator|WO|read|pages/config/Opening|—|本人|岗位|
|CAP-OPEN-002 独立审批后确认截止并建立期初库存|直接|stock.read opening.post|opening-operator|WO|high_risk warehouse_id owner_id warehouse owner source snapshot cutoff stop_proof restore_proof handover other_open rows controls digest|pages/approvals/ApprovalListPage pages/approvals/operation pages/config/Opening|—|本人|岗位|
|CAP-OPEN-003 核对期初凭证与原始流水|直接|stock.read opening.post|opening-operator|WO|read|pages/config/Opening|—|本人|查询|
|CAP-OPS-001 扫描、查询和预览业务标签及单据|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|W|read|pages/operations/PrintWorkbench|—|本人|岗位|
|CAP-OPS-001 扫描、查询和预览业务标签及单据|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|W|read|pages/operations/PrintWorkbench|—|本人|岗位|
|CAP-OPS-002 登记业务打印及补打|直接|task.read task.print|label-operator|W|write|pages/operations/PrintWorkbench|—|本人|岗位|
|CAP-OPS-003 查询任务可选执行人|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|对象/账号|read|pages/operations/TaskExecutor|—|本人|查询|
|CAP-OUT-001 Create outbound order|直接|outbound.write|outbound-planner|WO|write|pages/outbound/OutboundPage|OutboundPage|本人|提案|
|CAP-OUT-002 Allocate outbound demand|直接|outbound.allocate|dock-planner outbound-planner|对象/账号|write|pages/outbound/OutboundPage|OutboundPage|本人|提案|
|CAP-OUT-003 Reserve allocated stock|直接|outbound.reserve|dock-planner outbound-planner|对象/账号|write|pages/outbound/OutboundPage|OutboundPage|本人|岗位|
|CAP-OUT-004 Confirm and post a pick|直接|task.execute task.post|movement-posting vas-operator|对象/账号|write|field/FieldApp pages/inbound/PutawayPage pages/outbound/PickConfirmation|PutawayPage 现场|本人|岗位|
|CAP-OUT-005 Ship staged stock|ship|outbound.ship|shipping-clerk|对象/账号|write|pages/outbound/DispatchOperations|—|本人|岗位|
|CAP-OUT-005 Ship staged stock|cancel_draft|outbound.ship|shipping-clerk|对象/账号|write|pages/outbound/DispatchOperations|—|本人|岗位|
|CAP-OUT-008 Cancel outbound order|直接|outbound.cancel|dispatch-recovery|对象/账号|write|pages/outbound/OutboundPage|OutboundPage|本人|岗位|
|CAP-OUT-009 Query outbound order and bindings|直接|outbound.read|auditor cycle-manager cycle-service dispatch-recovery dock-planner outbound-planner shipping-clerk statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|对象/账号|read|待核|—|本人|查询|
|CAP-OUT-012 Packing unit lifecycle|open|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|seal|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|reopen|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|unpack|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|repack|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|pack_staged|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|unpack_staged|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|create_repack_task|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|confirm_repack_task|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|cancel_repack_task|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|link_shipment|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|cancel|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-012 Packing unit lifecycle|describe|outbound.write|outbound-planner|对象/账号|write|pages/outbound/PackingUnits|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|create|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|提案|
|CAP-OUT-014 Wave planning and zone picking|auto_group|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|add_orders|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|提案|
|CAP-OUT-014 Wave planning and zone picking|remove_order|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|提案|
|CAP-OUT-014 Wave planning and zone picking|preview|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|提案|
|CAP-OUT-014 Wave planning and zone picking|release|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|progress|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|zone_tasks|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|generate_zone_tasks|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|work_groups|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|history|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|cancel|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-014 Wave planning and zone picking|close|outbound.write outbound.read|outbound-planner|WO|write|pages/strategy/Waves|—|本人|岗位|
|CAP-OUT-015 订单行履约与占用分析|直接|outbound.read|auditor cycle-manager cycle-service dispatch-recovery dock-planner outbound-planner shipping-clerk statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|WO|read|pages/outbound/Fulfilment|—|本人|查询|
|CAP-OUT-016 登记或解除订单未发原因|直接|outbound.write|outbound-planner|对象/账号|write|pages/outbound/Fulfilment|—|本人|提案|
|CAP-OUT-017 核对出库剩余处置影响|stop|outbound.read outbound.cancel|dispatch-recovery|对象/账号|read|pages/outbound/Disposition|—|本人|查询|
|CAP-OUT-017 核对出库剩余处置影响|discard_plan|outbound.read outbound.cancel|dispatch-recovery|对象/账号|read|pages/outbound/Disposition|—|本人|查询|
|CAP-OUT-017 核对出库剩余处置影响|reopen|outbound.read outbound.cancel|dispatch-recovery|对象/账号|read|pages/outbound/Disposition|—|本人|查询|
|CAP-OUT-018 处理出库剩余需求或未预占计划|stop|outbound.read outbound.cancel|dispatch-recovery|对象/账号|write|pages/outbound/Disposition|—|本人|岗位|
|CAP-OUT-018 处理出库剩余需求或未预占计划|discard_plan|outbound.read outbound.cancel|dispatch-recovery|对象/账号|write|pages/outbound/Disposition|—|本人|岗位|
|CAP-OUT-018 处理出库剩余需求或未预占计划|reopen|outbound.read outbound.cancel|dispatch-recovery|对象/账号|write|pages/outbound/Disposition|—|本人|岗位|
|CAP-OUT-019 发运实物复核与装卸交接|verify|outbound.read outbound.ship|shipping-clerk|对象/账号|write|pages/outbound/DispatchOperations|—|本人|岗位|
|CAP-OUT-019 发运实物复核与装卸交接|load|outbound.read outbound.ship|shipping-clerk|对象/账号|write|pages/outbound/DispatchOperations|—|本人|岗位|
|CAP-OUT-019 发运实物复核与装卸交接|unload|outbound.read outbound.ship|shipping-clerk|对象/账号|write|pages/outbound/DispatchOperations|—|本人|岗位|
|CAP-OUT-020 核对退拣实物和原货位|直接|outbound.read outbound.cancel task.execute task.post|需组合|对象/账号|read|pages/outbound/Putback|—|本人|查询|
|CAP-OUT-021 退拣回原货位并保留原单预占|直接|outbound.read outbound.cancel task.execute task.post|需组合|对象/账号|write|pages/outbound/Putback|—|本人|岗位|
|CAP-OUT-022 波次接续与拣选实绩|直接|outbound.read task.read|auditor dock-planner outbound-planner shipping-clerk supply-analyst warehouse-supervisor|WO|read|pages/strategy/Waves|—|本人|查询|
|CAP-PA-004 Create putaway task from demand|直接|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|W|write|pages/inbound/PutawayPage|PutawayPage|本人|提案|
|CAP-PA-005 Post putaway task (stock movement)|直接|task.post|movement-posting vas-operator|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-PA-006 Query task and placement state|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|W|read|components/console/useCapabilityRead|—|本人|查询|
|CAP-PROD-001 按仓库货主查询工单与展开物料需求|直接|production.read|production-clerk production-supervisor supply-analyst|WO|read|pages/production/ProductionPage|ProductionPage|本人|查询|
|CAP-PROD-002 登记、修订、取消草稿及下达工单需求|create|production.write|production-clerk|WO|write|pages/production/ProductionPage|ProductionPage|本人|提案|
|CAP-PROD-002 登记、修订、取消草稿及下达工单需求|revise|production.write|production-clerk|对象/账号|write|pages/production/ProductionPage|ProductionPage|本人|提案|
|CAP-PROD-002 登记、修订、取消草稿及下达工单需求|cancel|production.write|production-clerk|对象/账号|write|pages/production/ProductionPage|ProductionPage|本人|岗位|
|CAP-PROD-002 登记、修订、取消草稿及下达工单需求|release|production.write|production-clerk|对象/账号|write|pages/production/ProductionPage|ProductionPage|本人|提案|
|CAP-PROD-003 工单齐套与突发物料需求只读测算|直接|production.read stock.read inbound.read outbound.read|supply-analyst|对象/账号|read|pages/production/ProductionPage|ProductionPage|本人|查询|
|CAP-PROD-003 工单齐套与突发物料需求只读测算|直接|production.read stock.read inbound.read outbound.read|supply-analyst|WO|read|pages/production/ProductionPage|ProductionPage|本人|查询|
|CAP-PROD-004 按工单预占、补占及释放未执行占用|reserve|production.write stock.read|production-clerk|对象/账号|write|pages/production/ProductionPage|ProductionPage|本人|岗位|
|CAP-PROD-004 按工单预占、补占及释放未执行占用|release_claims|production.write stock.read|production-clerk|对象/账号|write|pages/production/ProductionPage|ProductionPage|本人|岗位|
|CAP-PROD-005 按工单备料、送达、交接、消耗与退料|prepare|production.write stock.read task.execute task.write task.post|需组合|对象/账号|write|pages/production/FeedPanel|—|本人|提案|
|CAP-PROD-005 按工单备料、送达、交接、消耗与退料|withdraw|production.write stock.read task.execute task.write task.post|需组合|对象/账号|write|pages/production/FeedPanel|—|本人|岗位|
|CAP-PROD-005 按工单备料、送达、交接、消耗与退料|deliver|production.write stock.read task.execute task.write task.post|需组合|对象/账号|write|pages/production/FeedPanel|—|本人|岗位|
|CAP-PROD-005 按工单备料、送达、交接、消耗与退料|handover|production.write stock.read task.execute task.write task.post|需组合|对象/账号|write|pages/production/FeedPanel|—|本人|岗位|
|CAP-PROD-005 按工单备料、送达、交接、消耗与退料|consume|production.write stock.read task.execute task.write task.post|需组合|对象/账号|write|pages/production/FeedPanel|—|本人|岗位|
|CAP-PROD-005 按工单备料、送达、交接、消耗与退料|return|production.write stock.read task.execute task.write task.post|需组合|对象/账号|write|pages/production/FeedPanel|—|本人|岗位|
|CAP-PROD-006 核对生产可备实物与任务交接记录|直接|production.read stock.read task.read|production-clerk supply-analyst|对象/账号|read|pages/production/FeedPanel|—|本人|查询|
|CAP-PROD-007 登记完工或制造退回并关联入库草稿|直接|production.write inbound.write stock.read task.read|需组合|对象/账号|write|pages/production/NoticePanel|—|本人|岗位|
|CAP-PROD-007 登记完工或制造退回并关联入库草稿|直接|production.write inbound.write stock.read task.read|需组合|对象/账号|write|pages/production/NoticePanel|—|本人|岗位|
|CAP-PROD-008 按工单核实完工与退料入库进度|直接|production.read inbound.read stock.read|supply-analyst|对象/账号|read|pages/production/NoticePanel|—|本人|查询|
|CAP-PROD-009 预览生产停供与结单影响及处置历史|直接|production.read stock.read inbound.read task.read|supply-analyst|对象/账号|read|pages/production/Settlement|—|本人|查询|
|CAP-PROD-010 停止生产供料、撤销未实作需求或核清结单|stop|production.read stock.read inbound.read task.read production.close|需组合|对象/账号|write|pages/production/Settlement|—|本人|岗位|
|CAP-PROD-010 停止生产供料、撤销未实作需求或核清结单|cancel|production.read stock.read inbound.read task.read production.close|需组合|对象/账号|write|pages/production/Settlement|—|本人|岗位|
|CAP-PROD-010 停止生产供料、撤销未实作需求或核清结单|close|production.read stock.read inbound.read task.read production.close|需组合|对象/账号|write|pages/production/Settlement|—|本人|岗位|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|create_aisle|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|提案|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|create_rack|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|提案|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|place_location|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|set_physical|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|add_restriction|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|create_workstation|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|提案|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|set_active|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-008 Warehouse resource hierarchy and physical attributes|list|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-009 Location availability and legal storage candidates|availability|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-RES-009 Location availability and legal storage candidates|evaluate|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-RES-009 Location availability and legal storage candidates|candidates|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-RES-010 Physical stacking configuration and occupancy|create_stack|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-RES-010 Physical stacking configuration and occupancy|set_position|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-RES-010 Physical stacking configuration and occupancy|place|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-RES-010 Physical stacking configuration and occupancy|release|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-RES-010 Physical stacking configuration and occupancy|positions|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-RES-010 Physical stacking configuration and occupancy|set_hu_physical|hu.write|configuration-manager shipping-clerk vas-operator|对象/账号|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-RES-011 Accessibility and removal tasks|reachability|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-RES-011 Accessibility and removal tasks|plan|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/operations/OperationsPage|OperationsPage|本人|提案|
|CAP-RES-011 Accessibility and removal tasks|create_removal_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/operations/OperationsPage|OperationsPage|本人|提案|
|CAP-RES-011 Accessibility and removal tasks|confirm_removal_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-RES-011 Accessibility and removal tasks|cancel_removal_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|create_layout|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|activate_layout|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|set_origin|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|set_coordinates|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|set_zone_space|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|batch_coordinates|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|set_distance|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|distance|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|euclidean|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-012 Warehouse space model and distances|model|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|pages/strategy/RoutePanel|—|本人|岗位|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|get_config|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|查询|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|recommend|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|查询|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|route|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|查询|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|stations|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|查询|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|preview_change|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|score_history|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|route_history|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|putaway_references|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-013 查询上架策略、路由、版本、业务引用、工位及推荐合法库位|allocation_references|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/strategy/PolicyHistory pages/strategy/RoutePanel pages/strategy/StrategyOperation pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-014 Layout optimisation and relocation planning|analyze|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-014 Layout optimisation and relocation planning|plan|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-014 Layout optimisation and relocation planning|apply|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-014 Layout optimisation and relocation planning|confirm_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-014 Layout optimisation and relocation planning|list_tasks|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-014 Layout optimisation and relocation planning|cancel_task|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-015 按版本修改上架评分和库区路由|set_config|stock.read strategy.manage|duty-manager strategy-manager|WO|write warehouse_id owner_id action expected_version rule_version impact_digest impact|pages/approvals/ApprovalListPage pages/approvals/operation pages/strategy/RoutePanel pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RES-015 按版本修改上架评分和库区路由|set_route|stock.read strategy.manage|duty-manager strategy-manager|WO|write warehouse_id owner_id action expected_version rule_version impact_digest impact|pages/approvals/ApprovalListPage pages/approvals/operation pages/strategy/RoutePanel pages/strategy/StrategyPage|—|本人|岗位|
|CAP-RET-001 Create customer return (against a shipment)|直接|return.write|returns-clerk supplier-return|WO|write|pages/reverse/Execution|—|本人|提案|
|CAP-RET-002 Create and post a supplier return|直接|return.supplier|supplier-return|W|high_risk doc_no action digest|pages/reverse/Execution pages/reverse/ReversePage|ReversePage|本人|岗位|
|CAP-RET-003 Receive a customer return into quarantine|直接|return.receive|returns-clerk|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-004 Scrap stock (authorised)|直接|return.scrap|scrap-requester|W|high_risk doc_no action digest|pages/approvals/ApprovalExecutePage pages/approvals/operation pages/inventory/IncidentsPage pages/reverse/Execution pages/reverse/ReversePage|IncidentsPage ReversePage|本人|强审|
|CAP-RET-005 Quality decision (quarantine → available/blocked)|直接|return.quality|quality-controller|对象/账号|write|pages/inbound/InspectionForm pages/inbound/InspectionPage pages/reverse/ReversePage|InspectionPage ReversePage|本人|岗位|
|CAP-RET-006 Query return and reverse documents|直接|return.read|auditor quality-controller returns-clerk scrap-requester statement-import statement-publish statement-verify supplier-return warehouse-supervisor|对象/账号|read|待核|—|本人|查询|
|CAP-RET-007 查询可退来源、占用额度与逆向凭证|直接|return.read|auditor quality-controller returns-clerk scrap-requester statement-import statement-publish statement-verify supplier-return warehouse-supervisor|对象/账号|read|pages/reverse/Execution|—|本人|查询|
|CAP-RET-007 查询可退来源、占用额度与逆向凭证|直接|return.read|auditor quality-controller returns-clerk scrap-requester statement-import statement-publish statement-verify supplier-return warehouse-supervisor|对象/账号|read|pages/reverse/Execution|—|本人|查询|
|CAP-RET-007 查询可退来源、占用额度与逆向凭证|直接|return.read|auditor quality-controller returns-clerk scrap-requester statement-import statement-publish statement-verify supplier-return warehouse-supervisor|WO|read|pages/reverse/Execution|—|本人|查询|
|CAP-RET-008 客户退货拒收、取消余量和关闭|close|return.write|returns-clerk supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-008 客户退货拒收、取消余量和关闭|cancel|return.write|returns-clerk supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-008 客户退货拒收、取消余量和关闭|reject|return.write|returns-clerk supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-009 按原批准数量执行退供拣发与反馈|close|return.supplier|supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-009 按原批准数量执行退供拣发与反馈|cancel|return.supplier|supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-009 按原批准数量执行退供拣发与反馈|reserve|return.supplier|supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-009 按原批准数量执行退供拣发与反馈|pick|return.supplier|supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-009 按原批准数量执行退供拣发与反馈|unpick|return.supplier|supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-009 按原批准数量执行退供拣发与反馈|ship|return.supplier|supplier-return|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-010 客户实收检验、恢复或转不合格|pass|return.quality|quality-controller|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-010 客户实收检验、恢复或转不合格|fail|return.quality|quality-controller|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-010 客户实收检验、恢复或转不合格|release|return.quality|quality-controller|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-010 客户实收检验、恢复或转不合格|block|return.quality|quality-controller|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RET-010 客户实收检验、恢复或转不合格|rework|return.quality|quality-controller|对象/账号|write|pages/reverse/Execution|—|本人|岗位|
|CAP-RPT-001 Operations overview|直接|stock.read task.read inbound.read outbound.read|auditor dock-planner supply-analyst warehouse-supervisor|WO|read|pages/approvals/ApprovalExecutePage pages/dashboard/DashboardPage|—|本人|查询|
|CAP-RPT-002 历史时点、收发存和模拟库龄|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/History|—|本人|查询|
|CAP-RPT-003 按期间统计生产实耗|直接|stock.read production.read|production-clerk production-supervisor supply-analyst|WO|read|pages/reports/History|—|本人|查询|
|CAP-RPT-004 突发订单和生产供需测算|直接|stock.read production.read inbound.read outbound.read task.read|supply-analyst|WO|read|pages/reports/Supply|—|本人|查询|
|CAP-RPT-004 突发订单和生产供需测算|直接|stock.read production.read inbound.read outbound.read task.read|supply-analyst|WO|read|pages/reports/Supply|—|本人|查询|
|CAP-RPT-005 入库达成、收货实绩|直接|inbound.read|auditor dock-planner inbound-clerk quality-controller receiving-reviewer statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-006 出库履约|直接|outbound.read|auditor cycle-manager cycle-service dispatch-recovery dock-planner outbound-planner shipping-clerk statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-007 任务与人员效率|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-008 盘点准确率|直接|count.read|auditor count-approver count-posting cycle-manager cycle-service inventory-controller warehouse-supervisor|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-009 异常与损耗|直接|incident.read stock.read|incident-clerk incident-reviewer|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-010 质量转换|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-011 客户退回、供应商退回|直接|return.read|auditor quality-controller returns-clerk scrap-requester statement-import statement-publish statement-verify supplier-return warehouse-supervisor|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-012 工单供料|直接|production.read|production-clerk production-supervisor supply-analyst|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-013 制造退料与完工|直接|production.read inbound.read|supply-analyst|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-014 单据审批时效|直接|approval.read|independent-approver kit-operator opening-operator|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-015 库存健康与载具绑定|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/History|—|本人|查询|
|CAP-RPT-016 生产交换|直接|integration.read production.read|需组合|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-017 供应交换|直接|integration.read inbound.read|需组合|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-018 库存对账|直接|integration.read stock.read|需组合|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-019 设备反馈|直接|integration.read task.read|需组合|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-020 载具流转|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-021 货主空载具记录|直接|carrier.write|carrier-operator|WO|read|pages/reports/metricBooks|—|本人|查询|
|CAP-RPT-022 物料综合档案|直接|stock.read production.read inbound.read outbound.read task.read|supply-analyst|WO|read|pages/reports/MaterialProfile|—|本人|查询|
|CAP-RPT-023 受控报表设计与查询|catalog|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/definition|—|本人|查询|
|CAP-RPT-023 受控报表设计与查询|query|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/definition|—|本人|查询|
|CAP-RPT-024 报表模板、运行证据与排程预演|library|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|查询|
|CAP-RPT-024 报表模板、运行证据与排程预演|versions|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-024 报表模板、运行证据与排程预演|runs|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-024 报表模板、运行证据与排程预演|workers|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-024 报表模板、运行证据与排程预演|download|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-024 报表模板、运行证据与排程预演|schedule|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-024 报表模板、运行证据与排程预演|attempts|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-024 报表模板、运行证据与排程预演|preview|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-025 维护报表、生成文件与管理排程|save|report.design stock.read|report-designer report-manager report-publisher|WO|write|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-025 维护报表、生成文件与管理排程|generate|report.design stock.read|report-designer report-manager report-publisher|WO|write|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-025 维护报表、生成文件与管理排程|publish|report.design stock.read|report-designer report-manager report-publisher|WO|write|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-025 维护报表、生成文件与管理排程|pause|report.design stock.read|report-designer report-manager report-publisher|WO|write|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-025 维护报表、生成文件与管理排程|resume|report.design stock.read|report-designer report-manager report-publisher|WO|write|pages/reports/designer/Library|—|本人|岗位|
|CAP-RPT-026 企业对账查询、预览及导出|partners|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|read|pages/reports/statements/statement|—|本人|查询|
|CAP-RPT-026 企业对账查询、预览及导出|rules|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|read|pages/reports/statements/statement|—|本人|查询|
|CAP-RPT-026 企业对账查询、预览及导出|preview_rule|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|read|pages/reports/statements/statement|—|本人|岗位|
|CAP-RPT-026 企业对账查询、预览及导出|preview|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|read|pages/reports/statements/statement|—|本人|岗位|
|CAP-RPT-026 企业对账查询、预览及导出|batches|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|read|pages/reports/statements/statement|—|本人|查询|
|CAP-RPT-026 企业对账查询、预览及导出|detail|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|read|pages/reports/statements/statement|—|本人|查询|
|CAP-RPT-026 企业对账查询、预览及导出|export|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|read|pages/reports/statements/statement|—|本人|岗位|
|CAP-RPT-027 发布对账模板与导入对账单|publish|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|write|pages/reports/statements/statement|—|本人|岗位|
|CAP-RPT-027 发布对账模板与导入对账单|import|masterdata.read report.statement return.read stock.read|statement-import statement-publish statement-verify|WO|write|pages/reports/statements/statement|—|本人|岗位|
|CAP-RPT-028 独立复核对账批次|review|masterdata.read report.statement report.verify return.read stock.read|statement-verify|WO|write|pages/reports/statements/statement|—|本人|岗位|
|CAP-SCH-001 查看值守排程与发布影响|list|schedule.read|cycle-manager duty-manager report-manager risk-scheduler|WO|read|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-001 查看值守排程与发布影响|history|schedule.read|cycle-manager duty-manager report-manager risk-scheduler|WO|read|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-001 查看值守排程与发布影响|sources|schedule.read|cycle-manager duty-manager report-manager risk-scheduler|WO|read|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-001 查看值守排程与发布影响|workers|schedule.read|cycle-manager duty-manager report-manager risk-scheduler|WO|read|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-001 查看值守排程与发布影响|preview|schedule.read|cycle-manager duty-manager report-manager risk-scheduler|WO|read|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-002 发布、暂停或补跑值守|publish|schedule.manage|cycle-manager duty-manager report-manager risk-scheduler|WO|write|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-002 发布、暂停或补跑值守|pause|schedule.manage|cycle-manager duty-manager report-manager risk-scheduler|WO|write|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-002 发布、暂停或补跑值守|resume|schedule.manage|cycle-manager duty-manager report-manager risk-scheduler|WO|write|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-SCH-003 领取到期值守票据|直接|schedule.run|cycle-service duty-service report-service risk-service|WO|read|—（值守进程）|—|服务|不开放|
|CAP-SCH-004 按票据执行到期值守|直接|schedule.run|cycle-service duty-service report-service risk-service|WO|write|—（值守进程）|—|服务|不开放|
|CAP-SCH-005 确认整位盘点建议并冻结|直接|count.read count.write outbound.read schedule.manage schedule.read stock.read|cycle-manager|WO|write|pages/strategy/DutyPanel|—|本人|岗位|
|CAP-TASK-002 Task and document lifecycle|task|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-TASK-002 Task and document lifecycle|document|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-TASK-002 Task and document lifecycle|evidence|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-TASK-002 Task and document lifecycle|takeovers|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|待核|—|本人|查询|
|CAP-TASK-004 Pause / resume / exception / takeover|pause|task.execute|movement-posting vas-operator warehouse-operator|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-TASK-004 Pause / resume / exception / takeover|resume|task.execute|movement-posting vas-operator warehouse-operator|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-TASK-004 Pause / resume / exception / takeover|exception|task.execute|movement-posting vas-operator warehouse-operator|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-TASK-004 Pause / resume / exception / takeover|takeover|task.execute|movement-posting vas-operator warehouse-operator|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-TASK-004 Pause / resume / exception / takeover|recover|task.execute|movement-posting vas-operator warehouse-operator|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-TASK-005 Execution evidence, takeovers and loss handling|mark_lost|task.execute task.read|movement-posting vas-operator warehouse-operator|对象/账号|high_risk task_id task_no action loss_digest|pages/approvals/operation pages/tasks/MovementApproval|—|本人|岗位|
|CAP-TASK-005 Execution evidence, takeovers and loss handling|write_off_loss|task.execute task.read|movement-posting vas-operator warehouse-operator|对象/账号|high_risk task_id task_no action loss_digest|pages/approvals/operation pages/tasks/MovementApproval|—|本人|岗位|
|CAP-TASK-005 Execution evidence, takeovers and loss handling|restore_loss|task.execute task.read|movement-posting vas-operator warehouse-operator|对象/账号|high_risk task_id task_no action loss_digest|pages/approvals/operation pages/tasks/MovementApproval|—|本人|岗位|
|CAP-TASK-008 Assign a warehouse task|直接|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|提案|
|CAP-TASK-009 Cancel a warehouse task|直接|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/inbound/PutawayPage|PutawayPage|本人|岗位|
|CAP-TASK-010 Confirm task line (field fact)|直接|task.execute|movement-posting vas-operator warehouse-operator|对象/账号|write|field/FieldApp pages/inbound/PutawayPage|PutawayPage 现场|本人|岗位|
|CAP-TASK-011 Start movement (in-transit protection)|直接|task.execute|movement-posting vas-operator warehouse-operator|对象/账号|write|pages/operations/OperationsPage|OperationsPage|本人|岗位|
|CAP-TASK-012 Diagnose a stalled movement|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|对象/账号|read|pages/operations/OperationsPage pages/tasks/TaskCenterPage|OperationsPage|本人|查询|
|CAP-VAS-001 增值作业与实绩|直接|task.read stock.read|auditor dock-planner duty-manager duty-service inventory-controller movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|pages/operations/Vas|Vas|本人|查询|
|CAP-VAS-002 下达或取消增值任务|book|task.read stock.read task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/Vas|Vas|本人|岗位|
|CAP-VAS-002 下达或取消增值任务|cancel|task.read stock.read task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|WO|write|pages/operations/Vas|Vas|本人|岗位|
|CAP-VAS-003 认领、报告异常或登记贴标检查|claim|task.read stock.read task.execute|movement-posting vas-operator warehouse-operator|WO|write|pages/operations/Vas|Vas|本人|岗位|
|CAP-VAS-003 认领、报告异常或登记贴标检查|problem|task.read stock.read task.execute|movement-posting vas-operator warehouse-operator|WO|write|pages/operations/Vas|Vas|本人|岗位|
|CAP-VAS-003 认领、报告异常或登记贴标检查|finish|task.read stock.read task.execute|movement-posting vas-operator warehouse-operator|WO|write|pages/operations/Vas|Vas|本人|岗位|
|CAP-VAS-004 同位换装或简单组合|pack|task.read stock.read task.execute task.post hu.write|vas-operator|WO|write|pages/operations/Vas|Vas|本人|岗位|
|CAP-WEB-001 Inbound document console|直接|inbound.read|auditor dock-planner inbound-clerk quality-controller receiving-reviewer statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|WO|read|api/console pages/config/PartnerOrders pages/inbound/InboundPage pages/inbound/PutawayPage|InboundPage PutawayPage|本人|查询|
|CAP-WEB-002 Outbound document console|直接|outbound.read|auditor cycle-manager cycle-service dispatch-recovery dock-planner outbound-planner shipping-clerk statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|WO|read|api/console pages/config/PartnerOrders pages/outbound/OutboundPage|OutboundPage|本人|查询|
|CAP-WEB-003 Stock workbench|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/console components/console/IdentityPicker field/FieldApp pages/inventory/Kitting pages/operations/Vas|Vas 现场|本人|查询|
|CAP-WEB-004 Task centre|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|WO|read|api/console field/FieldApp|现场|本人|查询|
|CAP-WEB-005 Counting console|直接|count.read|auditor count-approver count-posting cycle-manager cycle-service inventory-controller warehouse-supervisor|W|read|api/console|—|本人|查询|
|CAP-WEB-006 Returns console|直接|return.read|auditor quality-controller returns-clerk scrap-requester statement-import statement-publish statement-verify supplier-return warehouse-supervisor|WO|read|api/console|—|本人|查询|
|CAP-WEB-007 Movement and transfer console|直接|task.read|auditor dock-planner duty-manager duty-service inbound-clerk inventory-controller label-operator movement-posting movement-recovery outbound-planner production-clerk shipping-clerk supply-analyst vas-operator vas-planner warehouse-operator warehouse-supervisor|W|read|api/console|—|本人|查询|
|CAP-WEB-008 Business object picker|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/console pages/inventory/InventoryPage|InventoryPage|本人|查询|
|CAP-WEB-009 Operational reports|直接|stock.read|auditor carrier-operator count-posting cycle-manager cycle-service dispatch-recovery dock-planner duty-manager duty-service incident-clerk incident-reviewer inventory-controller kit-operator masterdata-manager movement-posting movement-recovery opening-operator outbound-planner production-clerk production-supervisor quality-controller report-designer report-manager report-publisher report-service reservation-recovery returns-clerk risk-scheduler risk-service scrap-requester shipping-clerk statement-import statement-publish statement-verify stock-reconciler strategy-manager supplier-return supply-analyst vas-operator vas-planner warehouse-designer warehouse-operator warehouse-supervisor|WO|read|api/console|—|本人|查询|
|CAP-WEB-010 Create shipment from staged bindings|直接|outbound.ship|shipping-clerk|对象/账号|write|pages/outbound/OutboundPage|OutboundPage|本人|提案|
|CAP-WEB-011 结束本批收货或正常关闭|直接|inbound.receive|inbound-clerk|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|岗位|
|CAP-WEB-012 Close a shipped outbound order|直接|outbound.write|outbound-planner|对象/账号|write|pages/outbound/OutboundPage|OutboundPage|本人|提案|
|CAP-WEB-013 Dispatch an inbound order|直接|inbound.write|inbound-clerk|对象/账号|write|pages/inbound/InboundPage|InboundPage|本人|提案|
|CAP-WEB-014 Create a pick task from reserved allocations|直接|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|对象/账号|write|pages/outbound/OutboundPage|OutboundPage|本人|提案|
|CAP-WEB-015 Create a transfer order (internal move or cross-warehouse)|直接|task.write|dock-planner duty-manager duty-service outbound-planner vas-planner warehouse-supervisor|W|write|pages/operations/OperationsPage|OperationsPage|本人|提案|
|CAP-WEB-016 Handling-unit lifecycle|create|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|提案|
|CAP-WEB-016 Handling-unit lifecycle|load|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-WEB-016 Handling-unit lifecycle|unload|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-WEB-016 Handling-unit lifecycle|nest|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-WEB-016 Handling-unit lifecycle|unnest|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-WEB-016 Handling-unit lifecycle|split|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-WEB-016 Handling-unit lifecycle|merge|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-WEB-016 Handling-unit lifecycle|repack|hu.write|configuration-manager shipping-clerk vas-operator|WO|write|pages/inventory/InventoryPage|InventoryPage|本人|岗位|
|CAP-WEB-017 Create a receiving dock or staging position|直接|masterdata.write|configuration-manager masterdata-manager warehouse-designer|W|write|待核|—|本人|提案|
|CAP-XD-001 按实收查询可匹配出库需求|直接|inbound.read outbound.read stock.read|auditor dock-planner statement-import statement-publish statement-verify supply-analyst warehouse-supervisor|WO|read|pages/inbound/Crossdock|—|本人|查询|
|CAP-XD-002 绑定收货份额并预占越库数量|直接|inbound.read outbound.read stock.read outbound.allocate outbound.reserve|dock-planner|WO|write|pages/inbound/Crossdock|—|本人|岗位|
|CAP-XD-003 解除未执行越库并恢复待上架|直接|inbound.read outbound.read stock.read outbound.cancel|需组合|WO|write|pages/outbound/OutboundPage|OutboundPage|本人|岗位|

## 来源条件

同一入口还须满足下列来源权限。预警多主题按并集核实，不能只授权预警岗位。集成须同时核实对端身份和路由。

|动作|来源|追加权限|
|---|---|---|
|CAP-AIM-001 直接|本人管理|*.global|
|CAP-AIM-002 直接|本人管理|*.global|
|CAP-AIM-003 直接|本人管理|*.global|
|CAP-AIM-004 直接|远程发送需另行授权及确认|copilot.remote|
|CAP-ALR-001 live|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-001 live|capacity|designer.read|
|CAP-ALR-001 live|late, held, unallocated|outbound.read|
|CAP-ALR-001 live|readiness|outbound.read production.read stock.read|
|CAP-ALR-001 live|delay|inbound.read|
|CAP-ALR-001 live|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-001 live|tasks|task.read|
|CAP-ALR-001 live|accuracy|count.read|
|CAP-ALR-001 live|exchange_production|integration.read production.read|
|CAP-ALR-001 live|exchange_supply|inbound.read integration.read|
|CAP-ALR-001 live|exchange_snapshot|integration.read stock.read|
|CAP-ALR-001 live|exchange_device|integration.read task.read|
|CAP-ALR-001 live|loss|incident.read stock.read|
|CAP-ALR-001 queue|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-001 queue|capacity|designer.read|
|CAP-ALR-001 queue|late, held, unallocated|outbound.read|
|CAP-ALR-001 queue|readiness|outbound.read production.read stock.read|
|CAP-ALR-001 queue|delay|inbound.read|
|CAP-ALR-001 queue|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-001 queue|tasks|task.read|
|CAP-ALR-001 queue|accuracy|count.read|
|CAP-ALR-001 queue|exchange_production|integration.read production.read|
|CAP-ALR-001 queue|exchange_supply|inbound.read integration.read|
|CAP-ALR-001 queue|exchange_snapshot|integration.read stock.read|
|CAP-ALR-001 queue|exchange_device|integration.read task.read|
|CAP-ALR-001 queue|loss|incident.read stock.read|
|CAP-ALR-001 inbox|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-001 inbox|capacity|designer.read|
|CAP-ALR-001 inbox|late, held, unallocated|outbound.read|
|CAP-ALR-001 inbox|readiness|outbound.read production.read stock.read|
|CAP-ALR-001 inbox|delay|inbound.read|
|CAP-ALR-001 inbox|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-001 inbox|tasks|task.read|
|CAP-ALR-001 inbox|accuracy|count.read|
|CAP-ALR-001 inbox|exchange_production|integration.read production.read|
|CAP-ALR-001 inbox|exchange_supply|inbound.read integration.read|
|CAP-ALR-001 inbox|exchange_snapshot|integration.read stock.read|
|CAP-ALR-001 inbox|exchange_device|integration.read task.read|
|CAP-ALR-001 inbox|loss|incident.read stock.read|
|CAP-ALR-001 history|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-001 history|capacity|designer.read|
|CAP-ALR-001 history|late, held, unallocated|outbound.read|
|CAP-ALR-001 history|readiness|outbound.read production.read stock.read|
|CAP-ALR-001 history|delay|inbound.read|
|CAP-ALR-001 history|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-001 history|tasks|task.read|
|CAP-ALR-001 history|accuracy|count.read|
|CAP-ALR-001 history|exchange_production|integration.read production.read|
|CAP-ALR-001 history|exchange_supply|inbound.read integration.read|
|CAP-ALR-001 history|exchange_snapshot|integration.read stock.read|
|CAP-ALR-001 history|exchange_device|integration.read task.read|
|CAP-ALR-001 history|loss|incident.read stock.read|
|CAP-ALR-001 people|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-001 people|capacity|designer.read|
|CAP-ALR-001 people|late, held, unallocated|outbound.read|
|CAP-ALR-001 people|readiness|outbound.read production.read stock.read|
|CAP-ALR-001 people|delay|inbound.read|
|CAP-ALR-001 people|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-001 people|tasks|task.read|
|CAP-ALR-001 people|accuracy|count.read|
|CAP-ALR-001 people|exchange_production|integration.read production.read|
|CAP-ALR-001 people|exchange_supply|inbound.read integration.read|
|CAP-ALR-001 people|exchange_snapshot|integration.read stock.read|
|CAP-ALR-001 people|exchange_device|integration.read task.read|
|CAP-ALR-001 people|loss|incident.read stock.read|
|CAP-ALR-001 preview|expiry, quarantine, idle, short, surplus|alert.configure stock.read|
|CAP-ALR-001 preview|capacity|alert.configure designer.read|
|CAP-ALR-001 preview|late, held, unallocated|alert.configure outbound.read|
|CAP-ALR-001 preview|readiness|alert.configure outbound.read production.read stock.read|
|CAP-ALR-001 preview|delay|alert.configure inbound.read|
|CAP-ALR-001 preview|production|alert.configure inbound.read outbound.read production.read stock.read|
|CAP-ALR-001 preview|tasks|alert.configure task.read|
|CAP-ALR-001 preview|accuracy|alert.configure count.read|
|CAP-ALR-001 preview|exchange_production|alert.configure integration.read production.read|
|CAP-ALR-001 preview|exchange_supply|alert.configure inbound.read integration.read|
|CAP-ALR-001 preview|exchange_snapshot|alert.configure integration.read stock.read|
|CAP-ALR-001 preview|exchange_device|alert.configure integration.read task.read|
|CAP-ALR-001 preview|loss|alert.configure incident.read stock.read|
|CAP-ALR-002 publish|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-002 publish|capacity|designer.read|
|CAP-ALR-002 publish|late, held, unallocated|outbound.read|
|CAP-ALR-002 publish|readiness|outbound.read production.read stock.read|
|CAP-ALR-002 publish|delay|inbound.read|
|CAP-ALR-002 publish|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-002 publish|tasks|task.read|
|CAP-ALR-002 publish|accuracy|count.read|
|CAP-ALR-002 publish|exchange_production|integration.read production.read|
|CAP-ALR-002 publish|exchange_supply|inbound.read integration.read|
|CAP-ALR-002 publish|exchange_snapshot|integration.read stock.read|
|CAP-ALR-002 publish|exchange_device|integration.read task.read|
|CAP-ALR-002 publish|loss|incident.read stock.read|
|CAP-ALR-002 assign|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-002 assign|capacity|designer.read|
|CAP-ALR-002 assign|late, held, unallocated|outbound.read|
|CAP-ALR-002 assign|readiness|outbound.read production.read stock.read|
|CAP-ALR-002 assign|delay|inbound.read|
|CAP-ALR-002 assign|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-002 assign|tasks|task.read|
|CAP-ALR-002 assign|accuracy|count.read|
|CAP-ALR-002 assign|exchange_production|integration.read production.read|
|CAP-ALR-002 assign|exchange_supply|inbound.read integration.read|
|CAP-ALR-002 assign|exchange_snapshot|integration.read stock.read|
|CAP-ALR-002 assign|exchange_device|integration.read task.read|
|CAP-ALR-002 assign|loss|incident.read stock.read|
|CAP-ALR-003 scan|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-003 scan|capacity|designer.read|
|CAP-ALR-003 scan|late, held, unallocated|outbound.read|
|CAP-ALR-003 scan|readiness|outbound.read production.read stock.read|
|CAP-ALR-003 scan|delay|inbound.read|
|CAP-ALR-003 scan|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-003 scan|tasks|task.read|
|CAP-ALR-003 scan|accuracy|count.read|
|CAP-ALR-003 scan|exchange_production|integration.read production.read|
|CAP-ALR-003 scan|exchange_supply|inbound.read integration.read|
|CAP-ALR-003 scan|exchange_snapshot|integration.read stock.read|
|CAP-ALR-003 scan|exchange_device|integration.read task.read|
|CAP-ALR-003 scan|loss|incident.read stock.read|
|CAP-ALR-004 handle|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-004 handle|capacity|designer.read|
|CAP-ALR-004 handle|late, held, unallocated|outbound.read|
|CAP-ALR-004 handle|readiness|outbound.read production.read stock.read|
|CAP-ALR-004 handle|delay|inbound.read|
|CAP-ALR-004 handle|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-004 handle|tasks|task.read|
|CAP-ALR-004 handle|accuracy|count.read|
|CAP-ALR-004 handle|exchange_production|integration.read production.read|
|CAP-ALR-004 handle|exchange_supply|inbound.read integration.read|
|CAP-ALR-004 handle|exchange_snapshot|integration.read stock.read|
|CAP-ALR-004 handle|exchange_device|integration.read task.read|
|CAP-ALR-004 handle|loss|incident.read stock.read|
|CAP-ALR-004 verify|expiry, quarantine, idle, short, surplus|stock.read|
|CAP-ALR-004 verify|capacity|designer.read|
|CAP-ALR-004 verify|late, held, unallocated|outbound.read|
|CAP-ALR-004 verify|readiness|outbound.read production.read stock.read|
|CAP-ALR-004 verify|delay|inbound.read|
|CAP-ALR-004 verify|production|inbound.read outbound.read production.read stock.read|
|CAP-ALR-004 verify|tasks|task.read|
|CAP-ALR-004 verify|accuracy|count.read|
|CAP-ALR-004 verify|exchange_production|integration.read production.read|
|CAP-ALR-004 verify|exchange_supply|inbound.read integration.read|
|CAP-ALR-004 verify|exchange_snapshot|integration.read stock.read|
|CAP-ALR-004 verify|exchange_device|integration.read task.read|
|CAP-ALR-004 verify|loss|incident.read stock.read|
|CAP-AUD-003 events|策略与执行, 拣货包装发运|outbound.read task.read|
|CAP-AUD-003 events|异常处置|incident.read|
|CAP-AUD-003 events|盘点调整|count.read|
|CAP-AUD-003 events|业务审批|approval.read|
|CAP-AUD-003 events|生产供退料|inbound.read production.read task.read|
|CAP-AUD-003 events|入库上架|inbound.read task.read|
|CAP-AUD-003 events|生产消息|integration.read production.read|
|CAP-AUD-003 events|生产消息与发布|integration.configure integration.read production.read|
|CAP-AUD-003 events|供应消息|inbound.read integration.read|
|CAP-AUD-003 events|供应消息与发布|inbound.read integration.configure integration.read|
|CAP-AUD-003 events|库存消息|integration.read|
|CAP-AUD-003 events|库存消息与发布|integration.configure integration.read|
|CAP-AUD-003 events|设备消息|integration.read task.read|
|CAP-AUD-003 events|设备消息与发布|integration.configure integration.read task.read|
|CAP-CFG-001 my_uses|库存冻结|count.write|
|CAP-CFG-001 my_uses|收货差异|inbound.decide|
|CAP-CFG-001 my_uses|任务异常|task.execute|
|CAP-CFG-001 my_uses|任务取消|task.write|
|CAP-CFG-001 my_uses|盘点差异|count.review|
|CAP-CFG-001 my_uses|客户退货|return.write|
|CAP-CFG-001 my_uses|生产退料|production.write stock.read task.execute task.post task.write|
|CAP-CFG-001 my_uses|异常判定|incident.decide incident.read stock.read|
|CAP-CFG-002 set_requirement|企业原因必选要求|*.global masterdata.read|
|CAP-CFG-007 create|设置伙伴分类|masterdata.read|
|CAP-CFG-007 update|设置伙伴分类|masterdata.read|
|CAP-CFG-008 直接|共享字典及单位预览与提交|*.global config.manage|
|CAP-CFG-008 直接|共享字典及单位预览与提交|*.global config.manage|
|CAP-CFG-008 直接|共享字典及单位预览与提交|*.global config.manage|
|CAP-CFG-009 直接|共享字典及单位预览与提交|*.global config.manage|
|CAP-CNT-003 直接|引用企业原因分类|masterdata.read|
|CAP-DOC-004 handover|收货核实|inbound.read|
|CAP-DOC-005 flow_read|企业流程定义|*.global|
|CAP-DOC-005 flow_choices|企业流程定义|*.global|
|CAP-DOC-005 flow_preview|企业流程定义|*.global|
|CAP-DOC-005 flow_simulate|企业流程定义|*.global|
|CAP-DOC-006 flow_save|企业流程定义|*.global|
|CAP-DOC-006 flow_publish|企业流程定义|*.global|
|CAP-DOC-006 flow_retire|企业流程定义|*.global|
|CAP-IE-001 create_rule|补货|strategy.manage|
|CAP-IE-001 set_rule_enabled|补货|strategy.manage|
|CAP-IE-001 list_rules|补货|stock.read task.read|
|CAP-IE-001 confirm_task|补货|stock.read task.execute task.post task.read|
|CAP-IE-001 list_tasks|补货|stock.read task.read|
|CAP-IE-002 freeze|引用企业原因分类|masterdata.read|
|CAP-IGW-002 services|production|integration.configure production.read|
|CAP-IGW-002 services|supply|inbound.read integration.configure|
|CAP-IGW-002 services|snapshot|integration.configure stock.read|
|CAP-IGW-002 services|device|integration.configure task.read|
|CAP-IGW-002 templates|production|integration.configure production.read|
|CAP-IGW-002 templates|supply|inbound.read integration.configure|
|CAP-IGW-002 templates|snapshot|integration.configure stock.read|
|CAP-IGW-002 templates|device|integration.configure task.read|
|CAP-IGW-002 routes|production|production.read|
|CAP-IGW-002 routes|supply|inbound.read|
|CAP-IGW-002 routes|snapshot|stock.read|
|CAP-IGW-002 routes|device|task.read|
|CAP-IGW-002 releases|production|integration.configure production.read|
|CAP-IGW-002 releases|supply|inbound.read integration.configure|
|CAP-IGW-002 releases|snapshot|integration.configure stock.read|
|CAP-IGW-002 releases|device|integration.configure task.read|
|CAP-IGW-002 messages|production|production.read|
|CAP-IGW-002 messages|supply|inbound.read|
|CAP-IGW-002 messages|snapshot|stock.read|
|CAP-IGW-002 messages|device|task.read|
|CAP-IGW-002 detail|production|production.read|
|CAP-IGW-002 detail|supply|inbound.read|
|CAP-IGW-002 detail|snapshot|stock.read|
|CAP-IGW-002 detail|device|task.read|
|CAP-IGW-002 preview|production|integration.configure production.read|
|CAP-IGW-002 preview|supply|inbound.read integration.configure|
|CAP-IGW-002 preview|snapshot|integration.configure stock.read|
|CAP-IGW-002 preview|device|integration.configure task.read|
|CAP-IGW-003 publish|production|production.read|
|CAP-IGW-003 publish|supply|inbound.read|
|CAP-IGW-003 publish|snapshot|stock.read|
|CAP-IGW-003 publish|device|task.read|
|CAP-IGW-004 process|production|production.read production.write|
|CAP-IGW-004 process|supply|inbound.read inbound.receive|
|CAP-IGW-004 process|snapshot|stock.read|
|CAP-IGW-004 process|device|task.read|
|CAP-IGW-004 reject|production|production.read production.write|
|CAP-IGW-004 reject|supply|inbound.read inbound.receive|
|CAP-IGW-004 reject|snapshot|stock.read|
|CAP-IGW-004 reject|device|task.read|
|CAP-IGW-004 refresh|production|production.read production.write|
|CAP-IGW-004 refresh|supply|inbound.read inbound.receive|
|CAP-IGW-004 refresh|snapshot|stock.read|
|CAP-IGW-004 refresh|device|task.read|
|CAP-IGW-004 resolve|production|production.read production.write|
|CAP-IGW-004 resolve|supply|inbound.read inbound.receive|
|CAP-IGW-004 resolve|snapshot|stock.read|
|CAP-IGW-004 resolve|device|task.read|
|CAP-IGW-004 verify|production|production.read production.write|
|CAP-IGW-004 verify|supply|inbound.read inbound.receive|
|CAP-IGW-004 verify|snapshot|stock.read|
|CAP-IGW-004 verify|device|task.read|
|CAP-IN-006 直接|关联业务伙伴|masterdata.read|
|CAP-IN-010 直接|引用企业原因分类|masterdata.read|
|CAP-INC-003 restore|引用企业原因分类|masterdata.read|
|CAP-INC-003 scrap|引用企业原因分类|masterdata.read|
|CAP-INC-003 reject|引用企业原因分类|masterdata.read|
|CAP-INC-003 repack|引用企业原因分类|masterdata.read|
|CAP-KB-002 直接|本人管理|*.global|
|CAP-KB-003 直接|本人管理|*.global|
|CAP-OPEN-001 直接|销售预占|outbound.read|
|CAP-OPEN-002 直接|人工冻结|count.write|
|CAP-OPEN-002 直接|销售预占|outbound.allocate outbound.read outbound.reserve|
|CAP-OUT-001 直接|关联业务伙伴|masterdata.read|
|CAP-OUT-014 release|波次|outbound.allocate outbound.reserve task.write|
|CAP-OUT-014 progress|波次|task.read|
|CAP-OUT-014 zone_tasks|波次|task.read|
|CAP-OUT-014 generate_zone_tasks|波次|task.write|
|CAP-OUT-014 work_groups|波次|task.read|
|CAP-OUT-014 cancel|波次|outbound.cancel outbound.reserve task.write|
|CAP-PROD-005 return|引用企业原因分类|masterdata.read|
|CAP-RES-013 putaway_references|关联业务明细|task.read|
|CAP-RES-013 allocation_references|关联业务明细|outbound.read|
|CAP-RET-001 直接|引用企业原因分类|masterdata.read|
|CAP-RPT-023 query|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read|
|CAP-RPT-023 query|货主空载具记录|carrier.write|
|CAP-RPT-023 query|生产交换|integration.read production.read|
|CAP-RPT-023 query|供应交换|inbound.read integration.read|
|CAP-RPT-023 query|库存对账|integration.read|
|CAP-RPT-023 query|设备反馈|integration.read task.read|
|CAP-RPT-023 query|入库达成, 收货实绩|inbound.read|
|CAP-RPT-023 query|出库履约|outbound.read|
|CAP-RPT-023 query|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|task.read|
|CAP-RPT-023 query|盘点准确率, 盘点进度, 盘点调整实绩|count.read|
|CAP-RPT-023 query|异常与损耗|incident.read|
|CAP-RPT-023 query|客户退回, 供应商退回|return.read|
|CAP-RPT-023 query|制造退料与完工|inbound.read production.read|
|CAP-RPT-023 query|单据审批时效|approval.read|
|CAP-RPT-023 query|客户订单履约|masterdata.read outbound.read|
|CAP-RPT-023 query|越库分流与发运|inbound.read outbound.read|
|CAP-RPT-024 library|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read|
|CAP-RPT-024 library|货主空载具记录|carrier.write|
|CAP-RPT-024 library|生产交换|integration.read production.read|
|CAP-RPT-024 library|供应交换|inbound.read integration.read|
|CAP-RPT-024 library|库存对账|integration.read|
|CAP-RPT-024 library|设备反馈|integration.read task.read|
|CAP-RPT-024 library|入库达成, 收货实绩|inbound.read|
|CAP-RPT-024 library|出库履约|outbound.read|
|CAP-RPT-024 library|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|task.read|
|CAP-RPT-024 library|盘点准确率, 盘点进度, 盘点调整实绩|count.read|
|CAP-RPT-024 library|异常与损耗|incident.read|
|CAP-RPT-024 library|客户退回, 供应商退回|return.read|
|CAP-RPT-024 library|制造退料与完工|inbound.read production.read|
|CAP-RPT-024 library|单据审批时效|approval.read|
|CAP-RPT-024 library|客户订单履约|masterdata.read outbound.read|
|CAP-RPT-024 library|越库分流与发运|inbound.read outbound.read|
|CAP-RPT-024 versions|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|report.design|
|CAP-RPT-024 versions|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read report.design|
|CAP-RPT-024 versions|货主空载具记录|carrier.write report.design|
|CAP-RPT-024 versions|生产交换|integration.read production.read report.design|
|CAP-RPT-024 versions|供应交换|inbound.read integration.read report.design|
|CAP-RPT-024 versions|库存对账|integration.read report.design|
|CAP-RPT-024 versions|设备反馈|integration.read report.design task.read|
|CAP-RPT-024 versions|入库达成, 收货实绩|inbound.read report.design|
|CAP-RPT-024 versions|出库履约|outbound.read report.design|
|CAP-RPT-024 versions|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|report.design task.read|
|CAP-RPT-024 versions|盘点准确率, 盘点进度, 盘点调整实绩|count.read report.design|
|CAP-RPT-024 versions|异常与损耗|incident.read report.design|
|CAP-RPT-024 versions|客户退回, 供应商退回|report.design return.read|
|CAP-RPT-024 versions|制造退料与完工|inbound.read production.read report.design|
|CAP-RPT-024 versions|单据审批时效|approval.read report.design|
|CAP-RPT-024 versions|客户订单履约|masterdata.read outbound.read report.design|
|CAP-RPT-024 versions|越库分流与发运|inbound.read outbound.read report.design|
|CAP-RPT-024 runs|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|report.design|
|CAP-RPT-024 runs|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read report.design|
|CAP-RPT-024 runs|货主空载具记录|carrier.write report.design|
|CAP-RPT-024 runs|生产交换|integration.read production.read report.design|
|CAP-RPT-024 runs|供应交换|inbound.read integration.read report.design|
|CAP-RPT-024 runs|库存对账|integration.read report.design|
|CAP-RPT-024 runs|设备反馈|integration.read report.design task.read|
|CAP-RPT-024 runs|入库达成, 收货实绩|inbound.read report.design|
|CAP-RPT-024 runs|出库履约|outbound.read report.design|
|CAP-RPT-024 runs|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|report.design task.read|
|CAP-RPT-024 runs|盘点准确率, 盘点进度, 盘点调整实绩|count.read report.design|
|CAP-RPT-024 runs|异常与损耗|incident.read report.design|
|CAP-RPT-024 runs|客户退回, 供应商退回|report.design return.read|
|CAP-RPT-024 runs|制造退料与完工|inbound.read production.read report.design|
|CAP-RPT-024 runs|单据审批时效|approval.read report.design|
|CAP-RPT-024 runs|客户订单履约|masterdata.read outbound.read report.design|
|CAP-RPT-024 runs|越库分流与发运|inbound.read outbound.read report.design|
|CAP-RPT-024 workers|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|货主空载具记录|carrier.write report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|生产交换|integration.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|供应交换|inbound.read integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|库存对账|integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|设备反馈|integration.read report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 workers|入库达成, 收货实绩|inbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|出库履约|outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 workers|盘点准确率, 盘点进度, 盘点调整实绩|count.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|异常与损耗|incident.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|客户退回, 供应商退回|report.design return.read schedule.manage schedule.read|
|CAP-RPT-024 workers|制造退料与完工|inbound.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|客户订单履约|masterdata.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 workers|越库分流与发运|inbound.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 download|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|report.design|
|CAP-RPT-024 download|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read report.design|
|CAP-RPT-024 download|货主空载具记录|carrier.write report.design|
|CAP-RPT-024 download|生产交换|integration.read production.read report.design|
|CAP-RPT-024 download|供应交换|inbound.read integration.read report.design|
|CAP-RPT-024 download|库存对账|integration.read report.design|
|CAP-RPT-024 download|设备反馈|integration.read report.design task.read|
|CAP-RPT-024 download|入库达成, 收货实绩|inbound.read report.design|
|CAP-RPT-024 download|出库履约|outbound.read report.design|
|CAP-RPT-024 download|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|report.design task.read|
|CAP-RPT-024 download|盘点准确率, 盘点进度, 盘点调整实绩|count.read report.design|
|CAP-RPT-024 download|异常与损耗|incident.read report.design|
|CAP-RPT-024 download|客户退回, 供应商退回|report.design return.read|
|CAP-RPT-024 download|制造退料与完工|inbound.read production.read report.design|
|CAP-RPT-024 download|单据审批时效|approval.read report.design|
|CAP-RPT-024 download|客户订单履约|masterdata.read outbound.read report.design|
|CAP-RPT-024 download|越库分流与发运|inbound.read outbound.read report.design|
|CAP-RPT-024 schedule|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|货主空载具记录|carrier.write report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|生产交换|integration.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|供应交换|inbound.read integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|库存对账|integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|设备反馈|integration.read report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 schedule|入库达成, 收货实绩|inbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|出库履约|outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 schedule|盘点准确率, 盘点进度, 盘点调整实绩|count.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|异常与损耗|incident.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|客户退回, 供应商退回|report.design return.read schedule.manage schedule.read|
|CAP-RPT-024 schedule|制造退料与完工|inbound.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|客户订单履约|masterdata.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 schedule|越库分流与发运|inbound.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|货主空载具记录|carrier.write report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|生产交换|integration.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|供应交换|inbound.read integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|库存对账|integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|设备反馈|integration.read report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 attempts|入库达成, 收货实绩|inbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|出库履约|outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 attempts|盘点准确率, 盘点进度, 盘点调整实绩|count.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|异常与损耗|incident.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|客户退回, 供应商退回|report.design return.read schedule.manage schedule.read|
|CAP-RPT-024 attempts|制造退料与完工|inbound.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|客户订单履约|masterdata.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 attempts|越库分流与发运|inbound.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|货主空载具记录|carrier.write report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|生产交换|integration.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|供应交换|inbound.read integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|库存对账|integration.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|设备反馈|integration.read report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 preview|入库达成, 收货实绩|inbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|出库履约|outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|report.design schedule.manage schedule.read task.read|
|CAP-RPT-024 preview|盘点准确率, 盘点进度, 盘点调整实绩|count.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|异常与损耗|incident.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|客户退回, 供应商退回|report.design return.read schedule.manage schedule.read|
|CAP-RPT-024 preview|制造退料与完工|inbound.read production.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|客户订单履约|masterdata.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-024 preview|越库分流与发运|inbound.read outbound.read report.design schedule.manage schedule.read|
|CAP-RPT-025 save|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read|
|CAP-RPT-025 save|货主空载具记录|carrier.write|
|CAP-RPT-025 save|生产交换|integration.read production.read|
|CAP-RPT-025 save|供应交换|inbound.read integration.read|
|CAP-RPT-025 save|库存对账|integration.read|
|CAP-RPT-025 save|设备反馈|integration.read task.read|
|CAP-RPT-025 save|入库达成, 收货实绩|inbound.read|
|CAP-RPT-025 save|出库履约|outbound.read|
|CAP-RPT-025 save|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|task.read|
|CAP-RPT-025 save|盘点准确率, 盘点进度, 盘点调整实绩|count.read|
|CAP-RPT-025 save|异常与损耗|incident.read|
|CAP-RPT-025 save|客户退回, 供应商退回|return.read|
|CAP-RPT-025 save|制造退料与完工|inbound.read production.read|
|CAP-RPT-025 save|单据审批时效|approval.read|
|CAP-RPT-025 save|客户订单履约|masterdata.read outbound.read|
|CAP-RPT-025 save|越库分流与发运|inbound.read outbound.read|
|CAP-RPT-025 save|共享发布|report.publish|
|CAP-RPT-025 generate|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read|
|CAP-RPT-025 generate|货主空载具记录|carrier.write|
|CAP-RPT-025 generate|生产交换|integration.read production.read|
|CAP-RPT-025 generate|供应交换|inbound.read integration.read|
|CAP-RPT-025 generate|库存对账|integration.read|
|CAP-RPT-025 generate|设备反馈|integration.read task.read|
|CAP-RPT-025 generate|入库达成, 收货实绩|inbound.read|
|CAP-RPT-025 generate|出库履约|outbound.read|
|CAP-RPT-025 generate|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|task.read|
|CAP-RPT-025 generate|盘点准确率, 盘点进度, 盘点调整实绩|count.read|
|CAP-RPT-025 generate|异常与损耗|incident.read|
|CAP-RPT-025 generate|客户退回, 供应商退回|return.read|
|CAP-RPT-025 generate|制造退料与完工|inbound.read production.read|
|CAP-RPT-025 generate|单据审批时效|approval.read|
|CAP-RPT-025 generate|客户订单履约|masterdata.read outbound.read|
|CAP-RPT-025 generate|越库分流与发运|inbound.read outbound.read|
|CAP-RPT-025 publish|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|schedule.manage schedule.read|
|CAP-RPT-025 publish|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read schedule.manage schedule.read|
|CAP-RPT-025 publish|货主空载具记录|carrier.write schedule.manage schedule.read|
|CAP-RPT-025 publish|生产交换|integration.read production.read schedule.manage schedule.read|
|CAP-RPT-025 publish|供应交换|inbound.read integration.read schedule.manage schedule.read|
|CAP-RPT-025 publish|库存对账|integration.read schedule.manage schedule.read|
|CAP-RPT-025 publish|设备反馈|integration.read schedule.manage schedule.read task.read|
|CAP-RPT-025 publish|入库达成, 收货实绩|inbound.read schedule.manage schedule.read|
|CAP-RPT-025 publish|出库履约|outbound.read schedule.manage schedule.read|
|CAP-RPT-025 publish|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|schedule.manage schedule.read task.read|
|CAP-RPT-025 publish|盘点准确率, 盘点进度, 盘点调整实绩|count.read schedule.manage schedule.read|
|CAP-RPT-025 publish|异常与损耗|incident.read schedule.manage schedule.read|
|CAP-RPT-025 publish|客户退回, 供应商退回|return.read schedule.manage schedule.read|
|CAP-RPT-025 publish|制造退料与完工|inbound.read production.read schedule.manage schedule.read|
|CAP-RPT-025 publish|客户订单履约|masterdata.read outbound.read schedule.manage schedule.read|
|CAP-RPT-025 publish|越库分流与发运|inbound.read outbound.read schedule.manage schedule.read|
|CAP-RPT-025 pause|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|schedule.manage schedule.read|
|CAP-RPT-025 pause|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read schedule.manage schedule.read|
|CAP-RPT-025 pause|货主空载具记录|carrier.write schedule.manage schedule.read|
|CAP-RPT-025 pause|生产交换|integration.read production.read schedule.manage schedule.read|
|CAP-RPT-025 pause|供应交换|inbound.read integration.read schedule.manage schedule.read|
|CAP-RPT-025 pause|库存对账|integration.read schedule.manage schedule.read|
|CAP-RPT-025 pause|设备反馈|integration.read schedule.manage schedule.read task.read|
|CAP-RPT-025 pause|入库达成, 收货实绩|inbound.read schedule.manage schedule.read|
|CAP-RPT-025 pause|出库履约|outbound.read schedule.manage schedule.read|
|CAP-RPT-025 pause|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|schedule.manage schedule.read task.read|
|CAP-RPT-025 pause|盘点准确率, 盘点进度, 盘点调整实绩|count.read schedule.manage schedule.read|
|CAP-RPT-025 pause|异常与损耗|incident.read schedule.manage schedule.read|
|CAP-RPT-025 pause|客户退回, 供应商退回|return.read schedule.manage schedule.read|
|CAP-RPT-025 pause|制造退料与完工|inbound.read production.read schedule.manage schedule.read|
|CAP-RPT-025 pause|客户订单履约|masterdata.read outbound.read schedule.manage schedule.read|
|CAP-RPT-025 pause|越库分流与发运|inbound.read outbound.read schedule.manage schedule.read|
|CAP-RPT-025 resume|实时库存结构, 物料收发存与模拟库龄, 库位与身份收发存, 实际库存流水, 载具流转, 质量转换, 容器状态分布, 组套与拆套过账, 调拨与损失过账|schedule.manage schedule.read|
|CAP-RPT-025 resume|实际消耗趋势, 工单供料, 生产备料与领退实绩|production.read schedule.manage schedule.read|
|CAP-RPT-025 resume|货主空载具记录|carrier.write schedule.manage schedule.read|
|CAP-RPT-025 resume|生产交换|integration.read production.read schedule.manage schedule.read|
|CAP-RPT-025 resume|供应交换|inbound.read integration.read schedule.manage schedule.read|
|CAP-RPT-025 resume|库存对账|integration.read schedule.manage schedule.read|
|CAP-RPT-025 resume|设备反馈|integration.read schedule.manage schedule.read task.read|
|CAP-RPT-025 resume|入库达成, 收货实绩|inbound.read schedule.manage schedule.read|
|CAP-RPT-025 resume|出库履约|outbound.read schedule.manage schedule.read|
|CAP-RPT-025 resume|任务与人员效率, 搬运、上架与补货行, 增值作业实绩|schedule.manage schedule.read task.read|
|CAP-RPT-025 resume|盘点准确率, 盘点进度, 盘点调整实绩|count.read schedule.manage schedule.read|
|CAP-RPT-025 resume|异常与损耗|incident.read schedule.manage schedule.read|
|CAP-RPT-025 resume|客户退回, 供应商退回|return.read schedule.manage schedule.read|
|CAP-RPT-025 resume|制造退料与完工|inbound.read production.read schedule.manage schedule.read|
|CAP-RPT-025 resume|客户订单履约|masterdata.read outbound.read schedule.manage schedule.read|
|CAP-RPT-025 resume|越库分流与发运|inbound.read outbound.read schedule.manage schedule.read|
|CAP-RPT-026 partners|客户|outbound.read|
|CAP-RPT-026 partners|供应商|inbound.read|
|CAP-RPT-026 rules|客户|outbound.read|
|CAP-RPT-026 rules|供应商|inbound.read|
|CAP-RPT-026 preview_rule|客户|outbound.read report.publish|
|CAP-RPT-026 preview_rule|供应商|inbound.read report.publish|
|CAP-RPT-026 preview|客户|outbound.read report.import|
|CAP-RPT-026 preview|供应商|inbound.read report.import|
|CAP-RPT-026 batches|客户|outbound.read|
|CAP-RPT-026 batches|供应商|inbound.read|
|CAP-RPT-026 detail|客户|outbound.read|
|CAP-RPT-026 detail|供应商|inbound.read|
|CAP-RPT-026 export|客户|outbound.read|
|CAP-RPT-026 export|供应商|inbound.read|
|CAP-RPT-027 publish|客户|outbound.read report.publish|
|CAP-RPT-027 publish|供应商|inbound.read report.publish|
|CAP-RPT-027 import|客户|outbound.read report.import|
|CAP-RPT-027 import|供应商|inbound.read report.import|
|CAP-RPT-028 review|客户|outbound.read|
|CAP-RPT-028 review|供应商|inbound.read|
|CAP-SCH-001 list|本人replenish|stock.read task.read task.write|
|CAP-SCH-001 list|本人cycle|count.read outbound.read stock.read|
|CAP-SCH-001 list|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.read alert.scan stock.read|
|CAP-SCH-001 list|本人risk.capacity|alert.read alert.scan designer.read|
|CAP-SCH-001 list|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.read alert.scan outbound.read|
|CAP-SCH-001 list|本人risk.readiness|alert.read alert.scan outbound.read production.read stock.read|
|CAP-SCH-001 list|本人risk.delay|alert.read alert.scan inbound.read|
|CAP-SCH-001 list|本人risk.production|alert.read alert.scan inbound.read outbound.read production.read stock.read|
|CAP-SCH-001 list|本人risk.tasks|alert.read alert.scan task.read|
|CAP-SCH-001 list|本人risk.accuracy|alert.read alert.scan count.read|
|CAP-SCH-001 list|本人risk.exchange_production|alert.read alert.scan integration.read production.read|
|CAP-SCH-001 list|本人risk.exchange_supply|alert.read alert.scan inbound.read integration.read|
|CAP-SCH-001 list|本人risk.exchange_snapshot|alert.read alert.scan integration.read stock.read|
|CAP-SCH-001 list|本人risk.exchange_device|alert.read alert.scan integration.read task.read|
|CAP-SCH-001 list|本人risk.loss|alert.read alert.scan incident.read stock.read|
|CAP-SCH-001 history|本人replenish|stock.read task.read task.write|
|CAP-SCH-001 history|本人cycle|count.read outbound.read stock.read|
|CAP-SCH-001 history|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.read alert.scan stock.read|
|CAP-SCH-001 history|本人risk.capacity|alert.read alert.scan designer.read|
|CAP-SCH-001 history|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.read alert.scan outbound.read|
|CAP-SCH-001 history|本人risk.readiness|alert.read alert.scan outbound.read production.read stock.read|
|CAP-SCH-001 history|本人risk.delay|alert.read alert.scan inbound.read|
|CAP-SCH-001 history|本人risk.production|alert.read alert.scan inbound.read outbound.read production.read stock.read|
|CAP-SCH-001 history|本人risk.tasks|alert.read alert.scan task.read|
|CAP-SCH-001 history|本人risk.accuracy|alert.read alert.scan count.read|
|CAP-SCH-001 history|本人risk.exchange_production|alert.read alert.scan integration.read production.read|
|CAP-SCH-001 history|本人risk.exchange_supply|alert.read alert.scan inbound.read integration.read|
|CAP-SCH-001 history|本人risk.exchange_snapshot|alert.read alert.scan integration.read stock.read|
|CAP-SCH-001 history|本人risk.exchange_device|alert.read alert.scan integration.read task.read|
|CAP-SCH-001 history|本人risk.loss|alert.read alert.scan incident.read stock.read|
|CAP-SCH-001 sources|本人replenish|stock.read task.read task.write|
|CAP-SCH-001 sources|本人cycle|count.read outbound.read stock.read|
|CAP-SCH-001 sources|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.read alert.scan stock.read|
|CAP-SCH-001 sources|本人risk.capacity|alert.read alert.scan designer.read|
|CAP-SCH-001 sources|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.read alert.scan outbound.read|
|CAP-SCH-001 sources|本人risk.readiness|alert.read alert.scan outbound.read production.read stock.read|
|CAP-SCH-001 sources|本人risk.delay|alert.read alert.scan inbound.read|
|CAP-SCH-001 sources|本人risk.production|alert.read alert.scan inbound.read outbound.read production.read stock.read|
|CAP-SCH-001 sources|本人risk.tasks|alert.read alert.scan task.read|
|CAP-SCH-001 sources|本人risk.accuracy|alert.read alert.scan count.read|
|CAP-SCH-001 sources|本人risk.exchange_production|alert.read alert.scan integration.read production.read|
|CAP-SCH-001 sources|本人risk.exchange_supply|alert.read alert.scan inbound.read integration.read|
|CAP-SCH-001 sources|本人risk.exchange_snapshot|alert.read alert.scan integration.read stock.read|
|CAP-SCH-001 sources|本人risk.exchange_device|alert.read alert.scan integration.read task.read|
|CAP-SCH-001 sources|本人risk.loss|alert.read alert.scan incident.read stock.read|
|CAP-SCH-001 workers|本人replenish|stock.read task.read task.write|
|CAP-SCH-001 workers|本人cycle|count.read outbound.read stock.read|
|CAP-SCH-001 workers|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.read alert.scan stock.read|
|CAP-SCH-001 workers|本人risk.capacity|alert.read alert.scan designer.read|
|CAP-SCH-001 workers|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.read alert.scan outbound.read|
|CAP-SCH-001 workers|本人risk.readiness|alert.read alert.scan outbound.read production.read stock.read|
|CAP-SCH-001 workers|本人risk.delay|alert.read alert.scan inbound.read|
|CAP-SCH-001 workers|本人risk.production|alert.read alert.scan inbound.read outbound.read production.read stock.read|
|CAP-SCH-001 workers|本人risk.tasks|alert.read alert.scan task.read|
|CAP-SCH-001 workers|本人risk.accuracy|alert.read alert.scan count.read|
|CAP-SCH-001 workers|本人risk.exchange_production|alert.read alert.scan integration.read production.read|
|CAP-SCH-001 workers|本人risk.exchange_supply|alert.read alert.scan inbound.read integration.read|
|CAP-SCH-001 workers|本人risk.exchange_snapshot|alert.read alert.scan integration.read stock.read|
|CAP-SCH-001 workers|本人risk.exchange_device|alert.read alert.scan integration.read task.read|
|CAP-SCH-001 workers|本人risk.loss|alert.read alert.scan incident.read stock.read|
|CAP-SCH-001 preview|本人replenish|stock.read strategy.manage task.read task.write|
|CAP-SCH-001 preview|本人cycle|count.read count.write outbound.read schedule.manage stock.read|
|CAP-SCH-001 preview|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.configure alert.read alert.scan stock.read|
|CAP-SCH-001 preview|本人risk.capacity|alert.configure alert.read alert.scan designer.read|
|CAP-SCH-001 preview|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.configure alert.read alert.scan outbound.read|
|CAP-SCH-001 preview|本人risk.readiness|alert.configure alert.read alert.scan outbound.read production.read stock.read|
|CAP-SCH-001 preview|本人risk.delay|alert.configure alert.read alert.scan inbound.read|
|CAP-SCH-001 preview|本人risk.production|alert.configure alert.read alert.scan inbound.read outbound.read production.read stock.read|
|CAP-SCH-001 preview|本人risk.tasks|alert.configure alert.read alert.scan task.read|
|CAP-SCH-001 preview|本人risk.accuracy|alert.configure alert.read alert.scan count.read|
|CAP-SCH-001 preview|本人risk.exchange_production|alert.configure alert.read alert.scan integration.read production.read|
|CAP-SCH-001 preview|本人risk.exchange_supply|alert.configure alert.read alert.scan inbound.read integration.read|
|CAP-SCH-001 preview|本人risk.exchange_snapshot|alert.configure alert.read alert.scan integration.read stock.read|
|CAP-SCH-001 preview|本人risk.exchange_device|alert.configure alert.read alert.scan integration.read task.read|
|CAP-SCH-001 preview|本人risk.loss|alert.configure alert.read alert.scan incident.read stock.read|
|CAP-SCH-002 publish|本人replenish|schedule.read stock.read strategy.manage task.read task.write|
|CAP-SCH-002 publish|本人cycle|count.read count.write outbound.read schedule.read stock.read|
|CAP-SCH-002 publish|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.configure alert.read alert.scan schedule.read stock.read|
|CAP-SCH-002 publish|本人risk.capacity|alert.configure alert.read alert.scan designer.read schedule.read|
|CAP-SCH-002 publish|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.configure alert.read alert.scan outbound.read schedule.read|
|CAP-SCH-002 publish|本人risk.readiness|alert.configure alert.read alert.scan outbound.read production.read schedule.read stock.read|
|CAP-SCH-002 publish|本人risk.delay|alert.configure alert.read alert.scan inbound.read schedule.read|
|CAP-SCH-002 publish|本人risk.production|alert.configure alert.read alert.scan inbound.read outbound.read production.read schedule.read stock.read|
|CAP-SCH-002 publish|本人risk.tasks|alert.configure alert.read alert.scan schedule.read task.read|
|CAP-SCH-002 publish|本人risk.accuracy|alert.configure alert.read alert.scan count.read schedule.read|
|CAP-SCH-002 publish|本人risk.exchange_production|alert.configure alert.read alert.scan integration.read production.read schedule.read|
|CAP-SCH-002 publish|本人risk.exchange_supply|alert.configure alert.read alert.scan inbound.read integration.read schedule.read|
|CAP-SCH-002 publish|本人risk.exchange_snapshot|alert.configure alert.read alert.scan integration.read schedule.read stock.read|
|CAP-SCH-002 publish|本人risk.exchange_device|alert.configure alert.read alert.scan integration.read schedule.read task.read|
|CAP-SCH-002 publish|本人risk.loss|alert.configure alert.read alert.scan incident.read schedule.read stock.read|
|CAP-SCH-002 pause|本人replenish|schedule.read stock.read strategy.manage task.read task.write|
|CAP-SCH-002 pause|本人cycle|count.read count.write outbound.read schedule.read stock.read|
|CAP-SCH-002 pause|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.configure alert.read alert.scan schedule.read stock.read|
|CAP-SCH-002 pause|本人risk.capacity|alert.configure alert.read alert.scan designer.read schedule.read|
|CAP-SCH-002 pause|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.configure alert.read alert.scan outbound.read schedule.read|
|CAP-SCH-002 pause|本人risk.readiness|alert.configure alert.read alert.scan outbound.read production.read schedule.read stock.read|
|CAP-SCH-002 pause|本人risk.delay|alert.configure alert.read alert.scan inbound.read schedule.read|
|CAP-SCH-002 pause|本人risk.production|alert.configure alert.read alert.scan inbound.read outbound.read production.read schedule.read stock.read|
|CAP-SCH-002 pause|本人risk.tasks|alert.configure alert.read alert.scan schedule.read task.read|
|CAP-SCH-002 pause|本人risk.accuracy|alert.configure alert.read alert.scan count.read schedule.read|
|CAP-SCH-002 pause|本人risk.exchange_production|alert.configure alert.read alert.scan integration.read production.read schedule.read|
|CAP-SCH-002 pause|本人risk.exchange_supply|alert.configure alert.read alert.scan inbound.read integration.read schedule.read|
|CAP-SCH-002 pause|本人risk.exchange_snapshot|alert.configure alert.read alert.scan integration.read schedule.read stock.read|
|CAP-SCH-002 pause|本人risk.exchange_device|alert.configure alert.read alert.scan integration.read schedule.read task.read|
|CAP-SCH-002 pause|本人risk.loss|alert.configure alert.read alert.scan incident.read schedule.read stock.read|
|CAP-SCH-002 resume|本人replenish|schedule.read stock.read strategy.manage task.read task.write|
|CAP-SCH-002 resume|本人cycle|count.read count.write outbound.read schedule.read stock.read|
|CAP-SCH-002 resume|本人risk.expiry, 本人risk.quarantine, 本人risk.idle, 本人risk.short, 本人risk.surplus|alert.configure alert.read alert.scan schedule.read stock.read|
|CAP-SCH-002 resume|本人risk.capacity|alert.configure alert.read alert.scan designer.read schedule.read|
|CAP-SCH-002 resume|本人risk.late, 本人risk.held, 本人risk.unallocated|alert.configure alert.read alert.scan outbound.read schedule.read|
|CAP-SCH-002 resume|本人risk.readiness|alert.configure alert.read alert.scan outbound.read production.read schedule.read stock.read|
|CAP-SCH-002 resume|本人risk.delay|alert.configure alert.read alert.scan inbound.read schedule.read|
|CAP-SCH-002 resume|本人risk.production|alert.configure alert.read alert.scan inbound.read outbound.read production.read schedule.read stock.read|
|CAP-SCH-002 resume|本人risk.tasks|alert.configure alert.read alert.scan schedule.read task.read|
|CAP-SCH-002 resume|本人risk.accuracy|alert.configure alert.read alert.scan count.read schedule.read|
|CAP-SCH-002 resume|本人risk.exchange_production|alert.configure alert.read alert.scan integration.read production.read schedule.read|
|CAP-SCH-002 resume|本人risk.exchange_supply|alert.configure alert.read alert.scan inbound.read integration.read schedule.read|
|CAP-SCH-002 resume|本人risk.exchange_snapshot|alert.configure alert.read alert.scan integration.read schedule.read stock.read|
|CAP-SCH-002 resume|本人risk.exchange_device|alert.configure alert.read alert.scan integration.read schedule.read task.read|
|CAP-SCH-002 resume|本人risk.loss|alert.configure alert.read alert.scan incident.read schedule.read stock.read|
|CAP-SCH-003 直接|限定服务replenish|stock.read task.read task.write|
|CAP-SCH-003 直接|限定服务cycle|count.read outbound.read stock.read|
|CAP-SCH-003 直接|限定服务risk.expiry, 限定服务risk.quarantine, 限定服务risk.idle, 限定服务risk.short, 限定服务risk.surplus|alert.read alert.scan stock.read|
|CAP-SCH-003 直接|限定服务risk.capacity|alert.read alert.scan designer.read|
|CAP-SCH-003 直接|限定服务risk.late, 限定服务risk.held, 限定服务risk.unallocated|alert.read alert.scan outbound.read|
|CAP-SCH-003 直接|限定服务risk.readiness|alert.read alert.scan outbound.read production.read stock.read|
|CAP-SCH-003 直接|限定服务risk.delay|alert.read alert.scan inbound.read|
|CAP-SCH-003 直接|限定服务risk.production|alert.read alert.scan inbound.read outbound.read production.read stock.read|
|CAP-SCH-003 直接|限定服务risk.tasks|alert.read alert.scan task.read|
|CAP-SCH-003 直接|限定服务risk.accuracy|alert.read alert.scan count.read|
|CAP-SCH-003 直接|限定服务risk.exchange_production|alert.read alert.scan integration.read production.read|
|CAP-SCH-003 直接|限定服务risk.exchange_supply|alert.read alert.scan inbound.read integration.read|
|CAP-SCH-003 直接|限定服务risk.exchange_snapshot|alert.read alert.scan integration.read stock.read|
|CAP-SCH-003 直接|限定服务risk.exchange_device|alert.read alert.scan integration.read task.read|
|CAP-SCH-003 直接|限定服务risk.loss|alert.read alert.scan incident.read stock.read|
|CAP-SCH-003 直接|限定服务r.balance, 限定服务r.sku, 限定服务r.position, 限定服务r.flow, 限定服务r.carrier, 限定服务r.quality, 限定服务r.containers, 限定服务r.kits, 限定服务r.transfers|stock.read|
|CAP-SCH-003 直接|限定服务r.consume, 限定服务r.production, 限定服务r.materials|production.read stock.read|
|CAP-SCH-003 直接|限定服务r.carrier_pool|carrier.write stock.read|
|CAP-SCH-003 直接|限定服务r.exchange_production|integration.read production.read stock.read|
|CAP-SCH-003 直接|限定服务r.exchange_supply|inbound.read integration.read stock.read|
|CAP-SCH-003 直接|限定服务r.exchange_snapshot|integration.read stock.read|
|CAP-SCH-003 直接|限定服务r.exchange_device|integration.read stock.read task.read|
|CAP-SCH-003 直接|限定服务r.inbound, 限定服务r.receipt|inbound.read stock.read|
|CAP-SCH-003 直接|限定服务r.outbound|outbound.read stock.read|
|CAP-SCH-003 直接|限定服务r.tasks, 限定服务r.task_lines, 限定服务r.vas|stock.read task.read|
|CAP-SCH-003 直接|限定服务r.accuracy, 限定服务r.count_progress, 限定服务r.adjustments|count.read stock.read|
|CAP-SCH-003 直接|限定服务r.loss|incident.read stock.read|
|CAP-SCH-003 直接|限定服务r.customer, 限定服务r.supplier|return.read stock.read|
|CAP-SCH-003 直接|限定服务r.returns|inbound.read production.read stock.read|
|CAP-SCH-003 直接|限定服务r.by_customer|masterdata.read outbound.read stock.read|
|CAP-SCH-003 直接|限定服务r.dock|inbound.read outbound.read stock.read|
|CAP-SCH-004 直接|限定服务replenish|stock.read task.read task.write|
|CAP-SCH-004 直接|限定服务cycle|count.read outbound.read stock.read|
|CAP-SCH-004 直接|限定服务risk.expiry, 限定服务risk.quarantine, 限定服务risk.idle, 限定服务risk.short, 限定服务risk.surplus|alert.read alert.scan stock.read|
|CAP-SCH-004 直接|限定服务risk.capacity|alert.read alert.scan designer.read|
|CAP-SCH-004 直接|限定服务risk.late, 限定服务risk.held, 限定服务risk.unallocated|alert.read alert.scan outbound.read|
|CAP-SCH-004 直接|限定服务risk.readiness|alert.read alert.scan outbound.read production.read stock.read|
|CAP-SCH-004 直接|限定服务risk.delay|alert.read alert.scan inbound.read|
|CAP-SCH-004 直接|限定服务risk.production|alert.read alert.scan inbound.read outbound.read production.read stock.read|
|CAP-SCH-004 直接|限定服务risk.tasks|alert.read alert.scan task.read|
|CAP-SCH-004 直接|限定服务risk.accuracy|alert.read alert.scan count.read|
|CAP-SCH-004 直接|限定服务risk.exchange_production|alert.read alert.scan integration.read production.read|
|CAP-SCH-004 直接|限定服务risk.exchange_supply|alert.read alert.scan inbound.read integration.read|
|CAP-SCH-004 直接|限定服务risk.exchange_snapshot|alert.read alert.scan integration.read stock.read|
|CAP-SCH-004 直接|限定服务risk.exchange_device|alert.read alert.scan integration.read task.read|
|CAP-SCH-004 直接|限定服务risk.loss|alert.read alert.scan incident.read stock.read|
|CAP-SCH-004 直接|限定服务r.balance, 限定服务r.sku, 限定服务r.position, 限定服务r.flow, 限定服务r.carrier, 限定服务r.quality, 限定服务r.containers, 限定服务r.kits, 限定服务r.transfers|stock.read|
|CAP-SCH-004 直接|限定服务r.consume, 限定服务r.production, 限定服务r.materials|production.read stock.read|
|CAP-SCH-004 直接|限定服务r.carrier_pool|carrier.write stock.read|
|CAP-SCH-004 直接|限定服务r.exchange_production|integration.read production.read stock.read|
|CAP-SCH-004 直接|限定服务r.exchange_supply|inbound.read integration.read stock.read|
|CAP-SCH-004 直接|限定服务r.exchange_snapshot|integration.read stock.read|
|CAP-SCH-004 直接|限定服务r.exchange_device|integration.read stock.read task.read|
|CAP-SCH-004 直接|限定服务r.inbound, 限定服务r.receipt|inbound.read stock.read|
|CAP-SCH-004 直接|限定服务r.outbound|outbound.read stock.read|
|CAP-SCH-004 直接|限定服务r.tasks, 限定服务r.task_lines, 限定服务r.vas|stock.read task.read|
|CAP-SCH-004 直接|限定服务r.accuracy, 限定服务r.count_progress, 限定服务r.adjustments|count.read stock.read|
|CAP-SCH-004 直接|限定服务r.loss|incident.read stock.read|
|CAP-SCH-004 直接|限定服务r.customer, 限定服务r.supplier|return.read stock.read|
|CAP-SCH-004 直接|限定服务r.returns|inbound.read production.read stock.read|
|CAP-SCH-004 直接|限定服务r.by_customer|masterdata.read outbound.read stock.read|
|CAP-SCH-004 直接|限定服务r.dock|inbound.read outbound.read stock.read|
|CAP-TASK-004 exception|引用企业原因分类|masterdata.read|
|CAP-TASK-009 直接|引用企业原因分类|masterdata.read|

共 61 个模板，75 项权限，222 个契约，509 个顶层动作分支。子类型、布尔开关及领域状态条件见对应契约和处理器。
