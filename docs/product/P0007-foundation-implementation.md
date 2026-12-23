# P0007 基础配置与实施体系——工程任务书

状态：APPROVED / 待 Pi 执行。项目负责人已在对话中明确批准基础配置专项实施及逐领域推进方式（2026-12-12）。基线 9118b4feca624177177ae90956fedf1b39170e35（业务源码仍为 P0006.3 试用候选 8fc925b）。配套设计 P0007-foundation-design.md、P0007-foundation-rules.md；本任务书细化执行边界，不能扩大总体 P0007 范围。本批次已获得负责人批准；收到正式下达指令后执行。不要求 Pi 重新研究其他 WMS。

## 1. 交付目标和边界
交付从空库到真实仓库可运营的配置工作台：统一定义、岗位角色、主数据、伙伴、初始化、数据选择和配置检查；修复该范围内已发现的授权及类型不一致问题。保留现有仓储 Core、Designer、可信能力、审批、事务与历史。不开发生产需求、经营情报、业务流程审批、PDA、Copilot runtime、企业连接器；不全面重审 Core；不合并 main，不使用试用库做测试。P0006.3 不自动验收。
产品研究第一批仍有未完成的其他领域；本批采用逐领域证据充分后实施的方式，与 P0007 原先整批对标后实施顺序存在调整，已获负责人明确批准。P0006.3 已知包装、盘点安排等非本批问题保持登记，后续业务管理批次处理，不以本任务验收替代它们。

## 2. 代码及复用范围
后端 domain/masterdata.py、domain/models.py、domain/hu.py、identity/__init__.py、services/{masterdata_service,standard_seed,equipment_service,resource_service,designer_service,query_service,locks}.py、capabilities/{contracts,client}.py、api/capability_api.py 及必要授权/审计模块。新配置服务及实体放现有 domain/services 内，避免通用框架。前端 pages/masterdata、pages/admin、components/console/ObjectPicker、api、app/navigation 和必要初始化/配置页面；复用现有 UI、Designer、Excel 预览和 useSubmission。工具 tools/wms-ops 增加正式初始化及只读升级检查；现有试用脚本功能保留。迁移从 0043 向前增量，禁止修改历史迁移。新增测试、契约快照、产品帮助及交付证据。超出上述范围的业务服务只允许为同一类型验证、配置影响锁及数据安全接线做最小改动，并记录逐入口依据。
实施不引入新 WMS、IAM、工作流、规则引擎或额外数据库。复用来源沿用既有记录。

## 3. 契约及实现约束

