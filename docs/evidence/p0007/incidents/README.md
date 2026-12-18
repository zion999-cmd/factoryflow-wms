# 库存异常、实际核销与处置

2026-12-18。dab0eab 后引入 0060 的本提交。使用[基线](../baseline/README.md)的独立 PostgreSQL 16 容器、Python 3.12、Node 22 和 Chromium。仅使用测试数据。

## 服务端实测

在 backend 分别执行以下命令。

- factoryflow_test_codex_remaining 上 `pytest -vv --tb=short tests/test_p00051_migration_upgrade.py` 2 通过，断言迁移至 0060。未替代最终安装升级和历史对账。
- 同库 `pytest -vv --tb=short tests/test_p0007_incidents.py tests/test_p0007_production_execution.py` 13 通过。登记冻结不改余额及流水，重放不重复冻结，责任转交、独立判定、原案查阅范围、部分及全部普通解冻拒绝、拒绝强制整托搬运、退回重查旧授权失效、篡改数量即使另经审批仍拒绝。两笔 4 件和 3 件的异常仅解除前者，后者 3 件继续受保护。事务回滚无残留。真实多连接通过 pg_blocking_pids 证明锁等待，第二人重复提交旧版被拒绝。
- factoryflow_test_codex 上 `pytest -vv --tb=short tests/test_p00051_capability_http_matrix.py tests/test_p00051_http_counting.py tests/test_p00051_http_returns_inventory.py tests/test_p00052_hu_types_carriers.py tests/test_p00055_freeze_quality.py tests/test_p0007_incidents.py tests/test_p0007_packing.py tests/test_returns.py tests/test_w4_4_1_returns.py tests/test_w4_4_counting_returns.py tests/test_w4_5_reverse_documents.py` 141 通过，含以下整改后的回归。未修改旧断言。
- `make lint capabilities docs-check contract` 通过，契约 83 项。试用库只读核实 0043、5 行，8090 无监听。main 和 p0006.3 未修改。

## 复现与整改

1. 无审批和重复已消费审批由既有 HTTP 错误映射返回 400 approval_invalid。新增反例最初按 403 或内部大写代码断言，核对真实对外契约后校正。核销命令额外存储异常经办权限供查询、重放复核。
2. 已部分冻结的 10 件在库 4 件异常，创建实盘后库位有活动盘点范围，没有新增盘点冻结。修复前核销竟返回 200。修复后在有效盘点范围补充校验，核销拒绝，原案冻结、4 件保护和批准未丢失，无逆向单，取消盘点后同一审批执行一次，在手 6。旧的显式盘点冻结优先，保持原 ReturnError 与 count_freeze 原因。最初回归 134 通过、2 失败，分别是旧错误类型变化和先运行逆向造数后触发装箱全局不变量。恢复错误类型，按仓库文件顺序把装箱放回逆向反例前，完整重跑。
3. 前端初次类型检查发现未识别动作可能无名称，已过滤该动作。导航清单增加已实现的库存异常入口，保留所有旧项。首次浏览器定位“待独立审批”匹配两段文案，调整为精确定位状态标签。

## 岗位实测

`make web-check web-build` 通过，Vitest 52 项。独立 factoryflow_e2e_codex 以 web 为工作目录运行 `npx playwright test e2e/p0007-incidents.spec.ts --reporter=list` 1 通过。三账号实收上架 10 件、报告破损 4 件、调查、独立判定报废、独立审批、离开再打开原案恢复申请、核销、现场交接、关闭。核对核销前在手 10 冻结 4，核销后在手 6 冻结 0，恰好一笔 -4 流水，处置前不允许关闭。原 `e2e/console.spec.ts` 同命令 9 通过。截图在独立工作树 tmp/codex/browser/p0007-incidents/screenshots/posted.png 和 closed.png，可用专项复现。

## 限制

首批仅覆盖有可冻结在库数量、判定恢复与报废。未将生产退回、运输异常、盘盈亏等既有事实自动转为异常单，未完成换装、供应商退货、维修、冲销和损耗经营分析等后续场景。不得以本次结果替代全链路验收。

## 保护查询和人工释放

2026-12-18，基于 be6baf1 的本提交，head 0060。库存保护原页未指定仓库，使用错误的返回字段和释放数量，旧服务在仓主过滤前截断。读取改用 CAP-INV-017，旧入口仍保留多货主显式指定规则。原部分释放在关闭自动刷新时会先丢弃未落库的缓存变化，现在核对唯一实际切片并同事务更新缓存，释放全部走既有服务。

- 在 backend 的 factoryflow_test_codex 上执行 `pytest -vv --tb=short tests/test_p00055_freeze_quality.py tests/test_p00061_console_correctness.py tests/test_p00062_designer.py tests/test_p0007_incidents.py tests/test_p0007_inventory_protection.py`，109 通过。初次回归旧公斤保护 2.5 被新整数校验拒绝，校验已放回人工录入入口。没有放宽原物料约束。含冻结、质量、Designer、仓库与货主隔离、整范围拒绝、库存异常。
- 新增撤权反例后，factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_inventory_protection.py`，4 通过。先创建 1 条仍有效和 201 条后续已释放的真实记录，历史列表共 202 条，第 201 条后仍能查到首笔，旧接口也返回该有效记录。双连接通过 pg_blocking_pids 确认等待，原余量 7，第一人释放 2 后第二人按旧余量重提被拒绝，保护及余额均为 5。撤权后原命令重放 404。
- `make lint capabilities docs-check contract` 通过，83 项契约。保护环境只读确认同前。Web 类型、Lint、Vitest 53 项及构建通过。web 中使用独立浏览器库执行 `npx playwright test e2e/p0007-protection.spec.ts --reporter=list` 和相同命令的 p0007-incidents.spec.ts 各 1 通过。在手 10 先人工冻结 6，释放 2 后余 4，释放剩余查看已解冻历史，最终在手 10 冻结 0。异常行没有解冻按钮，可下钻实际原案。截图见 tmp/codex/browser/p0007-protection/screenshots/manual.png。
