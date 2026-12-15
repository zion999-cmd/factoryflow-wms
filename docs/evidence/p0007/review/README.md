# P0007 入出库业务审批验证

2026-12-16。受测源码与本记录同次提交，父提交 0174fef。环境与[隔离基线](../baseline/README.md)一致。0047 为两类单据增加可空制单及责任主体，新建规则、申请与动作表。历史单据不猜测制单人。已有审批和库存余额均不迁入新表。降级发现已生成审批或制单事实时拒绝丢弃，应从升级前备份恢复。

## 后端与契约

在 backend 运行以下命令。使用独立容器 55437 的 factoryflow_test_codex。175 项通过，包含空库及旧版迁移、0045 与 0046 逐表快照比较，另在 factoryflow_test_codex_review 运行前三个文件共 32 项通过，数量重叠。

```bash
.venv/bin/pytest -vv --tb=short tests/test_p0007_document_review.py tests/test_p00051_approval_authorization.py tests/test_p00061_console_correctness.py tests/test_p00051_migration_upgrade.py tests/test_p00051_approvals.py tests/test_p00051_http_outbound.py tests/test_p00051_http_contract.py tests/test_p0007_review_guards.py tests/test_p0007_review_concurrency.py tests/test_p0007_foundation.py tests/test_p0007_packing.py tests/test_outbound.py tests/test_inbound_capabilities.py tests/test_inbound_receiving.py
```

- 入库行量 4 EA 可直接下达，5 EA 起需审。未经批准立即下达失败，事务不残留草稿。逐级签核后仍为草稿，独立下发后才记录执行。出库普通与波次分配均不能越过审批。取消未执行单据时待办失效。
- 送审、催办、撤回、重提、驳回及再次重提保留历史。更改单据后旧批准不可执行，规则影响变化使预览过期。停用岗位后原人不能签核，启用替代规则后重提。相同命令只保留一次申请，缩小授权后重放拒绝。两连接分别先排队撤回和先排队批准，pg_locks 同一管理锁确认两个等待 PID 和持有者，再放行。仅先到动作成功，申请记录两条事件，无下达。
- 首轮扩大回归 594 通过、1 失败。测试经办人按注册表动态授予所有权限，注册业务审批后兼具强制审批查看和签核权。保留原越权期望并将无签核经办人与有权审批者分别验证。新用例曾误预期缺权限返回 403，核对网关隐藏未授权契约使用 404 后改为精确断言。独立审批岗实测发现旧列表缺 SQL 组合函数导入，已修复，并验证双货主的完整覆盖与部分覆盖。未更改令牌签发、消费或委托规则。
- make lint capabilities docs-check contract 通过。首次目录检查指出 C23、C25 缺八行，已补入。注册表 119，STANDARD 75，AI 运行时无新增授权。协议 83 通过，既有依赖告警保留。

## 浏览器

make web-check web-build 通过，Vitest 28 项。前端首次 ESLint 报全角空格已纠正，保留原分包警告。各文件按基线先核实独立容器和 URL，再用 web/e2e/prepare-db.sh 初始化 factoryflow_e2e_codex。项目内置 Chromium 连接 18072，禁用复用正在运行的服务。

- 运行 npx playwright test e2e/p0007-review.spec.ts --reporter=list。通过管理 API 准备授权人员，实际页面应用规则、制单、送审、换人核实物料 6 EA、审批、再换人下发。审批后查询仍为 draft，下发后为 open，三条业务动作依次为申请、独立签核、原制单人下发，仓库库存行仍为零。首次断言通过但服务日志有旧列表 500，不作通过依据。补服务端错误响应监测和列表断言后重测通过。
- [独立签核](review.png)与[下达时间线](dispatch.png)均来自内建验收账号和临时业务数据。
- 同环境 console.spec.ts 的 8 项及 console-outbound.spec.ts 的 1 项通过。包括原强制审批、核销、装箱、短拣旧断言和撤单。短拣的旧状态断言允许两种结果，不能据此认定余量正确。新增专项已复现错误，后续单独修复。
- p0007-acceptance.spec.ts 三项通过，含 2400 库位导出、两岗位协作与受限导出。以上四个文件共 13 项通过，日志未见服务端异常。对审批专项单独重跑一次以屏蔽截图时的抽屉切换动画，仍通过。OpenAPI 生成报告原有 health 操作名重复告警。
