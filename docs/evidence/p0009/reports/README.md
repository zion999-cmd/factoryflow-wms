# 第五阶段 · 报表及企业对账验证

## 受控报表设计与查询

起点 027cdc2，复现版本以本节首次提交为准。2026-12-29 在统一 TEST、PostgreSQL 16、迁移 0081，通过现有 HTTP、SQLAlchemy、浏览器和 Web 工具验证。所有重置 TEST 的命令串行运行。此部分不改变数据库结构。

- 用两行采购需求 10 和 6、先收 2 核对入库达成 12.50%，实到与实际接收独立统计。下钻两行并只请求第一页一行，分别核查 CSV 标题、工作簿列序、实际合计与比率。期间内补收使旧汇总失效，下钻和文件均冲突。
- 目录全部主题通过真实账号调用明细和汇总。空主题只验证查询可执行，不代表每种业务均在本次造数。另以 EA 10+6、KG 2 的收货上架验证严格分单位，已核实分组可下钻，单次事务中构造一条无法核准的余额后同单位期末整体未知，回滚恢复摘要。HTTP 调用与写锁探针分离。
- 货主越界拒绝，切至授权空货主无数据，撤销入库读权后新查询、原回执和同命令重放均拒绝，实时库存查询仍可用。拒绝内部行键、非法排序、未授权列、公式列名及错误分组。
- 首轮工具返回 1，历史单位列重复绑定导致内部错误，已消除重复绑定。测试中的收货明细将实到误作应收，改为两主题分别核对。首次文档检查返回 2，补充覆盖表契约行并同步数字。首次浏览器返回 1（三项通过），真实搜索“容器”找不到中文分组，已改用标签过滤。

后端最终 30 项通过，进程退出码 0。命令如下。

```sh
./wms test -vv --tb=short tests/test_p0009_report_design.py tests/test_p0007_metrics.py tests/test_p0009_roles.py tests/test_p0007_stock_history.py tests/test_p0007_profile.py tests/test_p0007_reports.py
```

以上覆盖原指标、岗位目录、历史截止、库存档案、在途待核双仓权限与授权回执。未执行全量 CI，最终统一运行。

前端与文档退出码均为 0，类型、ESLint、88 项 Vitest、构建与 Chromium 4 项通过。合成库存岗位按物料和容器交叉分组，重命名，下载完整 CSV，实读并下钻核实 13 EA。浏览器上架夹具为散件，本次未以此证明带容器业务。[截图](designer.png)中悬浮助手与表头右侧按钮局部重叠，纳入第七阶段统一体验检查。工作簿内容由 HTTP 测试用 openpyxl 重新打开核对。

```sh
backend/.venv/bin/python tools/wms-ops/permission_matrix.py && make capabilities docs-check lint && ./wms web-check
./wms browser --build e2e/p0009-design.spec.ts e2e/p0007-history.spec.ts e2e/p0007-metrics.spec.ts
```

## 0082 · 共享定义、个人文件和计划执行

代码基线 bff41959440763d9f6560c25763872c10454b088，结果对应本节首次提交。新增 report_revision、report_run 仅记录定义与文件证据，不改写业务表。统一 DEV 切换前仍为 0081。后台命令在 TEST 通过 HTTP 以真实限定服务账号执行，未在 DEV 常驻调度。

