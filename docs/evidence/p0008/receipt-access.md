# P0008 · 历史命令的动态授权

2026-12-29，p0008-v1，从 207a7e379b0253c4cd407c4cba91c0c49cadee0b 接续，原产品 a5ad208。按 D0053 定点整改。角色模板、能力编号、对外请求与回执结构未扩张。下列均使用隔离的合成数据。

## 原版事实

在 0076 的 backend 下用 tests/p0008_receipts_live.py 启动两个 Uvicorn 子进程，独立连接真实 PostgreSQL 16.16。测试按原模板建立人员及受限服务，登录后经第一进程发布补货排程、领取票据或查询。用正式身份服务变更岗位权限并提交。第二进程查 /v1/auth/me 证明仍持原调度权，再比较新命令、GET /v1/commands/{ref} 和同号同载荷 POST /v1/capabilities/{id}。普通回归使用真实数据库凭据验证器和 FastAPI TestClient。无运行中的业务写锁跨测试会话调用 HTTP。

|受影响回执|权限变化|原版新请求|原版回读、重放|整改后回读、重放|
|---|---|---|---|---|
|SCH-001 补货列表|保留 schedule.read，撤 task.write|403|200、200|403、403|
|SCH-001 发布预览|保留 schedule.read 和补货权，撤 strategy.manage|403|200、200|403、403|
|SCH-003 到期票据|保留 schedule.run，撤 task.write|403|200、200|403、403|
|OPEN-001 有销售预占的期初预演|撤 outbound.read|403|200、200|403、403|
|KB-001 查询本人原先可见的 WEB-003|保留 copilot.use，撤 stock.read|匹配 0 条|200、200，原命中仍可见|403、403|
|AIM-004 远程模型发送说明|保留 copilot.use，撤 copilot.remote|available 为假|200、200，原授权说明仍可见|403、403|

最后一项只替换外网传输，沿用既有模型发布夹具，未向云端发送。确认旧说明仍可见，不据此推断已执行外发。知识测试另核对越过末页时总数造成的披露及与命中无关的撤权。

- plantschrbefore，两个脚本 8 失败、退出 1。双进程和进程内各三组调度均复现，旧库所存权限仅 schedule.read 或 schedule.run。另复现知识检索。第八项准备销售单的测试账号没有建单权限，404 并未到达目标断言。改由原有具备销售建单权限的独立人员准备来源，另用最小权限人员预演。
- plantschrmore，期初及模型两项均在目标断言实得 200、200，2 失败、退出 1。禁止借由此问题推断曾有库存改写。
- 第一版修复后 plantschrfirst 22 过、退出 0。plantschredge 4 过、1 失败、退出 1。撤销委托已注销旧会话，委托重建后复用旧会话实得 401。保留旧会话 401 验证，增加新会话可发新查询但不能读原委托回执的 403 验证。plantschrdeleg 1 过、退出 0。
- plantschrwait，先令第一请求停在记录审计、提交之前。第二请求已通过认证，在 PostgreSQL 上由 pg_blocking_pids 证明正在等待同一命令的持有者。此时撤销 task.write 并提交，再放行首请求。首请求已获准，副本在等待后仍以先前身份返回 200。1 失败、退出 1。复用 locked_access 的实时授权检查后 plantschrwaitfix 首请求 200、副本 403 且无结果字段、后续查询与重放均 403，1 过、退出 0。超时只用于中止无进展等待。

## 核查结论

从 6f5b974 和 207a7e3 对 docs/contracts/capability-manifest.json 按 capability_id 作差得新增 29 项。核对注册、处理器、实际条件和命令取回路径。下表是源码分类，定向反例见上表，不声称每项都独立跑遍各终端。

|新增组|核对结果|
|---|---|
|SCH-001 至 005|原网关只给 002、004、005 保存 duty.rights。五项现在共用 duty.authorize、契约动作和当前仓货主检查。保存业务种类与动作，缺失来源的旧读即使无票也拒绝。旧写只接受自身结果、主体、范围和快照可交叉核实的事实。|
|OPEN-001 至 003|001 原先漏了预演关联订单的读权。002 旧版已保存独立过账所需动态权限。两项现在同时核对已验证的控制数和原权限。非负数量、逐行凭证及汇总一致由原开仓规则保证。003 沿用契约与数据范围。|
|KB-001 至 003|001 按角色及契约过滤，连本页外命中对 total 也有贡献。留存命中的权限来源标识，按当前可见目录和原快照同时核验。无旧命中证明拒绝。002、003 已复核全局管理及本人条件。|
|AIM-001 至 004|004 原先漏远程授权，现按已披露的远程属性复核。旧版可从原可用说明明确证明的仍校验实时条件。001 至 003 继续核实管理岗、全局和本人。|
|IE-006、007，OUT-022|补货列表、实物确认和波次接续所需权限由各自契约覆盖，007 另有本人和回执范围校验。|
|ANA-002、RES-015，KIT-001、002，VAS-001 至 004，XD-001 至 003|对照分类、策略、成套、增值作业、越库处理器，未发现同类按业务种类缺存附加权限的入口。保留独立审批、现场及资源范围规则。|

