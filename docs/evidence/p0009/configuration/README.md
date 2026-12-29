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

## 伙伴分类与原单引用（0079）

父提交 03a84ad，迁移和测试与本节同批交付。使用统一 TEST。伙伴和审批回归首次退出 1，24 项失败。新查询参数置于位置参数之前，导入处理器时报语法错误。调整参数顺序后同批 24 项全部通过，退出 0。随后将伙伴关联校验前移到物料和暂存位校验之前，补测配置使用范围，扩大回归。

`./wms test -vv --tb=short tests/test_p0009_partners.py tests/test_p0008_action_receipts.py tests/test_p0007_document_review.py tests/test_p0007_review_concurrency.py tests/test_p0007_foundation.py tests/test_p0007_master_import.py tests/test_p0009_dictionary_workbook.py tests/test_p0009_business_reasons.py tests/test_p0009_roles.py tests/test_p00051_migration_upgrade.py tests/p0009_partner_upgrade.py`，82 项通过，99.17 秒，退出 0。

- 原单、待审明细及分类使用清单均通过实际账号和 HTTP 验证。货主不同不返回关联数或伙伴，角色错误、版本冲突、停用、缺少关联都不能新增原单。撤销主数据读权后拒绝原命令重放和回执读取。
- 两个会话并发编辑、关联同一伙伴，观察连接用 pg_blocking_pids 和真实事务锁等待证明提交顺序。编辑提交后，建单收到 409。未留下旧版单据。
- 独立执行 `./wms test -svv --tb=short tests/p0009_partner_upgrade.py`，1 项通过，14.03 秒，退出 0。临时库 0078 加载 03a84ad 的旧代码，HTTP 入库、上架，建立一张在审采购入库单和一张客户单。两张原单都使用与伙伴代码相同的外部参考。0079 后不推断伙伴。逐行对账两张入库单、一张出库单、一个伙伴、一个货主关联、两个伙伴角色、一条规则、一条审核、一条动作、三个主体和 38 条审计。十张库存相关表中有 3 条流水、2 行余额、1 个身份和 1 项作业，其他六表为空。原审批人重新登录审批，原制单人下达成功，十表仍与升级前相等。
- `./wms web-check`、`make capabilities docs-check` 退出 0。类型、ESLint、82 项 Vitest、216 契约和 468 个动作分支。另行 `npm run build -- --outDir ../tmp/parties79` 退出 0，保留现有包体警告。

### 伙伴岗位实操

首轮 `./wms browser --build e2e/p0009-partners.spec.ts e2e/p0007-foundation.spec.ts e2e/p0009-reasons.spec.ts e2e/p0007-review.spec.ts e2e/console-outbound.spec.ts`，7 过 1 失败，退出 1。选择窗口关闭后仍留有隐藏的对话框，提交脚本定位到该窗口。选择窗口关闭即卸载。保持提交和数据库对账断言，单独复测伙伴场景 1 项通过，退出 0。人工复核截图发现出库单 open 使用了容器状态「已开箱」。原单列表、筛选、详情和伙伴引用按单据含义显示，入库 open 为待收货，出库 open 为待分配。新增截图前的状态断言。

修正后 `./wms web-check` 82 项 Vitest 通过，类型和 ESLint 通过。相同五个浏览器文件重建后 8 项通过，2.3 分钟，退出 0。对[同一伙伴的进出原单](partner-orders.png)人工核对出库「待分配」，两张单均标明伙伴第 2 版、钢材合作企业第 1 版。SQL 对比两张单的外部原文、实际伙伴和分类版本。测试包与 DEV 候选构建均为 index-CmyBcpHa.js。

### DEV 接续

确认 18800 进程的工作目录、本机专属实例、0078 和没有活动业务连接后停止本工作树旧服务。./wms migrate 在用户私有目录留存 factoryflow_dev-20261229-121940.dump，归档目录可读，升级退出 0。升级前后均有 3 个主体、18 条定义和 0 行余额。./wms dev 重启后检查 /health/ready 返回 ready 和 database ok，前端资源为 index-CmyBcpHa.js。./wms status 确认 TEST 无连接或等待锁。实例仅有默认 postgres 和统一 DEV、TEST 两个非模板业务库，所有当次临时库已回收。不涉及历史环境。

