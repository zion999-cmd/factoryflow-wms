# P0007 基础配置与实施体系 — 交接（工程实现）

- 分支：`p0006.3`；基线 `68a0cad`（业务源码仍为 P0006.3 试用候选）
- 任务书：`docs/product/P0007-foundation-implementation.md`（已批准）
- 配套设计：`docs/product/P0007-foundation-design.md`、`P0007-foundation-rules.md`
- 状态：**工程实现完成，等待技术负责人独立审查**；P0006.3 仍为 USER ACCEPTANCE PENDING，未合并 `main`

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