### 3.1 读写分离
在现有注册表添加独立产品契约，建议使用 CAP-CFG-001..006（启动前核对无冲突，编号只用于工程，不显示于业务 UI）。全部使用现有 Capability Gateway、输入输出 JSON Schema、准入、审计及 command_ref，不直接从前端写数据库。
- CAP-CFG-001 定义查询，READ，masterdata.read；action=list_groups/list_items/describe，group、code、search、active、offset、limit 按 action 必填/禁止字段组合校验。返回定义来源、业务标签、可编辑性、状态、版本；列表返回 rows,total,offset,limit。
- CAP-CFG-002 可编辑定义写入，WRITE，config.manage；action=create/update/disable/enable，group,code；create 需 name，update/disable/enable 需 expected_version；共享全局项另要求真实 global scope。固定组及系统码禁止改行为。
- CAP-CFG-003 主数据分页与详情，READ，masterdata.read；entity 为已支持主数据实体及 partner；list 支持 search、warehouse_id、owner_id、parent_id、active、offset、limit，describe 用稳定 id 或完整业务键；rows,total,offset,limit，详情返回有权 row。固定组权限和字段可见性遵守 rules §3。默认30、最大100、稳定排序；历史关联回读同样授权。
- CAP-CFG-004 配置影响预览，READ，按目标实体写权限及范围验证；entity/id、action、changes 为明确 per-entity schema；返回 allowed、warnings、blockers、digest、expected_version、可披露影响摘要；不落业务写入。使用实际配置和占用快照。不得用一个任意 JSON 对象绕过字段白名单。
- CAP-CFG-005 初始化模板预览及检查，READ，masterdata.read 加实施范围验证；action=list_templates/preview/check；template_code/version、真实 site/owner/warehouse 引用及明确定义的候选区域。返回 objects/diff/conflicts/checks/digest；不自动生成假物理资源。
- CAP-CFG-006 初始化模板应用，WRITE，config.manage + masterdata.write，必须明确全局或覆盖完整作用域的合法授权；同一 preview inputs、expected_digest、command_ref，锁内重算，失败原子回滚，重复不新增。
Partner 写入另用独立产品契约 CAP-CFG-007（WRITE，masterdata.write）：create/update/enable/disable/attach_owner/detach_owner；id/code/name/roles/owner_ids/expected_version 按动作严格限定；不能普通用户通过 attach_owner 获得未授权归属。伙伴全局代码唯一，角色固定 SUPPLIER/CUSTOMER/CARRIER，owner 关联非空，删除最后关联拒绝，停用关系采用 active 状态保留历史。代码、历史伙伴引用不可改写。
CAP-CFG-008 主数据批量导入预览（READ，masterdata.write）和 CAP-CFG-009 应用（WRITE，masterdata.write）独立契约，使用现有文件解析/Excel 限制、规范化行输入和摘要确认；仅 product/partner/uom/category，category/uom 另要求 config.manage 及全局；所有行权限通过才允许整个批次。返回每行错误及新增/更新计数；应用绑定同一摘要、版本、command_ref。
上述新权限、schema、编号属于拟实现设计；不要把它们当已存在契约。新增契约独立计数，不修改 Core 75 分母。输出契约以真实字段为准并生成 snapshot；拒绝额外字段，不能统一接受任意 payload。
旧 CAP-MD-012/013、HU/Carrier、UOM、包装维护仍沿用既有公开业务语义；旧读路径也必须授权，写路径采用同一校验。旧 structure code 接口只在唯一且有权且明确实体的情况下兼容；zone/location 若缺仓库范围导致多解必须拒绝，不随意选一行。UI 一律稳定 id。涉及非空行为配置的旧入口同样执行预览确认和版本/摘要绑定；保留安全合法空载配置兼容，不保留可绕过限制的旧参数。修改契约须更新公开文档和相关调用者，不隐式降权。
HTTP 错误沿用 api/errors.py：未认证401、缺动作403、对象不存在或范围外404、版本/业务冲突409，schema 校验和业务校验采用现有400/422分类。不能为了本任务改变全局错误语义。

### 3.2 角色管理
复用 /v1/admin/roles 及主体管理 API，补充显式角色更新接口（建议 PUT /v1/admin/roles/{code}），name、完整 permissions、expected_version，替换而非合并；新增角色冲突明确409，既有 bootstrap 内部 create_role 合并用途独立保留。停用角色需要持久化状态、版本及有效权限解析过滤；最后有效管理员保护覆盖用户禁用、角色撤销、角色停用和权限替换。管理写须当前真实 admin.identity；修改全局授予/影响范围不能由受限主体扩大自身权限。全部权限由实际准入注册表及明确管理权限生成，含 rules §2 新权限。逐角色模板按 rules §2.3，批准后以该表为规范，不自动授予旧用户。权限验证在服务端，既有会话下一请求读取当前授权。密码重置、委托、角色授予、权限替换同一审计纪律，不记录密钥。
独立审批人列表及详情按 rules §2.4，待决状态、完整仓库/货主集合、真实负责人与委托分离；必须证明全部集合覆盖。数据库过滤后计数/分页，不能只用旧单仓/单货主列；保持申请人历史可见性，不增加任意审批历史查询权。审批决定仍走原强制审批接口。

