# P0007 基础配置与实施体系 — 交接（工程实现）

- 分支：`p0006.3`；基线 `68a0cad`（业务源码仍为 P0006.3 试用候选）
- 任务书：`docs/product/P0007-foundation-implementation.md`（已批准）
- 配套设计：`docs/product/P0007-foundation-design.md`、`P0007-foundation-rules.md`
- 状态：**技术负责人最终验收通过，专项关闭（CLOSED，验收基线 `8acd33a`，见 §12）**；
  Foundation 代码进入只读；P0006.3 仍为 USER ACCEPTANCE PENDING，未合并 `main`，
  `factoryflow_trial` 未迁移

## 1. 实际交付能力

| 能力 | 实现 | 契约 |
|---|---|---|
| 统一定义目录（固定词汇 + 可维护分类） | `domain/definitions.py`、`services/definition_service.py`、迁移 `0044` | `CAP-CFG-001`（读）、`CAP-CFG-002`（写） |
| 主数据分页查询（11 类实体，含伙伴） | `capabilities/config_handlers.py::masterdata_read` | `CAP-CFG-003` |
| 配置影响预览（库位/库区/物料/容器类型） | `services/onboarding_rules.py` | `CAP-CFG-004` |
| 初始化模板与上线检查 | `services/onboarding_service.py` | `CAP-CFG-005`（读）、`CAP-CFG-006`（写） |
| 业务伙伴（供应商/客户/承运商 + 按货主关联） | `domain/partner.py`、`services/partner_service.py` | `CAP-CFG-007` |
| 批量导入预览/应用（物料/伙伴/单位/分类） | `onboarding_service.preview_import/apply_import` | `CAP-CFG-008`、`CAP-CFG-009` |
| 权限目录与岗位模板 | `identity/permissions.py`、`GET /v1/admin/permissions` | — |
| 角色替换式编辑、停用、最后管理员保护 | `identity.replace_role_permissions/set_role_active`、`PUT /v1/admin/roles/{code}`、`POST /v1/admin/roles/{code}/state` | — |
| 独立审批人可见待办 | `api/capability_api.py`（`_can_decide` + SQL 谓词） | 复用既有审批契约 |
| 主数据页面服务端分页 | `web/src/pages/masterdata/MasterDataPage.tsx` | 经 `CAP-CFG-003` |
| 前端配置工作台 | `标准定义`、`业务伙伴`、`初始化向导`（基础配置分组） | 上述契约 |
| 实施工具 | `tools/wms-ops/system_init.py`、`upgrade_check.py` | — |

## 2. 本批修复的既有缺陷（有据可查）

1. **库区/库位 `code` 单键定位**（`contracts.warehouse_structure_admin`）：跨仓同码时编辑/停用会取到任意一行。现按 `id` 或 `code + warehouse_id` 定位，缺仓库且多解时拒绝。
2. **结构列表全表读取**：`list` 无作用域过滤，单仓账号可枚举他仓结构。现在 SQL 内按作用域过滤。
3. **位置类型未统一校验**：`create_location_type/create_location` 接受任意 `kind`（如 `bin`），且不校验与 `LocationType.kind` 一致。现由 `domain.masterdata.LOCATION_KINDS` 单一权威校验，类型与库位冲突拒绝。
4. **角色编辑实为合并**：`POST /v1/admin/roles` 对已存在角色只增不减，无法收回权限。现 `PUT` 替换 + `expected_version`；停用角色立刻停止授权（`principal_permissions` 过滤 `AppRole.active`）。
5. **权限字符串无白名单**：任意字符串可写入角色。现由注册表 + 平台权限生成目录，未知权限拒绝；授予 `*.global`/`admin.identity` 需自身持有。
6. **最后管理员**：新增 `_guard_last_admin`，角色替换/停用不能导致没有可用平台管理员。
7. **独立审批人的待办不可见**：有 `approval.decide` 却看不到未决申请。现 `approval.read + approval.decide` 可看其完整覆盖范围内的待决申请（排除本人申请），条件在 SQL 内、计数/分页之前。
8. **移库单要求手输库位 id**：来源库位现由所选库存自动带出，目标库位改为服务端检索选择器；跨仓调拨的目标库位选择器不再被限制在当前仓。
9. **移库单空 id 变成 `null`**：拆分为“非空才发送”，`null` 不再作为库位引用。
10. **系统管理角色授予需手输角色代码**、**角色权限为自由文本域**：改为角色下拉与按业务领域分组的权限选择器。

## 3. 与设计的偏差（据实登记）

