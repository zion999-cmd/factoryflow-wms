# 短拣、补分配与部分发运回归

2026-12-16，在 88ffbcc 的本次增量执行。使用[专用环境](../baseline/README.md)，PostgreSQL 16.16，迁移 0047。测试账号仅用于本地验收。

## 原始失败与修复

原版在需求 10、可得 5、拣发 3 时返回整单已发，另一次把同库位身份的 5 件在同一订单两行分配成 4 和 3。修复分母和同单计划抵扣，允许保留原预占并续派余量。已发后拒绝整单取消及提前关闭。后端实际补收 6，原单分三次发出 3、2、5，最终关闭，库存和出库不变量均无违规。并发场景用两个真实等待 PID 证明在同仓事务锁后排队，仅一张 4 件任务成立，另一请求 409。

验收 E 在专用浏览器库 factoryflow_e2e_codex_remaining 运行。截图见[部分发运](e1-partial-shipment.png)。续拣过账后只读核对该单为 partially_shipped，需求 10、已分配 5、缺口 5、已拣 5、已发 3。两次任务行的计划、实际、过账分别为 5/3/3 和 2/2/2。余下在手与预占各为 2。此处仅核对原有散件分批路径，实装另见[装箱证据](../packing/README.md)。

## 命令与结果

- backend 下运行 `.venv/bin/pytest -vv --tb=short tests/test_cross_lifecycle.py tests/test_outbound.py tests/test_p00051_http_outbound.py tests/test_p00052*.py tests/test_p00054*.py tests/test_p00063_query.py tests/test_p0007_document_review.py tests/test_p0007_packing.py tests/test_p0007_remaining.py tests/test_w4_1b1_ship_authorization.py tests/test_w4_3_outbound_movement.py`，221 通过。含本次 3 个回归及原发运授权 11 个。
- 首次自行排列的专项顺序有 20 个失败。8 个授权用例发现装箱改动把原业务拒绝提前改成范围或整箱错误，已改为锁内先核实实际资源权限，再核实分配关系和每个切片累计，整单重判后才过账。另 12 个出现在故意提交损坏数据的授权反例之后，全库不变量读到了反例。恢复仓库按文件名收集顺序在新测试环境执行同批全部用例，未删断言。人为改变顺序的测试污染仍需注意。
- `make lint capabilities docs-check contract` 通过，契约 83 项。`make web-check web-build` 通过，前端单测 28 项。浏览器脚本调整后另跑 `npm run lint` 通过。
- web 下使用项目 Playwright 配置执行 `npx playwright test e2e/console-outbound.spec.ts` 1 项和 `npx playwright test e2e/console.spec.ts` 8 项通过。初次 D、E 创建任务后按钮卸载，原 Esc 未关闭抽屉，点击被遮挡。两处改为显式点击关闭并断言抽屉消失，保留原业务断言。
- 只读复核试用库 0043、5 行，8090 未监听。原工作树干净，main 与 p0006.3 仍在指定提交。

未覆盖已错误完结单据的恢复、终止剩余需求、短拣原因、分配失效后重选、积压跟进及产品综合验证。