### 3.3 定义和历史类型
rules §1 作为已核实初始集合，实施前运行只读实际数据库扫描并核对当前源码定义、调用及测试使用值。这里允许 Pi 做有限的工程事实采集，禁止自行设计新语义。对未经证实类型、无法安全映射的历史值或与设计有实质冲突的行为，报告技术负责人；不得自选替代类型。正常可兼容值直接保留，不将扫描变成另一个开放式研究任务。
UI 固定枚举使用服务端目录；自定义分类、原因按组管理，历史原因码保留。首批原因目录作为定义管理能力，不全面重写后续业务操作。产品分类参与固定库位限制，不能当纯标签随意改写。carrier_type 可维护分类但允许清单语义保持，HuType.can_hold 的 NULL/[] 分别保持原语义。库位与库区语义区分。全部类型写入口共用服务端合法性检查。
在途/出库暂存硬不可承诺性必须沿实际分配入口验证，而非只调整显示；已批准的其他区域 override 不扩大本批修改。若真实历史用法冲突，停止该变更并报告。

### 3.4 物理影响和锁
复用 services/locks.py 的 RESERVATION_LOCK_NS，业务 writer shared、全范围修改 exclusive（acquire_scope_lock）；不得新造不互斥命名空间。对于全局共享物料/HuType/LocationType 变更，不能只锁当前已发现有库存的仓库：可能有新的仓库或第一次使用。此批安全实现采用显式全局授权、锁住所有现存仓库（id 升序），再刷新全影响事实；仓库建立与共享行为配置变更共用事务级管理序列化锁，防仓库集合幻读；新仓库初始化不持有该锁之外的反序仓库锁。配置写先管理锁再确定仓库集合，再按现有锁协议，禁止持 shared 后升 exclusive；业务写不得以相反顺序进入管理锁。纯仓库局部配置不增加全局锁，按完整范围取锁。核查真实占用写入入口都与该协议互斥，对缺失锁的直接相关路径定点接线；不扩大全 Core 重构。
锁内重新加载对象及占用/活跃任务，授权重判，重新计算 digest、版本、影响；同一事务修改及审计。不能证明完整占用和承诺影响就拒绝，不得用受限视图替代物理总量。对于非空或有活跃引用且无法复用现有确定性计算覆盖的行为配置，本批采用保守拒绝并显示需要先完成相关作业，不允许猜测安全值；该限制记录为产品已知边界，不用虚构通过的测试掩盖。已知占用800kg→改500kg必须拒绝；实际能证明安全的非空变更可应用。拒绝后库存、配置、任务及审计成功记录不变。
所有历史配置冲突通过只读检查列出，不自动改账本。测试必须确定性交错：业务写先持锁/配置写等待后刷新拒绝；配置先提交/业务重新验证新限制；新仓库创建与全局共享配置串行。所有会改变分类/物理约束的接口同守卫。

## 4. 前端及实施体验
一级“基础配置”保留主数据、仓库设计、标准定义及初始化入口；系统管理继续管理身份、角色、会话和委托。导航及按钮以实际权限显示，只读用户可以查看不可写，后端独立授权。按业务名称显示可选项、关联对象、合法操作及错误原因。复用现有组件，不另建同功能页面；避免原始 ID、英文内部枚举、JSON、权限文本域及原始能力编号。
初始化向导依次完成站点货主、仓库及区域模板、Designer 真实库位、主数据导入、岗位授权、配置检查。三个模板按 design §6，用户确认真实编码及区域用途，不自动创建虚假业务数据。检查返回阻断/警告/未知/不适用/通过。岗位未配置不得伪称仓库已就绪。物料、伙伴、包装、HU、载具、分类等现有页面按设计补齐生命周期及真实字段。
主数据搜索、翻页、已选项回读使用 CFG-003 或兼容 CAP-WEB-008 扩展（保持原 stock.read 调用者、为只需主数据的新角色使用 masterdata.read 路径），不要给独立审批人和配置用户无关库存权限。不同权限集合实际可登录、可进入业务页面；Dashboard 不具备 overview 组合权限时显示有权工作入口，不显示伪零值，不重做经营看板。

