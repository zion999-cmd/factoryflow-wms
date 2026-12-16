# 出库余量处置

受测增量基于 62264ae，2026-12-16。[专用容器](../baseline/README.md)的 PostgreSQL 16.16，0049 在需求行持久化明确终止量，并保留处理前的单据、实发、预占和处置依据。历史行终止量默认为零，未知的历史业务意图不作推断。已有处置禁止有损降级。

## 验证范围与实际结果

- [真实浏览器终止余量](stop.png)。完成收货、上架、预占、短拣和实发后从出库单打开影响预览，输入依据再执行。原需求 10，发 3，终止 7。剩余在手 2 不变，预占从 2 变为 0，流水条数不变。历史面板保留经办人和说明。关闭后无误恢复入口。另一场景 E 仍可选择补分配与续拣。
- 锁竞争以 pg_locks 观察两条独立连接先后等待仓库锁，先处理终止后，续拣返回 409。在办拣货先成立时，终止请求被拒绝。写入证据前人为加上仅限测试单号的 PostgreSQL 约束，触发冲突，事务回滚后预占、在手、流水、单头与历史均保持原状，解除约束后可成功执行。
- 两张订单竞争 5 件，一张已预占，另一张预占被拒。放弃失效计划后重放旧分配不再产生新计划。另收 3 件并补分配，最终在手和预占各 8 件。处置前后均未释放其他单据的承诺。
- 已确认的旧版错误终态在专库中通过原始业务链生成真实发运行，测试仅还原旧版单头和行终态，验证恢复、原关闭时间与续派。此测试未连接试用库，未对历史客户单自动变更。
- 初轮 5 项中两项失败。误完结恢复遗漏了行状态，已同步修复。原预占拒绝按领域契约返回 422，新增断言修正为该码并同时检查原因。增加并发和数据库回滚后 7 项全部通过。文档 C25 首轮指出未来 AI 对库存写操作的风险分类有误，已与原出库取消保持 APPROVAL_REQUIRED 和 NOT_READY。当前仅允许真人操作。浏览器首轮匹配到表头与隐藏测量单元，改为精确定位列标题后通过。

## 可复现命令

在 backend 执行下列关联回归，124 通过，1 条既有收集警告。含空库安装、带库存历史库逐版升级至 0049 并比较全部既有库存快照。另在 factoryflow_test_codex_remaining 跑上述 7 个专项用例，数量与关联回归重叠。

```bash
.venv/bin/pytest -vv --tb=short tests/test_cross_lifecycle.py tests/test_outbound.py tests/test_p00051_http_outbound.py tests/test_p00051_migration_upgrade.py tests/test_p00063_query.py tests/test_p0007_disposition.py tests/test_p0007_document_review.py tests/test_p0007_fulfilment.py tests/test_p0007_packing.py tests/test_p0007_remaining.py tests/test_w4_1b1_ship_authorization.py tests/test_w4_3_outbound_movement.py
```

仓库根目录执行 `make lint capabilities docs-check contract`，123 个能力登记、文档通过，契约 83 项通过。`make web-check web-build` 含 30 项单测通过。在独立 18072 端口按文件运行 Playwright 的 p0007-disposition.spec.ts 与 console-outbound.spec.ts，各 1 项通过。岗位说明见[余量处置](../../../help/capabilities/outbound-disposition.md)。

当前只允许无实际暂存、无草稿、无在办拣货的安全处置。已拣未发的退回仍需实物逆向验证。其余交付条件见 [P0007](../../../proposals/P0007.md)。
