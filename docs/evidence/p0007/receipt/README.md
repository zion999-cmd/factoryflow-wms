# 分批收货与独立短收审批

2026-12-16 至 17，基于 2c61762 加本提交的收货变更，PostgreSQL 16.16，迁移仍为 0052。按[隔离基线](../baseline/README.md)运行，测试库 factoryflow_test_codex 系列，浏览器 factoryflow_e2e_codex，回环端口 18072。证据限本专项。上架实绩另行验证。

- 后端在 backend 执行以下命令，286 通过。一个既有测试辅助类 TestAdmissionClient 带自定义构造函数的收集警告。首次回归暴露审批错误结构、行顺序、越权异常及高风险锁观察点差异，修正新测试的事实读取和服务端授权及锁调用后复跑。新增反例曾证实载具指定可用能覆盖强制待检、超收接受丢失序列号及同箱追收超重。整改后实物相关 51 项及上述关联回归通过。两连接以 pg_blocking_pids 证实迟到确认实际等待，关闭提交后确认被拒绝。覆盖重放再授权、核销回滚、超收待决与拒收、申请后新增到货及累计变更。

```sh
.venv/bin/pytest -vv --tb=short tests/test_cross_lifecycle.py tests/test_inbound_capabilities.py tests/test_inbound_properties.py tests/test_inbound_receiving.py tests/test_p00051_approval_authorization.py tests/test_p00051_approvals.py tests/test_p00051_capability_http_matrix.py tests/test_p00052_http_equipment.py tests/test_p00052_hu_types_carriers.py tests/test_p00053_resources.py tests/test_p00055_freeze_quality.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_p0007_document_review.py tests/test_p0007_receipt.py tests/test_putaway_tasks.py tests/test_w4_2a_write_authorization.py tests/test_w4_5_high_risk.py
```

- 仓库根目录 `make lint capabilities docs-check contract`，契约 83 通过。新增短收审核依据及执行入口。收货关闭不触发上架。前端 `make web-check web-build`，类型检查、ESLint、36 项单测及构建通过。
- 隔离脚本 `bash tmp/codex/browser.sh console p0007-receipt p0007-review` 按文件分别准备专库并运行 `npx playwright test e2e/<名称>.spec.ts --reporter=list`。首次控制台 A 场景遇到刷新期间抽屉遮挡操作，修改收货明细在重读期间保留表单，重建后 9 + 1 + 1 通过。原单 10，首次 4，结束本批保留订单，次车建议 6 实收 3。[独立审批](short-review.png)后尚未关闭，经办人重进单据[执行短收 3](short-settled.png)。数据库核对 1 次许可核销，库存 7，两条经办人实收流水。
