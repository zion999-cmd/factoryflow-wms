# P0008 · 实施与独立审查证据

- 从[主地图](../../product/FactoryFlow-product-map.md)按业务定位。[已批准范围](../../proposals/P0008.md)以 §13 为准。部署包、岗位、模型和值守见[交班指南](../../help/P0008-operations.md)。
- [缺陷复现与分项整改](implementation.md)记录每一阶段的实测版本、源文件、命令和失败过程。期初、身份保护及对话接续另可与[三厂的真实末班数据](factories.md)和[分厂汇总](plant-summary.csv)交叉核对。
- [安装、负载、恢复和最终回归](reliability.md)区分阶段样本与候选版本。原始口令、会话、数据库备份和浏览器跟踪只在专用环境保存，仓库只留可核实的合成汇总和复现方法。

**0077 回执整改**　[动态授权、并发及旧库升级](receipt-access.md)。

**a5ad208 候选复验**　[动作写表](effects-a5ad208.csv) · [浏览器](browser-a5ad208.csv) · [三厂接续](plant-summary-a5ad208.csv)。版本、命令、失败复现及覆盖边界均见上述专题。

## 71602b8 产品审查证据

[主地图](../../product/FactoryFlow-product-map.md) · [逐项接口附表](interfaces.md) · [三厂设计](factories.md)。2026-12-28。证据锚点为产品基线，后续仅文档。以下命令是隔离验证记录；禁止在任何现有验收、试用或客户库运行 pytest 初始化。

## 基线及样本

远端与本地 p0006-pda-copilot 开始时均为 71602b8fc66e17449eab5565f2070125db557e5d，git status -sb 干净。
git ls-remote origin、git branch -vv、git worktree list、相邻远程引用逐对 git merge-base --is-ancestor 已核实。
本地旧 p0007-codex 工作树 e6ee63f 落后远端，p0007-astra-final 只有远程跟踪引用。最初直接解析其本地名退出 128，改查远端链成功。
git log --all -- docs/proposals/P0008.md 无记录。solution/sinen 与产品线的共同祖先 3074d21，曾使用 P0008 提交前缀（如 4b62bcc），没有同号正式 Proposal；未合入、未改写。以后用分支、路径和 SHA 区分。

|远端|实际 SHA，按祖先到后继排列|
|---|---|
|main|201427d17dd32df4243b2c2bdc6947def6b8a0c8|
|p0006.3|38c44168a045b21f6bb97c2c92ac549755c90f5f|
|p0007-codex|511841c89e449dab77e4da2673699e0e76a1afc6|
|p0007-astra-final|3cd4e97f98c390adc7fd8a972d484420a49d6959|
|p0006-pda-copilot|71602b8fc66e17449eab5565f2070125db557e5d|

建树前 backend 下 .venv/bin/alembic heads 得 0072 (head)，未连接原站数据库。审查树从完整 SHA 新建。
对 AGENTS、README 与 docs 的 Markdown、JSON、YAML 做全文索引，393 份（含 34 份提案与任务归档、60 份交接、44 份证据文本、43 份契约资料、138 份帮助、30 份产品设计）。
逐阶段抽取目标、状态、未决与结束段，对关键条目回读设计、源码及验证断言。未逐张复判历史截图，文件命中不计通过。

独立 PostgreSQL 16.16，Docker postgres:16，ff-p8-71602b8，仅 127.0.0.1:55498。每次按保存的容器 ID、宿主绑定、连接解析、factoryflow_test_p8_ 前缀、用户及库名核验。临时口令随机注入。Python 3.12.12、pytest 9.2.0，终端工作树环境只读取得版本，独立 venv 安装 58 条固定版本依赖。离线缓存缺 alembic 退出 1，按原版本联网安装退出 0。安装器报告历史 pytest-timeout 2.5.0 已撤回；保留本轮基线，发布构建须单独评估工具版本，不改原测试超时。FFWMS_DATABASE_URL 和 FFWMS_TEST_DATABASE_URL 同指当次专库；从 backend 执行，PYTHONPATH 包含本树 src、tests，使用本树 venv。pytest 的 conftest 会重建 public，仅限新库。进度日志和退出码分开保留在本机，不上传日志、备份或口令。

## 本轮直接验证

