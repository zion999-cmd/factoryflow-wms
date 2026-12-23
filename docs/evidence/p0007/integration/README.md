# P0007 标准化集成验证

## 1.0 规范化入口

2026-12-23 从 f005dd2 接续。仓库根调用 `backend/.venv/bin/python -m factoryflow.adapters.standard.catalog`
生成 [Schema 与模板](../../../contracts/integration/1.0)。独立环境 backend 下
`.venv/bin/pytest -vv --tb=short tests/test_p0007_standard_mapping.py`，22 passed，退出 0。
两套输入的行号、物料、单位、时间及小数串归一后逐字段相等。含重复行、编码缺失、错目标、
字段冲突、时区、精度、未知字段和协议漂移拒绝。首轮重复引用同对象的明细被首行解析消耗，
已按行隔离再验。这里只验证翻译层，未据此认定完成消息接收、业务执行或实机联调。

## 0069 数据及业务验证

独立 PostgreSQL 16.16，Python 3.12.12。以 a47bb79 为父提交的本次服务端变更，
各批使用独立测试库。以下命令在 backend 执行，均退出 0，重叠批次不相加。

- `.venv/bin/pytest -vv --tb=short tests/test_p0007_integration.py tests/test_p0007_standard_mapping.py tests/test_p00051_capability_matrix.py tests/test_p00051_migration_upgrade.py -k "IGW or integration or standard_mapping or migration_upgrade or registry_equals"`
  44 passed。早期发现重复 preview/publish 动作分支，改为动作内互斥输入。撤权后隐藏契约返回 404，
  路由停用后新命令受阻，原命令重放及查询均拒绝。真实双请求并发仅一个建单，强制反馈失败整笔回滚。
- 增加模板读取、服务范围过滤及预警来源后，`.venv/bin/pytest -vv --tb=short tests/test_p0007_integration.py tests/test_p0007_alerts.py tests/test_p00051_command_and_races.py tests/test_p00051_http_contract.py tests/test_p00051_capability_http_matrix.py`
  33 passed，1 warning。跨版本排队、补齐、修订、取消，未签收多次投递事件号稳定。生产结果已签收仍能发现
  错记出账，修正后人工复核解除。供应原单补齐后重试，计划 6 实收 4，同一同步不新增事件。实存 20，
  外部 19、有差异，申报更正后解除，在途零，流水不变。设备到位观察未完成现场任务。
  根目录 `make capabilities docs-check` 180 契约，C1–C27 通过。发现早期命名与旧 ADAPTER 能力冲突，改用 IGW。
- 浏览器连续库 factoryflow_e2e_ret67 端口 55467，只读核验 0068、无其他业务写入，
  `psql -XAt -v ON_ERROR_STOP=1` 运行 [reconcile.sql](reconcile.sql)，`.venv/bin/alembic upgrade 0069`，
  同样导出用 cmp 逐表比较，120 张旧表全部一致。75 行在手合计 290，预占 13，流水 123。
  再按原 bootstrap_admin 更新测试岗位，通过数据库认证 HTTP 接续原已下达工单 WORKZ5GMQR，
  PROD-003 核实齐套，PROD-004 预占及同命令重放。版本 2→3，物料 23 在手 10 保持，
  占用 0→7→7，流水均为 3，重放标志首次 false、重复 true。全程不接触试用库。
  以上 HTTP 专项使用 TestClient，另行验证真实网络及浏览器。

## 集成中心和通用对端（接续 2007476）

- Node 22.22，`make web-check web-build` 退出 0，TypeScript、ESLint、27 个文件 66 个 Vitest 通过。
  首次 ESLint 提示 structuredClone 不在项目全局列表，改为复制被修改的路径。Vite 仍有主包偏大警告。
  加入对端场景后另跑 web-check，退出 0。
- 复用已升级 0069 的独立连续库，端口 18167，web 目录
  `node_modules/.bin/playwright test e2e/p0007-integration.spec.ts e2e/p0007-alerts.spec.ts --reporter=list`，
  Chromium 4 passed，退出 0。首次断言同时命中差异摘要和历史，拆成精确的投递 2 次、差异字段和复查结果。
  见[实施岗预览](integration-preview.png)和[生产岗复查](integration-verified.png)。
- 真实服务凭证、不同人员登录、独立 [HTTP 对端](../../../../tools/integration-peer/README.md)进程。
  伙伴格式工单 00078、行 0001、7 件。故意不消费提交响应，重启取原命令，重放不重建。
  两次投递只收一份事件，丢失签收响应后重试。对端错记出账 1 件，改回 0，人工复查通过，仍只有一张草稿、零库存流水。
  规范格式供应通知第二版先到，待首版生效后修订至 6 件，预约后带托实收 4，快照一致，设备到位反馈不改变任务及 1 条流水。
  停用服务账号后新登录 HTTP 401。仅为通用对端业务模拟。
