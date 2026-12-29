# 配置与工厂初始化验证

2026-12-29，基于 e88f2a0，以下实测对应本目录首次提交。统一 DEV/TEST 的用法及回收要求见[操作说明](../../../../infra/local.md)。本批包含 0078，尚非阶段二全部交付。

## 并发及配置

1. `./wms test -vv --tb=short tests/test_p0009_configuration.py` 在 0077 复现，退出 1。事务 A 修改 v1 原因并持锁，观察连接用 pg_blocking_pids 确认 B 确实等待 A。A 提交后 B 按 v1 停用本应返回 stale，实际返回 retired。
2. 在 0078 的首次回归（下面命令不含最后的 action_receipts）68 过，1 失败，1 清理错误，退出 1。初始化回归会删除测试字典项再验证补种，外键使种子无法替换。改为独立保留原项身份、组、代码和版本的不可变快照，按原身份查询，重建同码不转移历史。清理失败是 ff_test 执行强制断开时权限不足。已在确认归属且零连接后用该账号回收当次临时库；夹具改为正常删除，其他会话存在即报错，不扩大授权。
3. `./wms test -vv --tb=short tests/test_p0009_configuration.py tests/test_p0007_foundation.py tests/test_p0007_config_fields.py tests/test_p0007_review_guards.py tests/test_p00051_migration_upgrade.py tests/test_p0008_action_receipts.py` 84 过，58.46 秒，退出 0。B 锁内刷新后拒绝旧版，最终 v2、已改名、仍启用。验证回滚不额外增加版本，跨货主引用分别返回一个或两个可见物料。三种模板经 HTTP 预览、按所选区域执行、重放、复查已存在状态。包含空库安装及 0017 存量库存升级对账。

## 0077 带数据接续

`./wms test -vv --tb=short tests/p0009_definition_upgrade.py`，1 过，8.38 秒，退出 0。临时库先迁到 0077，用 git archive 提取 e88f2a0 的原始后端源码，核实实际加载路径，录入业务原因和物料分类，分别修改和停用。两条定义、四条审计逐列一致，340 字说明未截断，两个 v2 基线没有伪造创建者或 v1。升级后原原因可接续至 v3。该场景十张库存相关表为空，未把空表比较当成带库存升级验证。阶段七仍需带在办业务的综合升级。

## 控制台

`./wms web-check && make capabilities docs-check` 退出 0，TypeScript、ESLint、80 项单测、216 项能力与文档核查通过。`./wms browser --build e2e/p0009-config.spec.ts e2e/p0007-foundation.spec.ts e2e/p0008-opening.spec.ts` 退出 0，6 项 Chromium 通过（1.3 分钟）。覆盖定义、伙伴、向导、240 个库位、批量导入、跨页检索、两表期初与独立审批。新增场景在[配置中心](center.png)选择企业集成及流程制造，取消余料退回区，SQL 核实 FEED、RAW 已创建且无 RETURNS，再创建及修改分类，核实[新旧版本](versions.png)。运行模式调整引导，不代表配置了真实外部系统。

## DEV 切换

在本轮实例中停止原 DEV，./wms migrate 退出 0，生成私有备份 factoryflow_dev-20261229-113133.dump，并核对归档目录。升级前后 3 个账号、18 条定义、0 行库存余额。18 条留存记录的身份、代码、分组、名称、说明、顺序、启用状态及版本逐列相等，原操作者未知。启动 18800，/health/ready 数据库 ok，/app/config 指向 index-DmPFJ7vu.js。TEST 零连接，无临时库或等待锁。未使用试用库或原验收站。

## 企业原因使用与回执

基于 7918b95 的下一次原因分类提交，数据库 0078。以下均使用统一 TEST 按套串行验证。

