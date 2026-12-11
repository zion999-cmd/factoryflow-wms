# P0007 基础配置与实施体系专项设计

状态：DRAFT，技术负责人设计；待产品负责人批准实施。不是 P0006.3 验收结论。
基线：05a3308690b330a7e9fcfa9264205e99e03ff35e；依据 P0007 §5.1–5.5、§11.2 及 docs/research/P0007-product-benchmark.md。
本设计限定基础配置、身份角色、主数据、初始化及通用选择器；不启动业务单据、生产物流、集成引擎、PDA、Copilot runtime。后续领域使用本设计建立的定义与查询机制。

## 1. 研究及复用决策

已读取 domain/masterdata.py、domain/models.py、domain/hu.py、services/masterdata_service.py、services/standard_seed.py、identity/__init__.py、api/capability_api.py、capabilities/contracts.py、tools/wms-ops/bootstrap_admin.py、trial_seed.py、web/src/pages/masterdata/{entities.ts,lookups.ts,MasterDataPage.tsx}、web/src/pages/admin/AdminPage.tsx、web/src/components/console/ObjectPicker.tsx。以下行为基于固定提交源码，不代表已执行运行复现。
既有 Q7 MIT d0b1cbe 与 InvenTree 复用记录见 docs/research/wms-reuse-provenance.md、wms-reuse-decisions.md。继续复用已有结构、HU、单位、物料及身份模型；不导入另一个 WMS 引擎。Microsoft 仓库管理配置及独立 WMS 模式作为产品设计参考：https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-management-overview 。当前没有需要引入新依赖的证据。
DIRECT_REUSE：现有身份、授权、审计、事务、Designer、seed_all、ObjectPicker、Ant Design 表单、useSubmission、能力发现。
ADAPT：主数据维护、分页、权限配置、配置预览与摘要确认（复用 Designer 的预览/应用原则）、现有种子定义。
BUILD：薄层定义目录、可维护分类与原因、初始化模板及配置检查；不建通用规则引擎、EAV 或独立 IAM。

## 2. 必须先处理的现有缺陷

| 证据 | 问题 | 处理 |
|---|---|---|
| domain/masterdata.py 30–65；standard_seed.py | ZONE_KINDS 8 vs 7，物理类型定义和种子不一致 | 权威行为定义单一来源，种子只引用，不重复定义 |
| masterdata_service.py 35–180；entities.ts 266–269 | 混放实际为 mixed/single_sku/single_batch，UI 提示 single_product/single_lot；库区提示 picking 而后端 pickface | 服务端目录生成选择项；不得机械接受错误别名 |
| masterdata_service.py create_location_type/create_location | kind 未统一验证；location_type_id 与 kind 等组合缺少该层显式校验 | 核实所有调用路径和合法历史词汇后，统一创建/更新/Designer 校验，不能静默改变旧记录 |
| contracts.py 6070–6240 | 结构及物料 list 直接查询全表；结构变更按 code 查找，zone/location 的唯一键实际包含 warehouse_id | 显式作用域谓词及实体稳定主键；同名跨仓测试；该处可能产生越权/歧义，须端到端证实，不可仅靠 UI 修复 |
| contracts.py 487–595 | CAP-MD-012/013 list 与 write 混用 masterdata.write | 增设只读产品契约或复用适合的查询契约；原契约兼容且写入不降权 |
| identity/__init__.py 348–367；api/capability_api.py 516–554 | create_role 为合并权限而非替换；已有角色接口接受权限字符串 | 真实新增与显式替换分开；服务端权限白名单及并发版本检查 |
| bootstrap_admin.py 84–91；identity/__init__.py 490–550 | 试用管理员与审批人均获得能力全集；*.global 决定全局范围，is_admin 不能替代权限 | 正式最小权限角色模板；既有试用数据不静默改写 |
| entities.ts product、HuType、carrier | 缺重量体积等输入，HU 嵌套以逗号文本维护，物料类别自由输入 | 结构化选择、完整可支持属性、服务端校验 |
| lookups.ts；MasterDataPage.tsx | 一次性加载及客户端筛选；scope 变化与异步请求竞争 | 扩展已有 ObjectPicker 及服务端分页；不得新造重复组件 |
| masterdata_service.py 353–400 | deactivate 仅置 inactive；active 与业务使用限制需逐入口核实 | 明确停用语义及引用保护，禁止破坏已有业务关闭/恢复 |