|库后缀|实施与结果|证据边界|
|---|---|---|
|matrix|原始测试 618 passed，422.04 秒，退出 0|覆盖下表，非全量 CI|
|drum|临时核查 1 passed，33.43 秒，退出 0|真实收货作为起点，未验证期初导入。试验账号有整组权限，单仓单货主|
|preview|临时观测 1 passed，10.54 秒，退出 0|断言 CLI 可调用，数据库差异证明只读语义 **FAIL**|
|restore|全表比对和第三轮供退完成；误预期普通释放可通过，冲突令探针退出 1|拒绝符合业务规则，首次结果保留，未清除或修改测试|
|restore2|从源库另行恢复，明确断言拒绝、停供、关闭及独立校验，组合退出 0|小样本，同版本同主机逻辑恢复，不证明生产 RTO、RPO 或跨版本升级|

```bash
python -m pytest -vv --tb=short tests/test_p00051_capability_matrix.py tests/test_p00051_capability_http_matrix.py tests/test_p00065_rework.py tests/test_p0007_{master_import,combined,replenishment,production_execution,demand_authority,printing,alerts,slotting_scale}.py
```

|文件（test_ 前缀和 .py 省略）|通过|实测边界|
|---|---:|---|
|p00051_capability_matrix|562|注册集合 1，逐项发现及描述 187、畸形载荷非 500 且有定义拒绝 187、保留字段 422 共 187。真实登录，全权限场景|
|p00051_capability_http_matrix|5|入库上架库存、任务取消拒绝、实作偏差留证、报废退供及历史路径索引|
|p00065_rework|10|计划确认、额度恢复、委托、授权、失败与重复、动作过滤，14 个库存身份的 12 条摘要、原文 10+4 及合计拒绝。模型为测试序列|
|p0007_master_import|4|真实工作簿、无效单位、类型、过时更新和摘要|
|p0007_combined|1|连续工厂业务，核对入库反馈、库存、逆向及流水。未覆盖三厂完整设计|
|p0007_replenishment|7|越权、过期、并发建单和确认、批次承诺、状态回滚|
|p0007_production_execution|8|两种责任、交接、消耗竞争、原组再供、实收 HU 与序列|
|p0007_demand_authority|8|双源去重、同号异需、未登记、授权与修订边界|
|p0007_printing|4|重复、撤权、盲盘、跨域、并发及旧标签。无实机|
|p0007_alerts|8|来源范围、持续去重、撤权、独立复核事实、回滚、效期|
|p0007_slotting_scale|1|64 个空位、物理筛选、距离及少于 60 条 SQL，非百万库位或负载基准|

### 契约核查方法

在本树 Python 环境重建 capabilities.contracts.build_registry()，与 json.loads(Manifest) 逐字段比较；
调用 make_handlers(Session()) 获取实际 callable 并用 inspect 定位，核对 ADMITTED_CAPABILITIES、verify_handler_consistency、
历史入口表、运行资格表、每个帮助路径、JSON Schema Draft202012Validator.check_schema 输入输出。
对每个显式 action 核对 api/tool_policy.mode、model_schema 与 allowed_action。人工项不注册为模型动作。
附表的 Web 从 app/App 排除 field/FieldApp 后追踪，PDA 从 field/FieldApp 追踪，静态相对 import 及懒加载模块搜索字面量。
均在基线上退出 0。Web 图出现 154 项，PDA 图出现 119 项，backend/tests/test*.py 直接命中 168 项。
另 16 项报表 RPT-005…014、016…021 用 web/src/pages/reports/metricBooks.ts 动态拼装。余 17 项 Web 转查路径
包括等效业务页和外部接口，均不能仅由文本计数判缺失或通过。

[validate_capabilities.py](../../../tools/wms-ops/validate_capabilities.py) 使用 HANDLER_EFFECTS 占位检查且会导出文件，
此次未用它代替真实接线检查或改写清单。187 个回调均已绑定，未见空注册。
84 read、93 write、8 high_risk、2 draft；9 个契约声明批准绑定字段，不能把它与 AI 的两项独立审批或业务签核混算。
对照策略并不保证所有分支语义正确，以下是独立反例。

### CLI 预览确实写入策略（建议阻断）

