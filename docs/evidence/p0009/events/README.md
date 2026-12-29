# 第四阶段 · 可重建业务事件

2026-12-29，基于 p0009-enterprise 的 55267e0，以下结果对应本文件同次提交的工作树及注明的中间运行。统一 TEST，PostgreSQL 16，HTTP 网关及真实合成账号。重置套件串行。详见[设计](../../../product/P0009-events.md)、[操作指引](../../../help/capabilities/cap-aud-003-history.md)与[浏览器截图](timeline.png)。

## 原始事实与反例

- 采购收货 10，确认上架后按单据查回收货确认、上架份额、任务、现场证据和三笔流水 −10、+10、+10。每条均可从流水反查。对同一上架命令重放后，重新查询逐项一致，流水和来源记录未增加。另一账号看不到原命令入口，异货主范围内同号查询为空。
- 生产备料 7、送达、交接、消耗 4、退回 3、再次备料 6 并送达。七个动作、七条流水，与生产事件任务和原凭证逐项对应。原桶场景由生产执行回归覆盖整容器及余量处理，三厂连续运营仍须另验。
- 原托 100，部分脱托 40，装 20、撤 20、装 20、实际发运 20。拆分同一拣货证明后只计两条拣货流水。三次装撤事件，对应九条总流水，净减 20。
- 异常独立判定、换装 4 和结案。两笔流水分别 −4、+4，均指向实际换装。盘点少 3，实盘、差异、复核、批准、过账逐级反查。先审批后扣账，审批流程独立回看。质量转换核实 4，正负各 4。停用路由后能回查实际采用的第一版路由与评分。
- ERP、MES 两个独立服务账号对应统一需求 000008，保留两条入站及各自映射版本，权威来源执行，参考来源拒绝。供应消息缺单失败，补单后重试成功，反馈保留第 2、3 版。仅有消息读取权不能查配置发布，撤掉原业务读取权后无法重放和回读。
- 外层事务在写入来源后模拟失败，409，原回执不存在，原时间线、集合标识、来源行数不变。恢复后原命令执行一次。代理不可读取委托人命令，终止委托后原会话 401。

## 兼容性

`./wms test -s -vv --tb=short tests/p0009_event_upgrade.py tests/test_p0009_events.py tests/test_p00051_http_contract.py`，17 项通过，39.20 秒，退出 0。沿用现有健康接口 OpenAPI 重复操作名警告。升级脚本以 git archive 读取 55267e0 的后端及测试，建立 0080 待上架业务。新进程运行 0081。迁移前后按全行比较如下。

|事实|前后相同行数|
|---|---|
|账号、命令|各 1|
|审计|14|
|入库单、收货实绩、上架需求、任务、任务行|各 1|
|流水、库存余额、库存身份|各 1|
|HU、预占组、预占分配、冻结、在途、逆向单|各 0，不能据此证明有数据的这些表已实测|

旧命令可回读，6 个历史事件无虚构的调用关系。上架接续后共 11 个事件，3 条流水，库位和全仓都是 6 件。仅新上架的两条流水关联新命令。

## 验证过程

- 首轮 14 通过、2 失败，升级测试仍断言 0080。按新 head 校验 0081 并断言来源表存在。旧会签演练固定两端源码。`./wms test -vv --tb=short tests/test_p0007_putaway.py tests/test_p00051_migration_upgrade.py tests/test_p0009_flow_receipts.py tests/p0009_flow_upgrade.py` 17 通过，64.41 秒，退出 0。
- 新契约首次收集因顶层缺 object 退出 2，修正后 6 通过、1 失败，未带时区的输入校验实际为 422。核对接口后断言精确错误码。随后 9 项、20 项均退出 0。`./wms test -vv --tb=short tests/test_p0009_events.py tests/test_p0009_roles.py tests/test_p0009_{flow_runtime,flow_receipts,strategy_evidence}.py tests/test_p0007_{putaway,integration,demand_authority,production_execution,incident_repack,depallet_pack_chain}.py tests/test_p0008_receipt_access.py`，98 通过，217.19 秒，退出 0。随后拆分集成来源补查权限。
- 初次前端检查因元组与测试类型不完整退出 2，第二次仍有字段标签索引类型错误，完善类型后 `./wms web-check` 退出 0，87 项通过。
- `./wms browser --build e2e/p0009-events.spec.ts e2e/console-reports.spec.ts e2e/p0007-lot-trace.spec.ts`，首次 3 项通过，27.3 秒。截图发现同键筛选栏重复，改正后新增唯一性断言，3 项通过，27.8 秒，均退出 0。独立收货员分 5 次各收 1 件，直接核实 PostgreSQL 净增 5 件。从 10 条指令及流水进入收货时间线，核对本人真实 JSON 回执、其他账号无下载入口、17 条匹配的两页 CSV 完整，图中直接后续可分页。

## 复核后的补测

对照原集成网关，消息明细必须叠加消息种类的源业务读权限，查看发布证据还须配置权。已按四种来源分别调用原集成权限函数和本人岗位校验，生产退料及交接通知查询补查入库读取权。原始、幂等及历史回执共用同一函数。直接按消息主题读不能带出映射发布者与发布说明。

- `./wms test -vv --tb=short tests/test_p0009_{events,roles,flow_receipts,strategy_evidence}.py tests/test_p0007_integration.py tests/test_p00051_http_contract.py tests/p0009_event_upgrade.py`，38 通过，104.08 秒，退出 0。包括生产消息可读、供应消息不可读、映射未授权不可读、撤权后命令回执与重放同拒。再次覆盖带数据升级和接口快照，保留原健康接口操作名警告。
- `./wms test -vv --tb=short tests/test_p0009_events.py::test_same_drum_partial_consumption_and_return`，1 通过，8.22 秒，退出 0。真实带 HU 收货、上架、领用 10、线边消耗 4、原容器退回 6 后再次领用 6。十笔流水按容器完整核对，和入库、生产两条业务时间线的并集一致，库存身份唯一，净余 6。此例使用测试物料的基本单位 EA，不作秤具或计量设备认证。
- `backend/.venv/bin/python tools/wms-ops/permission_matrix.py && make capabilities docs-check lint && ./wms web-check && cd web && npm run build -- --outDir ../tmp/verified-events81-final`，退出 0。216 项能力、482 个动作、70 项权限、54 个模板。类型检查、ESLint、Vitest 87 项、文档一致性、编译及正式构建通过，保留主资源超过 500 kB 提示。
- 最新权限及界面复跑 `./wms browser --build e2e/p0009-events.spec.ts e2e/console-reports.spec.ts e2e/p0007-lot-trace.spec.ts`，Chromium 3 项通过，26.7 秒，退出 0。截图留自筛选栏修正后 27.8 秒的上一轮，未用作新增通道权限的验证。

## 统一运行环境

0080 DEV 停机前核实 18800 的工作目录及 PID、所属实例和无活动业务连接。原进程按指令收到 SIGTERM 退出 143。执行 `./wms migrate` 退出 0，备份 factoryflow_dev-20261229-135908.dump 目录可读。升级前后均有 3 个主体、18 条定义、0 行库存余额。重启 `./wms dev` 后健康检查 ready、数据库 ok，端口 18800 提供 index-CRo70m3L.js，DEV 0081。核实 TEST 连接与等待锁均 0，实例仅有 DEV、TEST 和 postgres，无迁移临时库留存。