- backend 执行 `.venv/bin/pytest -vv --tb=short tests/test_p0007_integration.py::test_disconnected_peer_recovers_after_gateway_starts`
  1 passed，退出 0。独占回环端口尚未监听时连接失败并保留本地命令，同一端口启动真实 Uvicorn，
  健康检查通过后送达，核对队列清空、原命令号和唯一工单，结束所属进程。

## 期间对账报表

以 831eb22 为父提交，四类消息使用原标准报表服务。backend 下
`.venv/bin/pytest -vv --tb=short tests/test_p0007_integration.py::test_confirmation_is_not_a_business_reconciliation tests/test_p0007_metrics.py`
10 passed，退出 0。已签收错记仍为 0，复查更正后为 1，旧摘要下钻 409，外部单号检索回到原消息。
`make capabilities docs-check web-check web-build` 184 契约、66 项前端单测、构建通过，退出 0。
连续库运行 `node_modules/.bin/playwright test e2e/p0007-integration.spec.ts e2e/p0007-metrics.spec.ts`
2 通过 1 失败，报表主题标签同时命中外框与输入框，改按唯一组合框定位。重跑
`node_modules/.bin/playwright test e2e/p0007-integration.spec.ts -g 实施岗`，1 passed，退出 0，
复查完成后标准报表明细显示比对一致，点击回到同一货主和来源的实际消息。

### 在途对账与路由影响（2026-12-23，3475b7b 后，0070）

- 新增 test_p0007_exchange_transit，在途区普通库位承接真实调拨，旧实现把 10 件分成仓内 10、
  在途 0，1 failed 退出 1。统一库存健康分桶并在单条 SQL 对账后，发出在途 10、到达 4 后在途 6，
  重查原时点在途 10。初次组合 19 passed、2 failed，提取 SQL 时消耗查询也误用了模板占位符。
  修正后单独重跑库存历史、在途及 test_s11_manifest_matches_help_docs 共 8 passed 退出 0。
- 3475b7b 的 make ci 快照发现帮助文档编号缩写造成不一致。逐项点明 CAP-RPT-017、018、019、021
  完整编号与权限后原断言通过，未改原测试。
- backend 内 `.venv/bin/pytest -vv --tb=short` 新建两独立库，分别执行
  `tests/test_p0007_transfer_remainder.py tests/test_p0007_stock_history.py tests/test_p0007_exchange_transit.py tests/test_domain_foundation.py::test_s11_manifest_matches_help_docs`
  14 passed 和 `tests/test_p0007_integration.py tests/test_p0007_standard_mapping.py tests/test_p0007_exchange_transit.py`
  32 passed，均退出 0。两套均覆盖在途。对端签收、对账差异分别使停用旧预览返回 409，重查明确待核反馈数。
  `make web-check web-build` 退出 0，67 Vitest 通过，保留体积提示。
- web 下 `node_modules/.bin/playwright test e2e/p0007-integration.spec.ts --reporter=list`，
  累计 0070 库 Chromium 2 passed，退出 0。服务主体停用后再次拉取返回预期 401。

### 规范业务字典（2026-12-23，4c7dbff 后同提交）

- 根目录 `backend/.venv/bin/python -m factoryflow.adapters.standard.catalog` 生成。make docs-check lint 通过。
  backend 中 `.venv/bin/pytest -vv --tb=short tests/test_p0007_profiles.py tests/test_p0007_standard_mapping.py`，
  首次 59 passed，补反馈日期、行引用及序列反例后 61 passed，退出 0。无数据库写入。
- 覆盖 22 个独立对象、现行四类通道、发布文件逐项一致性、真实 CLI 子进程正反例。
  采购行前导零保留，重复键拒绝并不回显输入。分别验证未知字段、错时区、退货来源、实到上限、
  批次日期、数量精度、同一序列重复、自嵌套与冲销自引用。22 类全部拒绝进入现行四通道。

## 跨来源生产需求（0071，D0029）

### 基线复现

9b891833a615545013702ba49ca498f13389dfb2，0070，macOS、Python 3.12、PostgreSQL 16，
独立实例 ff-ret67 回环 55467。所有测试库为本次新库。下列后端库名前缀 factoryflow_test_ret67_。
drred 执行 `.venv/bin/pytest -x -vv -s --tb=short tests/test_p0007_demand_authority.py`。
在该版本使用双来源用例的 channel、pair 和 projection，分别对两个账号发布空映射，
每条生产消息经 IGW-001、IGW-004 建草稿，对所有产生的单据走 PROD-002 下达、
PROD-004 预占，前后均查 RPT-004。原断言希望生产需求为 2，实测 4，1 failed，退出 1。
以下是实测的独立账号，均经登录并仅授交换权。业务由同范围岗位办理。