| 设计条目 | 实际 | 原因 |
|---|---|---|
| `CAP-CFG-007` 声明 `masterdata.read` + `masterdata.write` | 仅 `masterdata.write`；伙伴读取走 `CAP-CFG-003`（`entity=partner`） | 网关要求契约声明的**全部**权限都持有；把读权限并入写契约会让只读主体无法读取伙伴信息 |
| 伙伴 payload 字段 `owner_ids`/`owner_id` | `linked_owner_ids`/`linked_owner_id` | 网关把 `owner_ids` 保留为调用者自身数据范围，payload 不得声明范围 |
| 配置影响预览的“非空变更”可应用 | 预览给出 allowed/blockers/digest；**应用仍走既有服务入口**（`CAP-MD-012`/`CAP-DSN-003`），本批未新增统一“带 digest 的配置写入”契约 | 任务书 §3.4 要求复用既有服务与锁；新增写契约属于范围扩大，已按偏差登记，待审查决定 |
| 角色停用的“影响预览/确认” | 停用立即生效并在表格显示状态与版本；未做主体影响预览面板 | 时间与范围控制；设备/主体影响清单可用 `GET /v1/admin/principal/{code}` 逐主体查看 |
| 2400 库位分页验证 | 本批 E2E 用 240 个真实库位（Designer 应用）+ 主数据服务端分页与搜索；P0006.2 Designer E2E 单独覆盖 2400 库位分页 | 单场景耗时限制；2400 场景由既有 Designer 套件覆盖并在回归中执行通过 |
| 初始化向导“岗位授权”步骤 | 未提供向导内授权页；授权仍走系统管理 | 复用既有主体/角色界面，避免第二套授权入口 |
| 试用库迁移 | **未执行**：`factoryflow_trial` 保持原状（不重建、不迁移、不改数据） | 任务书 §6 与禁令要求 |

## 4. 验证（绑定本提交）

| 项 | 命令 | 结果 |
|---|---|---|
| 后端全量 | `FFWMS_TEST_DATABASE_URL=… pytest -q` | **全绿**（0 failed；含新增 `tests/test_p0007_foundation.py` 22 项） |
| 契约测试 | `pytest tests/contract -q` | **83 passed** |
| 契约注册与文档 | `make capabilities` | **111** 契约（102 + 9 `CAP-CFG-*`），全部通过 |
| 文档一致性 | `make docs-check` | PASS（C23/C25 已按 111 更新） |
| 前端 | `tsc -b --noEmit` / `eslint src e2e` / `vitest run` / `build` | PASS / PASS / **26 passed** / PASS |
| 浏览器：基础配置 | `playwright test e2e/p0007-foundation.spec.ts` | **2 passed**（标准定义/伙伴/初始化；240 库位分页搜索与库存选择） |
| 浏览器：既有回归 | `console*.spec.ts`（14）、`web-console.spec.ts`（10）、`designer.spec.ts`（10）、`ui-cleanliness.spec.ts`（1） | 全部 passed |
| 空库安装与升级 | `alembic upgrade head`（空库 → `0044`）；`test_p00051_migration_upgrade.py` | passed（空库迁移 + 0017 升级保账本一致） |
| 实施工具 | `tools/wms-ops/system_init.py`（幂等）、`upgrade_check.py`（只读报告） | 在隔离库实跑通过 |

证据与截图：`docs/evidence/p0007/foundation/`。

## 5. 未完成 / 已知边界

1. **配置写入未绑定影响摘要**：预览返回 `digest`，但既有写入口（`CAP-MD-012` 更新、Designer 应用）使用各自的校验与锁，未强制比对本预览摘要。若要“预览-写入强绑定”，需新增受控写契约，属审查决定。
2. **物理属性变更仅预览、未拦截旧入口**：`CAP-MD-012` 的 `update` 对库位 `capacity/max_weight` 仍走 `_apply_structure_update` 的既有校验；本批未把所有旧入口改为“先预览再写”。
3. **角色停用缺影响预览面板**；**初始化向导缺岗位授权步骤**（见 §3）。
4. **伙伴未接入单据**：`supplier_ref`/`customer_ref` 保持原样，单据绑定伙伴留给业务单据批次。
5. **产品分类仅用于标签/筛选**：固定库位限制的类别校验在影响预览中提示，未强制写入。
6. **未做 2400 库位的本批专项 E2E**（由 P0006.2 套件覆盖，见 §3）。
7. 系统管理页“授予角色”下拉为最小实现；主体/角色影响范围预览未做。
8. 试用环境未迁移：技术负责人审查后若需在试用库验证，须另行授权（`factoryflow_trial` 保持原状）。

## 6. 试用环境

`factoryflow_trial` 未重建、未迁移、未改数据；`bash tools/wms-ops/trial.sh status` 显示服务仍在运行。
本批新增的迁移 `0044` **未应用**到试用库（按禁令）；试用环境继续运行原版本。

