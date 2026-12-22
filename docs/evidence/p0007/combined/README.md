# P0007 §12 综合工程验证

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
