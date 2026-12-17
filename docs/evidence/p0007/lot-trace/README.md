# 批次定位与召回辅助

2026-12-17，3f946b53411da5e4437ed5e9d23e72ce98402464 加本目录同提交变更，0055。按[专用环境](../baseline/README.md)配置核对分支、容器、端口和库名。[追溯设计](../../../product/P0007-lot-trace.md)。

- 真实收货及上架 10 件，两次拣发 4、6。草稿发运不计已发，执行后预占归零，流水净额为零，已发两行合计 10。清零后仍按供应商批号反查，两页及空页按授权范围计数。另一订单取 8 发 3，原单占用 5。库内余量分别为 2 和 5，不叠加预占。跨仓、跨主、同名异物料、另主只有主档而无实物、无单据读取权限、非法筛选均已验证。
- backend 的 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_lot_trace.py tests/test_p00055_serial_trace.py tests/test_p0007_shelf_life.py tests/test_p0007_fulfilment.py tests/test_p0007_remaining.py tests/test_p0007_packing.py tests/test_p0007_inspection.py tests/test_p00063_authz.py`，75 通过。根目录 `make web-check web-build` 通过，含 46 项 Vitest，保留包体积提示。对 factoryflow_e2e_codex 重新初始化后，在 web 依次执行 `npx playwright test e2e/p0007-lot-trace.spec.ts --reporter=list` 及相同命令的 p0007-shelf-life.spec.ts，各 1 通过。按供应商批号查询 7 件，核对在库、流转、收货单和打开入库原单。[追溯画面](lot-trace.png)。
- 不含生产领用与消耗去向验收。未发起任何对外召回操作。
- 根目录 `make lint capabilities docs-check contract` 通过，契约 83 项。试用库只读复核 0043、5 行，8090 未见监听。