## 策略版本与引用

0079，不增加表或连接。起点 dabd51d。沿用 StrategyRun 区分配置发布、分配和上架。正式操作同事务保存建议依据，试算不留使用记录。原有记录不推断路由。

- `./wms test -vv --tb=short tests/test_p0009_strategy_evidence.py tests/test_p0008_strategy.py tests/test_p0008_route.py tests/test_p0009_roles.py` 首轮 22 项通过，22.47 秒，退出 0。HTTP 试算前后运行记录数不变。有权账号看到第 1 版路由、上架任务建议和出库分配。停用后仍可回查原依据，失去任务或出库读权后拒绝历史回执和重放。
- `./wms web-check && make capabilities docs-check` 退出 0，82 项前端单测通过。216 个契约，472 个动作分支，岗位目录包含引用查询所需的附加读权。
- `./wms browser --build e2e/p0008-route.spec.ts e2e/console-strategy.spec.ts e2e/p0009-config.spec.ts e2e/p0009-reasons.spec.ts` 4 项通过，退出 0。真实收货、生成上架任务、确认和过账，停用第 2 版后在[策略记录](route-history.png)核对第 1 版优先区、实际建议和任务状态。包含 ABC、波次、布局优化、企业字典与库存冻结操作。
- 补充独立货主 404 与发布事务回滚后，执行 `./wms test -vv --tb=short tests/test_p0009_strategy_evidence.py tests/test_p0008_strategy.py tests/test_p0008_route.py tests/test_p0009_roles.py tests/test_p00054_space_abc_slotting.py tests/test_p00051_http_outbound.py tests/test_p0007_putaway.py tests/test_p0009_configuration.py tests/test_p0007_foundation.py tests/test_p0008_action_receipts.py`，82 项通过，62.70 秒，退出 0。包含并发争用、失效版本拒绝、FEFO、物理约束和部分上架。

## 质量状态方向与版本

起点 41cad1d，0079。统一 TEST，真实 PostgreSQL 与 HTTP。使用质量岗位与管理员分别执行业务及设置测试前置条件。

- 新增 test_legacy_cannot_overwrite_quality_rules 在旧实现首次复现，第二次不带版本发布返回 200，预期 409，退出 1。修复后只兼容没有旧规则、库存流水或入库单的首次初始化。已有业务的仓库即使未设置过规则，也须先预览。
- `./wms test -vv --tb=short tests/test_p0009_quality_policy.py tests/test_p00055_freeze_quality.py tests/test_p0007_inspection.py tests/test_p0009_roles.py tests/test_p0007_reverse.py tests/test_p00051_http_returns_inventory.py tests/test_returns.py tests/test_w4_4_1_returns.py tests/test_w4_4_counting_returns.py tests/test_w4_5_reverse_documents.py tests/test_p0009_strategy_evidence.py`，140 项通过，117.08 秒，2 条测试辅助类收集警告，退出 0。验证预览无写入、篡改拒绝、同命令回放、实际转换后旧版本可查，竞争发布通过 PostgreSQL 锁等待确认先后。
- 前端第一次 81/82 项，新增导航漏登，退出 2。补齐入口清单及岗位权限断言。两次 `./wms web-check && make capabilities docs-check lint` 均退出 0，类型、ESLint 和 83 项 Vitest 通过。216 个契约，473 个顶层动作。
- `./wms browser --build e2e/p0009-quality.spec.ts e2e/p0007-inspection.spec.ts e2e/p0009-config.spec.ts e2e/p0007-foundation.spec.ts`，7 项通过，1.5 分钟，退出 0。仅单仓单货主、质量与主数据读权的人员在预览时 SQL 版本 0，确认后为 1。原有比例抽检、全检隔离和配置入口一并复测。
- 追加实际转换分页后，`./wms test -vv --tb=short tests/test_p0009_quality_policy.py tests/test_p00055_freeze_quality.py tests/test_p0007_inspection.py tests/test_p0009_roles.py`，39 项通过，46.36 秒，退出 0。先后按两个版本各执行一次送检，按一条一页核实第 2 版与第 1 版、完整记录和结束标识。
- `./wms browser --build e2e/p0009-quality.spec.ts` 复测 1 项通过，13.4 秒，退出 0。在正式入库上架 5 EA 后发布第 1 版，质量岗实际转待检 2 EA。[岗位回读](quality-policy.png)核对物料、库位、方向和实际采用版本。全页截屏右下助手覆盖版本尾字，浏览器断言核对完整文本，后续全局交互检查保留此情形。

