# 0067 逆向物流工程验证

2026-12-23，p0007-codex，原产品 6ba7188。对应本文件首次提交中的实现。Python 3.12.12、PostgreSQL 16.16、
Node 22.22、Playwright Chromium。独立容器 ff-ret67，映射 55467，测试、旧版升级和浏览器分库。
不连接试用环境。本文未宣告独立技术验收。

## 旧版在办单

用 git archive 6ba7188 backend 解出后端，保持源码和对应版本的测试夹具一起使用。新建单独 PostgreSQL
空库，名称以 factoryflow_test_ 开始、以 _reverse_upgrade 结束。两项数据库环境变量仅指向该库。
PY 和 SCRIPT 分别是当前后端虚拟环境 Python 和 [upgrade.py](upgrade.py) 的绝对路径，OLD 为解出目录。
在仓库根目录执行以下命令，两阶段均为 exit 0。

```bash
set -eo pipefail
(cd "$OLD/backend"
 export PYTHONPATH="$PWD/src:$PWD/tests"
 "$PY" -m alembic upgrade head
 "$PY" "$SCRIPT" seed)
(cd backend
 export PYTHONPATH="$PWD/src:$PWD/tests"
 "$PY" "$SCRIPT" upgrade)
```

0066 真实收货上架、装箱发运、部分退回和仅批准退供。升级后对原 16 表全列逐行比较。
退货单、行、实收、发运、发运行、逆向单、明细各 1，余额 5、库存身份 3、流水 9、过账命令 6、
预占组和切片各 1、冻结 0、审计 60、批准 1，全部一致。旧实收 2 续收至 4，两次分别检验、恢复并关闭。
旧退供批准尝试预占返回 409，取消仍保留批准，无退供扣减。另测空库及 0017 升级。

## 岗位和异常

- make capabilities docs-check web-check web-build，155 能力、文档检查、类型、ESLint、21 文件 54 项和构建通过。
  保留构建大包提示。make lint contract 编译及 83 条对端契约通过，保留测试客户端弃用警告。
- 以 FFWMS_E2E_CONTAINER=ff-ret67、FFWMS_E2E_DB=factoryflow_e2e_ret67、FFWMS_E2E_PORT=18167 和同一专用库配置运行
  bash web/e2e/prepare-db.sh，随后 web 下执行 node_modules/.bin/playwright test e2e/p0007-{production,reverse}.spec.ts --reporter=list。
  2 passed，exit 0，另查服务日志无 Traceback。[经办分批实收和质检](customer.png)，[退供经办及独立批准后交接](supplier.png)。
  原 10 发出 3，退货在隔离位分 1 和 2 接收。原位退供拣出 2 后仍在手 7、占用 2，实交后 5、占用 0。
- backend 下 .venv/bin/pytest -vv --tb=short tests/test_p0007_reverse.py tests/test_w4_5_reverse_documents.py tests/test_p00051_migration_upgrade.py
  在锁内补充旧入口人员重校前 36 passed，exit 0。并发用 pg_locks 确认等待，同一已发 5 两次申请 3，后者只能见剩余 2。
  发运在真实 post 后注入中断，整笔回滚再重试。检验人员撤出货主范围后重放被拒。批准报废和返工互斥。
  WMS 线边送 10、消耗 3、原托留 5、散件退 2，余 5 消耗后原单仍占 2 可再供。
- 两批重量测试 test_fractional_batch_returns_never_cross_lots 和跨生命周期 test_a2_forward_then_reverse_loop 复跑通过。
  前者错批拒绝后隔离 2.125、1.0625 KG。后者保留原发运 60，退回 20、恢复 15、独立批准报废 5，净在手 155。

## 发现与回归

首轮 10 项失败涉及能力准入、旧无来源正例、原批次不一致和旧质检。补齐受控准入、真实原发运及无来源拒绝用例，
修复后相关 124 项通过。能力矩阵首轮 501 通过、1 失败，原因是分支输入又声明顶层字段。改为完整分支，
Web 仅在所有输入分支均声明命令号时注入。RET 矩阵复测通过。浏览器曾遇到加载空值、重复文字和双字按钮空格，
并查到收货列表为空时提前读取来源，已分别修复并复测。旧跨生命周期直接报废待检量被正确拒绝，
用例改为先真实转不合格并核实原身份，再凭批准扣减，保留原守恒、流水与审计断言。单跑跨仓序列场景暴露
受控 EA 单位未初始化，夹具已改为主动检查建立。后续专项结果见下方或交接增量。

## 收口增量

- 定向回归（backend 下 .venv/bin/pytest -vv --tb=short）如下。首组 178 通过、4 失败、2 警告，exit 1。
  除上述 A2 直接报废，另外三项是把静态令牌的已验证主体当成了本地人员账号。按受信签发者区分，
  静态授权沿用原签名上下文与整单作用域，数据库人员仍在锁内重查当前角色及范围。
  第二组包含全部四项失败和人员撤权等，43 通过、1 警告、exit 0。第三组 97 通过、1 警告、exit 0，
  包含全流程序列件、跨仓部分到达、返源及损失、补货与保护、任务授权、生产预占。三组有交叉，不合计。
- 最后一次旧版升级复验 exit 0。整体 CI 和持续工厂验证另行登记。

```bash
.venv/bin/pytest -vv --tb=short tests/test_cross_lifecycle.py tests/test_p00051_http_returns_inventory.py tests/test_p0007_reverse.py tests/test_p0007_packing.py tests/test_p00055_serial_trace.py tests/test_w4_4_1_returns.py tests/test_returns.py tests/test_w4_2a_write_authorization.py tests/test_recovery.py::test_b1_duplicate_return_receipt_is_idempotent tests/test_p0007_production_{execution,notice,settlement}.py tests/test_w4_5_reverse_documents.py tests/test_p00051_migration_upgrade.py tests/test_p0007_inspection.py
.venv/bin/pytest -vv --tb=short tests/test_w4_2a_write_authorization.py tests/test_cross_lifecycle.py::test_a2_forward_then_reverse_loop tests/test_returns.py::test_fractional_batch_returns_never_cross_lots tests/test_p0007_reverse.py tests/test_p00051_http_returns_inventory.py
.venv/bin/pytest -vv --tb=short tests/test_p00055_cross_warehouse.py tests/test_transfer_transit.py tests/test_p0007_replenishment.py tests/test_p0007_production_reservation.py tests/test_p00051_http_movement.py tests/test_p00053_resources.py tests/test_w4_2b_task_authorization.py
```

## 逆向交付完整 CI

2026-12-23 从产品提交 2e2c287459f20abfafc7feb7a3c726ad8b61eba9 以 git archive 展开独立快照，
复用隔离虚拟环境，将 PYTHONPATH 显式指向快照 backend/src，确认导入路径后运行。
独立 PostgreSQL 16.16，factoryflow_test_ret67_ci，0067，PYTEST_ADDOPTS=-vv，执行 make ci 退出 0。
编译、文档与能力检查均通过，RCS 通用合同 83 passed（1 warning），后端 2133 passed（21 warnings，1946.30 秒）。
保留既有告警，包括 putback_service.py 中空主键的 SQLAlchemy 提示。仅对应逆向快照，不覆盖后续库内等提交。
