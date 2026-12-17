# P0007 预计到货、预约和实到验证

基于 5e668ff412e2aea9ac9ac5d2fedeaf7275df9585 加本目录同提交代码，2026-12-17。使用[基线隔离环境](../baseline/README.md)与 [业务规则](../../../product/P0007-inbound.md)。迁移 0053 仅增加通知、行、索引及关联约束。未替代最终历史库升级对账。

## 事实与回归

- 在 backend 启用隔离虚拟环境，专库 factoryflow_test_codex 执行 `pytest -vv --tb=short tests/test_inbound_capabilities.py tests/test_inbound_properties.py tests/test_inbound_receiving.py tests/test_p00051_capability_http_matrix.py tests/test_p00063_query.py tests/test_p0007_arrival.py tests/test_p0007_document_review.py tests/test_p0007_putaway.py tests/test_p0007_receipt.py tests/test_w4_2a_write_authorization.py tests/test_w4_5_high_risk.py`，189 通过。另在 factoryflow_test_codex_remaining 运行 `pytest -vv --tb=short tests/test_p0007_arrival.py tests/test_p0007_receipt.py tests/test_p0007_putaway.py tests/test_p00063_query.py tests/test_p00051_migration_upgrade.py`，38 通过，含空库及历史升级到 0053，两组有重叠。
- 验证同台相邻时段与冲突、跨货主隐藏、实到登记失败回滚和更正、撤权重放、排期变化使原短收许可失效。双连接以 PostgreSQL 实际阻塞者核实锁等待，再断言冲突拒绝。未到和已签到未结的未到份额均参与余量检查。原有无预约收货仍可执行。
- 初次契约覆盖检查提示 C23/C25 未登记新能力，已补齐覆盖与未来 AI 资格说明。`make lint capabilities docs-check contract` 通过，契约 83 项。`make web-check web-build` 类型、ESLint、40 项单测、构建通过。
- `bash tmp/codex/browser.sh console p0007-arrival p0007-receipt p0007-review` 在独立 factoryflow_e2e_codex、18072 使用 Chromium。首次控制台 A 在确认收货后跳转失败，原触发按钮随数量重建导致焦点丢失、抽屉拦截点击。改为仅在弹窗销毁时清理表单，不改历史断言。重跑控制台 9 项、到货预约、分批收货和业务签核各 1 项通过。随后限定月台选中编码显示、增加负数行校验，再次通过 web-check、构建、文档和预约浏览器验证。
- [预告后约台](reserved.png)前后没有收货单。登记实到后还没有库存流水。[从车次打开收货](received.png)按原单 10、本车 6 建议收 6，实际收 4 后再次建议 2。通知到达版本 3，余额为 4。通用预约不替代真实运输或车队集成。