## 3. 定义目录：分类与权威

A. 固定业务枚举：程序决定语义，不允许管理员新增值或修改行为。目录从实际领域常量、状态机、服务校验器生成；中文标签和说明可维护为版本化代码资源。状态只读，不能通过字典修改状态机。
B. 可配置分类：物料分类、业务原因、业务伙伴类型、载具分类中无固定业务行为部分。数据库维护，稳定 code，名称、排序、启停及说明可编辑；不可物理删除已引用记录。
C. 主数据：Owner/Uom/UomConversion/Site/Warehouse/Zone/LocationType/Location/Product/Lot/Serial/PackagingSpec/HuType/Carrier 及既有仓储资源；保持专用表和专用业务校验，不复制到字典。
D. 业务策略：影响分配、混放、容量、质量、审批等行为的类型化参数，由现有专用服务维护。字典不能成为任意 JSON 规则执行器。
E. 安全定义：权限和主体类型来自服务端权威注册表及身份模型，角色为可配置授权集合；不允许新增不存在的 permission 字符串、用户声明全局范围或绕过强制审批。

### 3.1 首批字段清册与默认语义

| 定义组 | 类型 | 实际值或原则 |
|---|---|---|
| zone.kind | A | bulk 整托储存、pickface 拣选、packing 包装、staging 暂存、in_transit 在途、overflow 溢出、line_side 线边、returns 退货；默认 bulk；非承诺集合保持现有领域规则 |
| location.kind / location_type.kind | A+C | 现有常量 shelf/rack/floor/dock/staging/line_side/in_transit/quarantine/scrap 与 seed bulk/pickface；现有默认 bulk。专项核对全部合法实际用途，保留必要历史值；不得只取常量交集。LocationType 业务实例独立管理 |
| location.access | A | ground 地面、step 登高、forklift 叉车；默认 ground |
| location.mixing | A | mixed 混放、single_sku 单物料、single_batch 单批次；默认 mixed；不新增 cross-owner 语义 |
| storage mode / accessibility | A | 复用 resource/stack 现有枚举，不人为扩展设备能力 |
| quality_status | A | AVAILABLE 可用、QUARANTINE 待检、BLOCKED 冻结质量状态、SCRAPPED 报废状态；质量 BLOCKED 与 StockHold 是不同事实 |
| HU mixing_policy | A | SINGLE_IDENTITY / SINGLE_PRODUCT / MIXED_PRODUCT；默认最严 SINGLE_IDENTITY；禁止跨货主 |
| HU can_hold | C | 已启用 HuType 引用多选；空集合禁止嵌套；保留环检测、深度与物理限制 |
| HU/Carrier/task/document/approval states | A | 由各自现有状态机发布；不得通用字典编辑 |
| carrier_type | A/B 待定映射 | 先核对 equipment_service/resource_service 实际行为及 allowed_carrier_types；只有无行为的分类可扩展，现有固定语义不能通过新字典绕过 |
| product.category | B | 原材料、包材、半成品、成品、备品备件、其他作为可选初始分类；现存自由文本先原样登记，未分类允许空；不自动猜测归类 |
| reason | B | 分组为收货差异、短拣、取消、盘点差异、冻结/解冻、损毁、损耗、报废、退货、质量转换、任务异常；现有硬编码系统原因保留 A 类，用户原因不可冒充系统事件 |
| UOM | C | 沿用 EA/KG/L/M/BOX/PLT 及现有小数规则；不得预设 BOX→EA、PLT→EA 的通用倍数 |
| timezone | A | IANA 时区选择；已有 Asia/Shanghai 默认保留，可按站点选择 |
| permissions | E | 已准入能力声明的权限 + 明确注册的管理权限；按业务领域展示中文说明与影响 |

