# P0007 基础配置专项规则与实施约束

状态：DRAFT。补充 P0007-foundation-design.md §8；发生细节冲突时以本文件提出的更具体规则为准，均须正式实施批准。基线 9da8570d76e72b8de4b9fc4757475eb48b922247。以下源码证据为静态检查，不是运行复现。P0006.3 仍待产品验收；不合并 main。

## 1. 类型目录及业务行为

### 1.1 已核实的定义及调用点
| 定义 | 权威来源/调用点 | 处理 |
|---|---|---|
| zone.kind | domain/masterdata.py ZONE_KINDS、NON_PROMISABLE_ZONE_KINDS；masterdata_service.create_zone；transfer_service._in_transit_location | 8 个现有值，bulk/pickface/packing/staging/in_transit/overflow/line_side/returns；移除 seed 重复常量，UI 从目录取值 |
| location.kind | domain/masterdata.py LOCATION_TYPES；standard_seed.LOCATION_TYPES；masterdata_service.create_location；designer_service.apply_plan | 当前可证实的兼容集合 shelf/rack/floor/dock/staging/line_side/in_transit/quarantine/scrap/bulk/pickface；不把 UI 示例 bin 当成合法值；历史其他值须逐项报告，不静默改写 |
| 收货位置 | inbound_service.py 67、432–454 | dock/staging；现有空 kind 绕过判断的兼容分支不能成为新建默认；新配置明确非空 |
| 出货暂存 | outbound_service.py 220–240、1953–1968 | dock/staging；关联库区不得 promisable；已用于出库的暂存位须符合绑定规则，不把收货 dock 当作普通储存 |
| 在途 | transfer_service.py 432–451；Zone.assert_override_allowed | 区域 in_transit 且真实活动库位；禁止承诺、禁止与普通暂存混用 |
| 可分配 | masterdata_service.location_is_allocatable；task_service.suggest_placement/_validate_placement；resource_service.legal_candidates；outbound_service._pinned_candidate | 当前解析为位置 override→LocationType→Zone→kind；新配置不得让类型或 override 覆盖不可承诺在途/出库暂存硬约束。先核实实际分配全路径，再在同一服务落实不可承诺硬门槛；保留其他已批准受控 override 语义 |
| location.mixing/access | masterdata_service.py 38–39；resource_service.set_location_physical | mixed/single_sku/single_batch；ground/step/forklift |
| storage_mode | resource_service.py 44、688–714 | fixed/random/mixed；fixed 必须有明确物料或分类限制 |
| category | resource_service.py 523–538、696–714 | 不只是展示字段，参与固定库位选择；更新分类必须检查相关库存和作业影响 |
| carrier_type | equipment_service.py 288–296、333–350 | 自定义业务分类，实际被 HU allowed_carrier_types 使用；新增分类不自动加入允许列表，不改变物理参数。当前空列表代表无该类限制，不能改成禁止所有 |
| HuType.can_hold | equipment_service.py 49–95；hu_service | NULL 保留历史内置规则，[] 禁止嵌套；新建明确选择规则，不能把历史 NULL 批量改为 [] |
| HU mixing_policy | equipment_service.create_hu_type；domain/hu.py | SINGLE_IDENTITY/SINGLE_PRODUCT/MIXED_PRODUCT，保留现有约束 |
| quality_status | domain/masterdata.py QUALITY_STATUSES | AVAILABLE/QUARANTINE/BLOCKED/SCRAPPED；只读定义 |

LocationType 是企业配置记录，不是额外的固定行为码。界面新增库位优先选择有效 LocationType，服务端验证其 kind 与新建库位实际 kind 一致；Designer 保留 rack/floor 等真实生成方式，未选类型时走同一合法集合。现有业务上 dock、staging 等固定 kind 不能改名或重新解释。允许历史记录继续查看；历史未识别类型不得直接用于新配置。固定类型兼容集合需要在真实升级库检查，未发现的值不自动认定合法。
系统目录应测试：所有种子、创建/更新/Designer/导入及业务选择器接受集合一致；所有写入口调用同一验证；类型冲突、未知值、inactive 类型、跨仓引用拒绝；在途不能因类型 allocatable=True 或 location override=True 成为可承诺库存。

## 2. 权限清册及岗位模板