命令原始摘要只校验同号载荷，不能用于反推来源。0077 向 api_command 增加可空 JSON 列 receipt_basis，没有重写历史。网关在原命令事务中同时保存权限全集与必要的补充依据。外部不能通过请求指定存储依据。读取与重放须同时满足当前契约、当前业务条件、原权限、主体与委托及范围，争用返回前复验数据库会话。对账及切换见[指南](../../help/P0008-operations.md)。

## 运行记录

- 早期专项在本轮独立测试容器 55499 运行，前一轮相关回归 plantschrreg 173 过、213.48 秒、退出 0，不含随后新增的并发断言。初次两轮升级测试各以四条旧调度命令核对后接班，均退出 0。
- 03:25:26 本机时间，并行初始化时原测试容器 /dev/shm 64 MiB 分配 32 MiB 失败，PostgreSQL 工作进程退出，实例自动恢复。plantschrup3 为 1 个设置错误、退出 1，plantschrfinal 为 54 过、120 个错误、退出 1。这两组不计作通过。恢复后查询 pg_is_in_recovery() 为假，本轮库前缀下连接及锁均为 0。
- 最终另建本机 127.0.0.1:55671 的独立容器，使用同一镜像 sha256:a026aff735540e5492c2ac4a782edd7dffa9b3b816dbda710d63b7a84f2c9b82，PostgreSQL 16.16，512 MiB 共享内存。各组使用不同新库，两轮完整 CI 串行执行。双 URL 均指定同一组 factoryflow_test_v1_plantschr 前缀的回环专库，PYTHONPATH 绑定该版本 backend/src、backend/tests 及 cli/src。每组原始日志单独落盘并记录命令退出码。

## 0077 专项与升级结果

- plantschrreg77，以下命令在 backend 目录执行，174 项通过、211.88 秒、退出 0，含两个真实 API 进程、调度、回执、撤权、盘点、风险、期初、模型、知识、策略、波次、补货、身份、竞争、审批与空库及旧库升级。

```bash
.venv/bin/python -m pytest -vv --tb=short tests/p0008_receipts_live.py tests/test_p0008_{receipt_access,duty,cycle,patrol,opening,models,knowledge,replenishment,waves,strategy,route,roles,copilot_access,action_receipts}.py tests/test_p00051_{command_and_races,http_refusals,third_review,migration_upgrade}.py
```

- plantschrup4，git archive 207a7e3 backend，只有 p0008_receipt_upgrade.py 和 test_p0008_receipt_access.py 两个测试文件从本版复制到旧版 tests。旧版目录内执行 python -m pytest -vv --tb=short tests/p0008_receipt_upgrade.py。2 过，10.42 秒。然后在本版 backend 目录绑定同一库，执行 python tests/p0008_receipt_upgrade.py，组合退出 0。新进程不运行清库夹具。
- 0076 的七条命令与在办排程来自正式接口。除版本表及新增列，130 张表逐行相同，其中 26 张非空，所有旧行依据列为 NULL。主管列表、影响预演、服务取票和旧知识检索未保存完整依据，原用户重新登录仍不能取回或重放。两种旧期初预演分开验证，原快照缺出库读权且控制数有预占的拒绝，无预占且原权限充足的仍可查。发布单原事实充分，旧命令可读且重放标志为真。用新命令领取相同到期版本，续派一次后无到期任务。值守记录两条、仓储任务一条，原命令、余额、流水及身份不变。

## 迁移保护与浏览器复验