新增字典最小逻辑模型：definition_group(code, name, scope_policy, editable)；definition_item(group_code, code, name, description, sort_order, active, version)。组为系统注册，不允许用户创建任意行为组；首批可编辑项采用全系统配置权限管理，不伪造租户隔离；需要仓库/货主范围的策略继续走专用实体。已有 product.category 保存稳定分类 code，不重复存名称；迁移前输出所有历史值及长度/冲突情况。原因码历史保留原 code；历史未知值可展示原文及待核实，不允许用作新业务操作直到确认。未来单据领域接入原因组时再实施相应写路径，本批不批量改动业务服务。

### 3.2 目录契约（拟定）
只读操作 list_groups、list_items(group, search, active, offset, limit)、describe(group,code)。返回 code/name/description/source/editable/active/sort_order/version 和实际适用约束；固定枚举不需要 DB 复制。
可编辑操作 create_item、update_item(expected_version)、disable_item(expected_version)、enable_item(expected_version)。强制明确 group/code，未知字段拒绝；同组 code 唯一，不改 code；名称非空、长度与引用字段一致。版本冲突 409，越权403，非法值422或沿用既有错误映射。写操作走可信网关、审计前后值、幂等提交。具体契约编号按现有注册表分配，独立产品分母。
固定系统码/内置权限不可经这些操作更改。Copilot 可发现只读定义；配置变更默认不向 Agent 暴露可执行资格，沿用 eligibility 机制。

## 4. 身份及权限管理

### 4.1 页面
用户列表按账号、姓名、主体类型、状态、角色搜索；详情展示真实有效权限、仓库及货主范围。新增用户/服务/设备/Agent 复用已有接口，Agent 委托人可选择。角色授予多选已存在角色（显示中文名、代码、影响范围）；管理员重置密码走已有 POST /v1/admin/principals/{code}/password，不显示或记录明文凭证；会话撤销真实生效。
角色列表支持新建、编辑名称、权限替换、查看使用主体、停用（如需持久化状态则迁移并确保所有权限解析路径过滤）、复制为自定义角色；不删除历史角色。已有 create_role 合并语义只保留兼容内部用途，不用作编辑替换。未用角色可停用；已分配角色需明确影响预览、确认、审计，不能静默使主体失权。至少保留一个可用的合法平台管理员；撤销最后一名有效管理员拒绝。不能依赖 is_admin 布尔跳过实际权限或范围。

### 4.2 正式岗位模板（推荐初始权限集合，不自动授予）
所有模板均为可配置起点。下表权限来自 contracts.py 已见声明；正式发布前与完整注册表逐项校验。只读主数据采用拟新增 masterdata.read；不得为选择器授予 masterdata.write。报表、审批列表需要的组合权限按真实契约核实；模板不存在的权限为阻断，不得猜测补齐。
| 角色 | 权限意图 |
|---|---|
| platform-admin | admin.identity；显式授权全局 *.global 仅平台管理员模板，业务写权限另授；不默认独立审批 |
| masterdata-manager | masterdata.read/write、hu.write、carrier.write 中确需维护部分；共享全局配置权限独立，仓库和货主默认明确选择 |
| warehouse-designer | designer.read/write、masterdata.read，按实际资源配置要求单独授权 |
| inbound-clerk | inbound.read/write、masterdata.read；收货权限 inbound.receive 按岗位另授 |
| outbound-planner | outbound.read/write/allocate/reserve、masterdata.read、stock.read；不自动 outbound.ship/cancel |
| warehouse-operator | task.read/execute，必要的 inbound.receive 或 count.execute 按工种选择；task.post 单独授权 |
| shipping-clerk | outbound.read/ship、必要的包装权限按实际契约配置 |
| inventory-controller | stock.read、count.read/write/review；count.post、stock.reconcile.apply 等高风险单独授予并保留强制审批 |
| quality-controller | return.read、return.quality 及必要入库查询；不得自批 |
| independent-approver | approval.decide 及满足审批列表/范围证明的必要只读权限；count.approve 等按既有真实语义核对；无通用业务写权限 |
| warehouse-supervisor | 相关业务读权限及明确授予的任务管理；高风险审批和执行分别授权 |
| auditor | 相关只读权限；无全局范围除明确授权 |

角色名称不是数据范围。所有非全局主体按已有 warehouse/owner 范围授权，空范围不自动开放。权限变动后下一次请求读取当前 DB，委托取交集；被撤销角色不能通过旧会话、重放或直接 API 继续执行。角色编辑必须校验授予权限在允许的管理边界内；服务端身份管理写入、全局权限授予、最后管理员约束及审计在事务内处理。既有试用 bootstrap 仅供试用，正式初始化不得运行全权限审批人逻辑，不自动缩减正在使用的客户角色。