| 发送方 | 路由 | 消息号 | 外部引用 | 业务版 | 内部工单 | 计划及实际预占 |
|---|---|---|---|---|---|---|
| ERP-2b91ea95 | 1 | ERP-1 | ERP-008 | 1 | INT-1-1 | 2 EA |
| MES-225396ce | 2 | MES-1 | MES-008 | 1 | INT-2-2 | 2 EA |

两条均来自本例已知的 PLAN-0008 计划，关联号仅用于追踪。期初 10，客户情景另需 8。
旧版下达后生产未占需求 4、缺口 2，预占后未占需求 0、可用 6、已占 4、缺口仍 2。
integration_execution 按路由和外部引用找前版，integration_business 按路由与消息生成单号。
material_coverage 已按工单行扣除实耗或占用，无需修改算法。整改在实际建单前按受控配置判定权威。

### 业务与故障验证

[专项用例](../../../../backend/tests/test_p0007_demand_authority.py)使用元数据、实收和上架、受控配置、
真实 PostgreSQL 和服务登录。关键结果如下。

- 参照先到，明确拒绝并发回原因。主报下达 2，试算未占需求 2、可用 10、缺口 0。
  预占后未占需求 0、可用 8、已占 2、缺口 0，重复测算不改库存。重复提交仍返回原消息状态。
- 同号、同量、同物料和相同关联号，实施确认统一号分别为 08 与 8，两单生效、合计 4。
  主报也可以是第二个来源。入站后新增生产路由会改变执行判定，未核实的消息等待，登记后可接续。
- 主报第二版先到会等待，第一版后原消息重试，调整到 3，再由主报第三版取消。
  参照的乱序取消、修订和创建均不能改动原单。旧未归属有效单据阻止新建，禁止改成参照。
- 发布影响变化、双主报、重复映射、冒用业务字段、未授权岗位、越货主、撤销服务角色均被拒绝。
  首次测试对服务身份读取人员入口误期望 403，实际按网关隐藏入口为 404。保留确定的 404 及无业务影响断言。
- 两线程同步投递。注入事务反馈异常后原工单、回执均未落库。另以独立连接仅持原管理和仓库 advisory 锁，
  第四连接查询 pg_blocking_pids 证实两个执行请求均在等锁后释放。主报执行、参照拒绝，
  只产生一张工单。旧执行版本被拒。未用延时或线程存活判定成功。

相关回归 drreg 在 backend 运行，126 passed，255.01 秒，退出 0。后续追溯展示补充另记。

```bash
.venv/bin/pytest -vv --tb=short tests/test_p0007_demand_authority.py tests/test_p0007_standard_mapping.py tests/test_p0007_profiles.py tests/test_p0007_integration.py tests/test_p0007_exchange_transit.py tests/test_p0007_production*.py tests/test_p0007_supply.py tests/test_p0007_sales_readiness.py tests/test_p0007_alerts.py tests/test_p0007_combined.py tests/test_p00051_migration_upgrade.py
```

### 带数据升级

1. 以 git archive 9b89183 backend 运行 0070 原源码和测试夹具。drlegacy 实收上架 10，
   第一条需求下达预占 2，第二条不同需求留在 received。另保留 drred 旧双单库。
2. 检查源库名及 alembic_version，停写后分别以 createdb -T 复制至 drcontinuity、drduplicate。
   每步同时绑定独立目标的 FFWMS_DATABASE_URL、FFWMS_TEST_DATABASE_URL。
   在新版 backend 运行 `.venv/bin/alembic upgrade 0071` 和
   `PYTHONPATH=src:tests:. .venv/bin/python ../tools/wms-ops/demand_continuity.py`。
   逐库核对源库 0070、目标 0071，对 public 除版本表外的 124 张原表全列转 JSONB 文本排序逐行相等。
   唯一新表 integration_demand_link 为空。
3. drduplicate 保留原两张已下达工单、已占 4、在手 10 和三条原流水。未自动合并或释放。
   drcontinuity 接续原待执行消息，下达另一张单并预占 2，在手仍 10、累计占用 4、可用 6、未占需求 0，
   三条库存流水逐行未变。两库 verify_invariants.py 和 reconcile.py --check all 均退出 0。
