# 出库实物退拣与原位预占

2026-12-16，d0501c4 后与本记录同提交的 0052 增量。[运行隔离和工具版本](../baseline/README.md)，使用合成业务。迁移只扩展处置类型，有退拣历史时拒绝有损降级。

- 在独立专库执行 `cd backend && .venv/bin/pytest -vv --tb=short tests/test_p0007_putback.py`。首次增加预检时，容量超限先返回设备错误，6 过 1 失败。按上架规则先核实目标容量和混放再核设备，保留原断言并增加预览错误码核对，最终 7 过。覆盖同一暂存绑定部分已发、同库存身份他单占用、实数和货位不符、草稿、包装撤装、再拣发、原 HU 整托回位、冻结与撤权重放。核实回写历史失败时两行移动一同回滚，pg_locks 确证另一连接创建发运草稿受阻，解锁后不能再发已退绑定。
- 首轮 197 项自选组合 178 过，容量错误 1 项，另 18 项全库不变量报告其他单的已发大于已拣、短缺不平或载具位置不符。此次把 W4 跨仓和篡改测试放在全库检查前。如 test_b_partially_shipped_order_cannot_be_cancelled 故意提交未拣已发事实，后续全库检查不能将其视为正常。使用原 pytest 文件发现顺序和校验顺序改正后的代码，空测试库完整复跑同批文件，197 过，无跳过、未削弱全库检查。命令为

```bash
cd backend
.venv/bin/pytest -vv --tb=short tests/test_cross_lifecycle.py tests/test_outbound.py tests/test_p00051_http_outbound.py tests/test_p00051_migration_upgrade.py tests/test_p00052_task_and_ship_gate.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_p0007_dispatch.py tests/test_p0007_disposition.py tests/test_p0007_document_review.py tests/test_p0007_fulfilment.py tests/test_p0007_packing.py tests/test_p0007_pick_evidence.py tests/test_p0007_putback.py tests/test_p0007_remaining.py tests/test_putaway_tasks.py tests/test_w4_1b1_ship_authorization.py tests/test_w4_3_outbound_movement.py
```

- `make lint capabilities docs-check contract` 通过，契约 83 过。 `make web-check web-build` 通过，Vitest 34 过。新增浏览器脚本后又运行 `cd web && npx tsc -b --noEmit && npm run lint` 通过。
- 独立 18072 服务和 Chromium，按[基线浏览器流程](../baseline/README.md)逐文件运行 p0007-putback、p0007-disposition、console-outbound。校验顺序改正后复跑前两份各 1 过。需求 10，实收 5，实拣 5，发运 3，退回 2。[现场与历史](putback.png)对账原位在手与预占均 2，暂存均 0，增加两条守恒流水。原拣货任务仍为 5，单行当前已拣及实发均 3。再终止余量 7，原位在手 2、预占 0，无额外扣减。
- 原工作树干净。main 与 p0006.3 仍为 201427d 和 38c4416。试用库只读 0043、5 行库存，8090 无监听。原整单取消及全产品连续运营另验。