- 0081 旧版由 git archive 取出独立源代码和测试模块，确认模块路径及版本，按原岗位创建采购、收货 6、上架在办及受控查询回执。0082 升级前后按表逐行比较，库存快照亦逐项比较。主体 1、命令 2、审计 16、入库单及实收各 1、上架待办和任务行各 1、来源 6、余额 1、流水 1。旧账号可重读原回执，实时查询摘要相同，新模板库为空。旧账号未获新增设计权，拒绝创建，数据库无版本。完成原上架后库位 6、全仓 6、流水 3，位置变化令旧摘要失效。
- 兼容验证首轮退出 1，测试把缺少合约基础权限的响应误定为 403。原网关会隐藏契约并返回 404，已按原规则核实并新增零写入断言。复测同时覆盖原 0080 → 0081 在办接续，2 项通过，退出 0。版本对比库通过既有临时库夹具回收。
- 共享定义由发布人撤回后，无权方旧目录命令拒读。其他岗位不能下载作者的文件，自己生成时按本人过滤。撤销主题或设计权限后重新校验本人回执。过期定义和过期排程版本拒绝。每次生成对照版本、实际截止、行数及 SHA-256。
- 并发测试以文件计算结束事件为屏障，在独立连接上撤销签发人的报表设计权、撤销工作服务的库存权、暂停生成。分别断言待核实、403、409，三种均无新文件。一次性成功后停止，定期成功后换票，重复命令不会重复生成。未通过静态等待判定业务成功。
- 浏览器真实岗位保存共享模板、载入并按此版生成。下载本人历史文件与初次交叉表查询 CSV 逐字节相同，重新运行、核对 13 EA 和下钻。退出 0，[截图](library.png)。排程用服务主体通过 HTTP 验证，本次浏览器没有人工启动守护进程。

```sh
./wms test -v -s --tb=short tests/p0009_event_upgrade.py tests/p0009_report_upgrade.py
./wms test -vv --tb=short tests/test_p0009_report_library.py tests/test_p0009_roles.py tests/test_p0008_duty.py tests/test_p0008_receipt_access.py tests/test_p0009_report_design.py tests/test_p00051_migration_upgrade.py
backend/.venv/bin/python tools/wms-ops/permission_matrix.py && make capabilities docs-check lint && ./wms web-check
./wms browser --build e2e/p0009-design.spec.ts
```

最终后端 40 项通过，退出 0，包含原值守与回执回归、空库安装和 0017 带数据升级。另验证审计写入失败返回 500，原票据仍然可领，本人无文件，原命令重试并幂等回放后只有一份结果。契约、文档、编译、TypeScript、ESLint、88 项 Vitest、构建与专项浏览器均退出 0。统一实例仅 DEV 0081、TEST 0082 和维护库 postgres，TEST 结束后其他连接 0、等待锁 0；DEV 健康检查 ready。

## 标准作业报表

基于 6420d95，沿用 0082。首轮额外主题查询退出 1，增值工作使用 JSON 类型而非 PostgreSQL 专属 JSONB 取值接口，改用 SQLAlchemy as_string 后 10 项专项通过、退出 0。包含以下独立断言。

- 真实原桶 10，第一次交接 10、实际消耗 4、退回 6，再备料并送达 6。按工单累计备料和送达各 16，交接 10，仓储出账及实际消耗各 4。按物料净额入 10 出 4，容器与库位结存 6，当前在手 6 预占 6。
- 跨仓调拨 10，接收并过账 4。原仓净变化 −4、现存 6，目标仓净变化 +4、现存 4。越库分流 6，余量待上架 4，实际拣货、发运均为 0，库存仍 10、预占 6。
- 组套消耗 9、产出 3，整笔撤销后三个物料各自净额 0，余额 10、10、0。增值组合包装按各行核实计划、确认与过账，实存总量 20。独立审批后盘亏 3、盘盈 0，已盘与应盘逐项相符。

最终回归后端 33 项、前端单元 88 项、类型检查、ESLint、契约、文档、构建和 Chromium 1 项，退出码均为 0。浏览器同时核实仅库存读取的岗位能选组套过账，看不到生产领退主题。测试账户另有模板设计与共享权。

```sh
./wms test -vv --tb=short tests/test_p0009_report_design.py tests/test_p0009_report_operations.py tests/test_p0009_events.py tests/test_p0009_report_library.py tests/test_p0009_roles.py
backend/.venv/bin/python tools/wms-ops/permission_matrix.py && make capabilities docs-check lint && ./wms web-check
./wms browser --build e2e/p0009-design.spec.ts
```