4. 工具复现可将 demand_continuity.py 复制到隔离的 0070 归档 backend/tests/test_dr_seed.py，
   使用全新 drseed 测试库单独执行该文件。实测 1 passed。复制至 drrecheck 后重复上述迁移、比较和接续，
   124 表一致，两项核查均退出 0。脚本只适用于专用测试实例和指定库名，切勿在验收库执行 pytest。

### 岗位回读

补齐主报最新生效版本和内部工单回读后，新库 drproof 在 backend 下执行
`.venv/bin/pytest -vv --tb=short tests/test_p0007_demand_authority.py tests/test_p0007_integration.py`，
17 passed，100.44 秒，退出 0。主报未落单时单号为空，主报生效及第三版取消后参照方的授权操作员能核对来源、
单号和版本。仅参照回执不包含主报工单内容。make web-check、make web-build 退出 0，
28 个文件 68 项前端单测通过。

在 drproof 以只读事务从 integration_demand_link 按路由、来源单号关联 integration_inbox，
用同仓同货主与消息结果单号核对 production_order、production_line，另按各自独立仓汇总 stock_balance。
以下为前两例留存的真实测试数据，四条均为业务第 1 版。

| 仓／货主 | 路由及服务主体 | 消息／来源单号 | 统一号及职责 | 业务结果 |
|---|---|---|---|---|
| 1／2 | 1 ERP-5e61050b | ERP-1／ERP-008 | `000008` 主报 | INT-1-2 下达 2 EA |
| 1／2 | 2 MES-8d3ef204 | MES-1／MES-008 | `000008` 参照 | DEMAND_REFERENCE，无工单 |
| 2／4 | 3 ERP-b1a177f2 | ERP-1／ERP-008 | `08` 主报 | INT-3-3 下达 2 EA |
| 2／4 | 4 MES-f3faf08e | ERP-1／ERP-008 | `8` 主报 | INT-4-4 下达 2 EA |

仓 1 在手 10、预占 2。仓 2 在手 10、预占 4。第二例刻意复用相同消息号、来源单号和计划内容，
用以验证按实施确认的不同统一号独立办理。

### 防误降级

在 9de9cc1 用 createdb -T 将 drproof 复制到新库 drdownguard，确认两库均为 0071 并核对目标身份，
只在副本运行 `.venv/bin/alembic downgrade 0070`。因已有生产需求路由，明确拒绝丢失归属保护，
Alembic 按预期退出 1。随后在只读事务中与源库逐表逐行比较，含版本在内 126 表未变，16 条关联完整，
版本仍为 0071。负例验证脚本退出 0。

### 产品提交 9de9cc1800158090574a50a74bc52bb0bbaff55d 的岗位验证

先前 drui1 定位“来源职责”同时命中两个元素，严格模式退出 1。改按组合框角色与名称定位，
drui2 专项 1 项、drui3 相关 8 项均通过。保留岗位操作、工单、消息及版本断言。
补充主报回读后再在全新 factoryflow_e2e_ret67_drweb 升至 0071，使用 Chromium，
在 web 目录执行以下命令，8 passed，2.5 分钟，退出 0。

```bash
node_modules/.bin/playwright test e2e/p0007-integration.spec.ts e2e/p0007-production.spec.ts e2e/p0007-supply.spec.ts e2e/p0007-alerts.spec.ts e2e/p0007-profile.spec.ts --reporter=list
```

覆盖实施发布、参照拒绝、主报执行与岗位追溯、供应和设备、工单、情景测算、物料档案、预警及权限隔离。
同库以 PGOPTIONS 限制只读，实查 21 条库存流水、12 行余额，运行 `tools/wms-ops/verify_invariants.py`
和 `tools/wms-ops/reconcile.py --check all`，不变量违规 0，全项对账通过，退出 0。
前端构建仍有混合动态和静态导入及大包提示。此处为相关场景回归，未连接真实客户系统。

### 最终完整 CI

2026-12-23，以 `git archive 9de9cc1` 解出的独立目录运行 `make ci`，后端绑定新建的
factoryflow_test_ret67_drci，执行输出和退出码分开保存至本地 tmp/ret67/demand/drci.log、drci.exit。
实际退出 0。编译、文档一致性、187 项能力校验通过。契约 83 passed，1 条警告，1.66 秒。
后端 2360 passed，21 条警告，2491.91 秒。含空库至 0071、0017 升级、全部 8 项新增用例及原有回归。
定向与全量结果有重叠，不累加。保留测试辅助类收集、Starlette 客户端弃用、字段别名、健康检查
Operation ID 重复及 SQLAlchemy 空主键等警告。归档时 tar 提示默认区域设置失败，解包和后续命令正常完成。
后续交接只改文档。未在已交付的 0070 验收库或试用库执行任何检查或迁移。