### 2.1 基线权限
已检查 capabilities/contracts.py 直接 permissions 声明及 4183–4218、4317–4435 动态产品契约注册：36 个不同业务权限。
carrier.write;
count.approve, count.execute, count.post, count.read, count.review, count.write;
designer.read, designer.write;
hu.write;
inbound.decide, inbound.decide.over_receipt, inbound.read, inbound.receive, inbound.write;
masterdata.write;
outbound.allocate, outbound.cancel, outbound.read, outbound.reserve, outbound.ship, outbound.write;
return.quality, return.read, return.receive, return.scrap, return.supplier, return.write;
stock.read, stock.reconcile, stock.reconcile.apply;
task.compensate, task.execute, task.post, task.read, task.write.
另有 admin.identity、approval.decide、*.global，合计39个基线已见权限，与 bootstrap_admin._role_permissions 逻辑一致。*.global 是数据范围授权，不授予业务动作；is_admin 字段不代替权限。正式构建时从实际 admitted registry 和明确管理权限生成目录并以集合等价测试校验，不维护第二份手写运行白名单。

### 2.2 本批拟增加权限（固定、非用户自定义）
masterdata.read：主数据只读列表及选择器。
config.manage：安装级共享配置维护及模板管理；不授予仓储库存操作或身份管理。
approval.read：有范围的待审批业务访问，仅适用于审批授权主体；不授予批准权限。
hu.type.manage：HU 类型维护；carrier.type.manage：载具类型共享分类维护。
现有 CAP-HU-008 使用 hu.write，且 CAP-HU-009 使用 carrier.write；本批为共享 HU 类型管理和载具分类管理增加明确额外权限，不能因新权限将现有业务执行权扩大。现有只读查询入口改用明确只读契约，旧契约仍保留严格原权限；不向只读账号暴露原写入口。老角色升级只登记新权限及预览建议，不自动给已有账号广泛新权限；经过显式配置启用新角色模板。

### 2.3 初始岗位模板精确建议集合
以下为从空安装创建的角色模板，不直接授予任何既有用户。M=masterdata.read，S=stock.read，T=task.read；除平台管理员的显式全局范围外一律要求明确数据范围。读取通用对象不得要求库存写权限。模板是角色可组合的最小起点，岗位上没有列出的动作须另授。
| role code | 具体权限集合 |
|---|---|
| platform-admin | admin.identity, *.global, M；不默认拥有业务写或审批权限 |
| configuration-manager | config.manage, M, masterdata.write, hu.type.manage, carrier.type.manage, hu.write；共享配置变更另要求完整影响范围/明确全局授权，默认不含 *.global |
| masterdata-manager | M, masterdata.write, S；物料、包装、单位等写入按 §3；共享项仍需 config.manage |
| warehouse-designer | M, designer.read, designer.write, masterdata.write, S；仓库范围限制，不能维护全局定义 |
| inbound-clerk | M, inbound.read, inbound.write, inbound.receive, T |
| outbound-planner | M, S, outbound.read, outbound.write, outbound.allocate, outbound.reserve, T, task.write |
| warehouse-operator | M, T, task.execute, S；task.post 单独授予；不得默认执行库存补偿 |
| shipping-clerk | M, S, T, outbound.read, outbound.ship, hu.write；HU 写只限授权范围且不能配置全局 HU 类型 |
| inventory-controller | M, S, count.read, count.write, count.review, T；实盘 count.execute、调整 count.post 与审批 count.approve 单独授予 |
| quality-controller | M, S, inbound.read, return.read, return.quality；高风险质量转换仍需独立批准 |
| independent-approver | approval.read, approval.decide, M；具体批准命令仍遵守对应业务契约、职责分离与真实对象范围 |
| warehouse-supervisor | M, S, T, inbound.read, outbound.read, count.read, return.read, task.write；高风险业务动作单独授予 |
| auditor | M, S, T, inbound.read, outbound.read, count.read, return.read；只能读取有权业务事实 |

这里新增 configuration-manager，相对初稿为13类模板。不同角色可组合但不自动扩大范围；审批权不允许以代理主体自批；平台管理员不可因身份管理权自动拥有仓储审批权。模板需通过实际 API 业务动作与页面导航测试，不以权限名称数量作验收。stock.read 对 CAP-WEB-008/009 及 overview 组合权限的现有依赖不得通过给所有人全量业务读来绕过；主数据页面、看板、报表按真实权限独立显示。

