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