## 7. 下一步

技术负责人独立审查 → 决定 §3/§5 中的偏差与边界 → 授权后再进入下一专项（业务单据与审批、经营情报等）。

## 8. 独立审查整改（五项）

审查基线 `4261df2`。本轮只修审查提出的五项，不扩大 P0007 范围。

### 8.1 §1 物理与行为配置变更闭环

新增 **`services/config_guard.py`** 作为唯一守卫，协议与 Designer 的“预览—摘要—锁内重算”一致：

1. `preview()`：按**现存事实**（库存、容器、未完成任务）评估，返回 blockers/warnings 与
   `digest(entity,id,changes,current)`；
2. `apply_change()`：按既有 `locks.acquire_scope_lock` 取完整影响范围（共享对象=按 id 升序锁全部现存
   仓库；库位/库区=本仓；物料=其库存所在仓库），**`session.expire_all()` 后重读、重新授权、重算摘要**；
   摘要变化 → `409`，版本冲突 → `409`，影响未知或有阻断 → `422`；
3. 写入经既有服务（`resource_service` / `masterdata_service`）完成，审计与写入同事务；
4. 摘要按**规范化数值**计算（`Decimal('800')` 与数据库回读的 `Decimal('800.0000')` 视为同一值），
   否则锁内重算必然自我冲突。

接入的写入口：

| 入口 | 处理 |
|---|---|
| `CAP-MD-012` 更新 | `kind/mixing/capacity/capacity_uom/max_weight` 等受保护字段必须携带 `impact_digest`，经守卫写入；仅改名不需预览 |
| `CAP-MD-013` 更新 | `unit_net_weight_kg/unit_volume_l/category` 经守卫（并新增这两个字段的可编辑能力） |
| `CAP-RES-008 set_physical` | 容量/承重/容积/存储模式必须携带 `impact_digest`，经守卫 |
| `CAP-CFG-008/009` 导入 | 更新行在**预览阶段**即执行同一评估（越权/非法即整批拒绝），应用时经 `assert_change_is_safe` |
| Designer `apply_plan` | 其自有摘要与锁不变；物理字段写入前调用同一 `evaluate_change`，不会“换扇门就放过” |

前端：主数据编辑先调 `CAP-CFG-004` 预览，有阻断则直接显示原因并停止保存，否则把 `impact_digest`
带入写请求。**没有第二套容量/库存算法**——守卫只调用既有评估与既有服务。

### 8.2 §2 库区活动任务检查

`_active_tasks()` 的库区分支已覆盖**两端**：`from_location_id`（离开该库区）与
`actual_to_location_id`（进入该库区）都视为对该库区的占用；仍只统计未完成任务（`posted/closed/cancelled`
不阻断）。测试覆盖：任务离开库区被发现、任务进入目标库区被发现、无关库区不受影响、已完成任务不产生
虚假阻断。

### 8.3 §3 初始化检查的数据范围

`check_warehouse()` 现在：空 owner scope **直接拒绝**（`SCOPE_VIOLATION`）；指定 `owner_id` 先做服务端
授权（不在范围 → 拒绝）；Owner 与 Product 计数都限定在授权货主集合内；仓库本身仍按授权仓库校验。
反例覆盖：单货主只看自己、越权 owner 被拒、空 scope 被拒、他仓被拒。

### 8.4 §4 角色管理并发安全

* 新增 `locks.acquire_admin_lock()`（`pg_advisory_xact_lock`，独立命名空间）：角色创建/替换/停用与
  “最后管理员”检查在同一把锁下串行；
* `replace_role_permissions` / `set_role_active` 改为 `SELECT … FOR UPDATE`，版本检查与写入同事务；
* `_guard_last_admin` 在锁内重读角色（含 `FOR UPDATE`），判断“提交后是否仍有可用管理员”；
* 停用角色仍在权限解析时被过滤，授权撤销下一次请求立即生效。

**真实 PostgreSQL 多会话测试**（`tests/test_p0007_review_concurrency.py`，两个独立 Session + 屏障同步）：

| 场景 | 结果 |
|---|---|
| A 两个管理员互相撤销 `admin.identity`（其余管理员角色在测试内临时挂起） | **1 committed / 1 refused（最后管理员保护），事后仍有可用管理员** |
| B 两个管理员以同一版本替换同一角色 | **1 committed / 1 `409 CONFLICT`**，版本只前进一次，权限为该赢家的集合 |
| C 停用与权限替换并发 | **1 committed / 1 `409`**；最终有效权限与角色状态一致（停用则解析为空） |

### 8.5 §5 伙伴错误信息泄露