使用 cli 目录的临时副本安装 ffwms 1.0.0。新数据库、真实 Uvicorn、回环随机端口、数据库身份验证。
复用 test_p00051_capability_http_matrix 的 scene 和 operator（有效人工账号，具备配置所需权限）。
仅使用模拟工厂。空策略开始，按同仓同货主依次运行下表。每次退出后用独立数据库会话按 warehouse_id、owner_id 查询 StrategyConfig。

|步骤|输入与期望|实际|
|---|---|---|
|读取对照|ffwms preview CAP-RES-013 --input -，action=get_config|退出 0，配置行数 0|
|第一次预览|同命令，action=set_config，weights.distance=80，应拒绝或仅展示差异|退出 0，succeeded，command_ref 为空，新增策略 version=1|
|相同预览再试|相同内容，仍应无业务写入|退出 0，版本变 2，权重仍为 80，command_ref 为空|

[契约](../../../backend/src/factoryflow/capabilities/contracts.py#L943) read 且 effects 空，含 set_config。
[CLI](../../../cli/src/ffwms/cli.py#L167) 按契约整体判断，[调用器](../../../cli/src/ffwms/client.py#L150) 对 read 不生成写命令号。
[处理器](../../../backend/src/factoryflow/capabilities/contracts.py#L6412) 保存策略并登记业务审计，
[服务](../../../backend/src/factoryflow/services/slotting_service.py#L61) 每次更新递增版本。
影响上架评分与配置可追溯性，未证明有越权或直接扣账。模型只开放 recommend 与 get_config，本轮测试已验证拒绝 set_config。
建议按动作标明副作用、权限与命令要求；版本兼容旧调用，预览默认拒绝不明动作，正式写重试只产生一次变更。

### 原桶及灾备实测

临时探针通过项目 HTTP TestClient 使用真实 PostgreSQL。按 test_p0007_production_execution 的 scene 创建合成主数据，
物料单位 KG、跟踪批次，使用 hu_service.create_hu 创建空 HU；MD-011 建批，IN-006/007/008 收货 200，
PA-004 → TASK-008/010 → PA-005 实际上架。PROD-002 创建和下达 WMS 线边工单 200，PROD-004 预占，
PROD-006 取真实 piece_id，逐步携带最新版本按 PROD-005 的 prepare、deliver、handover、consume、return 办理。
每步用 stock_balance、stock_ledger、inventory_identity、handling_unit 独立读回。每次额外重复退 1 都返回 409。

|检查点|在库 KG|预占 KG|流水累计行|实物|
|---|---:|---:|---:|---|
|上架并预占|200|200|3|HU 1，库位 2|
|首送交接|200|200|5|同 HU，库位 3|
|首耗 10，原桶退回|190|190|8|原位 2|
|同单再送 190，耗 5，退回|185|185|13|原位 2|
|备份并恢复后再送 185，耗 1，退回|184|184|18|原位 2|
|普通释放拒绝，停供|184|184|18|未增加库存|
|按当前摘要核清关闭|184|0|18|未产生额外出入账|

每次移位、退回两行净零，只有收货和实际消耗改变总量。前两轮逐次核对同一身份、货主、批次、单位、HU 和正余额位置。
未跨单挪用、未测试真实容器皮重、精密称重、小数 KG、跨批次混装或重新检验。原桶跨位整桶移动，不能由此推断允许桶体同时在两个位置。

对 drum 执行 pg_dump -Fc，分别新建空库 pg_restore --exit-on-error。按 public 中每张表排序比较
to_jsonb(t)::text 全量结果，128 表 205 行均一致，之后才创建测试岗位继续工单。未比较序列对象当前值。
第一次在已实际领用的组上调用 release_claims，返回“没有可整体释放的未执行占用”。第二次在新副本上断言 409，
再按 test_p0007_production_settlement.change 使用 PROD-009 预览摘要及 PROD-010 stop、重新预览、close。
独立 verify_invariants.py、reconcile.py --check all 通过。该拒绝是 [既有供料规则](../../product/P0007-production.md)，不列缺陷。

## 复核界限

未重跑上一轮全量 CI、真实模型、MCP 客户端、浏览器全套或物理现场。上轮证据见 [多入口](../p0006.5/README.md)、
[综合与升级](../p0007/combined/README.md)。本轮不据此给产品验收或生产验证打通过。
