# 经营情报实测（P0007 DOING）

## 收发存与消耗

2026-12-23，基于 31b6f6e 的本节同提交实现，0067，PostgreSQL 16.16 隔离测试库和独立累计浏览器库。
以下命令均退出 0。口径见[产品说明](../../../product/P0007-intelligence.md)。

- backend 下 `.venv/bin/pytest -vv --tb=short tests/test_p0007_stock_history.py tests/test_p00063_query.py tests/test_p00063_authz.py tests/test_p00051_http_contract.py tests/test_p0007_production_execution.py`
  39 passed，1 条 OpenAPI 警告。核对时间边界、移位两侧与仓内净额、账实不符的未知状态、跨页结果变化、
  生产两种责任实耗及授权。入库 10 上架后仓级收入 10，位置级收入合计 20、发出 10。
- `make web-check web-build capabilities docs-check` 通过，56 项前端单测，160 项契约。
- web 下 `node_modules/.bin/playwright test e2e/p0007-history.spec.ts e2e/console-reports.spec.ts --reporter=list`
  Chromium 2 passed。限定仓、货主的库存分析员只有主数据和库存读权，无实耗入口。
  [仓级结存 13](rollforward.png) 下钻两处位置，核对[收货一次和上架两侧](history-flow.png)，CSV 三条含负向数量。
  原报表对象联动与筛选导出回归通过。此处未验证全厂连续经营。

## 分时供需与突发情景

基于 e61e052 的本节同提交实现，0067，仍用独立 PostgreSQL 16.16，161 项契约。命令均退出 0。

- backend 下 `.venv/bin/pytest -vv --tb=short tests/test_p0007_supply.py tests/test_p0007_production*.py tests/test_p0007_arrival.py tests/test_p0007_stock_history.py`
  44 passed。10 件中销售未占 4，新增 8，短缺 2。转成实占 4 后短缺仍为 2，插单能争用的原需求降为 0。
  已下达紧急工单增加 10 后原缺 4，新增后合计缺 12。单独核对 KG 辅料、无展开、未授权、无日期、
  预约 6 预计满足 5 但当前不齐套、实收 4 后预约不再计入、制造接管后实际消耗 3 不再出账。
- 追加跨仓反例后 `.venv/bin/pytest -vv --tb=short tests/test_p0007_supply.py tests/test_p0007_transfer_remainder.py`
  11 passed，与上组有重叠。实发 10，部分到达并过账 4，源仓在库 0、在途 6、目标在库 4，调拨待办两端各 6。
  单仓身份查不到跨仓单据或对端测算，不重复扣减在途。
- `make web-check web-build capabilities docs-check` 通过，58 项单测。首次类型检查对未定义行提示已处理。
- web 下 `node_modules/.bin/playwright test e2e/p0007-supply.spec.ts e2e/p0007-production.spec.ts --reporter=list`
  Chromium 2 passed。[物料保障岗](supply.png)实测库存 10、原紧急工单 7，突发成品 6 待补 3，改为生产新增 3 刚好齐套。
  SQL 前后核对余额、占用、流水数和原工单版本；原工单登记、下达、齐套及执行流程回归通过。

测算仅依据已授权范围、已知需求与预约，未把调拨、未定供应或平均周期自动填入预计可用。未验证外部多渠道去重或产能。

## 运营报表范围、审批可见性及完整导出

基于 d74b33c，0067，161 契约，同节实现。单据原先三个来源各按一页取数，改为 SQL 过滤后统一排序。
按一页一条核对入库、收货、出库的同一范围及末页，按入库单号搜索包含对应收货。任务、单据读取另验业务权限。

首轮 22 通过、1 失败。跨仓在途实作后为损失登记申请审批，原证明数组仅有发起仓。
只依据该数组时单仓审批人能看到本应整单核验的记录。报表增加对任务身份和源、建议及实际目标位置的
SQL 授权判定，保留原断言。覆盖双仓申请人、双仓非参与人、双仓与单仓审批人和选仓过滤。
本次仅修正运营报表，原审批中心及强制审批的损失主体证明范围需独立复核，未据此推定越权执行。