- 独立 Chromium 库 factoryflow_e2e_v1_schrweb，web 目录执行 `bash e2e/prepare-db.sh && npm run e2e -- e2e/p0008-duty.spec.ts e2e/p0008-opening.spec.ts e2e/p0008-knowledge.spec.ts`。3 过，47.3 秒，退出 0。覆盖值守派工、重启与暂停、期初建账及冻结、知识发布与检索。使用既有前端产物，未改动 Web。撤权与并发的判据来自 HTTP 和数据库。
- 首版 653e7d9 的完整 CI 在旧版库存身份、收货差异两处降级保护测试失败。plantschrdn 单独重现，2 失败，10.45 秒，退出 1。0077 无条件拒绝，导致无命令库无法到达原迁移的拒绝条件。改为在排他表锁内核实 api_command 为空才允许回退。既有任何命令都不允许回到旧读取行为，包含依据列全空的旧库。
- plantschrdnfix，在 backend 执行 `.venv/bin/python -m pytest -vv --tb=short tests/test_domain_hardening.py::test_migration_downgrade_refuses_to_drop_identity_data tests/test_inbound_receiving.py::test_downgrade_refuses_to_drop_decided_variances tests/test_p00051_migration_upgrade.py`。保留两条原断言，加空库及旧库存升级共 4 过，38.62 秒，退出 0。
- plantschrup5，复用以上双版本流程，旧程序 2 过，11.73 秒，组合退出 0。七条命令、130 张表、26 张非空表和派工、库存接续结果一致。新增两次尝试降级，分别在只有旧回执及已产生新依据后执行。均由 0077 明确拒绝，拒绝后核实版本及每条命令所有字段不变。

## 主体、范围与执行结果

- 人员 SCH-001 与服务 SCH-003，完整权限时同号重复返回原结果且 replayed 为真，GET 与首次结果一致。另一账号、只撤仓库范围、只撤货主范围分别验证两种读取均为 404。恢复原范围后可读，停用账号后两种读取均为 401。拒绝响应不带 result。
- 委托 Agent 访问人员调度回执或另起调度查询均为 404。用允许委托的 KB-001 验证终止，旧会话 401，重签委托后旧会话仍为 401，新会话新查询 200，但旧委托回执和重放 403。
- 空票据重放保持空结果，新取票才看到新版本。即使仍可取周期盘点票据，也不能在失去补货授权后读取原补货空票。风险巡检和周期盘点空列表分别撤 inbound.read、count.read 后，新查询、历史及同号重放均 403。补货服务在恢复授权后用原票据派工，随后无待派票据。

## 完整回归

使用独立 Git 归档、既有虚拟环境和专库，每次开跑前核实容器身份、端口及目标库尚未创建。执行 `PYTEST_ADDOPTS='-vv --tb=short' make ci`，保留未过滤日志及实际返回码。下列结果按产品提交分列，不能相加。

- 653e7d96d230284f980ea41381a9c2f307654326，plantschrci。契约 83 过。后端 2703 过、3 失败、13 警告，2466.70 秒，pytest 退出 1，make 退出 2。除前述两项外，第三项 test_migration_0064_backfills_what_it_can_and_reports_the_rest 也因 0077 无条件拦截，未能回到 0063。修正后 plantschrbind 单独运行 `.venv/bin/python -m pytest -vv --tb=short tests/test_p0007_binding_proof_backfill.py::test_migration_0064_backfills_what_it_can_and_reports_the_rest`，1 过、9.77 秒，退出 0。三项原测试均未改动。
- 47e53da5bf1560ea63d14e981924e4069904ab83，plantschrci2。新库执行完整 make ci 退出 0，编译、文档、契约目录及岗位矩阵检查通过，216 项契约。契约测试 83 过，0.78 秒，1 条 Starlette 测试客户端弃用警告。后端 2706 过，2260.60 秒，13 条警告，其中 12 条为 TestAdmissionClient 辅助类收集提示，另 1 条为 health 路由的重复 Operation ID。无失败。原三项降级用例及新增 16 项回执测试均在完整回归通过。
- 定向 174 项与浏览器 3 项对应 653e7d9 的应用实现。47e53da 后端变化仅为 0077 降级保护及专用升级验证脚本，应用和 Web 实现不变。未复跑全站浏览器、三厂持续运营或真实云端模型调用。0076 的现场证据仍归原版本。
- 测试结束后在临时实例排除检查会话，业务连接及锁均为 0。核实实例 ID、端口、库清单和自动回收配置后停止本次新建的 55671 实例，保留本地日志。未接入试用库或原验收库。日志含本地环境信息，不随仓库分发。

|本地日志|SHA-256|
|---|---|
|plantschrci2.log|cf6c7d098f0bc4e34235249f479735eddad0b498c574169e079b541ff093a6aa|
|plantschrreg77.log|1630db1899acf668bfc451a292ff9af4120b459ba499c9ff2303d42994afff8e|
|plantschrup5.log|85ddb283af275689cc54df67657e84f653e282d7ff0ae30f3d1617f3cd2fdc1b|
|schrweb.log|4e35c3843e05c6d9f5030a132afac1a282e59be179f9d9bbd54b5e797e614674|
