# 仓储抽检和质量判定验证

2026-12-17，7eba8c594425f8524ec085b2cdf8900161822c8d 加本目录同提交的检验改动。按[隔离基线](../baseline/README.md)复跑，设计与约束见[仓储抽检](../../../product/P0007-inspection.md)。

- 在 0054 的站点收窄反例中，只允许待检转阻断时用收货判定放行，原接口实测 200，预期 409。收货判定与库存质量转换改用同一站点规则，收窄与实作按仓库锁串行化。原强制审批未改变。
- 0055 增加可空抽检事实。通过真实收货，10 件中先判定 6 件，按 25% 应检 2 件，实检合格 2 件。余量 4 件定量取样 2 件，实检 3 件含 1 件不良，全段隔离。核对库存、上架需求、两组相反流水、凭据、操作人和分页。异常输入包括实检不足、不良放行、精度超限和缺失凭据。对小数物料 0.0011 的 5% 向上取到 0.0001。旧记录不补填抽样结论。
- PostgreSQL 多连接使用 pg_blocking_pids 或 pg_locks 验证实际等待。另一判定先消耗待检份额，超剩余请求拒绝。管理锁内撤销货主范围，等待中的请求和已成功命令重放均返回 404。过账后回滚无质量记录，重试只有一次用户审计。相同信封改凭据拒绝。
- backend 内 `pytest -vv --tb=short tests/test_p0007_inspection.py tests/test_p0007_putaway.py tests/test_p00051_migration_upgrade.py tests/test_p00055_freeze_quality.py tests/test_p00055_serial_trace.py tests/test_p00051_http_returns_inventory.py tests/test_w4_4_1_returns.py tests/test_w4_4_counting_returns.py tests/test_p0007_shelf_life.py` 首轮 118 通过，加入撤权、回滚、最小精度后 121 通过。随后新增按身份重读及队列筛选。前后套件重叠，不累计。
- `make lint capabilities docs-check contract` 通过，契约 83 项。`make web-check web-build` 通过，Vitest 44 项，构建有包体积提示。独立浏览器库升级至 0055 后，从 web 分别执行 `npx playwright test e2e/p0007-inspection.spec.ts --reporter=list` 及同命令的 p0007-putaway.spec.ts，均 1 通过。真实录入 6 件，4 件按 30% 实检 2 件后放行，余 2 件全检发现 1 件不合格并均隔离。实际余额为可用 4、隔离 2、待检 0。[检验画面](inspection.png)。
- 最终版本在 factoryflow_test_codex 上按上述 pytest 命令追加 `tests/test_p00063_authz.py tests/test_p00063_query.py tests/test_p00061_console_correctness.py` 整组重跑，160 通过。Chromium 额外执行 e2e/console.spec.ts 9 通过。只读复核试用库 0043、5 行，8090 未见监听。空库和 0017 升级测试不能替代最终 0043、0045 升级及恢复对账。