## 5. 实施步骤（单一工程任务，不另设编号）
1. 同步远端，核实基线、只读检查历史数据与固定词汇，列出影响入口；隔离 DB，必要时报告真实业务冲突。
2. 实现统一定义、权限角色及审批可见性；补齐作用域、选择器、主数据行为验证及变更锁。
3. 完成主数据、伙伴、批量导入、模板与初始化检查，以及所有相应真实 Web 交互。
4. 运行专项、直接回归、阶段全量及真实浏览器验收；修复本任务内阻断；交付文档和证据。
Pi 可以自行选择代码组织细节，不得替代本任务的业务规则。未完成不是可以跳到下一批的理由；超时仅故障保护。

## 6. 验收矩阵
完整执行 design §7 A–J，并增加以下明确反例：
- 同仓码/跨仓同码、不同货主、空 scope、全局管理与业务权分离、旧入口和重放越权、权限撤销后旧会话、错误类型/禁止区域及未知物理事实。直接 HTTP 与 Web 均需证据。
- 独立审批人有待审批入口、可处理合法请求、拒绝其他范围及自批；不得获得 admin.identity 或通用业务写。
- 800kg 现存改500kg拒绝；合法空载及可证明安全的非空配置修改；配置/入库并发、共享变更/仓库创建并发；摘要过期、无权全影响、NaN/Infinity、无单位/不精确单位拒绝。
- 真实2400库位，搜索、分页、跨页选择、已选项回读、全筛选导出及异步乱序；真实物料重量/体积、包装、HU 类型及伙伴维护；旧数据可读。
- 迁移0043→新 head 与空库安装分别测试，真实业务库存/流水/历史 identity 前后 digest 一致；正式角色模板重复 seed 不覆盖既有配置；试用库原状。
- 从空库真实操作初始化、Designer、主数据、授权、收货、上架、库存查看。至少实际完整走一次两种角色协作，而不是只用全权限管理员。
- 实际契约、注册表、OpenAPI、生成的前端类型同步，102 基线产品/业务契约行为无未经批准破坏；Core75 固定分母。
- 相关专项、原有身份/审批/授权、主数据、物理资源、Designer、库存/收发货相关回归；阶段全量 make ci、tsc/eslint/Vitest/build、P0006.1/2/3 现有 E2E 在隔离库按实际环境运行。不得删除/跳过原失败测试或降低断言。测试计数按最终 SHA 报告，不混合不同提交。

## 7. 文档、提交、交接
实施报告必须持久化：docs/handoffs/P0007-foundation.md；docs/status.md 更新实际批次状态（不自动 P0006.3 PASS）；docs/evidence/p0007/foundation/README.md 及测试/截图/迁移检查证据；docs/help/ 中基础配置和初始化产品操作说明（不含内部开发痕迹）；现有契约 manifest、OpenAPI、权限与复用记录按仓库惯例更新。真实客户数据、账号凭证及未脱敏现场资料不提交。重要决策由技术负责人登记 docs/decisions.md，Pi 不擅自批准。
提交前检查仅任务相关改动，commit message P0007: ...；推送当前 p0006.3 分支，不合并 main，不改公开性。报告实际 SHA、本地远端状态、变更列表、验证命令、结果、剩余阻断及与设计偏差。技术负责人独立验收后才关闭；完成后 STANDBY。

### 已批准的批量导入接续（技术验收后复审）

0071 配置有双契约但控制台没有调用点。复用 Designer 的工作簿边界与 openpyxl，
初始化向导按数据集和受权货主导入单表 Excel。解析只供预览，规范行和目标现状绑定原摘要，
落实角色范围、单位、分类、布尔值及物理属性检查。按原提交协议整批执行，保留真实执行者，
过期、非法或越权拒绝全部。测试含跨次编辑、无效行和网页预览至落库。
