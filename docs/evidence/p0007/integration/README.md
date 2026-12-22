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
