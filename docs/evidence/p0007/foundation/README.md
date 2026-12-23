# P0007 基础配置与实施体系 — 验证证据

- 分支 `p0006.3`；本目录记录**本提交**实际跑出的证据（截图、Playwright 报告、失败追踪）。
- 不并入 P0006.x 的证据目录：设计说明见 `docs/product/P0007-foundation-design.md`，
  工程报告见 `docs/handoffs/P0007-foundation.md`。

## 1. 浏览器场景（真实后端 + PostgreSQL）

| 场景 | 文件 | 结果 | 断言要点 |
|---|---|---|---|
| 标准定义、业务伙伴、初始化向导 | `web/e2e/p0007-foundation.spec.ts`（P0007-A） | **PASS** | 固定词汇只读（含"由系统发布，只读"提示）；新增物料分类并停用（`definition_item.active=f`）；新建伙伴并写入 `partner_owner`；模板预览→应用后库区增加而**库位数量不变**（模板不造物理资源）；上线检查表按真实事实判定 |
| 240 库位分页、搜索与选择 | 同上（P0007-B） | **PASS** | Designer 应用后 `location` ≥ 240；主数据页显示"共 N 条（已按筛选条件统计）"；搜索末页代码可直接命中；移库单以库存身份（含库位）选择来源、以选择器选目标，创建后 `transfer_order` 存在 |

截图：`screenshots/a1-definitions.png`、`a2-partners.png`、`a3-onboarding.png`、
`b1-masterdata-paging.png`、`b2-picker-selection.png`。

复现：

```bash
bash web/e2e/prepare-db.sh
cd web && FFWMS_EVIDENCE=p0007/foundation npx playwright test e2e/p0007-foundation.spec.ts
```

## 2. 后端与契约

| 项 | 命令 | 结果 |
|---|---|---|
| 基础配置专项 | `pytest tests/test_p0007_foundation.py -q` | **22 passed**（定义/权限/角色/作用域/伙伴/模板/影响预览/导入/校验） |
| 后端全量 | `pytest -q`（`FFWMS_TEST_DATABASE_URL=…factoryflow_test`） | **0 failed** |
| 契约 | `pytest tests/contract -q` | **83 passed** |
| 契约注册 + 帮助文档 | `make capabilities` | **111** 契约（新增 9 项 `CAP-CFG-*`）全部通过 |
| 文档检查 | `make docs-check` | PASS（C23 契约数、C25 就绪度分母已更新为 111） |
| 空库安装 | `alembic upgrade head` 于空库 | 到 `0044`（`test_p00051_migration_upgrade.py` 覆盖） |
| 0017 → head 升级 | 同上 | 库存/流水/身份 digest 前后一致 |
| 实施工具 | `tools/wms-ops/system_init.py`（幂等两次）、`upgrade_check.py`（只读） | 通过（隔离库 `factoryflow_p0007`） |

## 3. 既有能力回归（同一提交）

| 套件 | 结果 |
|---|---|
| `console.spec.ts`（A/B/C/D/H/H2/I/M） | 8 passed |
| `console-outbound.spec.ts`（E）、`console-tasks.spec.ts`（J）、`console-movements.spec.ts`（F/G）、`console-strategy.spec.ts`（K）、`console-reports.spec.ts`（L） | 6 passed |
| `web-console.spec.ts`（P0006.1，A–J） | 10 passed |
| `designer.spec.ts`（P0006.2，A–J，含 2400 库位分页） | 10 passed |
| `ui-cleanliness.spec.ts`（产品界面无开发痕迹） | 1 passed |

前端：`tsc -b --noEmit`、`eslint src e2e`、`vitest run`（26）、`npm run build` 全部通过。

## 3.1 独立审查整改的证据（第二轮）

