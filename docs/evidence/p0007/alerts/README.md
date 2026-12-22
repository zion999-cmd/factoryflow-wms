# 工作台与预警证据（2026-12-23，0436ba0 后的 0068）

所有 PostgreSQL 验证在 ff-ret67，16.16，端口 55467，独立于试用。Python 3.12.12、Node 22.22。

## 在办升级

1. 使用 0067 持续累积的专用浏览器库 factoryflow_e2e_ret67。包括五张已下达工单、一个在办任务、
   已有实绩和退货。停止本库浏览器操作，核验容器 ID、连接的主机端口、库名和 alembic_version。
2. 在仓库目录向同库执行 `psql -XAt -v ON_ERROR_STOP=1 -f docs/evidence/p0007/alerts/reconcile.sql`，
   保存输出。backend 下 `.venv/bin/alembic upgrade 0068`，再次运行脚本。cmp 退出 0。
   117 张原表按行转 JSONB，行摘要排序后计算表摘要并比较行数。未改写既有业务和权限数据。
   升级前后库存余额 59 行，在手 230.0000、预占 4.0000，库存流水 99 行。无规则时可降回 0067，
   已有规则时拒绝删除证据。未执行有数据的降级。
3. 对账后单独在验收库重跑现有 bootstrap_admin.py 更新测试管理员权限。生产须由实施负责人依最小权限授权。
   在 0067 下用 p0007-supply.spec.ts 建立的 WORKZ5U0JJ（原始需求 7）已下达，版本 2。
   升级后通过真实登录、FastAPI TestClient 和 CAP-PROD-003 核对 ready，
   CAP-PROD-004 reserve 成功后用相同信封重试，第二次 replayed 为真。
   对该物料按工单行关联余额和流水，版本 2 → 3 → 3，在手 10 → 10 → 10，预占 0 → 7 → 7，
   流水 3 → 3 → 3，再读版本 3 仍齐套。脚本断言退出 0。

## 专项

- 在 backend 内 `.venv/bin/pytest -vv --tb=short tests/test_p0007_alerts.py tests/test_p0007_stock_history.py tests/test_p0007_metrics.py tests/test_p00051_http_contract.py tests/test_p0007_production.py`
  36 passed，2 warnings，退出 0。另一次预警、供需、指标、打印、HTTP 合同组合 29 passed，含重叠，不累加。
- 同一管理锁前用双连接事件屏障同步，两个检查新增数排序后严格为 0、1，数据库只一条发现记录。
  注入审计异常整笔回滚。处理人与配置人分离，跨货主拒绝、转派后原人不可查，收窄来源权限后重放被拒。
  损毁 4 仍在手 10，可分配 6，盘差复盘后撤销原有效结论。销售占用 4 不重复挤占工单需求。
- 初测修正未加载规则的前端空值类型并在完整导航清单增加预警入口。既有精确顺序和读权断言保留。
  `make capabilities docs-check`、`make web-check web-build` 退出 0，176 项契约、64 项前端单测，保留包体提示。

## Chromium 岗位

- web 下 `node_modules/.bin/playwright test e2e/p0007-alerts.spec.ts e2e/p0007-metrics.spec.ts e2e/web-console.spec.ts -g '库存主管|班组长|入库专岗|登录、导航' --reporter=list`
  在累计库 4 passed，退出 0。[主管](alert-created.png)预览发布安全量 5 的规则，扫描后同范围责任人登录，
  从本人工作台下钻，登记后提前解警被拒。另一独立会话经原收货上架入口补入 6 件，再复查[解除](alert-closed.png)，
  库存流水仅 3 笔。仅有任务读权和预警读权的[班组长](team.png)按当日和执行人下钻到上架实绩，
  无安全量入口。入库专岗及导航同时回归。
- 初次合跑 4 passed / 1 failed，退出 1。ui-cleanliness.spec.ts 要求未选仓库时策略页显示提示，
  累计库默认已选第一仓，不具备此条件。保持原断言并增加预警中心检查，独立空库 factoryflow_e2e_ret67_clean68
  迁移至 0068 后仅初始化测试账号，`node_modules/.bin/playwright test e2e/ui-cleanliness.spec.ts --reporter=list`
  1 passed，退出 0，检查了无业务仓时的界面和无 5xx。
- 在累计库执行 `node_modules/.bin/playwright test e2e/console-strategy.spec.ts --reporter=list`，
  已选仓下上架推荐、ABC、波次与布局优化 1 passed，退出 0。