### 2.4 审批可见性的已核实阻断
api/capability_api.py 650–722、790–846：列表/详情现按参与者或 admin.identity 判定可见，decide 另按 approval.decide 和真实集合范围。这意味着独立审批人可能有批准权却看不到未决定的申请。不能把 admin.identity 授给审批人解决。
本批修正为：申请人/既有参与者保留原可见规则；有 approval.read 与 approval.decide 的主体可见其覆盖全部 warehouse_ids/owner_ids 且职责分离成立的待决申请；历史决定按参与者规则，审计查看权限以后专门设计。过滤须在计数、分页前，范围集合必须全部覆盖，不能仅用兼容单 warehouse_id/owner_id。列表、详情、待办与 decide 使用一致真实主体约束。新增审批人不能看到自己无权审批的其他主体申请或因筛选推知其存在。保留既有强制审批原语，不在本批建设业务流程审批引擎。

## 3. 主数据共享及范围策略

FactoryFlow 当前为单部署管理域，不增加多租户模型。共享只意味着企业内部定义共享，不意味着每个人都有写权限。
| 实体 | 读取归属 | 写入归属 |
|---|---|---|
| 固定定义、单位、LocationType、HuType、载具分类、分类/原因 | 按业务需要允许授权只读，返回必要属性，不附带跨范围业务使用量 | config.manage 与相应业务权限；影响全系统的行为配置须显式全局范围 |
| 站点、仓库 | 站点由授权仓库关联可见；仓库按授权集合 | 新站点/仓库由全局配置管理员建立并明确授予范围；已有结构维护按范围与设计权限 |
| Zone、Location、Rack、Stack、Station | 从所属仓库证明，不能泄漏他货主实际占用 | 授权仓库及必要管理权限；改变共享物理约束须全影响范围权威，不接受部分货主视图作为总占用 |
| Owner | 仅授权货主或全局 | 建立货主由全局管理员；修改受授权及业务约束 |
| Product、Lot、Serial、PackagingSpec | 通过 product.owner_id 等关联证明货主；兼容旧 owner 缺失记录须显式核对，不能因 null 自动全局可读 | 授权货主 + 对应权限，保持基本单位/货主身份不可改 |
| Carrier | 有 owner 按货主；有绑定 HU 时同时证明仓库及货主；无绑定且无货主的共享物理器具仅全局管理或经明确资源登记授权 | 真实归属和全部受影响 HU 证明；不能通过删除 owner 扩权 |
| Partner（新增） | 按货主关联可见 | 同货主及主数据写权限，企业级管理者需明确全局授权 |

伙伴设计定稿建议：partner(id,code,name,active,version) 企业范围唯一 code；partner_role(partner_id,role) 固定 SUPPLIER/CUSTOMER/CARRIER；partner_owner(partner_id,owner_id) 非空授权关联，可多货主共用同一伙伴；无 owner 关联不开放给普通业务账号。普通用户维护自己有权的伙伴关联；修改共享名称、停用整个伙伴须覆盖全部关联货主或全局授权。单货主停用合作关系不得影响其他货主。该模型只用于仓储交接及后续单据引用，不引入财务、采购、销售、CRM；现有 supplier_ref/customer_ref 原样保留，不猜测外部编码的对应关系。owner 本身仍是库存权属，不用 partner 替换。
站点/仓库、货主、产品等不得通过客户端筛选替代服务端范围。主数据旧 list/写入路径与新契约共用同一作用域验证；旧全表查询、单 code 歧义路径需定点修复，测试涉及两个仓库同 code、两个货主、非法空 scope、跨仓父关联及无权历史引用。

## 4. 物理属性配置变更保护

已核实 resource_service.set_location_physical（110–177）校验正值、storage_mode、mixing、access、类型存在和容量单位，但该函数自身未计算既有库存/任务的全影响；Designer apply_plan 有锁内预览摘要及调用该服务；contracts._apply_structure_update 可直接赋值 zone.kind/mixing 等。不能仅依赖 Designer 的界面校验。
统一规则：配置写入口调用明确的服务端变更校验，不绕过已批准原语。对纯名称说明修改不做全仓库存扫描；对行为字段按影响对象分析。