`_assert_covers_links()` 的拒绝对**不再返回 `owner_ids` 或数量**，只有“该伙伴与其他货主共享”的事实；
`detach_owner` 对不存在的关联返回不带其他货主信息的 `NOT_FOUND`。合法全局管理员与完整覆盖范围的主体不受
影响。测试断言：错误消息不含他货主 id、`details` 不含 `owner_ids`/`owners`。

### 8.6 回归与证据（绑定本提交）

| 项 | 结果 |
|---|---|
| 后端全量 `pytest -q` | **0 failed**（含新增 `test_p0007_review_guards.py` 12 项、`test_p0007_review_concurrency.py` 3 项） |
| 契约 `pytest tests/contract` | 83 passed |
| `make capabilities` / `docs-check` | 111 契约 / PASS |
| 前端 tsc / eslint / vitest / build | PASS / PASS / 26 / PASS |
| 浏览器 P0007 | 2 passed（专库） |
| 既有控制台 15、P0006.1 10、Designer 10、界面痕迹 1 | 全部 passed（各用独立库） |
| 受影响既有测试的调整 | `test_p00053_resources`、`test_p00053_business_paths` 的 `set_physical` 调用改为“先预览再带摘要”，断言**增加**而非放宽 |

### 8.7 剩余偏差与风险

1. **Designer 与导入走 `assert_change_is_safe` 而非二次摘要绑定**：它们已各自持有 plan/batch 摘要与锁，
   守卫在其中只做同一评估；若要求“预演摘要”与 plan 摘要合二为一，需要新的契约语义，属设计决策。
2. **`hu_type` 的共享变更需要全局范围**（守卫），但控制台尚未为 HU 类型提供影响预览入口；
   目前只能通过后端能力带摘要写入。
3. **`CAP-MD-012` 的 `location_type.kind`/`allocatable` 未纳入保护字段**：它们改变的是类型可用性，
   目前仍走既有校验；是否需要同一协议待审查决定。
4. **跨进程/多节点并发**由数据库锁保证（advisory + row lock），未做多实例压测。
5. 试用库未迁移、未改数据；本批 `0044` 仍未应用到 `factoryflow_trial`。

## 9. 复审收口（第二轮整改）

基线 `2455b17`。本轮按 `P0007-foundation-implementation.md` §3.4 与 `foundation-rules.md` §1/§2/§3/§4 收口。

### 9.1 统一配置保护（§1）

| 项 | 实现 |
|---|---|
| 共享配置锁 | 新增 `locks.acquire_config_lock()`（`pg_advisory_xact_lock`，独立命名空间）；`config_guard.apply_change` **先**取管理锁，再按 **id 升序锁全部现存仓库**；`masterdata_service.create_warehouse` 取同一把锁 → 新仓库不会在检查中途出现 |
| 全局授权 | `product`/`hu_type`/`location_type` 的受保护变更要求 `scope.is_global`（不再以“物料库存所在仓库”代替影响范围） |
| 受保护字段 | location（capacity/capacity_uom/max_weight/max_volume_l/mixing/access/storage_mode/location_type_id/kind/allocatable_override）、zone（kind/mixing）、product（单位重量/体积/分类）、hu_type（mixing_policy/can_hold/物理属性/allowed_carrier_types/status）、location_type（kind/allocatable/status） |
| 真实版本 | 迁移 **`0045`** 为 zone/location/product/hu_type/location_type 增加 `version`；摘要绑定 `(entity, id, version, changes, current)`；无 version 列即报错，不再用常量 1 |
| 摘要一致 | `onboarding_service.preview_change` 直接委托 `config_guard.preview`，避免两份摘要算法；数值规范化后锁内重算不再自相矛盾 |
| 分类限制 | 物料分类变更若违反现存固定库位的分类限制 → **blocker**（原为 warning） |
| 活动任务 | 库区/库位影响覆盖 `from_location_id`、`actual_to_location_id`、`suggested_location_id`，仍排除已完成状态 |
| 入口 | `CAP-MD-012`（zone/location/location_type）、`CAP-MD-013`（product）、`CAP-RES-008 set_physical`、`CAP-HU-008 update` 全部经守卫并要求 `impact_digest`；导入在预览与应用两处执行同一评估；Designer 保留几何校验并调用同一评估 |
| 前端 | 主数据编辑（含 HU 类型、库位类型）先预览再写；HU 类型嵌套规则改由 `CAP-CFG-004` 预览后带摘要提交 |
| 导入 | 摘要绑定目标记录 `id` + 当前 `version` + 行计划；授权改用**数据库实际的 `owner_id`**（文件不能改归属）；`uom`/`category` 需 `config.manage` + 全局范围；整批在配置管理锁内重校验后全量应用或回滚 |