- 初跑新增专项 2 过 1 失败，退出 1。错误组、伪造显示名和错误动作在契约校验返回 400，原新增用例误期望 422。修正为精确 400，缺命令号仍须 422，停用、过期、库存不足须 409。加上配置与回执回归共 26 过，退出 0。
- 本人使用记录首次测试 3 过 1 失败，退出 1。原作用域不再覆盖的命令应隐藏存在性，按既有访问规则断言回读和重放均为 404，新查询按现行范围返回 0。原范围内仅撤销操作权限则为 403。
- `./wms test -x -vv --tb=short tests/test_p0009_business_reasons.py tests/test_p0009_roles.py tests/test_p0009_configuration.py tests/test_p0007_inventory_protection.py tests/test_p0008_receipt_access.py` 32 过，退出 0。该次含 4 个原因用例。观察连接通过 pg_blocking_pids 和实际 advisory lock 等待证明冻结与停用交错，冻结获锁后整项拒绝，未生成成功回执或占用。
- 追加 6 个业务用例后 `./wms test -vv --tb=short tests/test_p0009_business_reasons.py` 10 过，退出 0。覆盖八个入口，所有分类成功写均查询回执并幂等重放。核收 12 件拒超量后实际 10，取消上架后原收货 4 仍在，客户退货申请不入账，生产交接 10 消耗 3 退回 2 后在手与预占均为 7。异常判定后仍冻结 4，盘点复核保留差额 -1 及独立说明。
- 前端首次类型检查发现组件可选回调直接调用，退出 2。修正后 80 过，补充动作匹配测试后 `./wms web-check && make capabilities docs-check` 82 过，退出 0。能力 216，新增本人使用查询后顶层动作 468。
- 浏览器首次 2 过 1 失败，退出 1。选择框已选文本覆盖内层输入，定位器等待超时。核实 18801 已退出，TEST 会话和等待锁为零。改用可见选择区域，无强制点击。复跑 `./wms browser --build e2e/p0007-protection.spec.ts e2e/p0009-reasons.spec.ts e2e/p0009-config.spec.ts` 3 过，退出 0。按真实业务和数据库核对在手 10，冻结 3，按原命令读取原因版本 1。
- 调整分类选项显示宽度后复跑相同前端和契约检查，82 过，退出 0。扩大浏览器回归 `./wms browser --build e2e/p0007-protection.spec.ts e2e/p0009-reasons.spec.ts e2e/p0009-config.spec.ts e2e/p0007-{receipt,putaway,counting,production,reverse,incidents}.spec.ts`，11 过，退出 0。覆盖配置、[冻结引用](business-reason.png)、收货、上架、盘点、生产单、逆向、异常换装及审批业务。其余七类原因的逐项选用、回读和重放由 HTTP 验证，未将普通浏览器业务通过计作逐项选用证明。

## 配置工作簿

2ca0a0b 后的字典批量维护提交，0078。TEST 串行执行。

- `./wms test -vv --tb=short tests/test_p0009_dictionary_workbook.py tests/test_p0007_master_import.py tests/test_p0008_action_receipts.py tests/test_p0007_foundation.py tests/test_p0007_config_fields.py tests/test_p0007_review_guards.py tests/test_p0009_roles.py tests/test_p0009_configuration.py tests/test_p0009_business_reasons.py tests/test_p0008_receipt_access.py`，119 过，退出 0。实测 208 条导入成功，停用 1 条后逐项核对 207 条导出编码。名称 `=1+1` 保持文本。校验跨组变更、预览后停用、非全局维护、撤销配置权限后的原预览和应用回执。陈旧预览提交被拒，同行新增未生效。
- 生成权限目录后运行 `make capabilities docs-check && ./wms web-check`，退出 0，包含 82 项前端单测。
- 浏览器初跑 6 过 1 失败，退出 1。提交后按钮卸载导致弹窗焦点丢失，Esc 未关闭，遮挡导出操作。核实 TEST 等待锁与残留连接为零、18801 已释放。增加可见返回按钮，完成后恢复焦点。首次复查 ESLint 的 no-undef 拒绝 DOM 全局类型，退出 2，改为从按钮推导引用类型。
- `./wms browser --build e2e/p0009-dictionary.spec.ts e2e/p0007-foundation.spec.ts e2e/p0009-config.spec.ts e2e/p0009-reasons.spec.ts` 7 过，退出 0。验证下载、上传、预览零写入、整批落地 27 行、焦点、键盘退出和跨页工作簿逐项核对。再次执行前端检查、能力、文档及生产构建，全部退出 0，82 项单测通过。Vite 仍提示主包较大。
- 18800 只切换本工作树与本次管理的 DEV 服务。旧服务按计划接受 TERM，退出 143。无数据库迁移，切换前 0078、3 个账号、18 项定义、0 行库存。新版本 index-CJZfoVZN.js，/health/ready 数据库 ok，TEST 无会话，等待锁为零。