| 变更 | 必须检查 | 拒绝条件/处理 |
|---|---|---|
| 库位承重/容积/尺寸/容量单位 | 当前全物理占用、嵌套 HU、在途和未完成入库/移库承诺 | 现存或已承诺超过新限制；需要限制而真实重量未知；跨单位无法精确换算 |
| 库位混放、存储模式、分类/物料限制 | 实际库存身份、全部待入位置任务及合法来源 | 新规则不允许现存或已承诺库存；fixed 未明确分配 |
| zone.kind、LocationType、allocatable | 影响库位、预占、暂存绑定、在途、活动任务 | 会将不可分配硬区域开放、使既有活跃任务无法合法收口或未明确迁移 |
| Product 单位重量/体积、分类 | 当前在库及所有 HU、位置限制、堆叠承重、活动放置计划、固定库位限制 | 预计变更使物理限制不满足或关键事实未知；不得修改既有历史过账事实 |
| HuType 混装、嵌套、允许载具及物理属性 | 已使用该类型的所有 HU、父子关系、载具及位置 | 新规则使已装载 HU 或活动任务不合法；历史 NULL 与 [] 语义不能变 |
| 停用 | 活动任务、未关闭单据、在手库存、有效引用 | 阻断新的使用；若停用会妨碍现有安全收口则先处理业务，禁止简单级联停用 |

空载且无活跃引用可直接按类型校验修改；非空变更先生成真实影响预览，写入时在已有仓库锁规则下锁内刷新、授权重判、计算并比较版本/摘要；涉及多仓按固定仓库顺序取锁，共享对象与物理使用并发需互斥，不能只锁配置记录而放任库存并发改变。可证明全局影响的主体才能确认；受限主体不返回他货主实际占用数量。优先复用 resource_service.evaluate、location_occupancy、hu_physical、stack 及现有 Designer 变更检查，不另造容量算法。若实际资源已因测量更正存在超限，应作为受控异常处理，不通过伪造容量或删除历史解围；本批拒绝直接制造新的超限，后续异常专项定义真实更正处置。
数值使用有限 Decimal，拒绝 NaN/Infinity/负值，受限尺寸/容量必须正值；null 表示未知或未设限制，按字段含义区分，更新缺字段与显式清空分离；不得把空值改为0。所有变更审计前后值、actor、范围、版本及原因，与业务提交同事务。

## 5. 升级与初始化

升级先只读检查：从实际数据库取所有 distinct 类型及分类、历史未知值、关联角色及权限、禁用父子关系、无权属对象、已有库存占用、活动任务；检查结果绑定数据库及 migration head，不修改数据。处理：
- 已识别合法代码原样保留；只补缺省定义，不覆盖名称或策略。
- 对旧分类原文值先做确定性同值映射，长度/冲突不得截断；历史自由文本保留可读，新增引用必须合法目录。分类参与限制时不自动重命名。
- 对未知固定类型及安全语义冲突列为阻断，给出实体、引用、影响及候选修复；禁止自动把 unknown/bin/picking 映射为 bulk/pickface。
- 既有 NULL can_hold 保持旧矩阵语义；旧载具分类按实际代码登记；unknown carrier_type 不猜测承重和兼容关系。
- 旧试用角色保留，正式最小模板单独建立；人工确认新授权后才切换，不自动缩权造成系统无法管理。生产不得沿用全权限审批人 bootstrap。
- 迁移只新增配置表、必要索引、版本字段及明确允许的数据补种；不重写库存余额、ledger、历史 identity、任务或已批准事实。真实升级前备份，隔离恢复验证。
- 首次安装和重复运行验证只补缺项；模板预览及应用复用 Designer 的版本与 digest 原则；不创建虚假客户数据。
- 发生无法无损处理的历史冲突，由技术负责人形成定点处理方案；影响真实业务时提交用户决定，Pi 不自行选择映射。

## 6. 当前技术设计边界与后续证据

本次已确定权限基线及拟新增权限、岗位模板、共享与范围、伙伴模型、物理变更规则及历史迁移原则。源码证据见 §1–5（路径前缀 backend/src/factoryflow/），补充原专项 §8。仍未运行实际数据库扫描或端到端验证，现有全部实体状态字典及各条旧写入口覆盖需要在实施前进行有限的精确清册核对；不得把未验证历史数据描述为已修复。新增伙伴、权限及物理配置约束均为拟设计，不宣称当前实现。
第一批对标尚有开源新增实现对照与其余产品领域细查，不宣称全部完成。本文件可作为下一步基础配置工程任务的设计输入，尚非工程启动命令。工程任务需明确现有基线、所有修改范围、接口 Schema、验收及隔离环境；经用户确认后由 Pi 执行。当前不修改代码，不启动 Pi，不改变 P0006.3/P0007 状态。