| 项 | 证据 |
|---|---|
| 配置变更守卫 | `backend/tests/test_p0007_review_guards.py`：无摘要拒绝、过期摘要 409、有阻断仍拒绝、安全变更通过并经审计、`set_physical` 与导入不能绕过、产品重量越限拒绝、库区改为暂存被拒 |
| 库区任务两端覆盖 | 同文件：离开库区被发现、进入目标库区被发现、无关库区不受影响、已完成任务不阻断 |
| 检查数据范围 | 同文件：单货主只见自己、越权 owner 拒绝、空 scope 拒绝、他仓拒绝 |
| 伙伴泄露 | 同文件：拒绝消息不含他货主 id，`details` 不含 owner 列表 |
| 角色并发（真实 PostgreSQL 多会话） | `backend/tests/test_p0007_review_concurrency.py`：A 互撤→1 成功 1 拒绝且仍有管理员；B 同版本编辑→1 成功 1 `409`；C 停用 vs 替换→1 成功 1 `409`，最终有效权限一致 |
| 既有 `set_physical` 调用 | `test_p00053_resources.py`、`test_p00053_business_paths.py` 改为“先预览、后带摘要”，断言增加 |

## 3.2 复审收口（第二轮）证据

| 项 | 证据 |
|---|---|
| 共享配置锁与全局授权 | `test_h_warehouse_creation_waits_for_the_configuration_lock`（两个连接：建仓必须等待配置锁）；`test_p0007_review_guards` 中非全局 scope 改物料被拒 |
| 真实版本与摘要 | `test_f_preview_then_stock_change_is_refused`（预览后库存变化→409）；`test_g_import_preview_then_target_change_is_refused`（目标记录变化→409） |
| 身份闭环 | `test_d_principal_disable_and_role_revoke_race_keeps_one_administrator`；`test_e_disabling_the_last_administrator_is_refused` |
| 范围与不泄露 | `test_p0007_review_guards`：单货主检查、越权 owner 拒绝、空 scope 拒绝、他仓拒绝、伙伴拒绝对不含 owner 信息 |
| 迁移 | 空库安装到 `0045`；0017→head 对账（`test_p00051_migration_upgrade.py`） |

## 4. 未覆盖路径（据实）

- 配置影响预览的 `digest` 已绑定 `CAP-MD-012` / `CAP-MD-013` / `CAP-RES-008`；Designer 与导入复用同一评估
  但不新增第二份摘要（见 Handoff §8.7）。
- `hu_type` 与控制台的影响预览入口已接入（主数据 HU 类型页与嵌套规则表单）。
- 初始化向导的岗位授权步骤、角色停用的影响预览、2400 库位主数据 E2E、单条端到端串联脚本尚未完成（见 Handoff §9.4）。
- 角色停用的主体影响预览、初始化向导内的岗位授权步骤未实现。
- 2400 库位在本批以 240 库位场景验证，2400 由 P0006.2 套件覆盖。
- 试用库 `factoryflow_trial` 未迁移、未改数据。

## 5. 最终验收证据（第三轮）

| 项 | 文件 | 说明 |
|---|---|---|
| 2400 库位分页与跨页选择 | `screenshots/c1-masterdata-paging.png` | 搜索 `ACCZ<suffix>` 得 2400 条、每页 30 条、跨页选 31 项、回读当前页 30 项 |
| 授权范围导出 | `screenshots/c1-masterdata-export.png` | 导出 2401 行（表头 + 2400），不含另一仓库的库位 |
| 向导应用与岗位授权 | `screenshots/c2-onboarding-applied.png`、`screenshots/c2-post-authorisation.png` | 模板只建库区；③ 岗位授权步骤 + ④ 检查列出岗位状态 |
| 两个岗位协作 | `screenshots/c3-clerk-receipt.png`、`screenshots/c3-operator-putaway.png`、`screenshots/c3-stock-query.png` | 收货员建单/到货/收货 → 仓管员建上架任务/确认/过账 → 库存查询 |
| 0043→0044 / →head 升级对账 | `upgrade-0043-0044.json`、`upgrade-0043-0045.json` | 业务事实指纹前后一致；0044 新表为空；0045 五个 `version` 列 `NOT NULL DEFAULT 1` |

