# 实收入位、余量和质量转换

2026-12-17，ed4c7f4 加本提交，迁移 0052，隔离 PostgreSQL 16.16。参照[基线](../baseline/README.md)的数据库及浏览器环境。以下结果按阶段列出，存在重叠，不累加。

## 反例和整改

- 初始 4 项均失败。实作 4 却结清 10，两笔同量过账仅入位 3，部分放行后仍指向原待检身份，失效选择剩余部分仍下发。整改后 4 项通过。
- 首轮 251 项中 14 项失败。2 个整托反例被认领检查提前截断，恢复物理约束的具体报错，仍在移动前核对认领。1 个序列反例要求上架一部分后另一件还能转待检，补入唯一序列件未确认时的保护性隔离。另 11 个全库检查读到此前高风险测试故意提交的脏数据，含 test_mv002_refuses_an_approval_issued_for_other_facts 将已过账量改为 1 而确认量为 2。按项目文件顺序在新测试 schema 重跑，保留所有断言。
- 后端在 backend 目录执行。第一组在增加接管及质量记录展示之前 278 通过，第二组针对最终改动 157 通过。使用 factoryflow_test_codex 及 factoryflow_test_codex_remaining 两个专库，保留原收集和依赖警告。

```sh
.venv/bin/pytest -vv --tb=short tests/test_cross_lifecycle.py tests/test_p00051_capability_http_matrix.py tests/test_p00051_http_returns_inventory.py tests/test_p00052_task_and_ship_gate.py tests/test_p00055_freeze_quality.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_p0007_putaway.py tests/test_p0007_receipt.py tests/test_putaway_tasks.py tests/test_returns.py tests/test_task_capabilities.py tests/test_w4_2b3_concurrent_claims.py tests/test_w4_2b_task_authorization.py tests/test_w4_4_1_returns.py tests/test_w4_4_counting_returns.py tests/test_w4_5_high_risk.py
.venv/bin/pytest -vv --tb=short tests/test_p0007_putaway.py tests/test_p0007_pick_evidence.py tests/test_p00055_freeze_quality.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_putaway_tasks.py tests/test_recovery.py tests/test_w4_1b_capability_review.py tests/test_w4_2b_task_authorization.py
```

## 实际验证

- 10 个新增场景包括两连接以 pg_blocking_pids 观察实际仓库锁阻塞。取消提交后迟到确认被拒绝，两个终端过账只产生一次移动及一笔余量。第二行注入冲突验证第一行已写的余额、流水、认领拆分随事务回滚，重试正确。核对跨货主查询、计数和写入、同码异物料、质量过账重用引用拒绝、任务异常交接与过账后不可取消。
- 根目录 `make lint capabilities docs-check contract` 和 `make web-check web-build`，契约 83、前端 38 项通过，类型、Lint、构建通过。构建保留混合导入及包体警告。
- 真实 Chromium，端口 18072，专库 factoryflow_e2e_codex。初次部分放行后库存已变为 2，同页质量记录仍空。网络跟踪显示未重读质量报表，补充处置后队列与记录联动刷新，过账后同步刷新上架队列。重建后 `bash tmp/codex/browser.sh p0007-putaway` 通过。逐件复验 6 放行 4，按质量逆序确认两行，过账前现场仍有 6，[首次入位 5，原位余 1](partial.png)，重新认领后[月台 0，目标 6](settled.png)。核对三条现场证据、六行流水及三条已完成需求。
- 同一构建 `bash tmp/codex/browser.sh console p0007-receipt`，9 + 1 项通过。脚本在每份用例前核对容器与专库，运行项目原 prepare-db.sh，再从 web 执行 `npx playwright test e2e/<名称>.spec.ts --reporter=list`。
- 本节不覆盖预约、抽检、效期和综合运营。历史实绩对不上原需求的行显示不可知，不回填虚构的实绩。