## 实施档案、设计器与现场定位

起点 ac2c820，统一 TEST 0079。现有配置与策略运行记录保存版本，未增加迁移。原始标签按当前仓库识别，带仓格式使用打印中心的编码和解码函数。仅在 PDA 查库位、查物料和上架扫码选位使用精确模式，普通模糊选项保留。

- `./wms test -vv --tb=short tests/test_p0009_site_profile.py tests/test_p0009_configuration.py tests/test_p0007_printing.py` 首次收集因新测试从错误模块引用 Zone 而退出 2，修正为现有 masterdata 模型。重跑 11 项通过，15.77 秒，退出 0。
- `./wms test -vv --tb=short tests/test_p0009_site_profile.py tests/test_p0009_configuration.py tests/test_p0007_printing.py tests/test_p00063_authz.py tests/test_p00063_query.py tests/test_p00062_designer.py tests/test_p0007_foundation.py tests/test_p0007_config_fields.py tests/test_p0009_roles.py tests/test_p0008_action_receipts.py` 166 项通过，104.95 秒，退出 0。包含 2,400 个库位设计、105 个相似候选下的精确识别、同名别码、跨仓、非规范编码、中文库位、版本恢复、越权及重放。并发用 pg_blocking_pids 证明等待后变更库位清单，原预览 409，未写区域与档案。
- `./wms web-check && make capabilities docs-check lint` 类型、ESLint、83 项 Vitest、文档和契约检查退出 0。新增浏览器测试后 ESLint 发现两处浏览器全局变量未限定，退出 2，已限定为 globalThis。
- `./wms browser --build e2e/p0009-labels.spec.ts e2e/field.spec.ts e2e/p0009-config.spec.ts`，4 通过 1 失败，退出 1。旧测试要求从配置中心选定企业集成后仍能找到对应模式的映射核对入口。恢复按当前选择显示的入口，保留原断言。
- `./wms browser --build e2e/p0009-labels.spec.ts e2e/field.spec.ts e2e/p0009-config.spec.ts e2e/p0007-foundation.spec.ts` 9 项通过，1.7 分钟，退出 0。配置中心入口、基础配置、现场断网、拣货、上架、仓库标签均回归。修正解码测试的全局引用后，`./wms web-check && make capabilities docs-check lint` 及独立目录 `npm run build` 退出 0，83 项单测，仍有打包体积提示。候选与浏览器实际构建均为 index-D2ppdtUK.js。
- DEV 确认 0079 和无活动业务事务，原 18800 进程属于本工作树。正常发送 TERM，旧进程退出 143，旧包保留在本机临时目录。未执行迁移。重启后 /health/ready 输出 ready 和 database ok，加载 index-D2ppdtUK.js。切换前后均为 3 个主体、18 个定义、0 行余额。
- `./wms browser --build e2e/p0009-labels.spec.ts` 再次执行 1 项通过，13.1 秒，退出 0。先收货上架 8 EA，在[实施档案](site-profile.png)读回企业集成和带仓格式第 1 版。设计器整架输出四张，取页面中的实际 SVG 在浏览器绘制为 PNG，独立 ZXing 读取。错仓拒绝后在 390 × 844 的[现场页面](label-scan.png)用实读字符串查到原货主、物料、库位及 8 EA，前后库存流水总行数不变。未使用工业扫码枪或实体打印机。