- 首次修正回归 40 passed。补充流水业务字段后，backend 下
  `.venv/bin/pytest -vv --tb=short tests/test_p0007_reports.py tests/test_p00063_query.py tests/test_p00063_authz.py tests/test_p0007_inspection.py tests/test_p0007_putaway.py tests/test_p00051_http_contract.py`
  46 passed，1 条 OpenAPI 警告，退出 0。
- `make web-check web-build docs-check` 退出 0，60 项单测。前端分页单测模拟 20003 行，实际每页返回 199，
  断言最后的单据键。重复、截断、总数变化、错页、读取失败拒绝局部导出。未以两万笔实单压测。
- web 下 `node_modules/.bin/playwright test e2e/p0007-history.spec.ts e2e/console-reports.spec.ts e2e/p0007-supply.spec.ts --reporter=list`
  Chromium 3 passed，退出 0。实仓业务单据、流水导出、受限库存岗没有任务和单据入口及分时供需回归通过。

## 标准指标与趋势

6153212 后本节同提交，0067，171 项契约，环境同上。

- `make capabilities docs-check` 退出 0。按十种权限组合注册十二个主题。
- backend 下 `.venv/bin/pytest -vv --tb=short tests/test_p0007_metrics.py tests/test_p0007_reports.py tests/test_p0007_stock_history.py tests/test_p0007_supply.py tests/test_p00051_http_contract.py`
  26 passed，1 条 OpenAPI 警告，退出 0。首轮测试辅助方法重复传入 group 已纠正。
  核实全部主题的空样本与越权。客户发运 5、退回 2 比例 40%，再收 1 后旧下钻和导出均冲突。
  供应商预占和拣货不计发运，交付 3 才计 3。制造接管 6、实耗 2、完工通知 5、实收 2 分开核对。
  复盘后只保留一个准确率样本。损毁 4、未核销时损失 0。审批人和同域无关人结果分别为 1 和 0。
  真实收货 10 和 4 按一条分页后完整 Excel 读回两行。另测公式样式单号及高精度小数按文本保真。
- `make web-check web-build docs-check` 退出 0，62 项单测。行键及测试样本类型初检错误已修复。
  原策略导航仍需库存读权。未授予库存权限的入库岗位只能看到对应指标，用服务器返回的授权货主选择统计范围。
- web 下 `node_modules/.bin/playwright test e2e/p0007-metrics.spec.ts e2e/p0007-supply.spec.ts e2e/p0007-history.spec.ts e2e/console-reports.spec.ts --reporter=list`
  Chromium 4 passed，退出 0。[入库读岗](metrics.png)实际接收 13，汇总 100%，常用筛选恢复后下钻原入库需求，
  CSV、工作簿和打印窗口同一范围。未验证物理打印机。

### 库存健康、ABC 与空间利用（2026-12-23，e654ce3 后同提交，0067）

- 初测生产准入拒绝 404，契约检查缺效果声明。补齐客户端效果和正式准入，未更改默认拒绝。
  `make capabilities docs-check` 通过。backend 内 `.venv/bin/pytest -vv --tb=short tests/test_p0007_stock_history.py tests/test_p0007_metrics.py tests/test_p0007_shelf_life.py`
  专用 PostgreSQL 16.16 空库迁移，29 passed，退出 0。同仓流出 8 和 2，分别 A、B，单查 2 仍 B。
  当天到期的 10 个计入临期，隔日效期场景用同事务可回滚批次档案变动检查摘要冲突。撤掉读权或换货主均拒绝。
- `make web-check web-build` 退出 0，63 单测通过，保留构建体积提示。web 内
  `node_modules/.bin/playwright test e2e/p0007-history.spec.ts e2e/p0007-supply.spec.ts e2e/p0007-metrics.spec.ts e2e/console-reports.spec.ts --reporter=list`
  5 passed，退出 0。累计库中[库存岗](health.png)筛选货位、导出 13 件，无效期显示未知。
  同仓全局账号看到物理占用率，[受限库容岗](capacity.png)能查到 7 件，无法据此推定全仓空位。
  当前绑定仅按双向记录吻合展示，不补写历史。载具使用记录、综合运营和集成报表继续核实。

### 载具（2026-12-23，2f1ec05 后同提交，0070）

