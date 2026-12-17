# 水位补货与退料实测

2026-12-17，fb5dc9da69d7b1010f6c7d1a12396ee0829273e0 加本目录同提交变更，0054 无新迁移。按[隔离基线](../baseline/README.md)的配置核对目标库后执行。见[业务设计](../../../product/P0007-replenishment.md)。

- 初始反例中其他货主可见策略，已到期批次仍可执行补货。整改后按仓库、货主、物料、实物及任务引用校验，过期后拒绝实作，允许取消。双连接观察 pg_blocking_pids 后提交前一事务，竞争建单、实作均拒绝重复执行。验证事务回滚、重试、跨仓拒绝、分页总量及错误来源。
- 首轮关联 37 通过 1 失败。连续入位排序使原波次只分到一个区，调整同日同效期分区顺序后关联回归 52 通过。扩大到 91 项后，已满的目标位先报水位冲突，原容量异常断言失败。保留原断言，先校验物理容量，再查水位。另补同位两个批次各 10 件，建议 10、9，逆序确认后来源 1 目标 19。
- 在 backend 对 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_replenishment.py tests/test_p00054_ops.py tests/test_p00054_rework.py tests/test_p00054_acceptance.py tests/test_outbound.py tests/test_p0007_shelf_life.py tests/test_p0007_document_review.py tests/test_p0007_fulfilment.py`，92 通过。与上述套件有重合。根目录 `make lint capabilities docs-check contract` 通过，契约 83 通过。前端 `make web-check web-build` 类型、ESLint、42 项 Vitest 与构建通过，保留原构建包体积提示。
- 对 factoryflow_e2e_codex 单独初始化后，在 web 执行 `npx playwright test e2e/p0007-replenishment.spec.ts --reporter=list`，Chromium 1 通过。重新初始化后按相同命令执行 e2e/console.spec.ts，9 通过。上架 20，目标 11、批量 2、安全库存 3、最低 4，下达 10 后余额仍为 20 和 0。确认后为 10 和 10，退料 3 后取消仍为 10 和 10，再下达并确认后为 13 和 7。[操作画面](replenishment.png)。
- 仅覆盖水位和现有预占触发。生产缓存、按工单需求及综合运营尚待验证。只读复核试用库 0043、5 行，8090 未见监听。
