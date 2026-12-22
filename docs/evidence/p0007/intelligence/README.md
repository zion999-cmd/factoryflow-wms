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
