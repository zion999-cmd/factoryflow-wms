# P0008 · 产品地图附表　业务原语、契约与动作核查

> 本表锁定审查时点 71602b8（0072，187 项）。本轮新增与变更以[现行岗位动作表](../../product/P0008-permissions.md)、[契约](../../contracts/capability-manifest.json)及[副作用与运行检查](reliability.md)为准。下列路径使用当前文件，追溯旧行号请在审查提交打开。

[返回唯一主地图](../../product/FactoryFlow-product-map.md) · [场景与运行证据](README.md) · [资格原文](../../product/P0006-runtime-eligibility.md)

基线 71602b8。此表作主地图的证据索引，不另行定义状态。先按业务名称查对应组，再按契约查实现。
旧覆盖表的 CAP 是历史业务编号，有的已与新接口同号异义。例如旧 MD-001 是主数据维护，现 MD-001 为库存读取。
下表按业务语义迁移，组内为组合承接，不能拿旧号直接调用。

|旧 STANDARD 组|历史行数|旧业务号与验收意图（省略 CAP 和组名）|现行承接路径（省略 CAP）|
|---|---:|---|---|
|MD|7|001 仓库/库区/库位/物料维护；002 库区/巷道/货架层级；003 货主（Owner）；004 UOM 与换算（可逆）；005 批次 Lot（有效期/质量属性）；006 序列号管控（唯一、单件）；007 包装规格（1 单元 = N 基本单位）|MD-009…013、CFG-003、RES-008、INV-001|
|RES|7|001 库位类型（含发运暂存位）；002 容量校验（过账前）；003 站点/工作站与库位解耦；004 Carrier（物理器具）与 HU 分离；005 StorageStack / StackPosition（物理堆叠）；006 Accessibility（可达性 + 重排要求）；007 承重/层数校验|RES-008…014、HU-009、DSN-001…009|
|HU|6|001 建 HU / 装载 / 封箱 / 上架（内容由流水推导，ADJ-3）；002 混装（受 HUType.mixing_policy）；003 容器嵌套（箱⊂托，深度受限）；004 拆分/合并/换装 + 双向追溯；005 非标准载具（IBC/桶）；006 HU 位置与内容位置一致性对账|HU-007…009、WEB-016、OUT-012、INC-004|
|INV|11|001 现存与流水（业务单据来源）；003 InventoryIdentity（7 属性身份键）；004 补偿过账（不删流水）；006 冻结 StockHold（独立事实）；007 allocatable 计算式（质量前置门槛）；008 预占重建 + 预占随库存移动；009 质量状态转换（身份转换过账）；010 身份转换通用机制（质量/HU/合并）；011 TaskTransit 在途记录 + `quantity_source` 区分 + 保护量（ADJ-4）；012 在途/位置对账（PositionMismatch + 在途双计检查，ADJ-5）；013 质量状态按身份隔离（待检不参与可用）|INV-001/008/011/012/014…017、IE-002/003、MV-002、WEB-003|
|IN|4|001 入库通知 → 收货 → 待上架；002 部分收货；003 差异记录与裁决；004 收货后待检/可用|IN-005…015、DOC-002/007、WEB-011/013|
|PA|3|001 上架任务 + 建议 + 确认 + 过账；002 建议与实际分离；003 容量/混放/堆叠可达性校验|PA-004…006、RES-013、TASK-010|
|MV|2|001 移库守恒（同 command）+ 预占携带；002 取消/补偿/部分完成|MV-001…003、TASK-004/009/010/011|
|IE|5|001 补货（水位策略）；002 冻结/解冻；003 质量状态转换；004 重排任务（堆叠取货前置）；005 在途位移与回源|IE-001/002/003/005、RES-011|
|OUT|11|001 出库需求单；002 分配 Allocation（不改变现存）；003 预占 Reserve（来源作用域）；004 拣货确认（守恒 BIN→STAGE）；005 发运确认（仅从 STAGE 扣减）；006 短拣显式记录；007 重复分配/扫描幂等；008 取消释放预占；009 StagingBinding（暂存归属 + 不可再分配）；010 暂存区不可分配（`Zone.promisable=false`，ADJ-7）；011 部分发运收口（再发/回源/报废）|OUT-001…005/008/009/012/014…021、WEB-010/012/014|
|CNT|7|001 盘点计划 + 显式冻结策略；002 实盘录入不过账；003 差异复核 + 审批；004 调整过账（仅审批后）；005 审批 ≠ 过账；006 同一库位并发盘点互斥（DB 约束）；007 冻结释放与过账同事务|CNT-001…003/008…015|
|RET|3|001 客户退货入待检；002 供应商退货/拒收；003 报废（审批 + 原因码）|RET-001…010、INC-001…004|
|TASK|7|001 执行中立的任务模型；002 任务状态与单据状态分离；003 `confirmed` ≠ `posted`；004 暂停/异常/人工接管/恢复；005 执行证据 + 接管留痕；006 在途保护（`protected_free`，仅 FREE 来源）；007 超时不判完成/丢失|TASK-002/004/005/008…012、WEB-004、OPS-003|
|AUD|2|003 业务状态转换留痕（含接管链）；004 补偿过账引用原 `command_ref`|AUD-003/004、INV-001、WEB-009|

## 当前 187 项

对每个编号，将注册表序列化与版本库 Manifest 全内容比较，构建真实 handler 映射、读两个历史索引及最新运行资格，
逐一验证 schema 结构、动作过滤和帮助文件存在。执行证据与限度见同目录 README。结果的含义如下。

- 输入列以根及 oneOf 中 action 的 const/enum 取并集。67 个契约有 294 个不同的（契约、动作）组合。
  120 个无显式动作，列出其主要判别字段或“单入口”。布尔、嵌套行、组合条件不按动作计数，不能用相加值声称穷尽场景。
- 处理列为 backend/src/factoryflow/capabilities 下实际回调首行。域、锁、身、验仅指回调文本分别出现范围/授权、锁、身份、校验线索。
  省略处须追到闭包与下层服务，不据此判断是否缺锁。入口权限是最低门槛，W/O 表示 schema 直接含仓库/货主字段。
  “对象”须按服务解析对象或会话范围，绝不表示全局。强审绑定列来自 approval_scope_fields，不涵盖单据送审或领域独立判定。
- 事务公共路径见 api/capability_api.py:209–466。先验主体、准入和权限，再核对已用命令号、载荷及重放范围。
  出现并发认领时取回原结果并重验。批准凭证绑定执行人，成功时业务、批准消费、命令及审计在同一提交内，失败回滚。
  真正的资源锁和领域状态校验在各业务服务。幂等列为契约原文，不能假设客户端在无命令号时也可安全重试。
  全部 completion_semantics 为 sync，仅表示本步返回。错误码、输出字段与前提详见每行链接及 [Manifest](../../contracts/capability-manifest.json)。
- W/P 为 Web、PDA 根组件静态相对导入图中包含编号的模块样本。共享模块可能只引用其他动作，不能推断岗位能完成操作。
  “转查”为历史等效路径，未发现直接字面引用；“动态”从 metricBooks 按代码拼装；“—”无直接证据。
  CLI 对每行都可经 capabilities describe/invoke 按本人可见范围尝试，服务主体及审批限制仍在。CLI 预览例外见 RES-013。
- AI 列对内部 Copilot 与外部委托 Agent 同用。查询可查，数字提案须确认（外部走计划），独立审批须按绑定审批，
  人工表示两者均不可代办。斜线后为可用动作或约束，未列动作不能从开放子集推定。MCP 仅向有效受托主体提供相应工具。
  逐动作过滤保留 77 个显式组合，与“77 项查询”计数维度不同。测试列是 backend/tests 中编号直接命中的代表文件（去 test_ 与 .py），
  空白改列早期样例或待追，均不代表业务正例已通过。逐行 HTTP 实测为发现、描述、非法载荷、保留字段，非全动作写入。