- PostgreSQL 16.16 隔离连续验收库。831eb22 在 0069 用 IN-008 将到货 4 EA 放入 BOXZ7U3JC，
  PA-004 创建上架任务 48，HU-009 登记 PALLET-Z7U3JC 并绑定。同库其他岗位继续业务。
  停写，前后用 psql -XAt -v ON_ERROR_STOP=1 执行 [reconcile.sql](reconcile.sql)，中间仅
  `backend/.venv/bin/alembic upgrade 0070`（在 backend 目录执行 .venv/bin/alembic），cmp 退出 0。
  125 张原表行数与摘要全部一致，余额 84 行在库 325、预占 20，流水 135 行，任务 50 行。
  升级后新增一条期初，仓 43 货主 44 月台 261，未推断更早的登记和绑定时间。
- TestClient 数据库身份调用 TASK-010 首次因重量和尺寸未知被拒 422。独立续跑首次漏设登录环境变量，
  补齐后通过 RES-010 登记测试件自重 1、净重 4 kg、50×40×30 cm，HU-009 登记载具自重 10 kg。
  TASK-010（任务 48 行 1，4 件到 257）与 PA-005 各同键重放，结果相同。核对脚本原假设先负后正且
  错取身份的库位，修正为本次实际顺序与余额库位后复跑退出 0。任务 posted，流水按 ID 为
  261 +4、257 +4、261 −4，正余额只在 257，4 件预占 0。仅期初及一次移动。
- backend 内 `.venv/bin/pytest -vv --tb=short tests/test_p0007_carriers.py tests/test_p0007_metrics.py tests/test_p00051_migration_upgrade.py`
  13 passed，退出 0。实测回滚、只追加、跨货主、按仓读取、解绑报废、发运与回收。空库及 0017 升级。
- `make capabilities docs-check web-check web-build`、补显示单测后 `make web-check lint docs-check` 退出 0，
  最后 67 Vitest 通过，构建保留体积提示。web 内 `node_modules/.bin/playwright test e2e/p0007-carriers.spec.ts --reporter=list`
  Chromium 1 passed 退出 0，API 准备实际收货、绑定、上架和解绑，库存读岗通过页面按容器下钻三笔。

## 物料档案及已起运货物（9b931fe 后本提交，0070）

* 首次档案与帮助一致性 2 passed。新反例在实发后读取在途区中普通类型、可分配覆盖为真的库位，
  首轮 1 failed，读到仓内 0、在途 10、可分配 10。修正可分配门禁、供需分桶后为 0、10、0。
  `cd backend` 后以独立 PostgreSQL 16.16 库运行 `.venv/bin/pytest -vv --tb=short`
  加 `tests/test_p0007_{profile,supply,exchange_transit,stock_history}.py`，14 passed。
  扩充出库需求反例后 `tests/test_p0007_profile.py tests/test_p00055_cross_warehouse.py`，25 passed。
  两组有重叠，均退出 0。新单 2 件全部缺货，未分配、未改库存。双仓人可见调出和对应任务，
  仅原仓者不可查对端任务。原预占随货、分批接收、实返、丢失核销、找回及序列件正常。
* 五项读权缺项和异货主返回 404。实物 10、订单预占 4 并生成任务，档案可分配 6，
  原占用只扣一次。来源检索不改变汇总。新增需求后旧摘要跨页读取 409，重查缺 3。
* 首次前端检查因表格行泛型不明确退出 2，显式声明类型后两次 make web-check 和隔离目录构建通过。
  最终 TypeScript、ESLint、Vitest 27 文件 67 项、Vite 构建退出 0。构建仍提示大包。
  浏览器初次断言销售单号也命中含该号的拣货任务，改用完整业务号及链接角色。
  通过同一 Playwright 配置副本仅将静态目录指向独立构建，避免干扰存量回归。
  `playwright test e2e/p0007-profile.spec.ts e2e/p0007-history.spec.ts e2e/p0007-supply.spec.ts --reporter=list`
  4 passed，退出 0。受限物料岗将预占 4 与已下达工单 7 对照，可分配 6、缺口 1。
  核实全部来源 CSV、按工单筛选、流水 3 行、原工单跳转及库存前后一致。持续占用另见[累计核对](../combined/README.md)。

### 跨仓审批接续

上文批准主体范围问题已有[实际复现与修正](../operations/README.md)。审批中心、工作台和报表均复核整项任务范围。
单仓查询不切出半张双仓批准。既有批准证据不足时保存历史并拒绝执行。
