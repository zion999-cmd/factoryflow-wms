# P0007 §12 综合工程验证

当前送审见[全产品复审](#全产品复审)、[综合复验](#026ba32-综合复验)及[最终结果](#本轮送审结果)。
以下 0070 及原分支 0071 的数据仅对应当时版本。

## 交付核对入口

以下为 0070 归档。

工程版本 3439a0b，0070，187 项契约。浏览器多仓步骤补充于 9a624e3。
三组 Chromium 均通过，见[逐项清单](browser-final.md)。文末列出最终各组命令、完整 CI 结果及警告。
[操作指南](../../../help/P0007-acceptance.md)与[交接](../../../handoffs/P0007.md)列明复验路径与外部边界。

| 在办版本 | 核对及接续 | 专项记录 |
|---|---|---|
| 0043、0045 → 0070 | 原版实收 10，旧上架任务接续。原列核对、备份还原和期末对账均通过 | 本页旧库恢复及文末复测 |
| 0066 → 0067 | 16 表逐行相同，部分退货续收，已批准退供接续 | [逆向](../reverse/README.md) |
| 0067 → 0068 | 117 张原表行数和摘要一致，预警不覆盖旧业务 | [预警](../alerts/README.md) |
| 0068 → 0069 | 120 张旧表一致，既有数据和权限保留 | [集成](../integration/README.md) |
| 0069 → 0070 | 125 张原表相同，旧载具绑定接续实际变动 | [经营情报](../intelligence/README.md) |

各专项数据集不同，不能相加。下文按执行顺序保留失败、修正和复测。

## 旧库在办业务、恢复演练（2026-12-23）

接续产品 9c07a67，macOS，Python 3.12，PostgreSQL 16.16，专用实例 ff-ret67 监听本机 55467。
使用全新测试库，不读取试用数据库。测试工具和登录凭据仅用于隔离复现，禁止指向生产。
历史版本分别通过 git archive 提取 backend，按当时源代码启动，不使用当前版本降表模拟旧代码。

| 旧代码 | 旧迁移 | 运行前缀 factoryflow_test_ret67_cont | 旧版关键事实 | 升级原库 | 恢复副本重做 |
|---|---|---|---|---|---|
| 8fc925b | 0043 | 0043、_r0043 | 收货 10，任务 created，流水摘要 0d2874285d1a | 0070 一致，接续成功 | 一致，接续成功 |
| 38c4416 | 0045 | 0045、_r0045 | 收货 10，任务 created，流水摘要 3aa9c9ef7172 | 0070 一致，接续成功 | 一致，接续成功 |

### 复现步骤

1. 在已确认隔离的实例创建新库。每步从相应版本 backend 目录，以同一虚拟环境执行，
   PYTHONPATH 指向该目录的 src、tests 和本目录。FFWMS_DATABASE_URL、FFWMS_TEST_DATABASE_URL
   一致，FFWMS_AUTH=database。校验本机端口、current_database() 和版本。
   设置 CHECK 为[核验脚本](../../../../tools/wms-ops/upgrade_continuity.py)绝对路径，F 为各版本私有临时凭据摘要文件，
   V 为旧迁移号。旧版执行 `alembic upgrade head`、`python "$CHECK" receive "$V" "$F"`。
   复用旧测试夹具建立隔离组织、库位、账号与物料。经真实能力、下达服务、实收入库和生成上架任务，不造余额。
2. 切换至 9c07a67，停写，`python "$CHECK" check "$V" "$F"`。以 umask 077、pg_dump -Fc
   保存旧库，pg_restore --exit-on-error 恢复至另一个独立新库，切换并重新验证该库身份及相同摘要。
3. 两个原库和两个恢复副本分别执行 `alembic upgrade 0070`、`python "$CHECK" check 0070 "$F"`。
   对旧版原列按行排序计算 SHA-256。库存余额、流水、身份、仓库任务、任务行、入库需求及行、
   收货及行、上架需求各一条，审计各 13 条。所有摘要与条数均一致。新列不在历史摘要中。
4. 各自 `python "$CHECK" continue 0070 "$F"`，原账号登录，TASK-010 确认全部 10 件，
   PA-005 过账，原任务 posted，唯一正余额在目标货位，10 件、零预占，流水 3 条净额 10。
   `python ../tools/wms-ops/verify_invariants.py`、`python ../tools/wms-ops/reconcile.py --check all`，
   四库均无违反项，库存、冻结逆向、入库检查通过。建库准备、原库升级与恢复演练各退出 0。
   不提交数据库文件、口令、完整运行日志。其他在办路径见各里程碑专项证据。

## 浏览器分组

9c07a67 与 4c7dbff 的 Web 相同。Chromium、单 worker、正式构建、独立全新库，各自先安装 0070，
仅 bootstrap_admin 建首次账号。空库 `e2e/ui-cleanliness.spec.ts` 单测通过退出 0。
其余 69 例累计运行。F 第一次失败时数据库移库已过账，pg_stat_activity 无锁等待，
Playwright trace 最后在目标选项重复报告不可见。两个下拉均包含相同库位，原定位跨两个弹层取首项。
改为跟随目标输入框 aria-controls 精确点选并验证已选库位。未更改时限和原断言。
在另一累计库复跑 `node_modules/.bin/playwright test e2e/console-movements.spec.ts -g 'F\. 库内' --reporter=list`
1 passed，退出 0。make docs-check lint web-check 退出 0，67 单测通过。

## 同仓持续运营（9c07a67 后同提交，0070）

在 backend 目录用专用空白测试库运行 `.venv/bin/pytest -vv --tb=short tests/test_p0007_combined.py`。
[完整链路](../../../../backend/tests/test_p0007_combined.py)首轮因基础夹具无 EA 被新物料校验拒绝，
增加 MD-012 建计量单位。次轮零差异未经复核关单被拒，保留 422 断言，加入独立岗位复核。
前两轮均退出 1，第三个全新库 plant3 实测 1 passed，54.11 秒，退出 0。
该链复用隔离仓库、岗位、初始物料、集货位和创建拣货任务夹具，业务经真实服务及 HTTP，
不直接写库存、审批、余额和过账结果。空厂配置另由浏览器证明。合计 11 个主体、257 条审计、24 条流水。

| 环节 | 期末核对 |
|---|---|
| 缺货 | 经办人处理，供应计划未执行及仅到 4 件都不能解除。实收 4+20 并上架后主管复核解除 |
| 供应接口 | 同文重复去重，先到通知缺少原单执行失败，原单下达后重试成功，实收反馈 24，经签收与业务比对一致 |
| 工单 | 初始占用 10，送达交接 8，消耗 6 退回 2。余 18 占用 4。成品实收上架 5 后停供核清，释放剩余占用 |
| 实际出货与逆向 | 成品实装封箱发运 3，客户按原发运退回 1，隔离、独立判定、放行、关单。退供 2 经批准、预占、拣货，实发方扣减 |
| 损耗盘点 | 原料报损 1，隔离、调查、独立判定、审批核销、现场处置、关闭。实盘 15，复核后关闭，原料及同位成品冻结均为零 |
| 突发订单 | 成品在库 3，新增真实需求预占 2，急单 8 可发 1 缺 7。查询前后余额、占用切片、任务与流水未变 |
| 期末 | 原料 24−6−2−1=15，成品 5−3+1=3，分别核对过账净额、余额与外部快照。损耗报告 1，逆向及仓内不变量未见异常 |

### 持续占用和期末独立核对（9b931fe 后，0070）

* 在同一隔离实例端口 55467，先检查实际连接库名、端口及迁移号，plant3 设 PGOPTIONS 只读，
  依次运行 `backend/.venv/bin/python tools/wms-ops/verify_invariants.py`、
  `backend/.venv/bin/python tools/wms-ops/reconcile.py --check all`。均退出 0。
  24 条流水、9 条余额，库存、HU 及入库未见违反，冻结反查无差额、无孤立分配。
* 另在累计浏览器库，原仓 36、货主 37、单号 C3WK6K3IY，实际预占起点为
  2026-12-22T20:52:52.267106Z。使用原管理员登录 TestClient，不回拨时间。
  命令脚本首次传 HTTP 标头参数错误退出 1，正确传递登录凭据后整组退出 0。
  以同仓同主调用 CAP-OUT-015 的 held_hours=1，CAP-ALR-001 的 action=live、kind=held、
  threshold="1"。履约行持续 5224 秒，预警命中相同单号、相同起点，均为占用 2 EA、已拣未发 0。
  72 小时两入口均无命中，不能据此声称验证了满 72 小时。CAP-RPT-022 取该行物料的销售来源核实已占 2。
  订单在拣货中，无人工原因和责任记录，未推断为某种延误。原仓实物 8、占用 2、流水 3 条前后相同。
  跟进录入、解除与保留历史另见[履约专项](../fulfilment/README.md)。

### 累积环境与大仓复测（3769133 后同提交，0070）

* 4c7dbff 累积浏览器回归 49 通过、3 失败、17 未执行，退出 1。移库弹层定位已按当前控件修正并单测通过。
  web-console B 的新货主前有 51 个货主，不在首页。按原套件空库前提在 3769133 独立安装，10 项通过，未改断言。
* Designer A 原来在首页点新仓，改为按仓码搜索并确认选中。累积仓 A/B 通过，C 导入 640 个库位等待应用超时，
  并发构建结束后 C/D/E 复跑通过。未将超时解释成业务结果。F 种入库存原取全局首件，单位与 DSN-EA 不匹配，
  且逐位推荐反复读容器、货架。仓内无新增目标余额，观察期间无阻塞 PID。改为按货主和物料取专用对象，
  单位冲突报错。原验收时限下 F–J 5 项 38.9 秒通过，含实入 4 及拒绝容量低于占用。未重写 Designer。
* 在 backend 运行 .venv/bin/pytest -vv --tb=short tests/test_p0007_slotting_scale.py tests/test_p00054_space_abc_slotting.py tests/test_p00053_resources.py tests/test_p00053_stacking.py tests/test_p0007_putaway.py tests/test_p0007_supply.py。
  64 库位比较逐位判定与批量结果，原始 731 条 SQL、首次优化 95 条均未通过。固定库位共用分配判定后通过。
  加工作站复现 131 条。按仓联查活动站点和已知距离，显式端点优先于同码库位，缺失不推断。
  保留少于 60 条的断言及每个可用位的物理事实、承重和容量余量比对，最终 41 通过，退出 0。
  原浏览器库只读调用 slotting_service.recommend（DSN-WH、DSN-OWNER、DSN-SKU、4 DSN-EA），
  SQLAlchemy before_cursor_execute 计数 15，5122 个库位、5121 个合法，首位 BIG-A-A01-R01-L1-S1。
* make docs-check lint capabilities、make web-check（27 文件 67 项）、make web-build 均退出 0，保留 Vite 大块提示。
  两个累积库各用 verify_invariants.py 和 reconcile.py --check all 只读复核，均退出 0。
  原 Designer 累积库 164 流水、103 余额，4c7dbff 回归库 198 流水、103 余额。

## 在办工厂第二班接续（4b830a0，0070）

验证程序 [continue_plant.py](../../../../tools/wms-ops/continue_plant.py) 只用于本机专用测试容器。
先按上文以单独的 test_plant_continuity 形成第一班。保留 plant3，确认无活动连接，以 PostgreSQL
createdb -T 从该库生成独立 factoryflow_test_ret67_plantnext2 副本。第二班使用 4b830a0 产品，
入口拒绝非本机、非 55467、非此组测试库、数据库名不符、非 0070 或期初不符。
在 backend 下设置 FFWMS_DATABASE_URL 和 FFWMS_TEST_DATABASE_URL 均为新副本，
FFWMS_AUTH=database，执行以下命令。只在专用副本中使用脚本创建的测试身份。

```bash
PYTHONPATH="$PWD/src:$PWD/tests:$PWD" .venv/bin/python ../tools/wms-ops/continue_plant.py factoryflow_test_ret67_plantnext2
.venv/bin/python ../tools/wms-ops/verify_invariants.py
.venv/bin/python ../tools/wms-ops/reconcile.py --check all
```

- 第一次复本 plantnext1 至调拨。原料及成品同张采购单，6 件待检抽 3，独立质检放行，
  3 件成品实收，两行上架。原料发 6，单仓人员确认跨仓收货返回 404。双仓人员确认 4 未过账仍有在途 6，
  过账后在途 2、目标 4。实返 2，原仓 17、分仓 4、在途 0。共 38 条流水。脚本及两个检查均退出 0。
- 加入生产缓存后从相同期初重新执行到期末。工单占 10，首送 6 到线边，已交接仍有 6 被占，空闲 0。
  按原规则低位 2、目标 12、来源安全量 3、批量 2。来源 11 中工单仍占 4，只建议 4。未完成补货已承诺 4，
  再评建议为 0。实际补入后来源 7、线边 10，合计 17、占用仍为 10。消耗 6、追加备料 2、再交接消耗 2，
  停供结单时只释放未用的 2。期末来源 5、线边 4、分仓 4。原料 15 + 6 − 8 = 13，跨仓无净增。
- 成品 3 + 3 = 6，原客户订单仍占 2，插单 8 缺 4，实测未改库存和占用。损耗仍为 1。
  第一班 24 条流水逐列未变，合计 46 条流水、12 行余额。脚本及两项只读检查均退出 0。
  第一班保留的实际时间、业务号与库存都保留。账号、测试分仓用项目测试夹具和主数据服务，
  仓储动作走既有服务、TestClient 与网关。两班未清空数据，没有用浏览器演示替代库存核对。

## 独立空厂环境（4b830a0）

独立持久卷、PostgreSQL 16、仅回环 55471，factoryflow_eval_0070，独立 FastAPI 端口 18179。
先验证容器、端口、current_database() 和空 public 模式。make migrate 至 0070，make seed 两次。
首次增加库位类型 7、单位 6、角色模板 13、物料分类 6、原因 12，第二次各 0。
bootstrap_admin 后立即通过身份服务分开两个初始账号口令，再开放服务。核对脚本首轮错误地把 make 回显
并入 JSON，退出 1。按实际输出从首行后解析并展开 definitions 核对，两次种子文件未改写。
make invariants、reconcile.py --check all、pg_dump -Fc 均退出 0。运行环境首次后台进程未保留，
改用独立启动脚本确认 /health 200。Chromium 两个独立会话分别登录管理员与审批人，都进入运营工作台。
此环境保留给产品验收，从[实施与操作路径](../../../help/P0007-acceptance.md)开始。未导入自动化测试账号或业务数据。

## 早期全量核对

3475b7b 独立归档 make ci，合同 83 通过，后端 2299 通过、1 失败、21 警告，3376.88 秒，退出 2。
唯一失败 test_domain_foundation.py 的 test_s11_manifest_matches_help_docs，帮助文件四个能力全名不完整。
4c7dbff 已按契约补齐。9b931fe 及 4b830a0 两次新库完整运行均已越过并通过该断言。各自总结果单独记录。

## §12 产品场景与复现入口

下表是场景到用例的索引。后端短名 x 对应 backend/tests/test_p0007_x.py，完整文件名均从 backend/tests 取。
Web 短名 y 对应 web/e2e/p0007-y.spec.ts，其他文件列全名。每组在隔离库执行，命令示例
`cd backend && .venv/bin/pytest -vv --tb=short tests/test_p0007_combined.py`、
`cd web && node_modules/.bin/playwright test e2e/p0007-reverse.spec.ts --reporter=list`。
pytest 必须另设全新 FFWMS_TEST_DATABASE_URL。浏览器用独立安装加首次平台账号，按 Playwright 配置指定
FFWMS_E2E_DATABASE_URL、FFWMS_E2E_PORT、FFWMS_EVIDENCE 和私有测试口令。禁止向验收站点运行清库脚本。
表内是核对项及已取证专项，整批运行结果以本文件对应 SHA 记录为准。

| 场景 | 后端 | Web 或接续入口 | 核对依据 |
|---|---|---|---|
| 新工厂实施 | foundation、config_fields | web-console.spec.ts、foundation、acceptance | 空库和多岗位，[模板、岗位、字典与仓库](../foundation/README.md) |
| 角色与权限 | review_guards、reports、integration | acceptance、console.spec.ts | 限域搜索、导出、服务身份、越权拒绝 |
| 基础定义 | foundation、config_fields | foundation、designer.spec.ts | 上述两次 seed，空厂向导、实测资源、已占用反馈 |
| 日常入库 | arrival、receipt、inspection、putaway | 同名套件、第二班 | [部分及短收](../receipt/README.md)、质检、上架及关闭 |
| 日常出库 | pick_evidence、packing、dispatch、remaining、putback | picking、depallet、putback、console-outbound.spec.ts | [部分拣货、装卸发运](../dispatch/README.md)、未发回退 |
| 库内作业 | replenishment、transfer_remainder、test_transfer_transit.py | replenishment、console-movements.spec.ts、第二班 | [在途与实返](../operations/README.md)、安全量、补料及损失 |
| 盘点 | counting_closure、test_count_integrity.py | counting、console.spec.ts | [任务、复盘、独立审批、解冻](../counting/README.md) |
| 库存异常 | incidents、incident_repack、combined | incidents、protection | [先保护、恢复或核销后处置](../incidents/README.md)，损耗与流水 |
| 逆向物流 | reverse、production_notice、production_settlement | reverse、production | [原发运、隔离判定、实交退供和退料](../reverse/README.md) |
| 突发生产需求 | supply、production_reservation | supply、production | 逐物料齐套、承诺、供应周期、无历史的未知量 |
| 突发客户订单 | supply、sales_readiness、combined | supply、profile、第二班 | 成品与上游展开用料，保留已有预占，前后核对事实 |
| 长期未发货 | fulfilment、alerts | disposition、alerts | [原订单跟进与处置](../fulfilment/README.md)、真实时长及未知原因 |
| 生产线物料交接 | production_execution、production_settlement、combined | production、第二班 | [两种责任](../production/README.md)，备料、送达、接管、实际消耗、退回分开 |
| 管理决策 | alerts、metrics、sales_readiness | alerts、metrics | [岗位、检查去重、转交、事实未变拒绝解除](../alerts/README.md) |
| 历史分析 | stock_history、metrics、profile、carriers | history、metrics、profile、carriers | [流水、实耗、时点、历史边界及导出](../intelligence/README.md) |
| 标准化集成 | standard_mapping、profiles、integration | integration | [两类来源与规范化](../integration/README.md)，在线与仅校验分开 |
| 接口异常 | integration、combined | integration、通用对端 | 同一业务键、版本间隙、重投重试、变更、取消、部分实绩 |
| 对账 | exchange_transit、integration、combined | integration、上述核验工具 | 源库存、在途、业务结果、证据更正与岗位复查 |
| 安全及恢复 | review_concurrency、task_roster、test_recovery.py | review、console-tasks.spec.ts、printing | 锁内撤权、重放、回滚、接班和重印凭据 |

独立审查时建议同时复核原始范围、业务授权和跨系统责任。第一班和第二班有前后继承，浏览器场景共库但分别准备各自业务对象，
故不将所有操作描述为同一订单。质量外部鉴定、返工制造、设备实际动作、纸张输出及品牌接口均无现场验收结论。

## 4b830a08f92806baa0ba5b9365106bca6a06e37a 交付回归

Python 3.12.12、PostgreSQL 16.16、Node 22.22、Chromium，0070，最终产品构建。
`node_modules/.bin/playwright test --list --reporter=list` 收集 36 文件 71 项。
以下各组使用独立 createdb，先确认实例、端口和库名，再迁移，使用 bootstrap_admin 及正式构建，
在 web 目录执行 `node_modules/.bin/playwright test` 加表中参数和 --reporter=list，单 worker，零自动重试。

| 隔离库后缀 | 端口 | 参数 | 实际结果 | 只读对账 |
|---|---|---|---|---|
| finalbase | 18177 | `e2e/ui-cleanliness.spec.ts e2e/web-console.spec.ts` | 11 passed，1.2 分钟，退出 0 | 10 流水、4 余额 |
| finaldesign | 18176 | `e2e/designer.spec.ts` | 10 passed，3.9 分钟，退出 0 | 3 流水、2 余额 |
| finalops | 18175 | `--grep-invert '产品界面不出现开发过程痕迹\|designer\.spec\.ts\|web-console\.spec\.ts'` | 50 passed，16.6 分钟，退出 0 | 201 流水、105 余额 |

[浏览器逐项记录](browser.md)从三组成功日志按文件、行列和标题提取，使用多重集合与全部收集结果比对。
71 项恰好各通过一次，缺失 0，多出 0。包含此前未执行和定位失败的所有场景。
各库的 verify_invariants.py、reconcile.py --check all 均退出 0。业务组持续累积，没有在每项之间初始化数据库。
[物料岗实测](material-profile.png)中仓内 10，销售已占 4，拣货任务计划 4 不另扣，现可分配 6。
生产未占需求 7，缺 1。无历史实耗不计算保障天数。图中主数据名称、账号与业务号均为自动化生成。
退拣页面复现既有可空 HU 查询 SAWarning，原断言与全库对账均成立，保留作依赖升级复查。

另在本产品重新以 pg_restore --exit-on-error 恢复上述原版 0043、0045 两份备份至新建的独立库
factoryflow_test_ret67_cont_final0043 和 factoryflow_test_ret67_cont_final0045。按本页接续步骤，
两个库升级前和升级后均核实 11 表原列一致，原账号完成 10 件上架，各 3 条流水、净额 10、预占 0。
恢复、升级、接续和两项独立校验全部退出 0。

### 完整 CI 基线区分

9b931fed6fc9b2acd0acfd0d4d8fc739f13a8604 独立 git archive，使用该目录 backend/src，
独立 PostgreSQL 测试库 factoryflow_test_ret67_full70，PYTEST_ADDOPTS=-vv，nohup make ci。
文档、编译、目录校验通过，合同 83 passed，1 warning。后端 2342 passed，22 warnings，
3184.01 秒，退出 0。这一结果不覆盖后续物料档案、齐套预警和大仓推荐改动。

4b830a0 另做相同隔离归档，factoryflow_test_ret67_ci187，make ci 退出 0。
契约 83 passed、1 warning，后端 2350 passed、22 warnings、2326.36 秒。
该次未涵盖 f179b92 后的跨仓审批修正。

### 双班同版复验

1e57bd0 仅增加核验工具和文档，产品仍为 4b830a0。全新 factoryflow_test_ret67_plantfinal，
backend 下 `.venv/bin/pytest -vv --tb=short tests/test_domain_foundation.py::test_s11_manifest_matches_help_docs tests/test_p0007_combined.py`，
2 passed，20.44 秒，退出 0。以上述步骤接续到 factoryflow_test_ret67_plantnext3，脚本与两项检查退出 0。
12 行余额、46 条流水，355 条审计。额外只读核对如下，顺序按仓库和物料，数量均为 EA。

```sql
SELECT warehouse_id, product_id, sum(on_hand), sum(reserved), sum(held)
FROM stock_balance GROUP BY 1, 2 ORDER BY 1, 2;
SELECT warehouse_id, product_id, sum(qty_change)
FROM stock_ledger GROUP BY 1, 2 ORDER BY 1, 2;
```

| 维度 | 在手 | 预占 | 冻结 | 流水净额 |
|---|---:|---:|---:|---:|
| 原仓原料 | 9 | 0 | 0 | 9 |
| 原仓成品 | 6 | 2 | 0 | 6 |
| 分仓原料 | 4 | 0 | 0 | 4 |

## 3439a0b67a913dce0417cabc7df3609a893df8ff 综合复验

在 4b830a0 的回归之后修正了跨仓在途损失审批。[双岗、历史批准及范围证明](../operations/README.md)。
本节产品固定为 3439a0b，后续浏览器步骤和文档单独标明。隔离实例、工具链和库名规则同上。

- 全新 factoryflow_test_ret67_plantend 在 backend 下运行
  `.venv/bin/pytest -vv --tb=short tests/test_p0007_combined.py`，1 passed，23.44 秒，退出 0。
  以该库 0070、24 条流水为前置，在无活动连接时 createdb -T 复制为 factoryflow_test_ret67_plantnext4，
  运行 `tools/wms-ops/continue_plant.py` 接续，退出 0。期末实查 355 条审计、46 条流水、12 行余额。
  按上表 SQL 复核原仓原料 9、成品 6（预占 2）、分仓原料 4，无冻结，三组净流水分别 9、6、4。
  只读 verify_invariants.py、reconcile.py --check all 均退出 0。
- 使用本页 0043 和 0045 原版在办业务备份，pg_restore --exit-on-error 分别恢复至全新隔离库
  factoryflow_test_ret67_cont_end0043 与 factoryflow_test_ret67_cont_end0045。按复现步骤先验旧版事实、
  升至 0070、再验原列、接续原上架，两个库都各自形成三条流水、净额 10。两项检查逐库通过，脚本退出 0。
- 独立验收空厂保留原 0070 和私有凭据。将后端归档和前端构建更新至本次产品，重新核对数据库身份。
  Chromium 独立上下文登录管理员和独立审批人，分别进入运营工作台，退出 0。未读取受保护试用库。
- 前端 make web-build、make web-check 均退出 0。TypeScript、ESLint、Vitest 28 文件 68 项通过。
  Chromium 首次共库运行中，H 单独通过，在 F/G 之后失败。重进应用选中首仓，搜索另一发起仓的任务得到 0。
  仅修改 H 操作步骤，进入任务中心后显式选择调拨发起仓，保留全部数量、审批及流水断言。
  重新执行 make web-check 退出 0，28 文件 68 项通过。
- 重跑使用全新 endbiz 库，按原顺序在 F、G 真实建仓和作业后执行 H，三项均通过。
  基础控制台组 endbase 11 项和 Designer 组 enddesign 10 项已分别通过。
  独立只读不变量及对账均退出 0，前者 10 条流水和 4 行余额，后者 3 条流水和 2 行余额。

### 完整浏览器结果（产品 3439a0b，H 操作步骤 9a624e3）

初批 endops 为 50 通过、1 失败，退出 1，详见前述默认仓问题。该批不计入下表。
所有组都从空库迁移至 0070，执行 bootstrap_admin，使用实际登录和本次 web/dist。
库名前缀 factoryflow_e2e_ret67_，下表列出组名后缀。Playwright 追加 --reporter=list。
结果按文件、行列、标题与 `node_modules/.bin/playwright test --list --reporter=list` 多重集比较，
[36 个文件 72 项](browser-final.md)全部命中且各一次。三个库使用只读连接分别执行
verify_invariants.py 与 reconcile.py --check all，均退出 0，无不变量错误及对账差异。

| 组别 | 端口 | playwright test 参数 | 实测 | 流水、余额行数 |
|---|---:|---|---|---|
| endbase | 18177 | `e2e/ui-cleanliness.spec.ts e2e/web-console.spec.ts` | 11 passed，1.1 分钟，退出 0 | 10、4 |
| enddesign | 18176 | `e2e/designer.spec.ts` | 10 passed，4.3 分钟，退出 0 | 3、2 |
| endbiz | 18177 | `--grep-invert '产品界面不出现开发过程痕迹\|designer\.spec\.ts\|web-console\.spec\.ts'` | 51 passed，17.1 分钟，退出 0 | 209、108 |

endbase 结束后才将端口用于 endbiz。三组各自累积，不互相覆盖数据。
截图、原始日志与恢复介质在执行机独立忽略目录 tmp/ret67，截图子目录为各组名下的 screenshots。
Git 中保留复现入口、实测数和逐项结果，避免提交会话、凭据和数据库备份。

### 最终完整 CI

从 git archive 3439a0b 独立取出跟踪文件。虚拟环境沿用本次隔离副本，显式将 PYTHONPATH 指向归档的
backend/src 并断言 factoryflow.__file__ 位于归档之内。新库 factoryflow_test_ret67_ciend。
`PYTEST_ADDOPTS=-vv nohup make ci` 的退出码为 0。编译、文档 C1 至 C27、能力目录 187 项通过。
契约 83 passed，1 warning，0.95 秒。后端收集 2352 项，2352 passed，20 warnings，2289.00 秒。
执行机日志 tmp/ret67/ciend.log 与退出码 ciend.exit。9a624e3 对该产品仅补浏览器步骤和文档，
git diff 3439a0b 9a624e3 在 backend/src、backend/tests、backend/alembic、web/src 及 tools 无变化。

保留的警告涉及 TestAdmissionClient 辅助类收集、TestClient 依赖弃用提示、健康检查 operation ID 重复、
测试使用空主键读取和前端包体积。未降低业务断言或将超时解释为业务结果。
验收站点核实 18179 的 /health 和 /app/ 均为 HTTP 200。验收数据库 0070 的余额和流水均为 0 行。
自动化浏览器端口 18175 至 18177 已无监听。专用验证数据库及备份保留供核查。

## 全产品复审

基线 511841c，审查工作树 p0007-astra-final。见[能力与功能差距](../../../research/P0007-product-benchmark.md#验收后全产品审查矩阵511841c-起p0007-astra-final)
及[契约索引](capability-paths.md)。范围包括 31 份提案与任务记录、58 份交接、D0001–29、28 份产品文档、
15 份研究、136 份帮助和 53 份文本证据。历史分工服从本次委托，旧阶段报告只作线索。
遍历后端源码、71 版迁移、测试、Web 及运维工具，按 Python 语法树、契约和引用建立索引，
再按业务核读入口、范围校验、状态转换、数据库事实和已有用例。静态覆盖不代表每条分支都实测。
库存业务写入沿用 domain/posting，预占重建由 reservation_service 受控执行。
资格表 84 项只读候选、76 项仅人工、27 项须审批，187 项均未开放 AI。首次静态核对中
153 项可直接定位 Web 引用、16 项报表动态选择、18 项核对等效路径或专用通道。

### 首轮问题与缺口

| 分类 | 事实、位置及影响 | 截至首轮核对 |
|---|---|---|
| 当前必备缺口 | count_service 和 WEB-005 大计划明细被截断，盲盘新增身份依赖内部编号 | 860d4e1，见盘点证据 |
| 当前必备缺口及缺陷 | onboarding 导入缺少操作入口、目标变化未绑定、前导零丢失 | 17e8238，见基础配置证据 |
| 实际缺陷 | posting.py 守恒只算总量、旧摘要缺身份维度，显式批号丢失。分仓位托盘可提交 | dimred、splitred 复现，整改及回归中 |
| 实际缺陷 | 入出库、盘点、预占和冻结允许错误计量，reservation_service 重放改指定库存与活动需求改量仍成功 | dimred、resred 复现，回归中 |
| 实际缺陷与当前缺口 | submission 查询未占用在途标记，标准定义、伙伴、向导将 sending 显示成功，前两页只取 100 行 | submitred 复现。修改后 web3 通过，岗位回归中 |
| 实际缺陷与当前缺口 | WEB-008 单据分支忽略仓库、货主及搜索，波次页不能找到窗口外订单，选择对象未按身份重读 | 待补真实大样本 |
| 待核实 | 主动质量隔离、单序列追溯与专用检验入口是否等价。历史多件序列只读与移动不可被新计量规则破坏 | 按保留策略和来源保护核查 |
| 回归 | dim2 非默认顺序 302 通过 4 失败。EA 已存在、先执行的 posting 用例保留人工占用使两条全局对账失败，独库 seedsolo 43、isolatedinvariants 23 通过。序列负例在建单即被 422 拒绝，需分别验证建单与收货 | 不删原断言 |
| 回归 | ciglobal 两单竞争失败，单独 twoorders 通过 | 保留失败，待完整错误及确定性交错 |
| 交付缺陷 | README 标记 P0000、架构仍标未实现、验收说明停在 0070、序列帮助将历史策略列为可用 | 按现状订正 |
| 待决、冻结及可选 | 按能力矩阵末段分列 | 不扩项 |

### 复现和定点回归（ca89b78 后的后端改动，0071）

执行环境为本地独立 PostgreSQL 16，ff-astra-final，端口 55482。
各次运行独立 factoryflow_test_astra_*，同时显式设置 FFWMS_DATABASE_URL 和 FFWMS_TEST_DATABASE_URL。
下列 pytest 均从 backend 使用 .venv/bin/pytest -vv --tb=short，测试模块省略 tests/test_ 和 .py。

- stock_dimensions 逐批加入反例。dimred 11 失败，splitred 1 失败 1 通过，resred 5 失败。
  pickerred 同时证明原过账接受半件、两类单据选择搜索第 1 张却返回 34 到 5。以上退出 1。
  修复见 D0030。重放兼容旧摘要，按原流水逐行核对。整件、称重、容器、多连接、冻结复验见下。
- dim2 初次 306 项退出 1，原日志文件后被同名只读诊断覆盖，保留当时终端汇总和独立重跑结果。
  对账差异定位于 test_posting 人工预占 7 无分配、test_transfer_transit 只改已履约 30 导致余额仍占 40 而应占 10。
  改为现有 reserve/fulfil 创建真实保护。序列负例拆成建单拒绝与合法单上实收拒绝。
  integrity2 105 通过 1 失败退出 1，30.5 重建正例物料须明确允许小数，另保留整件拒绝断言。
- integrity3 执行 concurrency、posting、transfer_transit、consistency、p00055_serial_trace、p0007_stock_dimensions，
  106 通过退出 0。并发取证使用双事务与观察连接屏障，按两个实际 PID 和 xact_start 取样，完成后再检查业务结果。
- qualred 2 失败退出 1。不同送检只带信封引用时第二次 409，跨货主同号查询 422。
  转换传递命令引用，按授权范围内的原流水消歧。quality1 运行 p00055_freeze_quality、
  p00055_serial_trace、p0007_inspection、p0007_lot_trace、p0007_reverse，63 通过退出 0。
- mdred 可见 X、Y 两货主但指定 Y，错误返回两家。交集过滤后 md1 运行 object_authorization、
  domain_foundation、p00063_query、p00063_authz，84 通过退出 0。
  包含跨仓选单、翻页、原身份重读与越权拒绝。make capabilities、make docs-check 退出 0。
- res1 90 通过退出 0，含 test_p0007_combined.py 的 test_plant_continuity，
  同一业务环境接续采购、制造、逆向、损毁、盘点、预警、供需测算和外部回执。最终仍须按交付代码重跑。
- tools/wms-ops/demand_continuity.py 新增隔离 0071 备份恢复核验，保留原 0070 验证。
  git archive 511841c backend，复制此脚本至归档 backend/tests/test_dr_seed.py，以旧代码在专用
  factoryflow_test_astra_source 执行该文件 1 通过。pg_dump -Fc 与 pg_restore --exit-on-error 恢复到空库
  factoryflow_test_astra_restored，再以工作树 PYTHONPATH=src:tests:. 执行原脚本。
  126 表逐行 JSONB 一致。接续未执行消息和新工单后在手 10、预占 2→4、原 3 笔流水逐行未变。
  verify_invariants.py 与 reconcile.py --check all 退出 0。无新迁移。

### 控制台接续（2852c6c 后）

- 两个重试并发查询时，submitred 中第二次被当成独立执行，Vitest 1 失败 8 通过，退出 1。
  现在查询、重发和原引用恢复共用在途标记。操作表单和三个基础配置入口只在 done 关闭并回读。
- 早期 web2、type4 类型检查各退出 2，分别发现提交参数类型缺项及新页面引用了错误的查询与校验属性。
  订正后 web4 的 TypeScript、ESLint、Vitest 69 项和 Vite 构建通过，退出 0。
- 独立新库 sui1 Chromium 5 项退出 0，覆盖策略选单、基础配置、跨页选择、模板导入、
  实物送检和序列查账。新收一件转待检，在库仍一件、质量转换一条、流水含收货及转换正负两笔。
  pagingui 另用真实能力写入分类、伙伴各 26 项，二页与搜索重置 1 项通过。
- 全量过程中发现 overview 的 2.5 KG 夹具未启用可分量标志，保留 3 EA 和 2.5 KG 原断言，
  只在 KG 物料明确允许小数。overviewfix 运营概览、保护及生产 29 项退出 0。
- 契约总数未变。新增送检入口后 154 项 Web 代码直接引用、16 项动态选择、17 项查专用或等效入口。
  当前资格与早期 CallContext 审查发现分开说明，不开放 AI 执行。

### 026ba32 综合复验

2026-12-24，分支 p0007-astra-final，产品树 026ba3223ab9344083f32442d585ab441f08603c。
Python 3.12.12、Node 22.22.0、PostgreSQL 16、Chromium。专用 ff-astra-final 只监听本机 55482。
每组独立新建测试库，执行前核对容器、回环地址、库名和版本。真实业务数据及账号不进入证据。

- plantfinal 在独立库执行 `cd backend && .venv/bin/pytest -vv --tb=short tests/test_p0007_combined.py`，
  test_plant_continuity 通过，退出 0。使用测试夹具建立基础资料、真实账号、权限及服务路由，同库连续执行业务能力。
  从生产、退料、成品发运、退货，到损毁、独立判定、盘点和供需查询，未在场景间重置库存。
  末态按商品汇总，原料在手 15 EA、占用 0，成品在手 3 EA、占用 2。两者冻结为 0。
  直接核对 stock_ledger 的 13 和 11 条记录，净额各 15 和 3。按 location_id、identity_id 汇总后全外联
  stock_balance，差异 0，未找到缺少执行人或 PostingCommand 的流水。open 分配未履约合计 2。
  audit_event 共 257 条，257 个不同 event_id，13 位执行主体，均有对象类型、对象与执行者。
  该场景未注入跨请求 correlation_id，未以此证明跨系统链路覆盖。
  `PYTHONPATH=src:tests:. .venv/bin/python ../tools/wms-ops/verify_invariants.py`
  及同环境 `reconcile.py --check all` 分别退出 0。
- drfinal 沿用上节真实 511841c 数据源，保留上次恢复库，重新执行备份和空库恢复。
  以 026ba32 复验 126 表一致，执行待处理消息后在手 10、预占 2→4，3 笔原流水未变。
  接续脚本、不变量及全量对账均退出 0。0071 到 0071 未新增迁移，验证的是带数据版本接续。
- webpinned 在提交后核对源码与 HEAD 一致，`make web-check` 类型、ESLint、28 文件 69 项 Vitest 通过，
  退出 0。先前 frontfinal 有一次 React ref 警告，提交后复查未再输出。
  normalweb 执行 `make web-build`，Vite 大包提示保留。对测试静态目录及独立验收站点分别
  `diff -qr` 均无差异，退出 0。
- 独立产品验收库 ff-astra-eval，127.0.0.1 端口 55483，factoryflow_astra_eval。
  按[操作路径](../../../help/P0007-acceptance.md)从空库安装、seed、初始化独立管理和复核账号，
  原始库存与流水均为 0，0071，不变量和对账均通过。后台提交未启动成功，移除该会话任务。
  在独立终端运行 start.command，18284 仅本机监听，health 返回 ok，smokeeval 两个 Chromium
  会话分别登录，均看到运营工作台，退出 0。不依赖历史试用或验收库，不安装系统自启动服务。

- Chromium 预跑 business 53 项通过，退出 0，仅作过程记录。
  026ba32 的 finalbase 为控制台及界面 11 项，finaldesign 为仓库设计器 10 项，分别退出 0。
  其中包含 2,400 库位、Excel 上传预览和原子应用、CAD 校准、多选、撤回、占用刷新及标签解码。
  最终三组均用 Playwright 原配置和测试超时，指向独立构建目录、专用输出路径和端口 18283。
  每组在新库执行 `alembic upgrade 0071` 和 `bootstrap_admin.py`。未对已有库执行清理。
  finalbusiness 55 项退出 0。按文件、位置和标题比对 `playwright test --list`，
  [37 文件 76 项](browser-final.md)各一次。分组依次选 ui-cleanliness.spec.ts 和 web-console.spec.ts、
  designer.spec.ts、其余业务场景。实施导入、分类与伙伴分页、在库转待检和单件追溯均在本轮实测。

### 发运授权回归夹具

首轮全量后段 3 个跨货主拒绝场景未到授权判断。shipcheck 在新库执行
`cd backend && .venv/bin/pytest -vv --tb=short tests/test_w4_1b1_ship_authorization.py tests/test_w4_1b_capability_review.py`，
3 失败、24 通过，退出 1。a1、b5 和 out005 向暂存位单边添加 5 件货主 Y 的托盘身份，
原托在原位仍有 30 件，提交时均被同一托盘不得分居两处的守卫拒绝。
建立原位关系并改用 hu_service.move 整托移动，校验 Y 的实存仅在本仓暂存位、总量仍为 30。
随后保留原错误归属、双行整体拒绝、无新增命令及流水等断言。shipfixed 原命令新库 27 通过，
退出 0。未变更产品或权限规则。已启动的 pytest 进程在收集时已载入旧用例，交付另跑完整 CI。

### 在途托盘反例与首轮汇总

- 首轮 ciglobal 收集于最初的守恒整改期间，`make ci` 契约 83 通过，后端 2377 通过、7 失败，
  make 退出 2。两单竞争采到 863、868、871 而缺少真实工作连接 872，旧采样会混入无关会话。
  另外两项整件校验和三项发运夹具见上。第七项在以下准备阶段失败。
- transred 独库执行 `tests/test_w4_5_high_risk.py::test_mv002_confirmed_transit_hu_must_match_its_line`，
  退出 1，原夹具把新托盘号直接附加在无托盘库存身份上，统一过账拒绝，未执行到在途核验。
  改为按实物数量先收进同一托盘，再按该身份整托转移，保留任务、过账与错误到达托盘反例。
  transfix 该模块 51 项退出 0。再明确起止 HU、保持非 HU 路径的原事务顺序，transonly
  原反例退出 0，先断言实际身份、任务与到达容器匹配，再证明错绑被拒且原有事实未变。

### 本轮送审结果

产品代码 026ba32，复验提交 2b5a9ac497e64efd0941568ffa8e165657a20a29，仅增加上述测试修正和证据。
以下每轮均使用不同的本机专用空库，根目录执行 `PYTEST_ADDOPTS='-vv --tb=short' make ci`，
不跳过失败、无重试标绿。pytest 的退出状态由 make 传递为成功 0 或构建失败 2。

| 运行 | 后端 | 契约 | make 退出码 | 结论 |
|---|---|---|---|---|
| ciglobal，整改中途 | 2377 通过、7 失败 | 83 通过 | 2 | 失败根因分列在上文，收集范围早于后续新增用例 |
| cifinal，2852c6c 加称重夹具，后端内容对应 026ba32 | 2385 通过、4 失败 | 83 通过 | 2 | 只余上述三项发运和一项调拨旧夹具 |
| release71，2b5a9ac | 2389 通过、0 失败 | 83 通过 | 0 | 编译、文档 C1–C27、能力 187 项和两套测试均通过，未跳过用例 |

复跑时在隔离 PostgreSQL 指定新的测试库，设置 FFWMS_DATABASE_URL 与 FFWMS_TEST_DATABASE_URL 为该库，
FFWMS_AUTH=database。浏览器按[逐项记录](browser-final.md)三组，从 web 目录用
`node_modules/.bin/playwright test` 分别选择两份基础文件、设计器和
`--grep-invert '产品界面不出现开发过程痕迹|designer\.spec\.ts|web-console\.spec\.ts'`。
与前述独立构建目录相同的静态产物可直接用仓库默认 web/dist。不得使用试用或验收库。

| 结论 | 问题、交付及验证 |
|---|---|
| 已修复并验证 | 860d4e1 全仓应盘明细及受限盲盘查找。17e8238 初始化导入预览、版本、原子应用。见[盘点](../counting/README.md)与[基础配置](../foundation/README.md) |
| 已修复并验证 | 2852c6c 库存身份维度、命令重放、计量、HU 位置、占用、货主筛选、质量命令和序列消歧。D0030、不变量及真实并发回归 |
| 已补齐并验证 | 026ba32 控制台实物送检、单件追溯、跨页对象查询、波次选单、未知结果重试及安装指引。实测见上述浏览器与前端记录 |
| 已修复并验证 | 2b5a9ac 用合法托盘位置、货主身份和实物数量准备拒绝场景。最终 7 个原失败用例均通过 |
| 已发现未消除 | Vite 大包提示。契约 1 条、后端 20 条警告，含测试客户端弃用、辅助类 TestAdmissionClient 的收集提示、两个相同的旧 /health 路由注册和散件退拣预览按空 HU 主键查询。当前快照、健康探测和退拣结果通过。依赖升级前复查，未抑制警告 |
| 待裁决 | P0006.3 用户验收及保留事项。越库、组包、增值服务及动态盘点扩展仍按原边界决定，不据此引入新流程 |
| 非本阶段、未做 | PDA、Copilot Runtime、另 22 类在线通道、厂商及客户现场、完整 ERP/MES/MRP。通用对端实测不代表现场结果 |
| 验证限制 | 覆盖源码树索引和业务路径审读，未穷举每条代码分支与岗位组合。未做多实例容量压测。无新迁移，未对其他验收库原地操作 |

专用自动验证实例 ff-astra-final 在确认无其他连接后已停止，保留本机数据与备份供核查。
18282、18283 已释放。独立验收站点仍在 18284，数据库就绪，初始余额及流水为空。
不合并原分支，不据本记录宣布产品验收通过。