### 9.2 身份管理闭环（§2）

`acquire_admin_lock()` 统一施加于：角色创建、权限替换、启用/停用、**主体禁用/启用**、**角色授予/撤销**；
最后管理员检查覆盖“角色权限替换 / 角色停用 / 主体禁用 / 撤销承载 `admin.identity` 的角色”，判断依据是
**实际有效权限**（活动角色上的权限行），不是角色名或 `is_admin`。角色**启用**需通过
`assert_can_grant`（不能借停用再启用来绕过全局授权限制）；授予已停用角色被拒绝（`409`）。

### 9.3 数据范围（§3）

- 伙伴详情 `owner_count` 只统计调用者可见关联；
- `CAP-CFG-003`：`uom`/`location_type` 为无维度共享词汇；`site` 经授权仓库证明；`owner` 经授权货主；
  `carrier` 经其 owner 或所绑定容器所在仓库；**无 owner 的物料对受限调用者不可见**（不再当作全局共享）；
- 配置影响预览：若库位存有调用者范围外货主的库存，直接拒绝（`403`），不返回他人的占用量或任务号；
- 初始化检查的范围过滤保持并纳入测试。

### 9.4 未完成事项（据实，不声明为完成）

| 项 | 状态 |
|---|---|
| 初始化向导内的**岗位授权步骤** | **未实现**。向导仍只有模板、预览、应用与检查；授权走系统管理。检查项未包含“岗位/权限是否已配置” |
| 角色停用的**影响预览与确认** | **未实现**（后端有最后管理员拦截与版本检查；前端只有按钮与结果提示） |
| 2400 库位的**主数据**分页/搜索/选择回读/范围导出 | **未完成**：本轮浏览器场景使用 240 个真实库位（2400 仍由 Designer 套件覆盖，不构成本项证据） |
| 空库安装→配置→Designer→主数据→岗位授权→收货→上架→库存的**单一端到端场景** | **未完成**：各环节分别有真实浏览器证据（P0007-A/B、console A/G、web-console B），但没有本任务要求的单条串联脚本 |
| 两种真实岗位协作的浏览器证据 | **未完成**（P0006.1 D 场景有两种账号协作，本轮未新增） |
| 0043→0044 升级对账 | 由 `test_p00051_migration_upgrade.py` 覆盖（现断言 head `0045`），**未**单独做 0043→0044 的隔离库对账报告 |
| “共享配置变更 vs 首次入库”确定性交错 | 以“预览后占用变化被拒”（`test_f`）覆盖同一不变量；未做“入库事务与配置事务同时开始”的交错脚本 |
| Designer 写入路径 | 复用同一评估函数（`assert_change_is_safe`），**保留**其 plan digest；未新增第二份摘要，符合本轮要求 |

### 9.5 验证（绑定本提交）

| 项 | 结果 |
|---|---|
| 后端全量 `pytest -q` | **0 failed**（新增 `test_p0007_review_concurrency.py` 8 项：A/B/C/D/E 与 F/G/H 交错） |
| 契约 `pytest tests/contract` | 83 passed |
| `make capabilities` / `docs-check` | 111 契约 / PASS |
| 前端 tsc / eslint / vitest / build | PASS / PASS / 26 / PASS |
| 浏览器 | P0007-A/B 2 passed；console 8 + outbound/tasks/movements/strategy/reports 7；ui-cleanliness 1（同一批 16 passed） |
| 迁移 | 空库 → `0045`；0017 → head 保账本一致（`test_p00051_migration_upgrade.py`） |

### 9.6 风险

- 共享配置的“全部现存仓库”是在配置锁内取快照；多节点部署下锁由数据库保证，未做多实例压测。
- `location_type` 与 `hu_type` 的 `status` 变更进入受保护字段后，旧的“直接置状态”路径不再可用，需带摘要。
- 伙伴的货主选择仍是客户端过滤（受会话授权货主列表限制）；改为服务端搜索选择器列入后续整改。

## 10. 最终验收收口（第三轮）

基线 `dd42fe4`。本轮补齐复核提出的三项源码缺陷、四项配置体验与五项专项验收。

### 10.1 源码缺陷（§A）

