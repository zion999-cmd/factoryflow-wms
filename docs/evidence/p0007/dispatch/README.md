# 出库现场复核、装卸与发运

2026-12-16，受测代码为 5bf13ab 之后与本记录同次提交的 0051 增量。使用[基线隔离配置](../baseline/README.md)和合成单据。[操作说明](../../../help/capabilities/outbound-dispatch.md)列出岗位授权和版本参数。

- 直发的既有浏览器 D 场景继续执行。同样的真实入库上架、制单、预占、拣货及 4 件装箱封箱流程另跑复核模式。核实发运前无放行按钮，逐行输入实物编码和实数，装车后无撤销草稿入口。实际卸车换车，再次复核、装车，SQL 校验五条 admin 记录，装卸前后流水不变。[装车后](loaded.png)及[发运后](shipped.png)均来自复测，10 件扣 4 余 6，箱内余额与预占归零，原占用履行 4。
- 真实 HTTP 的两行发运含一箱和散件。拒绝跨货主、缺行、重复、错物、错载具、错箱、错批次或序列及差 0.0001 的实数。发运过账新增两行出库流水。重复命令和重复发运不再次扣减。变更发运要求使原审批失效。卸车后旧版撤销、旧车次延迟发运均被拒绝。核对执行者、原单、余额、流水、占用和审计。
- 用 PostgreSQL pg_locks 确认两个请求均在事务锁后等待。先装车者成功，另一辆车返回冲突，交接记录仅一条。测试库临时约束拒绝写入时未留下现场证据，解除后原请求可重试。撤销原货主授权后重放与装车均被拒绝。
- 初次能力检查发现缺操作指南，补齐后重检。测试最初假定首发响应也有 replayed，按实际网关契约分别核对首发和重放。历史 E 场景曾按最后一个选择器找优先级，增加发运要求后该定位失效，改用字段名称，保留全部业务断言。

## 复测

在 backend 运行下列命令，154 项通过，含空库到 0051 和带库存历史库逐版升级快照对比。另在独立专库单跑 test_p0007_dispatch.py 六项通过，已计入关联回归。

```bash
.venv/bin/pytest -vv --tb=short tests/test_outbound.py tests/test_p00051_http_outbound.py tests/test_p00051_migration_upgrade.py tests/test_p00052_task_and_ship_gate.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_p0007_disposition.py tests/test_p0007_dispatch.py tests/test_p0007_document_review.py tests/test_p0007_fulfilment.py tests/test_p0007_packing.py tests/test_p0007_pick_evidence.py tests/test_p0007_remaining.py tests/test_w4_1b1_ship_authorization.py tests/test_w4_3_outbound_movement.py
```

根目录 make lint capabilities docs-check contract 通过，124 项契约注册，C1 至 C26 验证通过，契约测试 83 通过。make web-check web-build 通过，Vitest 33 项。浏览器定位调整后又执行 npx tsc -b --noEmit 和 npm run lint。按隔离基线逐文件准备浏览器库，在 web 执行 npx playwright test e2e/文件名.spec.ts，console-outbound、console、p0007-review 共 11 项通过。原工作树干净，试用库只读核对 0043 和 5 行库存。此处验证操作人员录入的现场事实，未对接真实车辆或客户系统。