### ALR

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-ALR-001](../../help/capabilities/alerts.md) 查询岗位风险与预警|live queue inbox history people preview；kind=expiry,quarantine,idle,short,surplus,capacity,late,held,readiness,unallocated,delay,production,tasks,accuracy,exchange_production,exchange_supply,exchange_snapshot,exchange_device,loss|[alerts.py:61](../../../backend/src/factoryflow/capabilities/alerts.py#L61) 域|alert.read / OW|read / 只读|riskCatalog / —|查询 / live queue inbox history people preview|p0007_integration|
|[CAP-ALR-002](../../help/capabilities/alerts.md) 发布预警规则与重新分派|publish assign；kind=expiry,quarantine,idle,short,surplus,capacity,late,held,readiness,unallocated,delay,production,tasks,accuracy,exchange_production,exchange_supply,exchange_snapshot,exchange_device,loss|[alerts.py:61](../../../backend/src/factoryflow/capabilities/alerts.py#L61) 域|alert.read alert.configure / OW|write / 命令号及来源范围重验，持续风险按规则和来源合并|AlertsPage / —|人工 / 责任分派、通知或解除告警须岗位核实|转查 查场景矩阵|
|[CAP-ALR-003](../../help/capabilities/alerts.md) 检查已发布规则并通知责任人|scan；kind=expiry,quarantine,idle,short,surplus,capacity,late,held,readiness,unallocated,delay,production,tasks,accuracy,exchange_production,exchange_supply,exchange_snapshot,exchange_device,loss|[alerts.py:61](../../../backend/src/factoryflow/capabilities/alerts.py#L61) 域|alert.read alert.scan / OW|write / 命令号及来源范围重验，持续风险按规则和来源合并|AlertsPage / —|人工 / 责任分派、通知或解除告警须岗位核实|转查 查场景矩阵|
|[CAP-ALR-004](../../help/capabilities/alerts.md) 登记处置和复查解除|handle verify；kind=expiry,quarantine,idle,short,surplus,capacity,late,held,readiness,unallocated,delay,production,tasks,accuracy,exchange_production,exchange_supply,exchange_snapshot,exchange_device,loss|[alerts.py:61](../../../backend/src/factoryflow/capabilities/alerts.py#L61) 域|alert.read alert.handle / OW|write / 命令号及来源范围重验，持续风险按规则和来源合并|AlertsPage / —|人工 / 责任分派、通知或解除告警须岗位核实|转查 查场景矩阵|

### ANA

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-ANA-001](../../help/capabilities/cap-ana-001-abc.md) ABC classification and turnover analysis|compute list class_of set_manual_class|[contracts.py:6370](../../../backend/src/factoryflow/capabilities/contracts.py#L6370) 身|stock.read / OW|write / by (scope, period, basis)|StrategyPage / —|人工 / 混合治理、终止或撤销，保留原岗位入口|转查 查场景矩阵|

### AUD

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-AUD-003](../../help/capabilities/cap-aud-003-history.md) Business status and execution history|task_history identity_history document_history|[contracts.py:5875](../../../backend/src/factoryflow/capabilities/contracts.py#L5875) 域身|stock.read / OW|read / read-only|转查 报表 / 单据、任务、命令 / —|查询 / task_history identity_history document_history|p00055_serial_trace|
|[CAP-AUD-004](../../help/capabilities/cap-aud-004-compensation.md) Original and compensating command trace|command_pair task_compensations|[contracts.py:5901](../../../backend/src/factoryflow/capabilities/contracts.py#L5901) 域身|stock.read / OW|read / read-only|转查 报表 / 命令与冲销证据 / —|查询 / command_pair task_compensations|p00055_serial_trace, p00055_cross_warehouse|

### CFG

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-CFG-001](../../help/capabilities/cap-cfg-001-definitions.md) Business definitions (read)|list_groups list_items describe；active?|[config_handlers.py:145](../../../backend/src/factoryflow/capabilities/config_handlers.py#L145) |masterdata.read / 对象|read / not applicable (read)|config / config|查询 / list_groups list_items describe|p0007_foundation|
|[CAP-CFG-002](../../help/capabilities/cap-cfg-002-definition-maintenance.md) Business definitions (maintain)|create update disable enable|[config_handlers.py:163](../../../backend/src/factoryflow/capabilities/config_handlers.py#L163) 域身|config.manage / 对象|write / by document version and digest|DefinitionsPage / —|人工 / 安全配置、权限或系统治理|p0007_foundation|
|[CAP-CFG-003](../../help/capabilities/cap-cfg-003-masterdata-query.md) Master data query|list describe by_ids；entity=product,owner,uom,site,warehouse,zone,location,location_type,hu_type,carrier,partner active?|[config_handlers.py:196](../../../backend/src/factoryflow/capabilities/config_handlers.py#L196) 域|masterdata.read / OW|read / not applicable (read)|config / config|查询 / list describe by_ids|p0007_foundation, p0007_config_fields|
|[CAP-CFG-004](../../help/capabilities/cap-cfg-004-impact-preview.md) Configuration impact preview|entity=location,zone,product,hu_type,location_type|[config_handlers.py:416](../../../backend/src/factoryflow/capabilities/config_handlers.py#L416) 域|masterdata.write / 对象|read / not applicable (read)|config / config|查询 / 按授权只读|p0007_review_guards, p0007_config_fields|
|[CAP-CFG-005](../../help/capabilities/cap-cfg-005-onboarding-templates.md) Initialisation templates and checks|list_templates preview check|[config_handlers.py:433](../../../backend/src/factoryflow/capabilities/config_handlers.py#L433) 域验|masterdata.read / OW|read / not applicable (read)|config / config|查询 / list_templates preview check|转查 查场景矩阵|
|[CAP-CFG-006](../../help/capabilities/cap-cfg-006-apply-template.md) Apply an initialisation template|单入口|[config_handlers.py:454](../../../backend/src/factoryflow/capabilities/config_handlers.py#L454) 域身|config.manage masterdata.write / W|write / by document version and digest|OnboardingPage / —|人工 / 安全配置、权限或系统治理|转查 查场景矩阵|
|[CAP-CFG-007](../../help/capabilities/cap-cfg-007-partners.md) Business partners (maintain)|create update enable disable attach_owner detach_owner；active?|[config_handlers.py:465](../../../backend/src/factoryflow/capabilities/config_handlers.py#L465) 域身|masterdata.write / 对象|write / by document version and digest|PartnersPage / —|数字提案 / create|转查 查场景矩阵|
|[CAP-CFG-008](../../help/capabilities/cap-cfg-008-import-preview.md) Master data import preview|单入口|[config_handlers.py:500](../../../backend/src/factoryflow/capabilities/config_handlers.py#L500) 域身|masterdata.write / O|read / not applicable (read)|MasterImport / —|人工 / 安全配置、权限或系统治理|p0007_master_import|
|[CAP-CFG-009](../../help/capabilities/cap-cfg-009-import-apply.md) Master data import apply|单入口|[config_handlers.py:512](../../../backend/src/factoryflow/capabilities/config_handlers.py#L512) 域身|masterdata.write / 对象|write / by document version and digest|MasterImport / —|人工 / 安全配置、权限或系统治理|p0007_master_import|

### CNT

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-CNT-001](../../help/capabilities/cap-cnt-001-open-plan.md) Open count plan (freezes the area)|policy=full,cycle,spot|[contracts.py:8592](../../../backend/src/factoryflow/capabilities/contracts.py#L8592) 域锁身|count.write / W|write / by plan_no (duplicate → CONFLICT); scope claim is atomic|Assistant / CountingPage|数字提案 / 开盘会冻结整个范围，须明确确认|p0007_incidents, p0007_incident_repack|
|[CAP-CNT-002](../../help/capabilities/cap-cnt-002-record-count.md) Record a count result|recount?|[contracts.py:8632](../../../backend/src/factoryflow/capabilities/contracts.py#L8632) 域锁身|count.execute / 对象|write / by command_ref (a repeated scan is a replay)|CountingPage / CountingPage|人工 / 现场确认、实际过账或实物处置|p0007_stock_dimensions, p0007_counting_closure|
|[CAP-CNT-003](../../help/capabilities/cap-cnt-003-review.md) Review a variance|accept?|[contracts.py:8663](../../../backend/src/factoryflow/capabilities/contracts.py#L8663) 域身|count.review / 对象|write / state-guarded (a reviewed variance cannot be re-reviewed)|CountingPage / CountingPage|人工 / 独立判断或本人签核，不可代决|p0007_counting_closure, w4_4_1_count_chain|
|[CAP-CNT-008](../../help/capabilities/cap-cnt-008-query.md) Query count plan and evidence|单入口|[contracts.py:8732](../../../backend/src/factoryflow/capabilities/contracts.py#L8732) 域身|count.read / 对象|read / natural (read-only)|转查 盘点 / WEB-005 / —|查询 / 按授权只读|p0007_counting_closure, count_integrity|
|[CAP-CNT-009](../../help/capabilities/cap-cnt-009-approve.md) Approve an adjustment (authorised)|单入口|[contracts.py:8685](../../../backend/src/factoryflow/capabilities/contracts.py#L8685) 域身|count.approve / 对象 / 强审 variance_id|high_risk / per variance (one adjustment per variance)|CountingPage / CountingPage|人工 / 独立判断或本人签核，不可代决|p0007_counting_closure, count_integrity|
|[CAP-CNT-010](../../help/capabilities/cap-cnt-010-post.md) Post a count adjustment|单入口|[contracts.py:8708](../../../backend/src/factoryflow/capabilities/contracts.py#L8708) 域身|count.post / 对象|write / by adjustment state and posting command ref|CountingPage / CountingPage|人工 / 现场确认、实际过账或实物处置|p0007_counting_closure, w4_4_1_count_chain|
|[CAP-CNT-011](../../help/capabilities/cap-cnt-011-close.md) Close or cancel a count plan|close?|[contracts.py:8717](../../../backend/src/factoryflow/capabilities/contracts.py#L8717) 域身|count.write / 对象|write / closing a closed plan returns it unchanged|CountingPage / CountingPage|人工 / 混合治理、终止或撤销，保留原岗位入口|p0007_combined, p0007_incidents|
|[CAP-CNT-012](../../help/capabilities/cap-cnt-012-worklist.md) Count worklist (blind execution view)|only_pending?|[contracts.py:8738](../../../backend/src/factoryflow/capabilities/contracts.py#L8738) 域身|count.execute / 对象|read / natural (read-only)|CountingPage / CountingPage|查询 / 按授权只读|p0007_count_evidence, p0007_counting_closure|
|[CAP-CNT-013](../../help/capabilities/cap-cnt-013-progress.md) Count progress and accuracy|单入口|[contracts.py:8751](../../../backend/src/factoryflow/capabilities/contracts.py#L8751) 域身|count.read / 对象|read / natural (read-only)|console / console|查询 / 按授权只读|p0007_counting_closure, count_integrity|
|[CAP-CNT-014](../../help/capabilities/cap-cnt-014-assign.md) Assign a count task|单入口|[contracts.py:8757](../../../backend/src/factoryflow/capabilities/contracts.py#L8757) 域身|count.write / 对象|write / re-assignment replaces the assignee and clears the claim|CountingPage / CountingPage|数字提案 / 确认计划后执行|p0007_combined, p0007_counting_closure|
|[CAP-CNT-015](../../help/capabilities/cap-cnt-015-claim.md) Claim a count task|单入口|[contracts.py:8767](../../../backend/src/factoryflow/capabilities/contracts.py#L8767) 域身|count.execute / 对象|write / claiming twice by the same principal keeps the first claim time|CountingPage / CountingPage|人工 / 现场确认、实际过账或实物处置|p0007_combined, p0007_counting_closure|

### DOC

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-DOC-001](../../help/capabilities/document-review.md) 业务审批待办与已处理记录|view=pending,mine,processed kind=inbound,outbound,production|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |approval.read / 对象|read / 只读|DocumentReview / DocumentReview|查询 / 按授权只读|p0007_shelf_life, p0007_fulfilment|
|[CAP-DOC-002](../../help/capabilities/document-review.md) 入库单送审、撤回和催办|submit withdraw remind|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |inbound.write / 对象|write / 命令信封重放和业务状态校验|DocumentReview / DocumentReview|数字提案 / remind submit withdraw|p0007_metrics, p0007_shelf_life|
|[CAP-DOC-003](../../help/capabilities/document-review.md) 出库单送审、撤回和催办|submit withdraw remind|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |outbound.write / 对象|write / 命令信封重放和业务状态校验|DocumentReview / DocumentReview|数字提案 / remind submit withdraw|p0007_dispatch, p0007_fulfilment|
|[CAP-DOC-004](../../help/capabilities/document-review.md) 当前步骤的本人签核|approve reject|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |approval.decide / 对象|write / 命令信封重放和业务状态校验|DocumentReview / DocumentReview|人工 / 独立判断或本人签核，不可代决|p0007_metrics, p0007_dispatch|
|[CAP-DOC-005](../../help/capabilities/document-review.md) 审批岗位、条件及规则变更预览|read preview；kind=inbound,outbound,production|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |config.manage / OW|read / 只读|ReviewRules / ReviewRules|人工 / 安全配置、权限或系统治理|p0007_document_review|
|[CAP-DOC-006](../../help/capabilities/document-review.md) 按已核对的影响应用审批规则|kind=inbound,outbound,production|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |config.manage / OW|write / 命令信封重放和业务状态校验|ReviewRules / ReviewRules|人工 / 安全配置、权限或系统治理|p0007_document_review|
|[CAP-DOC-007](../../help/capabilities/document-review.md) 入库单签核进度与历史|view=mine|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |inbound.read / 对象|read / 只读|DocumentReview / DocumentReview|查询 / 按授权只读|p0007_document_review|
|[CAP-DOC-008](../../help/capabilities/document-review.md) 出库单签核进度与历史|view=mine|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |outbound.read / 对象|read / 只读|DocumentReview / DocumentReview|查询 / 按授权只读|p0007_document_review|
|[CAP-DOC-009](../../help/capabilities/document-review.md) 生产需求送审、撤回和催办|submit withdraw remind|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |production.write / 对象|write / 命令信封重放和业务状态校验|DocumentReview / DocumentReview|数字提案 / remind submit withdraw|p0007_production|
|[CAP-DOC-010](../../help/capabilities/document-review.md) 生产需求签核进度与历史|view=mine|[document_review.py:103](../../../backend/src/factoryflow/capabilities/document_review.py#L103) |production.read / 对象|read / 只读|DocumentReview / DocumentReview|查询 / 按授权只读|p0007_production|

### DSN

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-DSN-001](../../help/capabilities/cap-dsn-001-structure.md) Warehouse structure read|单入口|[designer_handlers.py:41](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L41) 域|designer.read / W|read / read-only|designer / —|查询 / 按授权只读|p00062_designer|
|[CAP-DSN-002](../../help/capabilities/cap-dsn-002-preview.md) Design preview|kind=rack_grid,floor_area,bulk_edit,duplicate_area|[designer_handlers.py:49](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L49) 锁|designer.read / W|read / read-only|designer / —|查询 / 按授权只读|p00062_designer|
|[CAP-DSN-003](../../help/capabilities/cap-dsn-003-apply.md) Design apply|kind=rack_grid,floor_area,bulk_edit,duplicate_area,excel|[designer_handlers.py:62](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L62) 域锁身|designer.write / W|write / by command_ref|DesignerPage / —|人工 / 设计资源、图纸或文件需人工核验|p00062_designer|
|[CAP-DSN-004](../../help/capabilities/cap-dsn-004-drafts.md) Design drafts and underlays (read)|list get list_backgrounds；kind=rack_grid,floor_area,bulk_edit,excel,dxf|[designer_handlers.py:99](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L99) 域|designer.read / W|read / read-only|designer / —|人工 / 设计资源、图纸或文件需人工核验|p00062_designer|
|[CAP-DSN-005](../../help/capabilities/cap-dsn-005-excel.md) Designer spreadsheet exchange|template export import_preview import_apply|[designer_handlers.py:187](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L187) 域身|designer.write / W|write / by command_ref for apply; read-only otherwise|designer / —|人工 / 设计资源、图纸或文件需人工核验|p00062_designer|
|[CAP-DSN-006](../../help/capabilities/cap-dsn-006-dxf.md) DXF underlay parsing|单入口|[designer_handlers.py:225](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L225) 域|designer.read / W|read / read-only|designer / —|人工 / 设计资源、图纸或文件需人工核验|p00062_designer|
|[CAP-DSN-007](../../help/capabilities/cap-dsn-007-occupancy.md) Designer occupancy view|单入口|[designer_handlers.py:233](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L233) 域|designer.read / OW|read / read-only|designer / —|查询 / 按授权只读|p00062_designer|
|[CAP-DSN-008](../../help/capabilities/cap-dsn-008-labels.md) Location labels|单入口|[designer_handlers.py:239](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L239) 域|designer.read / W|read / read-only|designer / —|人工 / 设计资源、图纸或文件需人工核验|p00062_designer|
|[CAP-DSN-009](../../help/capabilities/cap-dsn-009-design-write.md) Design drafts, underlays and withdrawal (write)|save discard save_background withdraw；mode=retire,delete kind=rack_grid,floor_area,bulk_edit,excel,dxf|[designer_handlers.py:112](../../../backend/src/factoryflow/capabilities/designer_handlers.py#L112) 域身|designer.write / W|write / by command_ref for withdraw; by payload for drafts|DesignerPage / —|人工 / 设计资源、图纸或文件需人工核验|p00062_designer|

### HU

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-HU-007](../../help/capabilities/cap-hu-007-query-hu-contents.md) Query HU contents|include_nested?|[contracts.py:7576](../../../backend/src/factoryflow/capabilities/contracts.py#L7576) 域身|stock.read / 对象|read / natural (read-only)|InventoryPage / InventoryPage|查询 / 按授权只读|object_authorization, p00051_http_masterdata|
|[CAP-HU-008](../../help/capabilities/cap-hu-008-hu-types.md) Maintain HU types|create list update disable enable|[contracts.py:7314](../../../backend/src/factoryflow/capabilities/contracts.py#L7314) 域身|hu.write / 对象|write / by type code (create is unique)|entities / InventoryPage|数字提案 / create|p00052_final, p00052_rework|
|[CAP-HU-009](../../help/capabilities/cap-hu-009-carrier.md) Carrier lifecycle|register bind unbind retire recover list update|[contracts.py:7416](../../../backend/src/factoryflow/capabilities/contracts.py#L7416) 域身|carrier.write / O|write / by carrier code (register is unique)|entities / InventoryPage|数字提案 / register|p0007_carriers, p00052_rework|

### IE

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-IE-001](../../help/capabilities/cap-ie-001-replenishment.md) Replenishment and put-back|create_rule set_rule_enabled list_rules evaluate create_task confirm_task cancel_task return_to_reserve cancel_put_back list_tasks；enabled?|[contracts.py:6057](../../../backend/src/factoryflow/capabilities/contracts.py#L6057) 域身|task.write / OW|write / evaluation is read-only; tasks by rule and target|ReplenishmentWorkbench / ReplenishmentWorkbench|数字提案 / create_task evaluate|p0007_replenishment, p00054_ops|
|[CAP-IE-002](../../help/capabilities/cap-ie-002-freeze.md) Stock freeze and unfreeze|freeze release list；include_released?|[contracts.py:5362](../../../backend/src/factoryflow/capabilities/contracts.py#L5362) 域锁身|count.write / OW|write / by (identity, location, reason)|InspectionPage / InspectionPage|人工 / 占用、冻结或解除保护须岗位复核|p0007_incidents, p0007_inventory_protection|
|[CAP-IE-003](../../help/capabilities/cap-ie-003-quality.md) Quality-status conversion|convert history get_rules set_rule|[contracts.py:5501](../../../backend/src/factoryflow/capabilities/contracts.py#L5501) 域身|return.quality / OW / 强审 identity_id,location_id,qty,from_status,to_status|write / by command_ref|SerialTrace / SerialTrace|人工 / 现场确认、实际过账或实物处置|p0007_putaway, p00055_serial_trace|
|[CAP-IE-005](../../help/capabilities/cap-ie-005-cross-warehouse.md) Cross-warehouse receipt and return to source|receive declare_short close variances return_remaining；final?|[contracts.py:5604](../../../backend/src/factoryflow/capabilities/contracts.py#L5604) 域锁身|task.execute task.post / W|write / by task line and quantity (a repeated arrival is refused)|OperationsPage / OperationsPage|人工 / 现场确认、实际过账或实物处置|p0007_supply, p0007_reports|

### IGW

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-IGW-001](../../help/capabilities/integration.md) 接收外部意图、投递结果和登记回执|accept poll ack compare；kind=production,supply,device,snapshot|[integration.py:72](../../../backend/src/factoryflow/capabilities/integration.py#L72) 域|integration.exchange / OW|write / 命令号及完整授权，另按路由、消息号、幂等键及外部单据版本防重。|转查 外部服务主体，管理端 IntegrationPage / —|人工 / 安全配置、权限或系统治理|转查 查场景矩阵|
|[CAP-IGW-002](../../help/capabilities/integration.md) 查询集成运行、查看消息和测试映射|services templates routes releases messages detail preview；kind=production,supply,device,snapshot|[integration.py:72](../../../backend/src/factoryflow/capabilities/integration.py#L72) 域|integration.read / OW|read / 只读|model / —|人工 / 安全配置、权限或系统治理|转查 查场景矩阵|
|[CAP-IGW-003](../../help/capabilities/integration.md) 发布或回退路由版本|publish；kind=production,supply,device,snapshot|[integration.py:72](../../../backend/src/factoryflow/capabilities/integration.py#L72) 域|integration.read integration.configure / OW|write / 命令号及完整授权，另按路由、消息号、幂等键及外部单据版本防重。|Configuration / —|人工 / 安全配置、权限或系统治理|转查 查场景矩阵|
|[CAP-IGW-004](../../help/capabilities/integration.md) 执行业务消息、重试、拒绝或复核结果|process reject refresh resolve verify；kind=production,supply,device,snapshot|[integration.py:72](../../../backend/src/factoryflow/capabilities/integration.py#L72) 域|integration.read integration.process / OW|write / 命令号及完整授权，另按路由、消息号、幂等键及外部单据版本防重。|IntegrationPage / —|人工 / 安全配置、权限或系统治理|转查 查场景矩阵|

### IN

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-IN-005](../../help/capabilities/cap-in-005-query-inbound.md) Query inbound documents|单入口|[contracts.py:7677](../../../backend/src/factoryflow/capabilities/contracts.py#L7677) 域身|inbound.read / W|read / natural (read-only)|转查 入库 / WEB-001 / —|查询 / 按授权只读|domain_hardening, p00051_http_contract|
|[CAP-IN-006](../../help/capabilities/cap-in-006-create-inbound-order.md) Create inbound order (demand)|dispatch?|[contracts.py:7740](../../../backend/src/factoryflow/capabilities/contracts.py#L7740) 域身|inbound.write / OW|write / by order_no (duplicate → CONFLICT)|Assistant / InboundPage|数字提案 / 确认计划后执行|p0007_metrics, p0007_arrival|
|[CAP-IN-007](../../help/capabilities/cap-in-007-register-arrival.md) Register arrival|单入口|[contracts.py:7786](../../../backend/src/factoryflow/capabilities/contracts.py#L7786) 域身|inbound.receive / 对象|write / by receipt_no (duplicate → CONFLICT)|InboundPage / InboundPage|人工 / 现场确认、实际过账或实物处置|p0007_receipt, p0007_reports|
|[CAP-IN-008](../../help/capabilities/cap-in-008-confirm-receipt-line.md) Confirm receipt line|单入口|[contracts.py:7821](../../../backend/src/factoryflow/capabilities/contracts.py#L7821) 域身|inbound.receive / 对象|write / by command_ref (replay returns the original result)|InboundPage / InboundPage|人工 / 现场确认、实际过账或实物处置|p0007_putaway, p0007_receipt|
|[CAP-IN-009](../../help/capabilities/cap-in-009-query-variances.md) Query receipt variances|单入口|[contracts.py:7877](../../../backend/src/factoryflow/capabilities/contracts.py#L7877) 域身|inbound.read / 对象|read / natural (read-only)|InboundPage / InboundPage|查询 / 按授权只读|inbound_capabilities, w4_read_authorization|
|[CAP-IN-010](../../help/capabilities/cap-in-010-decide-variance.md) Decide a receipt variance|单入口|[contracts.py:7894](../../../backend/src/factoryflow/capabilities/contracts.py#L7894) 域身|inbound.decide / 对象|write / not idempotent (a decided variance cannot be re-decided)|InboundPage / InboundPage|人工 / 独立判断或本人签核，不可代决|p0007_receipt, inbound_receiving|
|[CAP-IN-011](../../help/capabilities/cap-in-011-accept-over-receipt.md) Accept over-receipt (authorised)|单入口|[contracts.py:7941](../../../backend/src/factoryflow/capabilities/contracts.py#L7941) 域身|inbound.decide.over_receipt / 对象 / 强审 variance_id|high_risk / by variance id (a decided variance cannot be re-decided)|InboundPage / InboundPage|人工 / 现场确认、实际过账或实物处置|p0007_receipt, counting|
|[CAP-IN-012](../../help/capabilities/receipt-short.md) 批准后短收并关闭入库需求|单入口|[receipt_close.py:53](../../../backend/src/factoryflow/capabilities/receipt_close.py#L53) |inbound.receive / 对象 / 强审 receipt_id,digest,reason|high_risk / 命令信封及一次性独立许可|ShortClose / ShortClose|独立审批 / 短收影响摘要、原因及原申请必须有效|p0007_receipt|
|[CAP-IN-013](../../help/capabilities/receipt-short.md) 核对原单短收影响与本人申请|单入口|[receipt_close.py:53](../../../backend/src/factoryflow/capabilities/receipt_close.py#L53) |inbound.receive / 对象|read / 只读|ShortClose / ShortClose|查询 / 按授权只读|p0007_arrival, p0007_receipt|
|[CAP-IN-014](../../help/capabilities/arrival-notice.md) 安排到货、调整预约、撤销或登记实到|create revise cancel arrive|[contracts.py:9243](../../../backend/src/factoryflow/capabilities/contracts.py#L9243) 域身|inbound.receive / 对象|write / 命令信封、通知号及版本|ArrivalBoard / ArrivalBoard|数字提案 / create revise cancel|p0007_supply, p0007_arrival|
|[CAP-IN-015](../../help/capabilities/arrival-notice.md) 到货计划及月台预约进度|单入口|[contracts.py:9244](../../../backend/src/factoryflow/capabilities/contracts.py#L9244) 域|inbound.read / OW|read / 只读|ArrivalBoard / ArrivalBoard|查询 / 按授权只读|p0007_arrival, p0007_combined|

### INC

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-INC-001](../../help/capabilities/incidents.md) 查询库存异常与处置历史|单入口|[incidents.py:72](../../../backend/src/factoryflow/capabilities/incidents.py#L72) 域|incident.read stock.read / OW|read / 只读|IncidentsPage / IncidentsPage|查询 / 按授权只读|p0007_incidents|
|[CAP-INC-002](../../help/capabilities/incidents.md) 登记隔离、调查、恢复、实物处置与结案|report take investigate recover dispose close|[incidents.py:64](../../../backend/src/factoryflow/capabilities/incidents.py#L64) 域身|incident.read stock.read incident.write count.write / OW|write / 命令信封、仓库货主发现单号、版本|IncidentsPage / IncidentsPage|人工 / 现场确认、实际过账或实物处置|p0007_alerts, p0007_metrics|
|[CAP-INC-003](../../help/capabilities/incidents.md) 独立判定异常恢复、换装、报废或退回重查|restore scrap reject repack|[incidents.py:64](../../../backend/src/factoryflow/capabilities/incidents.py#L64) 域身|incident.read stock.read incident.decide / 对象|write / 命令信封、仓库货主发现单号、版本|IncidentsPage / IncidentsPage|人工 / 独立判断或本人签核，不可代决|p0007_incidents|
|[CAP-INC-004](../../help/capabilities/incidents.md) 按异常判定实际装入或更换容器|单入口|[incidents.py:68](../../../backend/src/factoryflow/capabilities/incidents.py#L68) |incident.read stock.read incident.write count.write hu.write / 对象|write / 命令信封、仓库货主发现单号、版本|IncidentsPage / IncidentsPage|人工 / 现场确认、实际过账或实物处置|p0007_incident_repack|

### INV

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-INV-001](../../help/capabilities/cap-inv-001-trace.md) Business trace of stock facts|ledger command task_chain lot_trace；view=lots,positions,receipts,reserved,shipped,production,usage,movements|[contracts.py:5978](../../../backend/src/factoryflow/capabilities/contracts.py#L5978) 域身|stock.read / OW|read / read-only|LotTrace / LotTrace|查询 / ledger command task_chain lot_trace|p0007_lot_trace, p00055_serial_trace|
|[CAP-INV-008](../../help/capabilities/cap-inv-008-reservations.md) Reservations follow the stock|list verify|[contracts.py:5658](../../../backend/src/factoryflow/capabilities/contracts.py#L5658) 域身|stock.read stock.reconcile / OW|read / read-only|转查 库存保护与对账 / —|查询 / list verify|p00055_cross_warehouse|
|[CAP-INV-011](../../help/capabilities/cap-inv-011-in-transit.md) In-transit stock management|list detail diagnose；include_closed?|[contracts.py:5708](../../../backend/src/factoryflow/capabilities/contracts.py#L5708) 域身|task.read / OW|read / read-only|InventoryPage / InventoryPage|查询 / list detail diagnose|p00055_cross_warehouse|
|[CAP-INV-012](../../help/capabilities/cap-inv-012-mismatch.md) Position discrepancy reconciliation|detect list verify resolve reject protect unprotect；include_closed?|[contracts.py:6017](../../../backend/src/factoryflow/capabilities/contracts.py#L6017) 域身|stock.reconcile / W|write / by mismatch id|InventoryPage / InventoryPage|人工 / 现场确认、实际过账或实物处置|p00055_cross_warehouse|
|[CAP-INV-014](../../help/capabilities/cap-inv-014-query-available.md) Query available quantity|单入口|[contracts.py:5300](../../../backend/src/factoryflow/capabilities/contracts.py#L5300) 域身|stock.read / 对象|read / natural (read-only)|转查 库存 / 可分配量 / —|查询 / 按授权只读|w5_trusted_layer, security_context|
|[CAP-INV-015](../../help/capabilities/cap-inv-015-rebuild-reserved-dry-run.md) Rebuild reserved (dry run)|单入口|[contracts.py:7628](../../../backend/src/factoryflow/capabilities/contracts.py#L7628) 域身|stock.read stock.reconcile / W|draft / idempotent (same snapshot → same report)|InventoryPage / InventoryPage|人工 / 安全配置、权限或系统治理|w4_5_high_risk, w5_trusted_layer|
|[CAP-INV-016](../../help/capabilities/cap-inv-016-rebuild-reserved-apply.md) Rebuild reserved (authorised apply)|单入口|[contracts.py:7646](../../../backend/src/factoryflow/capabilities/contracts.py#L7646) 域身|stock.reconcile stock.reconcile.apply / W / 强审 run_id,digest,mismatch_count|high_risk / idempotent (per-key absolute assignment)|InventoryPage / InventoryPage|人工 / 安全配置、权限或系统治理|w4_5_high_risk, w5_trusted_layer|
|[CAP-INV-017](../../help/capabilities/cap-ie-002-freeze.md) 按库存身份和实际来源查询保护及释放历史|单入口|[protection.py:26](../../../backend/src/factoryflow/capabilities/protection.py#L26) 域|stock.read count.write / OW|read / 只读|ProtectionWorkbench / ProtectionWorkbench|查询 / 按授权只读|p0007_inventory_protection|

### MD

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-MD-001](../../help/capabilities/cap-md-001-query-product-stock.md) Query product stock|单入口|[contracts.py:5291](../../../backend/src/factoryflow/capabilities/contracts.py#L5291) 域|stock.read / O|read / natural (read-only)|转查 库存 / SKU 档案 / —|查询 / 按授权只读|domain_hardening, security_context|
|[CAP-MD-006](../../help/capabilities/cap-md-006-serial.md) Serial-number control|set_policy list trace；policy=single_piece,quantity|[contracts.py:5922](../../../backend/src/factoryflow/capabilities/contracts.py#L5922) 域身|masterdata.write stock.read / OW|write / by (product) / by serial|转查 物料、收货与拣选，旧多件仅历史。单件流水用 INV-001 / —|人工 / 安全配置、权限或系统治理|p00055_serial_trace, p00055_cross_warehouse|
|[CAP-MD-008](../../help/capabilities/cap-md-008-create-zone.md) Create inventory zone|kind=bulk,pickface,packing,staging,in_transit,overflow,line_side,returns|[contracts.py:7599](../../../backend/src/factoryflow/capabilities/contracts.py#L7599) 域身|masterdata.write / W|draft / rejected on duplicate (code, warehouse)|转查 主数据 / MD-012 / —|人工 / 安全配置、权限或系统治理|domain_foundation, p00051_http_masterdata|
|[CAP-MD-009](../../help/capabilities/cap-md-009-packaging.md) Packaging specs and package conversion|create list retire enable convert|[contracts.py:7197](../../../backend/src/factoryflow/capabilities/contracts.py#L7197) 身|masterdata.write / 对象|write / by (product, code)|entities / —|数字提案 / create|p00052_masterdata_packaging|
|[CAP-MD-010](../../help/capabilities/cap-md-010-uom-conversion.md) UoM conversion maintenance|create list|[contracts.py:7250](../../../backend/src/factoryflow/capabilities/contracts.py#L7250) 身|masterdata.write / 对象|write / by (from_uom, to_uom)|entities / —|数字提案 / create|p00052_masterdata_packaging|
|[CAP-MD-011](../../help/capabilities/cap-md-011-lot-serial.md) Batch and serial master data|create_lot create_serial list_lots|[contracts.py:7269](../../../backend/src/factoryflow/capabilities/contracts.py#L7269) 域锁身|masterdata.write / 对象|write / by (product, code) / (product, serial)|InboundPage / InboundPage|数字提案 / create_lot|p0007_shelf_life, p00052_masterdata_packaging|
|[CAP-MD-012](../../help/capabilities/cap-md-012-warehouse-structure.md) Warehouse structure maintenance|create list update disable enable；entity=site,warehouse,zone,location,location_type,owner,uom allocatable? decimals_allowed?|[contracts.py:6776](../../../backend/src/factoryflow/capabilities/contracts.py#L6776) 域锁身|masterdata.write / W|write / by code within parent|lookups / —|数字提案 / create|p0007_combined, p0007_foundation|
|[CAP-MD-013](../../help/capabilities/cap-md-013-product.md) Product master data|create list update disable set_flags；batch_tracked? serial_controlled? decimals_allowed? inspection_required?|[contracts.py:6889](../../../backend/src/factoryflow/capabilities/contracts.py#L6889) 域身|masterdata.write / O|write / by sku|lookups / —|数字提案 / create|p0007_combined, p0007_shelf_life|

### MV

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-MV-001](../../help/capabilities/cap-mv-001-post-transfer.md) Post transfer (conserving movement)|单入口|[contracts.py:8261](../../../backend/src/factoryflow/capabilities/contracts.py#L8261) 域锁身|task.post / 对象|write / per line via the posting command ref|PutawayPage / PutawayPage|人工 / 现场确认、实际过账或实物处置|p0007_supply, p0007_reports|
|[CAP-MV-002](../../help/capabilities/cap-mv-002-compensate.md) Compensate a posted movement|单入口|[contracts.py:8276](../../../backend/src/factoryflow/capabilities/contracts.py#L8276) 域锁身|task.compensate / 对象 / 强审 task_id,task_no,action,digest|high_risk / by line command ref (a second compensation cannot double-reverse)|ApprovalListPage / MovementApproval|人工 / 现场确认、实际过账或实物处置|w4_5_high_risk, p00051_approvals|
|[CAP-MV-003](../../help/capabilities/cap-mv-003-create-transfer-task.md) Create transfer task|单入口|[contracts.py:8218](../../../backend/src/factoryflow/capabilities/contracts.py#L8218) 域身|task.write / 对象|write / not idempotent (creating a task twice creates two tasks)|OperationsPage / OperationsPage|数字提案 / 确认计划后执行|p0007_production_reservation, p00055_serial_trace|

### OPS

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-OPS-001](../../help/capabilities/operations-print.md) 扫描、查询和预览业务标签及单据|kind=location,product,hu,carrier,package,receipt,shipment,task,count|[printing.py:42](../../../backend/src/factoryflow/capabilities/printing.py#L42) 域|task.read / W|read / 只读|PrintWorkbench / PrintWorkbench|人工 / 现场确认、实际过账或实物处置|p0007_printing|
|[CAP-OPS-002](../../help/capabilities/operations-print.md) 登记业务打印及补打|kind=location,product,hu,carrier,package,receipt,shipment,task,count|[printing.py:43](../../../backend/src/factoryflow/capabilities/printing.py#L43) 域|task.read task.print / W|write / 信封命令号和预览摘要，重复提交不再次登记|PrintWorkbench / PrintWorkbench|人工 / 现场确认、实际过账或实物处置|p0007_printing|
|[CAP-OPS-003](../../help/capabilities/cap-task-008-assign-task.md) 查询任务可选执行人|单入口|[contracts.py:9225](../../../backend/src/factoryflow/capabilities/contracts.py#L9225) 域|task.read / 对象|read / 只读|TaskExecutor / TaskExecutor|查询 / 按授权只读|p0007_task_roster|

### OUT

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-OUT-001](../../help/capabilities/cap-out-001-create-order.md) Create outbound order|单入口|[contracts.py:8379](../../../backend/src/factoryflow/capabilities/contracts.py#L8379) 域身|outbound.write / OW|write / by order_no (duplicate → CONFLICT)|Assistant / OutboundPage|数字提案 / 确认计划后执行|p0007_packing, p0007_dispatch|
|[CAP-OUT-002](../../help/capabilities/cap-out-002-allocate.md) Allocate outbound demand|单入口|[contracts.py:8428](../../../backend/src/factoryflow/capabilities/contracts.py#L8428) 域身|outbound.allocate / 对象|write / by command_ref and per line (an allocated line is never re-allocated)|Assistant / OutboundPage|数字提案 / 仅生成分配，不代替确认预占|p0007_packing, p0007_dispatch|
|[CAP-OUT-003](../../help/capabilities/cap-out-003-reserve.md) Reserve allocated stock|单入口|[contracts.py:8448](../../../backend/src/factoryflow/capabilities/contracts.py#L8448) 域锁身|outbound.reserve / 对象|write / by command_ref per allocation (a live group is returned, not duplicated)|OutboundPage / OutboundPage|人工 / 占用、冻结或解除保护须岗位复核|p0007_packing, p0007_remaining|
|[CAP-OUT-004](../../help/capabilities/cap-out-004-pick.md) Confirm and post a pick|单入口|[contracts.py:8461](../../../backend/src/factoryflow/capabilities/contracts.py#L8461) 域身|task.execute task.post / 对象|write / per line via the posting command ref (a re-scan does not re-pick)|PutawayPage / FieldApp|人工 / 现场确认、实际过账或实物处置|p0007_putback, p0007_packing|
|[CAP-OUT-005](../../help/capabilities/cap-out-005-ship.md) Ship staged stock|ship cancel_draft|[contracts.py:8501](../../../backend/src/factoryflow/capabilities/contracts.py#L8501) 域锁身验|outbound.ship / 对象|write / by shipment state and per-line posting command ref|DispatchOperations / DispatchOperations|人工 / 现场确认、实际过账或实物处置|p0007_reverse, p0007_putback|
|[CAP-OUT-008](../../help/capabilities/cap-out-008-cancel.md) Cancel outbound order|单入口|[contracts.py:8533](../../../backend/src/factoryflow/capabilities/contracts.py#L8533) 域身|outbound.cancel / 对象|write / cancelling a cancelled order returns it unchanged|OutboundPage / OutboundPage|人工 / 占用、冻结或解除保护须岗位复核|p0007_packing, p0007_remaining|
|[CAP-OUT-009](../../help/capabilities/cap-out-009-query.md) Query outbound order and bindings|单入口|[contracts.py:8548](../../../backend/src/factoryflow/capabilities/contracts.py#L8548) 域身|outbound.read / 对象|read / natural (read-only)|转查 出库及装箱 / WEB-002 / —|查询 / 按授权只读|p00054_rework, p00052_rework|
|[CAP-OUT-012](../../help/capabilities/cap-out-012-packing-unit.md) Packing unit lifecycle|open seal reopen unpack repack pack_staged unpack_staged create_repack_task confirm_repack_task cancel_repack_task link_shipment cancel describe|[contracts.py:7014](../../../backend/src/factoryflow/capabilities/contracts.py#L7014) 域锁身|outbound.write / 对象|write / by packing unit code and state, staged transitions by command_ref|PackingUnits / PackingUnits|人工 / 现场确认、实际过账或实物处置|p0007_reverse, p0007_putback|
|[CAP-OUT-014](../../help/capabilities/cap-out-014-waves.md) Wave planning and zone picking|create auto_group add_orders remove_order preview release progress zone_tasks generate_zone_tasks work_groups history cancel close|[contracts.py:6148](../../../backend/src/factoryflow/capabilities/contracts.py#L6148) 身|outbound.write / OW|write / by wave number; release reuses order state|StrategyPage / —|数字提案 / add_orders create preview remove_order|p00054_ops, p00054_rework|
|[CAP-OUT-015](../../help/capabilities/outbound-fulfilment.md) 订单行履约与占用分析|view=open,all,late,unknown|[fulfilment.py:69](../../../backend/src/factoryflow/capabilities/fulfilment.py#L69) 域|outbound.read / OW|read / 只读|Fulfilment / Fulfilment|查询 / 按授权只读|p0007_fulfilment, p0007_disposition|
|[CAP-OUT-016](../../help/capabilities/outbound-fulfilment.md) 登记或解除订单未发原因|单入口|[fulfilment.py:64](../../../backend/src/factoryflow/capabilities/fulfilment.py#L64) 域身|outbound.write / 对象|write / 命令信封和跟进修订号|Fulfilment / Fulfilment|数字提案 / 确认计划后执行|p0007_fulfilment|
|[CAP-OUT-017](../../help/capabilities/outbound-disposition.md) 核对出库剩余处置影响|stop discard_plan reopen|[disposition.py:44](../../../backend/src/factoryflow/capabilities/disposition.py#L44) |outbound.read outbound.cancel / 对象|read / 只读|Disposition / Disposition|查询 / stop discard_plan reopen|p0007_disposition, p0007_depallet_pack_chain|
|[CAP-OUT-018](../../help/capabilities/outbound-disposition.md) 处理出库剩余需求或未预占计划|stop discard_plan reopen|[disposition.py:45](../../../backend/src/factoryflow/capabilities/disposition.py#L45) |outbound.read outbound.cancel / 对象|write / 命令信封和处置预览摘要|Disposition / Disposition|人工 / 占用、冻结或解除保护须岗位复核|p0007_putback, p0007_disposition|
|[CAP-OUT-019](../../help/capabilities/outbound-dispatch.md) 发运实物复核与装卸交接|verify load unload|[dispatch.py:36](../../../backend/src/factoryflow/capabilities/dispatch.py#L36) 域身|outbound.read outbound.ship / 对象|write / 命令信封及每批次的现场记录版本|DispatchOperations / DispatchOperations|人工 / 现场确认、实际过账或实物处置|p0007_dispatch|
|[CAP-OUT-020](../../help/capabilities/outbound-putback.md) 核对退拣实物和原货位|单入口|[putback.py:41](../../../backend/src/factoryflow/capabilities/putback.py#L41) |outbound.read outbound.cancel task.execute task.post / 对象|read / 只读|Putback / Putback|查询 / 按授权只读|p0007_putback, p0007_hu_pick_split|
|[CAP-OUT-021](../../help/capabilities/outbound-putback.md) 退拣回原货位并保留原单预占|单入口|[putback.py:41](../../../backend/src/factoryflow/capabilities/putback.py#L41) |outbound.read outbound.cancel task.execute task.post / 对象|write / 命令信封和已核对的绑定摘要|Putback / Putback|人工 / 现场确认、实际过账或实物处置|p0007_putback, p0007_hu_pick_split|

### PA

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-PA-004](../../help/capabilities/cap-pa-004-create-putaway-task.md) Create putaway task from demand|单入口|[contracts.py:7966](../../../backend/src/factoryflow/capabilities/contracts.py#L7966) 域锁身|task.write / W|write / claiming the demand once (pending → claimed)|PutawayPage / PutawayPage|数字提案 / 确认计划后执行|p0007_putaway, p0007_shelf_life|
|[CAP-PA-005](../../help/capabilities/cap-pa-005-post-putaway-task.md) Post putaway task (stock movement)|单入口|[contracts.py:8086](../../../backend/src/factoryflow/capabilities/contracts.py#L8086) 域身|task.post / 对象|write / per line via the posting command ref|PutawayPage / PutawayPage|人工 / 现场确认、实际过账或实物处置|p0007_putaway, p0007_combined|
|[CAP-PA-006](../../help/capabilities/cap-pa-006-query-tasks.md) Query task and placement state|单入口|[contracts.py:8193](../../../backend/src/factoryflow/capabilities/contracts.py#L8193) 域身|task.read / W|read / natural (read-only)|useCapabilityRead / useCapabilityRead|查询 / 按授权只读|p0007_production_execution, task_capabilities|

### PROD

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-PROD-001](../../help/capabilities/production.md) 按仓库货主查询工单与展开物料需求|单入口|[production.py:183](../../../backend/src/factoryflow/capabilities/production.py#L183) 域|production.read / OW|read / 只读|ProductionPage / ProductionPage|查询 / 按授权只读|p0007_production|
|[CAP-PROD-002](../../help/capabilities/production.md) 登记、修订、取消草稿及下达工单需求|create revise cancel release|[production.py:167](../../../backend/src/factoryflow/capabilities/production.py#L167) 域身|production.write / OW|write / 命令信封、同仓同货主工单引用及版本|ProductionPage / ProductionPage|数字提案 / create revise release|p0007_production|
|[CAP-PROD-003](../../help/capabilities/production.md) 工单齐套与突发物料需求只读测算|单入口|[production.py:182](../../../backend/src/factoryflow/capabilities/production.py#L182) 域|production.read stock.read inbound.read outbound.read / OW|read / 只读|ProductionPage / ProductionPage|查询 / 按授权只读|p0007_production, p0007_production_reservation|
|[CAP-PROD-004](../../help/capabilities/production.md) 按工单预占、补占及释放未执行占用|reserve release_claims|[production.py:181](../../../backend/src/factoryflow/capabilities/production.py#L181) |production.write stock.read / 对象|write / 命令信封、工单版本及预占组业务来源|ProductionPage / ProductionPage|人工 / 占用、冻结或解除保护须岗位复核|p0007_production_reservation|
|[CAP-PROD-005](../../help/capabilities/production.md) 按工单备料、送达、交接、消耗与退料|prepare withdraw deliver handover consume return|[production.py:179](../../../backend/src/factoryflow/capabilities/production.py#L179) |production.write stock.read task.execute task.write task.post / 对象|write / 命令信封、仓库货主唯一实作凭据、工单版本|FeedPanel / FeedPanel|数字提案 / prepare|p0007_production_notice, p0007_production_execution|
|[CAP-PROD-006](../../help/capabilities/production.md) 核对生产可备实物与任务交接记录|单入口|[production.py:180](../../../backend/src/factoryflow/capabilities/production.py#L180) 域|production.read stock.read task.read / 对象|read / 只读|FeedPanel / FeedPanel|查询 / 按授权只读|p0007_production_execution|
|[CAP-PROD-007](../../help/capabilities/production.md) 登记完工或制造退回并关联入库草稿|kind=finished,unused,defect|[production.py:177](../../../backend/src/factoryflow/capabilities/production.py#L177) |production.write inbound.write stock.read task.read / 对象|write / 命令信封、仓库货主通知引用和版本|NoticePanel / NoticePanel|人工 / 现场确认、实际过账或实物处置|p0007_production_notice|
|[CAP-PROD-008](../../help/capabilities/production.md) 按工单核实完工与退料入库进度|单入口|[production.py:178](../../../backend/src/factoryflow/capabilities/production.py#L178) 域|production.read inbound.read stock.read / 对象|read / 只读|NoticePanel / NoticePanel|查询 / 按授权只读|p0007_production_notice|
|[CAP-PROD-009](../../help/capabilities/production.md) 预览生产停供与结单影响及处置历史|单入口|[production.py:175](../../../backend/src/factoryflow/capabilities/production.py#L175) 域|production.read stock.read inbound.read task.read / 对象|read / 只读|Settlement / Settlement|查询 / 按授权只读|p0007_production_settlement|
|[CAP-PROD-010](../../help/capabilities/production.md) 停止生产供料、撤销未实作需求或核清结单|stop cancel close|[production.py:176](../../../backend/src/factoryflow/capabilities/production.py#L176) |production.read stock.read inbound.read task.read production.close / 对象|write / 命令信封、当前工单版本及摘要|Settlement / Settlement|人工 / 占用、冻结或解除保护须岗位复核|p0007_production_settlement|

### RES

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-RES-008](../../help/capabilities/cap-res-008-resources.md) Warehouse resource hierarchy and physical attributes|create_aisle create_rack place_location set_physical add_restriction create_workstation set_active list；entity=aisle,rack,workstation active?|[contracts.py:6437](../../../backend/src/factoryflow/capabilities/contracts.py#L6437) 域身|masterdata.write / W|write / by code within parent|转查 主数据与布局设计 / —|数字提案 / create_aisle create_rack create_workstation|p0007_review_guards, p0007_config_fields|
|[CAP-RES-009](../../help/capabilities/cap-res-009-availability.md) Location availability and legal storage candidates|availability evaluate candidates|[contracts.py:6536](../../../backend/src/factoryflow/capabilities/contracts.py#L6536) 域身|stock.read / OW|read / read-only|转查 布局、入位与库存查询 / —|查询 / availability evaluate candidates|p00053_resources, p00053_business_paths|
|[CAP-RES-010](../../help/capabilities/cap-res-010-stacking.md) Physical stacking configuration and occupancy|create_stack set_position place release positions set_hu_physical|[contracts.py:6585](../../../backend/src/factoryflow/capabilities/contracts.py#L6585) 域身|hu.write / 对象|write / by (stack, layer, position)|InventoryPage / InventoryPage|人工 / 现场确认、实际过账或实物处置|p00053_stacking|
|[CAP-RES-011](../../help/capabilities/cap-res-011-accessibility.md) Accessibility and removal tasks|reachability plan create_removal_task confirm_removal_task cancel_removal_task|[contracts.py:6651](../../../backend/src/factoryflow/capabilities/contracts.py#L6651) 域身|task.write / 对象|write / by task number / current position|OperationsPage / OperationsPage|数字提案 / create_removal_task plan|p00053_stacking, p00053_business_paths|
|[CAP-RES-012](../../help/capabilities/cap-res-012-space.md) Warehouse space model and distances|create_layout activate_layout set_origin set_coordinates set_zone_space batch_coordinates set_distance distance euclidean model|[contracts.py:6287](../../../backend/src/factoryflow/capabilities/contracts.py#L6287) 身|masterdata.write / W|write / by (warehouse, version) / (pair)|转查 布局设计与距离策略 / —|人工 / 设计资源、图纸或文件需人工核验|p00054_space_abc_slotting|
|[CAP-RES-013](../../help/capabilities/cap-res-013-slotting.md) Putaway recommendation with scoring|recommend get_config set_config；enabled?|[contracts.py:6402](../../../backend/src/factoryflow/capabilities/contracts.py#L6402) 域身|stock.read / OW|read / deterministic for identical input|StrategyPage / —|查询 / get_config recommend；set_config 有写入，见预览缺陷|p00065_rework, p00054_acceptance|
|[CAP-RES-014](../../help/capabilities/cap-res-014-optimization.md) Layout optimisation and relocation planning|analyze plan apply confirm_task list_tasks cancel_task|[contracts.py:6232](../../../backend/src/factoryflow/capabilities/contracts.py#L6232) 身|task.write / OW|write / analysis read-only; apply creates tasks once per plan|StrategyPage / —|人工 / 设计资源、图纸或文件需人工核验|p00054_ops, p00054_acceptance|

### RET

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-RET-001](../../help/capabilities/cap-ret-001-create-return.md) Create customer return (against a shipment)|单入口|[contracts.py:8787](../../../backend/src/factoryflow/capabilities/contracts.py#L8787) 域身|return.write / OW|write / by order_no (duplicate → CONFLICT)|Execution / Execution|数字提案 / 确认计划后执行|p0007_reverse, p0007_metrics|
|[CAP-RET-002](../../help/capabilities/cap-ret-002-supplier-return.md) Create and post a supplier return|staged? post?|[contracts.py:8987](../../../backend/src/factoryflow/capabilities/contracts.py#L8987) |return.supplier / W / 强审 doc_no,action,digest|high_risk / by doc_no and per-line posting command ref|Execution / Execution|人工 / 现场确认、实际过账或实物处置|p0007_reverse, p0007_metrics|
|[CAP-RET-003](../../help/capabilities/cap-ret-003-receive-return.md) Receive a customer return into quarantine|单入口|[contracts.py:8882](../../../backend/src/factoryflow/capabilities/contracts.py#L8882) 域身|return.receive / 对象|write / by receipt_no (a replay stocks nothing)|Execution / Execution|人工 / 现场确认、实际过账或实物处置|p0007_reverse, p0007_metrics|
|[CAP-RET-004](../../help/capabilities/cap-ret-004-scrap.md) Scrap stock (authorised)|post?|[contracts.py:8990](../../../backend/src/factoryflow/capabilities/contracts.py#L8990) |return.scrap / W / 强审 doc_no,action,digest|high_risk / by doc_no and per-line posting command ref|Assistant / Execution|独立审批 / 仅 post=false，不报废过账|p0007_reverse, p0007_incidents|
|[CAP-RET-005](../../help/capabilities/cap-ret-005-quality-decision.md) Quality decision (quarantine → available/blocked)|approve?|[contracts.py:8907](../../../backend/src/factoryflow/capabilities/contracts.py#L8907) 域身|return.quality / 对象|write / per posting command ref|ReversePage / ReversePage|人工 / 独立判断或本人签核，不可代决|p0007_putaway, p0007_shelf_life|
|[CAP-RET-006](../../help/capabilities/cap-ret-006-query.md) Query return and reverse documents|单入口|[contracts.py:8993](../../../backend/src/factoryflow/capabilities/contracts.py#L8993) 域身|return.read / 对象|read / natural (read-only)|转查 逆向 / RET-007 / —|查询 / 按授权只读|w4_read_authorization, p00051_http_returns_inventory|
|[CAP-RET-007](../../help/capabilities/reverse-execution.md) 查询可退来源、占用额度与逆向凭证|kind=shipment,receipt|[reverse.py:69](../../../backend/src/factoryflow/capabilities/reverse.py#L69) 域|return.read / OW|read / 只读|Execution / Execution|查询 / 按授权只读|p0007_reverse|
|[CAP-RET-008](../../help/capabilities/reverse-execution.md) 客户退货拒收、取消余量和关闭|close cancel reject|[reverse.py:70](../../../backend/src/factoryflow/capabilities/reverse.py#L70) 域|return.write / 对象|write / 信封及业务凭证号、操作者和版本|Execution / Execution|人工 / 混合治理、终止或撤销，保留原岗位入口|p0007_reverse|
|[CAP-RET-009](../../help/capabilities/reverse-execution.md) 按原批准数量执行退供拣发与反馈|close cancel reserve pick unpick ship|[reverse.py:70](../../../backend/src/factoryflow/capabilities/reverse.py#L70) 域|return.supplier / 对象|write / 信封及业务凭证号、操作者和版本|Execution / Execution|人工 / 现场确认、实际过账或实物处置|p0007_reverse|
|[CAP-RET-010](../../help/capabilities/reverse-execution.md) 客户实收检验、恢复或转不合格|pass fail release block rework|[reverse.py:70](../../../backend/src/factoryflow/capabilities/reverse.py#L70) 域|return.quality / 对象|write / 信封及业务凭证号、操作者和版本|Execution / Execution|人工 / 独立判断或本人签核，不可代决|p0007_reverse|

### RPT

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-RPT-001](../../help/capabilities/cap-rpt-001-overview.md) Operations overview|单入口|[contracts.py:5855](../../../backend/src/factoryflow/capabilities/contracts.py#L5855) 域身|stock.read task.read inbound.read outbound.read / OW|read / read-only|DashboardPage / —|查询 / 按授权只读|转查 查场景矩阵|
|[CAP-RPT-002](../../help/capabilities/intelligence.md) 历史时点、收发存和模拟库龄|view=sku,position,flow|[intelligence.py:88](../../../backend/src/factoryflow/capabilities/intelligence.py#L88) 域|stock.read / OW|read / 只读，跨页复用同一截止点与结果摘要|History / —|查询 / 按授权只读|p0007_stock_history|
|[CAP-RPT-003](../../help/capabilities/intelligence.md) 按期间统计生产实耗|单入口|[intelligence.py:88](../../../backend/src/factoryflow/capabilities/intelligence.py#L88) 域|stock.read production.read / OW|read / 只读，跨页复用同一截止点与结果摘要|History / —|查询 / 按授权只读|p0007_stock_history|
|[CAP-RPT-004](../../help/capabilities/intelligence.md) 突发订单和生产供需测算|kind=production,customer|[intelligence.py:89](../../../backend/src/factoryflow/capabilities/intelligence.py#L89) 域|stock.read production.read inbound.read outbound.read task.read / OW|read / 只读，按本次业务事实重算|Supply / —|查询 / 按授权只读|p0007_supply, p0007_combined|
|[CAP-RPT-005](../../help/capabilities/intelligence.md) 入库达成、收货实绩|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|inbound.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-006](../../help/capabilities/intelligence.md) 出库履约|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|outbound.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-007](../../help/capabilities/intelligence.md) 任务与人员效率|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|task.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-008](../../help/capabilities/intelligence.md) 盘点准确率|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|count.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-009](../../help/capabilities/intelligence.md) 异常与损耗|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|incident.read stock.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics, p0007_combined|
|[CAP-RPT-010](../../help/capabilities/intelligence.md) 质量转换|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|stock.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|转查 查场景矩阵|
|[CAP-RPT-011](../../help/capabilities/intelligence.md) 客户退回、供应商退回|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|return.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-012](../../help/capabilities/intelligence.md) 工单供料|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|production.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-013](../../help/capabilities/intelligence.md) 制造退料与完工|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|production.read inbound.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-014](../../help/capabilities/intelligence.md) 单据审批时效|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|approval.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_metrics|
|[CAP-RPT-015](../../help/capabilities/intelligence.md) 库存健康与载具绑定|单入口|[intelligence.py:90](../../../backend/src/factoryflow/capabilities/intelligence.py#L90) 域|stock.read / OW|read / 只读，跨页复用全范围摘要|History / —|查询 / 按授权只读|p0007_stock_history|
|[CAP-RPT-016](../../help/capabilities/intelligence.md) 生产交换|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|integration.read production.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_integration|
|[CAP-RPT-017](../../help/capabilities/intelligence.md) 供应交换|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|integration.read inbound.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|转查 查场景矩阵|
|[CAP-RPT-018](../../help/capabilities/intelligence.md) 库存对账|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|integration.read stock.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|转查 查场景矩阵|
|[CAP-RPT-019](../../help/capabilities/intelligence.md) 设备反馈|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|integration.read task.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|转查 查场景矩阵|
|[CAP-RPT-020](../../help/capabilities/intelligence.md) 载具流转|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|stock.read / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_carriers|
|[CAP-RPT-021](../../help/capabilities/intelligence.md) 货主空载具记录|ascending? xlsx?|[metrics.py:43](../../../backend/src/factoryflow/capabilities/metrics.py#L43) 域身|carrier.write / OW|read / 只读，原条件和摘要校验后下钻、导出|动态 metricBooks / —|查询 / 按授权只读|p0007_carriers|
|[CAP-RPT-022](../../help/capabilities/intelligence.md) 物料综合档案|单入口|[intelligence.py:91](../../../backend/src/factoryflow/capabilities/intelligence.py#L91) 域|stock.read production.read inbound.read outbound.read task.read / OW|read / 只读，跨页复用完整档案摘要|MaterialProfile / —|查询 / 按授权只读|p0007_profile|

### TASK

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-TASK-002](../../help/capabilities/cap-task-002-lifecycle.md) Task and document lifecycle|task document evidence takeovers|[contracts.py:5752](../../../backend/src/factoryflow/capabilities/contracts.py#L5752) 域身|task.read / OW|read / read-only|转查 任务中心与单据详情 / —|查询 / task document evidence takeovers|p00055_cross_warehouse|
|[CAP-TASK-004](../../help/capabilities/cap-task-004-recovery.md) Pause / resume / exception / takeover|pause resume exception takeover recover|[contracts.py:8289](../../../backend/src/factoryflow/capabilities/contracts.py#L8289) 域锁身验|task.execute / 对象|write / state-guarded (an already-paused task cannot be paused again)|PutawayPage / PutawayPage|人工 / 现场确认、实际过账或实物处置|p0007_putaway, p0007_task_roster|
|[CAP-TASK-005](../../help/capabilities/cap-task-005-evidence-loss.md) Execution evidence, takeovers and loss handling|mark_lost write_off_loss restore_loss|[contracts.py:5821](../../../backend/src/factoryflow/capabilities/contracts.py#L5821) 域身|task.execute task.read / 对象 / 强审 task_id,task_no,action,loss_digest|high_risk / by task and action (a written-off line cannot be written off twice)|ApprovalListPage / MovementApproval|人工 / 现场确认、实际过账或实物处置|p0007_reports, p0007_transfer_remainder|
|[CAP-TASK-008](../../help/capabilities/cap-task-008-assign-task.md) Assign a warehouse task|单入口|[contracts.py:7999](../../../backend/src/factoryflow/capabilities/contracts.py#L7999) 域身验|task.write / 对象|write / idempotent for the same assignee|PutawayPage / PutawayPage|数字提案 / 另需 task.read，仅整单合格人员和未分派任务；另需 task.read|p0007_packing, p0007_putaway|
|[CAP-TASK-009](../../help/capabilities/cap-task-009-cancel-task.md) Cancel a warehouse task|release_demand?|[contracts.py:8109](../../../backend/src/factoryflow/capabilities/contracts.py#L8109) 域锁身|task.write / 对象|write / cancelling a cancelled task returns it unchanged|PutawayPage / PutawayPage|人工 / 混合治理、终止或撤销，保留原岗位入口|p0007_putaway, p0007_transfer_remainder|
|[CAP-TASK-010](../../help/capabilities/cap-task-010-confirm-task-line.md) Confirm task line (field fact)|单入口|[contracts.py:8026](../../../backend/src/factoryflow/capabilities/contracts.py#L8026) 域锁身|task.execute / 对象|write / not idempotent (a confirmed line cannot be re-confirmed)|PutawayPage / FieldApp|人工 / 现场确认、实际过账或实物处置|p0007_putaway, p0007_shelf_life|
|[CAP-TASK-011](../../help/capabilities/cap-task-011-start-movement.md) Start movement (in-transit protection)|单入口|[contracts.py:8240](../../../backend/src/factoryflow/capabilities/contracts.py#L8240) 域锁身|task.execute / 对象|write / not idempotent (a started movement already has protection)|OperationsPage / OperationsPage|人工 / 现场确认、实际过账或实物处置|p0007_production_reservation, p00055_serial_trace|
|[CAP-TASK-012](../../help/capabilities/cap-task-012-diagnose.md) Diagnose a stalled movement|单入口|[contracts.py:8367](../../../backend/src/factoryflow/capabilities/contracts.py#L8367) 域身|task.read / 对象|read / natural (read-only)|OperationsPage / OperationsPage|查询 / 按授权只读|w4_read_authorization, p00051_capability_http_matrix|

### WEB

|契约与说明|动作及判别|实际回调与线索|权限、范围与强审绑定|契约副作用与幂等|W / P|Copilot、MCP|专项定位|
|---|---|---|---|---|---|---|---|
|[CAP-WEB-001](../../help/capabilities/cap-web-001-inbound-console.md) Inbound document console|单入口|[product_handlers.py:118](../../../backend/src/factoryflow/capabilities/product_handlers.py#L118) 域|inbound.read / OW|read / natural (read-only)|links / InboundPage|查询 / 按授权只读|p0007_putaway, p0007_receipt|
|[CAP-WEB-002](../../help/capabilities/cap-web-002-outbound-console.md) Outbound document console|单入口|[product_handlers.py:130](../../../backend/src/factoryflow/capabilities/product_handlers.py#L130) 域|outbound.read / OW|read / natural (read-only)|links / OutboundPage|查询 / 按授权只读|p0007_putback, p0007_dispatch|
|[CAP-WEB-003](../../help/capabilities/cap-web-003-stock-workbench.md) Stock workbench|include_empty?|[product_handlers.py:137](../../../backend/src/factoryflow/capabilities/product_handlers.py#L137) 域|stock.read / OW|read / natural (read-only)|Assistant / FieldApp|查询 / 按授权只读|p0007_shelf_life, p0007_inspection|
|[CAP-WEB-004](../../help/capabilities/cap-web-004-task-centre.md) Task centre|open_only?|[product_handlers.py:149](../../../backend/src/factoryflow/capabilities/product_handlers.py#L149) 域|task.read / OW|read / natural (read-only)|Assistant / FieldApp|查询 / 按授权只读|p0007_putaway, p0007_reports|
|[CAP-WEB-005](../../help/capabilities/cap-web-005-counting-console.md) Counting console|summary_only?|[product_handlers.py:160](../../../backend/src/factoryflow/capabilities/product_handlers.py#L160) 域|count.read / W|read / natural (read-only)|console / console|查询 / 按授权只读|p0007_count_evidence, p0007_counting_closure|
|[CAP-WEB-006](../../help/capabilities/cap-web-006-returns-console.md) Returns console|单入口|[product_handlers.py:168](../../../backend/src/factoryflow/capabilities/product_handlers.py#L168) 域|return.read / OW|read / natural (read-only)|console / console|查询 / 按授权只读|转查 查场景矩阵|
|[CAP-WEB-007](../../help/capabilities/cap-web-007-movement-console.md) Movement and transfer console|单入口|[product_handlers.py:175](../../../backend/src/factoryflow/capabilities/product_handlers.py#L175) 域|task.read / W|read / natural (read-only)|console / console|查询 / 按授权只读|转查 查场景矩阵|
|[CAP-WEB-008](../../help/capabilities/cap-web-008-object-picker.md) Business object picker|kind=receiving_dock,product,owner,uom,lot,serial,location,hu,document,outbound,zone|[product_handlers.py:182](../../../backend/src/factoryflow/capabilities/product_handlers.py#L182) 域|stock.read / OW|read / natural (read-only)|InventoryPage / InventoryPage|查询 / 按授权只读|p00063_query|
|[CAP-WEB-009](../../help/capabilities/cap-web-009-reports.md) Operational reports|kind=balance,ledger,documents,tasks,commands,approvals,quality|[product_handlers.py:192](../../../backend/src/factoryflow/capabilities/product_handlers.py#L192) 域身|stock.read / OW|read / natural (read-only)|console / console|查询 / 按授权只读|p0007_putaway, p0007_reports|
|[CAP-WEB-010](../../help/capabilities/cap-web-010-create-shipment.md) Create shipment from staged bindings|单入口|[product_handlers.py:215](../../../backend/src/factoryflow/capabilities/product_handlers.py#L215) 域身|outbound.ship / 对象|write / by document state (a closed document returns unchanged)|OutboundPage / OutboundPage|数字提案 / 确认计划后执行|p0007_reverse, p0007_putback|
|[CAP-WEB-011](../../help/capabilities/cap-web-011-close-receipt.md) 结束本批收货或正常关闭|allow_short? finish_batch?|[product_handlers.py:245](../../../backend/src/factoryflow/capabilities/product_handlers.py#L245) 域身|inbound.receive / 对象|write / by document state (a closed document returns unchanged)|InboundPage / InboundPage|人工 / 现场确认、实际过账或实物处置|p0007_arrival, p0007_receipt|
|[CAP-WEB-012](../../help/capabilities/cap-web-012-close-outbound.md) Close a shipped outbound order|单入口|[product_handlers.py:265](../../../backend/src/factoryflow/capabilities/product_handlers.py#L265) 域身|outbound.write / 对象|write / by document state (a closed document returns unchanged)|OutboundPage / OutboundPage|数字提案 / 确认计划后执行|p0007_remaining|
|[CAP-WEB-013](../../help/capabilities/cap-web-013-dispatch-inbound.md) Dispatch an inbound order|单入口|[product_handlers.py:287](../../../backend/src/factoryflow/capabilities/product_handlers.py#L287) 域身|inbound.write / 对象|write / by document state (a closed document returns unchanged)|InboundPage / InboundPage|数字提案 / 确认计划后执行|p0007_shelf_life, p0007_document_review|
|[CAP-WEB-014](../../help/capabilities/cap-web-014-create-pick-task.md) Create a pick task from reserved allocations|单入口|[product_handlers.py:301](../../../backend/src/factoryflow/capabilities/product_handlers.py#L301) 域身|task.write / 对象|write / by document state (a closed document returns unchanged)|links / OutboundPage|数字提案 / 确认计划后执行|p0007_remaining, p0007_disposition|
|[CAP-WEB-015](../../help/capabilities/cap-web-015-create-transfer-order.md) Create a transfer order (internal move or cross-warehouse)|kind=internal,cross_warehouse|[product_handlers.py:329](../../../backend/src/factoryflow/capabilities/product_handlers.py#L329) 域身|task.write / W|write / by document state (a closed document returns unchanged)|OperationsPage / OperationsPage|数字提案 / 确认计划后执行|p00063_authz|
|[CAP-WEB-016](../../help/capabilities/cap-web-016-hu-lifecycle.md) Handling-unit lifecycle|create load unload nest unnest split merge repack；allow_held?|[product_handlers.py:358](../../../backend/src/factoryflow/capabilities/product_handlers.py#L358) 域身|hu.write / OW|write / by document state (a closed document returns unchanged)|InventoryPage / InventoryPage|数字提案 / create|p0007_putback, p0007_packing|
|[CAP-WEB-017](../../help/capabilities/cap-web-017-dock-location.md) Create a receiving dock or staging position|kind=dock,staging,in_transit|[product_handlers.py:484](../../../backend/src/factoryflow/capabilities/product_handlers.py#L484) 域身|masterdata.write / W|write / by document state (a closed document returns unchanged)|转查 主数据库位与布局设计 / —|数字提案 / 确认计划后执行|转查 查场景矩阵|

## 动作分派复查

本轮另按回调路径和首行定位 Python AST。对具名函数取函数节点下所有字符串常量，按 action 全值精确比对。匿名包装按需下钻，不用整文件中含 Schema 的字符串代替执行分支。初次仅匹配具名函数遇 lambda 退出 1，区分包装入口后全表运行退出 0。294 个组合中 168 个在具名回调内直接命中，55 项契约的 126 个组合需继续追下表。命中只是导航线索，未命中也不能算缺失。主表按编号查全部动作，本表说明去哪里复核分派。

|契约（省略 CAP）|需继续核对的路径|判据|
|---|---|---|
|ALR-001…004|alerts.handlers → [alert_service.execute](../../../backend/src/factoryflow/services/alert_service.py#L197)|按动作和风险来源授权。live、scan、verify 各有不同后果|
|DOC-002/003/004/005/009|document_review.invoke → [document_review_service](../../../backend/src/factoryflow/services/document_review_service.py#L290)|三类单据 by_document、本人 decide 与规则 read/preview 分开，提醒不能代签|
|IGW-001…004|integration.handlers → [integration_gateway.execute](../../../backend/src/factoryflow/services/integration_gateway.py#L259) → integration_execution|执行与签收分离，查询也可能留下审计，不能因此推定业务变更|
|IN-014、INC-002/003|arrival_service.apply、incident_service.change|预约实到走实际状态，判定 repack 和实际 package 分开|
|INV-012|contracts.mismatch_admin → [transfer_service.resolve_position_mismatch](../../../backend/src/factoryflow/services/transfer_service.py#L3002)|detect、list 之外的保护与复核按对象授权及状态执行|
|OUT-017/018/019|disposition_service.dispose 的 apply=False/True，dispatch_service.execute|同名 stop、discard_plan、reopen 要区分预演和实际执行；装卸与实发不同|
|PROD-002/004/005/010|production.change 分别转 production_service.change、production_reservation.apply、production_execution.apply、production_settlement.dispose|仅成功返回不能证明已核销。两种消耗路径与关闭见本轮原桶、接管证据|
|RET-008/009/010|reverse.handlers 绑定 permission → [reverse_execution.change](../../../backend/src/factoryflow/services/reverse_execution.py#L359)|按客户余量、退供步骤、质量处置分别认定，不互借 cancel 或 close 的含义|
|ANA-001、AUD-003/004、DSN-004/005/009|回调余下分支为手动分级、单据史、补偿任务、底图列表、应用导入和撤回|检查默认路径与动作枚举同时变化，不能让新枚举落入原写分支|
|HU-008/009、IE-001/002/003/005|enable、bind、return_to_reserve、freeze、convert、declare_short|核对启用/停用、绑定/解绑及各项相反动作，实物不能仅靠标签入账|
|INV-001/008/011、MD-006/009/010/011/013|task_chain、verify、list、trace、convert、create、create_serial、set_flags|对比读权限、单位精度、历史策略、串号与产品级限制|
|OUT-005/014、RES-008/010…014|ship、close、set_active、release、cancel_removal_task、euclidean、recommend、confirm_task|回调尾部分支与显式条件一起检查。推荐与 set_config 的副作用差异已实测|

上述是动作定位和关键语义审查，仍有运行边界。建议下一轮为每个具体场景保存“最低权限主体及作用域、修订/批准、真实输入与拒绝输入、提交前后对象及流水、重放撤权、错误回执和入口”。关键写入要加入确定性并发与回滚证据。当前没有逐一用实际岗位走完每个分支。