| # | 问题 | 修复 | 证据 |
|---|---|---|---|
| A1 | `config_guard._write` 只分派部分字段，其余字段"成功返回但未写入" | 拆为五类实体的完整分派（location/zone/product/hu_type/location_type），**写入后逐字段回读比对**；不一致即 `ValidationError(configuration_write_not_applied)` | `tests/test_p0007_config_fields.py`（28 项，含显式清空、缺省不动、非法数值、回读、模拟丢字段） |
| A2 | `CAP-RES-008 set_physical` 的 `length_cm/width_cm/height_cm` 绕过预览与摘要 | 三个尺寸与 mode/容量/重量/体积一并进入 `config_guard.apply_change`；**删除写入后的第二次 `set_location_physical` 调用**（不再有第二写入者）；契约补 `expected_version` | 同上 `test_set_physical_dimensions_need_the_previewed_digest`、`..._takes_the_guarded_path_not_a_second_writer`、`..._with_a_stale_digest_is_refused` |
| A3 | 预览返回 `expected_version: 1` 常量 | `preview()` 统一从真实 `version` 列取值，覆盖 `onboarding_rules` 里四处置 1 的写法，并与摘要绑定值一致 | `test_preview_reports_the_real_version_the_digest_binds`（五实体）、`test_cfg_004_returns_the_version_it_expects_on_the_write` |

### 10.2 配置实施体验（§B）

| 项 | 实现 | 源码 |
|---|---|---|
| 向导岗位授权步骤 | 初始化向导新增「③ 岗位授权」，复用 `/v1/admin/principals`、`/v1/admin/roles`、`/v1/admin/principals/{code}/roles`（无第二套 IAM） | `web/src/pages/config/OnboardingPage.tsx` |
| 配置检查含岗位/权限 | 新增 `REQUIRED_POSTS`（收货/上架/配置/审批）与 `_staffing_checks`：按**活动主体 + 活动角色 + 权限行**判定，未完成授权即阻断，`ready` 为假 | `backend/src/factoryflow/services/onboarding_service.py` |
| 角色停用影响预览与确认 | 新增 `GET /v1/admin/roles/{code}/impact`（持有账号数、在用账号、权限数、是否承载 `admin.identity`、`blocked/reason`）；前端停用改为弹窗确认，保留最后管理员保护与版本检查 | `backend/src/factoryflow/api/capability_api.py`、`web/src/pages/admin/AdminPage.tsx`、`web/src/api/client.ts` |
| 伙伴货主服务端作用域过滤 | 新建伙伴的货主改为 `ObjectPicker`（`CAP-WEB-008` 服务端 SQL 作用域过滤 + 分页），已选货主以标签呈现；客户端列表不再是边界 | `web/src/pages/config/PartnersPage.tsx` |

### 10.3 专项验收（§C）

| 项 | 证据 | 结果 |
|---|---|---|
| C1 2400 库位主数据 | `web/e2e/p0007-acceptance.spec.ts` P0007-C1：Designer 生成 2400 库位 → 主数据分页（页 1/页 2 内容不同、计数 2400）→ 搜索末页编码命中 1 条 → 跨页选择 31 项 → 回读（当前页 30 项来自服务端，另一页 1 项明确标注不可读）→ 导出 2401 行（表头 + 2400）且不含另一仓库 | PASS |
| C2 端到端链路 | 同文件 P0007-C2/C3：空库 → 仓库/货主/单位 → 向导模板（只有库区、无库位）→ Designer（12 库位 + 月台）→ 主数据建物料（货主/单位经界面）→ 岗位授权 → 收货员登录建单/下发/到货/收货 → 仓管员登录建上架任务/确认执行/过账 → 库存查询 | PASS |
| C3 两岗位协作 | 收货员 `recv-*`、仓管员 `stor-*` 两个真实账号（各自独立角色与作用域），截图 `screenshots/c3-clerk-receipt.png`、`c3-operator-putaway.png`、`c3-stock-query.png` | PASS |
| C4 0043→0044 升级对账 | `tools/wms-ops/upgrade_reconcile.py`：独立库写入 0043 事实（仓库/库位/货主/物料/identity/库存/流水）→ 升级 → 逐行指纹比对；报告 `upgrade-0043-0044.json`、`upgrade-0043-0045.json` | PASS（facts identical，0044 新表为空、0045 五个 version 列默认 1 且非空） |
| C5 配置变更 vs 首次入库交错 | `tests/test_p0007_review_concurrency.py` `test_i`（入库等配置锁）、`test_j`（配置改等入库并重新校验后拒绝）、`test_k`（空库同锁序） | PASS |

### 10.4 回归（绑定本提交）

| 项 | 结果 |
|---|---|
| 后端全量 `pytest` | **1789 passed / 0 failed** |
| 契约套件 `tests/contract` | 83 passed |
| `make capabilities` / `docs-check` | 111 契约 / PASS |
| 前端 tsc / eslint / vitest / build | PASS / PASS / 26 / PASS |
| 浏览器 P0007 验收 | `p0007-acceptance.spec.ts` 2 passed |
| 浏览器 P0007 基础 | `p0007-foundation.spec.ts` 2 passed |
| 控制台与痕迹套件 | console + outbound + tasks + movements + strategy + reports + ui-cleanliness **15 passed**（与验收 2 项同批共 17） |
| P0006.1 / P0006.2 | 各自干净库 10 passed / 10 passed |