复现命令：

```bash
bash web/e2e/prepare-db.sh
cd web && FFWMS_EVIDENCE=p0007/foundation \
  npx playwright test e2e/p0007-acceptance.spec.ts

cd backend && PYTHONPATH=src .venv/bin/python ../tools/wms-ops/upgrade_reconcile.py \
  --target 0044 --report ../docs/evidence/p0007/foundation/upgrade-0043-0044.json
```

第二轮记录的未完成项在本轮的去向：

| 第二轮未完成项 | 本轮状态 |
|---|---|
| 初始化向导岗位授权步骤 | **已实现**（向导 ③ + 检查项） |
| 角色停用影响预览与确认 | **已实现**（`GET /v1/admin/roles/{code}/impact` + 前端确认弹窗） |
| 2400 库位主数据分页/搜索/跨页选择/回读/范围导出 | **已完成**（P0007-C1） |
| 空库到库存可查的单条端到端链路 | **已完成**（P0007-C2/C3） |
| 两种岗位浏览器协作 | **已完成**（收货员 + 仓管员） |
| 0043→0044 专项对账 | **已完成**（`upgrade-0043-*.json`） |
| 配置变更 vs 首次入库交错 | **已完成**（`test_i`/`test_j`/`test_k`） |

## 6. 第四轮整改证据（跨页回读 / 受限导出 / 锁等待）

| 项 | 证据 |
|---|---|
| 跨页选择 31 项全部由服务端回读 | `P0007-C1`：抽屉显示「已从系统重新读取 31 项，全部可读」，31 行代码唯一、末行为第二页所选；截图 `screenshots/c1-masterdata-paging.png` |
| 受限账号导出（同前缀两仓库） | `P0007-C1B`：管理员 24 行（含 A、B）；受限账号 12 行（仅 A）；截图 `screenshots/c1b-scoped-export.png` |
| 按主键回读的后端规则 | `tests/test_p0007_config_fields.py`：跨页 4 条按序回读、越权/不存在 id 进入 `missing`、物料按 `sku` 身份回读、空 `ids` 被拒 |
| 锁等待的可证明交错 | `tests/test_p0007_review_concurrency.py`：`test_i`（配置先提交）、`test_j`（入库先提交）、`test_j2`（配置锁）——均以 `pg_locks` 的 `granted=false` 行 + 持有者 PID 为判据 |

复现：

```bash
cd backend && FFWMS_TEST_DATABASE_URL=.../factoryflow_test \
  .venv/bin/python -m pytest tests/test_p0007_review_concurrency.py tests/test_p0007_config_fields.py -q
bash web/e2e/prepare-db.sh && cd web && FFWMS_EVIDENCE=p0007/foundation \
  npx playwright test e2e/p0007-acceptance.spec.ts
```

## 511841c 验收后复核

初始化向导原无批量导入入口。red1 实测预览漏判两条非法行、分类并发改名未阻止过期写。
red2 四项失败另含不同文本编码沿用相同预览和工作簿入口缺失。
复用原双契约、影响预览、锁及审计，保护原编码、用途和实际货主。共享 Designer 下载与编码工具，
无新增依赖。在 ff-astra-final 独立 imports1 库，make lint capabilities 后在 backend 运行
`.venv/bin/pytest -x -vv --tb=short tests/test_p0007_master_import.py tests/test_p0007_foundation.py tests/test_p0007_review_guards.py tests/test_p0007_review_concurrency.py`，50 passed，10.52 秒，退出 0。
make web-check web-build 退出 0。iwui1 下载文件在浏览器临时路径无扩展名导致测试读取失败，
改按二进制打开真实文件，iwui2 运行 p0007-foundation.spec.ts 的实施岗下载场景，
1 passed，9.9 秒，退出 0。对账覆盖预览无写入、文本编码、货主、净重、布尔值和重复拒绝。
