# P0007 出库暂存装箱与发运验证

2026-12-15 至 16 日。以 b2ac239 为父提交，本目录首次提交随同 0046 及受测代码。采用[隔离基线](../baseline/README.md)的环境及身份校验，测试数据全部由测试环境创建。此记录不代替 P0007 综合验收。

## 数据及业务路径

- 0046 仅新增 staging_pack_event，每次装入或撤出通过 command_id 唯一关联真实守恒过账，余额仍来自 Posting Core。升级用例从 0017 经 0045 至 0046，逐表对照历史库存快照。空库、历史升级及旧容器迁移 3 项通过。降级时有装箱事件拒绝丢弃，恢复使用升级前备份。完整产品升级恢复仍待最终 head 复核。
- 在 backend 下以 .venv/bin/pytest -vv --tb=short 运行以下文件。197 passed，2 个既有 TestAdmissionClient 收集警告。覆盖旧整托、退货、容器、并发、过账和控制台。第一次扩大回归有一项原退货断言失败，原因是无转换行的 HU 错配被提前报为身份错配。恢复原有精确拒绝分支后通过，未改旧退货测试。

```bash
.venv/bin/pytest -vv --tb=short tests/test_p0007_packing.py tests/test_outbound.py tests/test_w4_3_outbound_movement.py tests/test_p00052*.py tests/test_p00051_http_outbound.py tests/test_p00051_http_returns_inventory.py tests/test_w4_4_1_returns.py tests/test_returns.py tests/test_p00061_console_correctness.py
```

- 同源两单分别拣 4 和 3，先装 2 后散件实存和预占均 5，另一单仍占 3，箱中 2。相同信封重放只产生一次转换。退回散件时发现旧 HU 逻辑把按锁序排列的最后一行当作目标，已改按正向流水识别。撤装后实存与预占恢复 7，分拆后撤单只释放一次。
- 两终端以独立请求争抢同一行，观察 pg_locks 的持有者和两个等待 PID，再释放外部锁。先入者 200，后入者 409，仅一个事件。3 kg 限重、0.5 kg 皮重、单件 2 kg 的容器装 4 被拒绝，无流水、占用和事件残留，装 1 成功。撤销货主范围后原命令重放返回 404。
- 拣 4、装 2，未封、仅发 1 或未经关联均拒绝。合法发 2 重放未再扣减，订单余 2。按真实发运行退 1 进入隔离。撤销草稿仅解除关联，再重开撤装可恢复散件。

## 浏览器与工程检查

make lint capabilities docs-check 通过。make web-check web-build 通过，Vitest 26 项，保留原构建告警。首次 D 在封箱后焦点丢失，Esc 未关闭抽屉。改为点击关闭并核实抽屉消失，D 专项重跑通过。新增实际审计人断言后的完整文件复测见下。

2026-12-16 以 0046 在隔离环境逐文件 prepare-db，Playwright Chromium 执行 console.spec.ts 8 passed、console-outbound.spec.ts 1 passed。场景 D 以真实 API 收货 10、Web 拣 4，实装同单 4，SQL 对比箱内实存、预占、绑定与切片均为 4。[封箱](05c-packed.png)并关联后[发运](05-outbound-shipped.png)，在库 6，箱内实存与预占均 0，切片履约 4。SQL 核对开箱、实装、封箱、关联四种审计事件的执行人为该场景账号。E 只覆盖原有部分执行路径，短拣余量的后续履约和关闭仍需完善。