### 10.5 本轮新增/变更的对外契约

- `CAP-CFG-004` 输出新增 `expected_version`（必填），并与摘要中的版本一致；
- `CAP-CFG-004` 输入 `entity` 枚举增加 `location_type`；
- `CAP-RES-008` 输入新增 `expected_version`；
- `CAP-MD-013` 输入新增 `expected_version`；
- 新增管理端点 `GET /v1/admin/roles/{code}/impact`（`openapi_snapshot.json` 已同步）。

### 10.6 仍未完成（据实）

| 项 | 状态 |
|---|---|
| 多实例（多进程）并发压测 | **未做**；锁协议在多连接下已验证，未在多于一个应用实例下压测 |
| 角色停用影响预览的浏览器断言 | 后端有专项测试；浏览器仅人工验证弹窗链路，未加入自动化断言（`p0007-acceptance` 未覆盖系统管理页停用流程） |
| 装箱/封箱 ↔ 预占归属 | 仍为待业务决策项（P0006.3 §登记），本轮未改动 |
| `factoryflow_trial` 升级 | 按禁令未迁移（仍 `0043`） |

## 11. 最终复审定点整改（第四轮）

基线 `4bb466a`。只改本任务指定的三处：跨页选择回读、受限范围导出证明、交错证据强度。

### 11.1 跨页选择回读改为按数据库主键由服务端回答

| 项 | 改动 | 位置 |
|---|---|---|
| 选择身份 | 表格 `rowKey` 改为稳定主键 `row.id`（不再用 `code`/SKU 之类的标签做键） | `web/src/pages/masterdata/MasterDataPage.tsx` |
| 服务端按 id 回读 | `CAP-CFG-003` 新增 `action=by_ids`：`ids`（≤500）→ 同一 `_apply_scope` SQL 过滤 + 逐行可见性判定 → 返回调用者顺序的 `rows` 与不可读的 `missing` | `backend/src/factoryflow/capabilities/config_handlers.py`、`contracts.py` |
| 授权 | 重新执行原有作用域规则（仓库/货主/站点/载具/无主物料），**未新增导出或回读专用权限** | `_assert_row_visible` + `_row_visible` |
| 不可读记录 | 明确列出编号与数量（抽屉内「N 项不可读」+ 编号），不静默忽略、不用缓存冒充 | 同上 + 前端抽屉 |
| 物料身份 | 物料以 `sku` 为业务标识、主键为 `id`：回读按主键，`describe` 仍按 `sku`；测试覆盖二者 | `tests/test_p0007_config_fields.py` |
| 只读账号可浏览 | 主数据页不再对没有 `masterdata.write` 的账号整页拒绝：按 `masterdata.read` 浏览与导出，隐藏新建/编辑/状态动作并标注「只读」 | `web/src/pages/masterdata/MasterDataPage.tsx` |

验收（P0007-C1）：第一页选 30 项、第二页选 1 项 → 「查看已选 31 项」→ 抽屉显示
「已从系统重新读取 31 项，全部可读」，31 行代码互不相同、全部属于本仓库、最后一行即第二页所选，
不再出现「30 项不可读」。

### 11.2 受限范围导出用真实受限账号证明

新增 P0007-C1B：

1. 两个仓库各由 Designer 生成 12 个库位，库区代码分别是 `SCZ<suffix>A` 与 `SCZ<suffix>B`，
   共用前缀 `SCZ<suffix>`；库内共 24 条匹配。
2. 管理员导出：25 行（表头 + 24），同时包含 `A` 与 `B`——证明两条数据确实存在且前缀相同。
3. 新建仅授予 `masterdata.read` + `stock.read`、作用域只含 A 仓的账号，登录后同一搜索前缀：
   界面计数 12，导出 13 行，包含 `SCZ<suffix>A`、**不含** `SCZ<suffix>B`。
4. 仍然复用 `CAP-CFG-003` 的服务端 SQL 作用域，没有新增导出权限体系。

### 11.3 交错证据：用 PostgreSQL 锁状态证明"确实在等锁"

保留 `test_i` / `test_j` / `test_k` 的业务不变量，改为可证明的交错：