## 5. 主数据及查询

### 5.1 业务实体维护
保留当前实体表及编码规则。Site/warehouse/zone/location 由 Designer 和主数据共用；仓库内 code 允许重复于其他仓库，编辑按 id 或 (warehouse_id,code)，禁止单 code 模糊定位。父子关系、作用域、active、类型一致性必须服务端判断；引用旧记录可读但不得用于新非法操作。
Product：SKU、名称、货主、基本单位、分类、批次/序列策略、允许小数、待检、单位净重 kg、单位体积 L。既有 SKU 全局唯一及基本单位、货主不可变约束保留。本批不擅改批次/序列互斥业务规则。重量体积使用 Decimal，未知 null 不填 0；物理事实更新需记录前后值，并评估已占用资源/活动任务影响，不静默重算历史。产品停用与启用补齐但不破坏已有订单关闭。
PackagingSpec：物料+code、每包装数量、单位、自重等已支持字段；已引用规格不得原地改写数量关系。需要新规格使用新代码，旧规格停用；不得把不同 SKU 包装倍数写成全局 UomConversion。
UomConversion：保持精确换算，方向、正数、精度、重复及冲突校验；当前只建与查，不虚构编辑能力。需停用/替换时专项验证历史引用；不在本批破坏已有换算契约。
Lot/Serial：提供按 SKU/货主查询及历史关联；批次创建/维护复用现有能力，序列号真实业务生命周期为权威，不批量伪造在库序列。效期、生产日期、供应商批号及封锁状态遵循现有规则；质量/库存转换不作为主数据编辑。
HuType/Carrier：补齐现有契约支持的自重、承重、容积、外尺寸、允许载具、嵌套及混装参数；引用多选；不自行给客户载具填默认尺寸承重。Carrier 独立于 HU，保留回收及报废状态机。
业务伙伴新增最小模型 Partner(code,name,active,roles,owner scope)；供应商/客户/承运方可多角色，业务伙伴不等同货主；本批维护、选择及外部编号预留，不迁移订单历史 supplier_ref/customer_ref、不建设 CRM 或结算，后续单据设计绑定伙伴。此模型为设计候选，货主与伙伴共享规则需在实施前定稿。

### 5.2 查询契约与 UI
使用已有 ObjectPicker/loadPicker/服务端查询模式，扩展需要的对象类型。列表参数 entity, search, warehouse_id, owner_id, active, offset, limit；稳定 order by code,id；默认 limit=30，最大100（若既有查询标准更严格则沿用）。输出 items,total,offset,limit；先权限及范围过滤，再条件、计数及分页；历史引用按稳定 id 单独查询且同样授权。共享定义与有范围对象分别管理；无权对象不存在与越权响应不得泄漏。
列表及选择器读权限和写权限分开；不得为读取主数据开放写契约；旧调用者需要兼容但必须收紧实际越权路径。选择仓库后过滤库区/库位，选择货主后过滤物料；切换父对象清除不再合法的选择。请求携带会话、范围及搜索版本，过期响应不得覆盖；网络错误显示失败而非无数据。选择框支持远程搜索及翻页，已选项可正确回显。禁止常规业务界面要求用户输入数据库 ID、内部枚举值及逗号分隔权限。
统一表单使用现有 Ant Design 组件和 useSubmission；保留明确未知值、服务端错误映射、命令重放查询及待提交状态。批量导入采用现有 Excel 预览/摘要/原子应用模式，首批物料、伙伴、单位、分类；预览列明新增、更新、冲突、无效；锁内重算摘要，变化拒绝。导出全部授权筛选范围而非当前页。无后台自动调整库存。

## 6. 初始化与实施流程