| 机制 | 实现 |
|---|---|
| 线程已启动 | `threading.Event` 在进入任务前 set，主线程 `assert wait(timeout=10)`；不再用 `sleep` 当作"应该已启动" |
| 确实在等锁 | `pg_locks` 查询：同一 advisory key 上存在 `granted=false` 的等待者，且持有者是目标事务的 `pg_backend_pid()`；查询前 `rollback()` 取新快照 |
| 顺序一（配置先提交） | `test_i`：配置事务持锁 → 证明入库后端在 `(0x5253, warehouse_id)` 上排队 → 提交后入库完成并看到新配置；先前的预览随后被拒 |
| 顺序二（入库先提交） | `test_j`：入库事务持共享锁 → 证明配置改的后端在同一个 key 上排队 → 入库提交后配置改重算并拒绝（50kg > 40kg），版本未变 |
| 另一把锁 | `test_j2`：建仓与共享配置变更在 `(0x4346, 0)` 上同样被观察到排队 |
| 超时 | 只作挂起保护（15s 轮询上限），成功判据是 `pg_locks` 里出现等待者，不是"等到某时刻" |
| 生产锁协议 | 未改动（`services/locks.py` 一行未改） |

负向自检：查询写错时该断言会报 `never waited for an advisory lock`，说明它是活的判据而不是恒真。

### 11.4 回归（绑定本提交）

| 项 | 结果 |
|---|---|
| 后端全量 | **1794 passed / 0 failed** |
| 契约套件 | 83 passed |
| `make ci` | exit 0（lint + docs-check + capabilities + contract + check） |
| 前端 tsc / eslint / vitest / build | PASS / PASS / **26** / PASS |
| 浏览器 P0007 验收 | **3 passed**（C1 31 项回读、C1B 受限导出、C2/C3 链路） |
| 浏览器 P0007 基础 + 控制台 + 痕迹 | **17 passed**（同批） |
| P0006.1 / P0006.2 | 各自干净库 10 passed / 10 passed |

### 11.5 契约变更

- `CAP-CFG-003`：`action` 增加 `by_ids`，新增输入 `ids`（≤500），输出增加 `requested`/`missing`；
  manifest 与 `docs/help/capabilities/cap-cfg-003-masterdata-query.md` 已同步，能力总数仍 111。

### 11.6 仍未完成（据实，未扩大范围）

| 项 | 状态 |
|---|---|
| 多实例（多进程）并发压测 | **未做**（锁协议在多连接下有 `pg_locks` 证据，未在多应用实例下压测） |
| 角色停用确认的浏览器自动断言 | **未做**（后端有专项测试；弹窗为人工验证） |
| A1–A3 / B1–B4 / C2–C4 | 按指示未重做，保持第三轮实现与结论 |

## 12. 技术负责人最终验收通过（专项关闭）

| 项 | 记录 |
|---|---|
| 结论 | **技术验收通过，P0007 Foundation 专项关闭（CLOSED）** |
| 验收基线 | `8acd33afca323f619419fed24b3a807f4395e83f`（分支 `p0006.3`，未合并 `main`） |
| 验收范围 | `docs/product/P0007-foundation-implementation.md`、`docs/product/P0007-foundation-rules.md` 定义的统一配置保护、身份与数据范围闭环、配置实施体验（向导岗位授权步骤、检查含岗位/权限项、角色停用影响预览与确认、伙伴货主服务端选择）、五项专项验收（2400 库位主数据、空库到库存可查的端到端链路、两岗位协作、0043→0044 升级对账、配置变更与首次入库的确定性交错） |
| 关闭后约定 | **不再修改 Foundation 功能代码**；代码进入只读，后续如发现缺陷需另行下达任务 |
| 环境约定 | 不合并 `main`；不迁移 `factoryflow_trial`（仍 `0043`） |
| 登记位置 | `docs/status.md`（当前阶段与专项条目）与本文件 §12 |

### 12.1 保留的非阻断事项（不影响关闭结论）

1. **多实例（多进程）并发压测未做**：锁协议已有多连接下的 `pg_locks` 等待证据（`test_i` / `test_j` /
   `test_j2`、`test_h`），未在多于一个应用实例下压测。
2. **角色停用确认的浏览器自动断言未做**：后端有最后管理员保护与版本检查的专项测试，
   `/v1/admin/roles/{code}/impact` 已实现，前端确认弹窗为人工验证，未纳入自动化断言。

两项均为非阻断记录，本轮不新增实现；除本 §12 与 `docs/status.md` 外未改动任何代码与测试。

### 12.2 与 P0006.3 的关系

P0006.3 的产品试用与用户验收状态**保持不变**：尚未完成的业务决策项（装箱/封箱 ↔ 预占归属、
客户退货收货浏览器证据等）与其 `USER ACCEPTANCE PENDING` 状态不因本次登记而改变；
P0006.4 / P0006.5 继续冻结。