系统初始化分两层：
1. 安装级标准定义：沿用 standard_seed.seed_all，扩展内置分类、原因、权限模板；仅插入缺项、不得覆盖已存在客户数据，内置冲突列为待处理。不得创建虚拟工厂/物料/库存、不得预填通用包装换算或真实设备参数。正式管理员由安全引导命令创建，密码/凭证不写 Git、不输出到普通日志。
2. 客户实施向导：选择站点及货主→创建真实仓库→选择功能区模板→确认名称/编码/用途→在 Designer 建实际库位/堆叠→导入物料、单位、包装、伙伴→配置角色及范围→配置检查→开始运营。模板只提供结构候选，不产生假货架与容量。
首批模板：普通平面仓（储存、收货、发运暂存）；货架仓（储存/拣选/暂存）；制造配套仓（储存/拣选/暂存/线边候选）。待检/退货/包装按实际业务勾选。模板功能区只在现有语义映射可验证后发布，不新增无实现 kind。实际在途仅用真实跨仓模型，不借普通暂存替代。
初始化预览输出模板版本、对象、变更差异、警告、阻断、digest；应用时重新读取 DB 与权限，在事务内校验同一 digest、创建缺项并审计。重复应用无重复对象，修改配置显式发起新预览；不得自动覆盖现有项。Designer 继续负责几何及物理位置，不另造画布。
配置检查按仓库和货主输出可追溯结果：父子关联、启用状态、合法类型、收发货落点、计量单位、追踪规则、容量事实、角色范围、必要权限及冲突。区分阻断/警告/不适用/未知，不能将检查未通过伪装为成功；无数据仓库可初始化但不能创建虚假库存。
已有客户升级：先 dry-run 历史定义、自由文本、权限、重复仓内 code、停用引用、缺失物理事实；生成冲突报告，不自动归并业务记录。新增迁移不得重写账本、身份、既有库存及实际业务状态。发现可能改变可分配语义的历史类型，要求专项迁移决策，不能默认变更。

## 7. 验收要求

在隔离 PostgreSQL 真实空库及基线升级库验证，试用库只读保留。不得以 mock 或截图代替事实。
A. 从空库安装，两次标准 seed 结果稳定，无虚假仓/库存/业务单；管理员与审批人权限不等同；已有客户自定义配置不被覆盖。
B. 初始化真实最小仓，Designer 建库位，维护物料重量/体积与包装，真实收货上架及库存查询可闭环；无假定尺寸或重量。
C. 每个固定定义选择项与服务端合法集一致，直接 API 传错值拒绝；UI 不展示开发枚举；历史未知项可读、不可新用。
D. 两仓有同 code 库位及库区，按稳定身份修改正确对象；单仓用户不能搜索、计数、读写另一仓。货主隔离、空 scope、跨仓父引用、越权重放反例。
E. 真实2400库位及多页SKU，搜索末页目标、选择回显、导出全范围；快速切换仓库及会话不会串结果。
F. 新建自定义角色、权限替换移除旧权限、授予/撤销、最小权限、禁用角色、最后管理员保护、旧会话及委托不越权；审批人与申请人隔离仍生效。
G. 停用及重新启用分类/实体；有引用历史保持；禁止新引用不合法对象，合法历史业务收口不被阻断；物理参数非法值、冲突及并发变更反例。
H. 批量导入预览与实际一致，摘要变更拒绝，全批非法行回滚；重复提交及并发不重复创建。
I. 主数据更新前后库存余额、流水及已有命令事实不发生未授权变化；现有 Core、HTTP 契约、Designer、P0006.3 回归保持；测试记录绑定实际提交。
J. UI 全量相关页面与对话框截图及浏览器证据；无内部编号/原始 JSON/自由权限代码要求。报告明确未覆盖路径。

## 8. 实施门槛与交付

本设计已明确产品结构、复用与关键规则，但仍需技术负责人补齐：完整固定枚举/实际调用路径清册（尤其 location.kind、carrier_type、历史类型）、全部权限注册表及模板精确集合、共享主数据与作用域策略、伙伴归属、物理属性变更守卫及迁移冲突策略的源码证据。未解决前不得让 Pi 自行决定。P0006.3 原有验收状态保持；P0007 尚未批准实施。
正式工程任务应一次覆盖上述已冻结设计，指定基线、具体契约、文件范围、迁移、测试、文档及提交要求；Pi 不承担开放式产品研究。工程实施前由负责人确认启动范围。研究、设计、归档由 ChatGPT 直接提交，Pi 当前 STANDBY。
