# V1 候选生产验证基准

2026-12-28 制定，依据 P0008 §13 十一。下列为开跑前冻结的工程门槛。目标是单厂、两应用进程共用一套 PostgreSQL 的首批制造客户规模，非客户 SLA。现场规模高于本档须用相应数据重测。缺项保留待验证，失败须记录原数据、定位与同条件重测。

## 运行口径

- 合成制造工厂。在隔离 PostgreSQL 16 空库安装，至少 2,000 种物料、1,000 个位置、50,000 个正库存余额、50,000 行原始流水。用统一过账服务生成负载底账，保留每批引用，不以负载造数代替上线验收。单厂多货主隔离包含对照身份，另以三厂真实混合职责场景验证业务正确性。
- 两个独立应用进程各自建连接池。12 个客户端相当于 2 组 6 个现场或计划岗位。每个进程接入六个实际登录会话。预热仅限每会话一次，之后至少 1,200 个请求，闭环并发，不剔除失败或慢响应。80% 查询（物料过滤、跨页、限定库位与按范围查库存，页长 20），20% 成对创建及取消出库需求。在本地回环测完整 HTTP 往返，按请求类别记录样本、p50、p95、p99、最大值及总吞吐，最近秩法。预期读 p95 ≤ 2.5 秒、写 p95 ≤ 3 秒、两类 p99 ≤ 5 秒，总吞吐 ≥ 8 请求/秒。非预期错误、跨权泄露、漏单或重复单任一即失败。写类只衡量单据，不能外推为每秒发运量。
- 争用独立测。两实例同时争用同一库存、任务、审批，每类至少 10 轮，每轮双方发令由屏障协调，用原始回执、唯一成功事实或确定拒绝、库存、任务、审批、流水和审计逐轮核实。重放须返回原结果或被撤权守卫拒绝。补充真实锁等待测试。不得用耗时推断顺序。
- 值守两进程。至少 30 分钟实际运行，至少三次真实到期，每次同版仅一个有效结果，正常到期在 60 秒内记录。中断一进程、再启动、全停错过一班及补跑、撤权及人工接管要有持久记录。恢复后首次成功核对不超过 120 秒。过期授权不得派工。另验模拟多班，不能将模拟时钟写作实际运行天数。
- 备份与升级在隔离库执行。静止切换期间确认零写入，RPO 为已封存截点零笔丢失，不保证截点后新业务。大库基线静止备份到异实例恢复、恢复后事实核对与服务就绪合计 ≤ 15 分钟。核对每表、序列、库存账实、预占、冻结、任务、审批及审计。另从 0072 带数据升级至候选版本，恢复后用原单与新命令继续。不得只比行数。
- 记录硬件、系统、镜像、版本、并行干扰和运行命令。压力测试独占负载库，记录共用主机负载。超时为故障诊断，按退出码和持久事实判定。未受控的现场网络、设备、商业系统和真实长期可用性另列。


## 2026-12-28 · 5a9c02f 产品，0076

隔离宿主 macOS 14.7.6、i9-9880H 2.30 GHz、16 逻辑核、64 GiB。Docker 8 核、2083364864 字节内存，主库 postgres:16 Debian 16.16，恢复库 postgres:16-alpine 16.16，回环独立端口。Python 3.12.12。负载库无其他业务请求，同机另有 325dc0c 归档 CI 与值守长跑，未扣除其影响。下述均为真实 HTTP 和数据库，不包含客户网络与终端时间。

### 可复现方式

在 backend，项目 Python 环境中将 src、tests、../cli/src 加入 PYTHONPATH。设置 FFWMS_DATABASE_URL 与 FFWMS_TEST_DATABASE_URL 为同一回环 psycopg 专库，库名前缀 factoryflow_test_v1_plant，每个 pytest 命令都必须用不同全新库，测试初始化会重置专库。umask 077。账号、日志、备份只落在本机私有目录。p0008_live.py 分别绑定两个独立临时端口并核实 /health/ready。

- race2 运行 python -m pytest -v -s --tb=short tests/p0008_races.py，退出 0，10 passed，34.19 秒。每轮两个客户端屏障齐发，两个不同命令。收货 10，同一上架任务一成一拒（409 TASK_STATE_INVALID），同一独立核损批准一成一拒（409 conflict），余 7 被两单各计划 7，只有一单预占 7，另一单未生成预占组（422 OUTBOUND_RULE_VIOLATION，无法按原计划锁定）。原请求在对端进程重放，逐轮核对命令、唯一成功审计、行实绩、审批消耗、分配归属与四条流水。首轮探针 race1 误预期库存不足为 400/409，退出 1，依实测业务错误改成精确错误码、类型及原因。屏障证明同时发令，锁顺序另由原 after_wait 等 PostgreSQL 阻塞者验证。
- volume1 指定空目录 FFWMS_REHEARSAL。python -m pytest -q --tb=short tests/p0008_volume.py 再 python tests/p0008_volume.py，同库退出 0。2,000 物料、1,000 存储位、100 次统一过账，403.09 秒生成 52,000 正余额和 52,000 流水。授权 5,000,000 EA，另一货主 26,000 EA。保持该库与目录，另设空 FFWMS_SAMPLE，python tests/p0008_pressure.py 退出 0。批次 bbc5e6dd4a4041abb3344cfb37a4195f，12 会话，60.007 秒，19.998 请求/秒。每次查总量、单位、明细归属、筛选、顺序、跨页与其他存位数。120 张单负责人和取消态正确，库存总计 5,026,000，无预占和冻结，零异常。

|请求|次数|p50 秒|p95 秒|p99 秒|最长秒|
|---|---:|---:|---:|---:|---:|
|授权库存|960|0.646|1.116|2.142|2.338|
|建单、取消|240|0.211|0.623|0.930|1.234|

- 停测后从仓库根运行 bash tools/wms-ops/plant_restore.sh 源容器完整ID 源测试库 新测试库 恢复容器完整ID。只用本次独立容器。按 C 排序的逐表行内容校验、计数及序列值和调用标志在源端两次及目标端完全相同（131 表、123 序列）。静态恢复 12 秒。再切换双 URL 到恢复实例 factoryflow_test_v1_plantrecovered1，保留人员目录，换新 FFWMS_SAMPLE，在 backend 运行 python tests/p0008_recovered.py。两实例均能实际登录、按范围查库存并重放原命令，跨实例新建及取消第 121 单，逐库存键全连接核对数量、单位及流水。总耗时 21 秒，退出 0。
- 0072 → 0076。git archive 71602b8 解出 backend，仅带入 tests/p0008_dock_upgrade.py。双 URL 指向同一新 factoryflow_test_v1_xdoldv1，在旧版 backend 设置本地 src、tests 并执行 python -m pytest -v -s tests/p0008_dock_upgrade.py。然后在候选 backend 使用新版路径执行 python tests/p0008_dock_upgrade.py 0076。退出 0。旧实收与应上架 10、已预占 6，127 张原表（34 张非空）逐行相等，含 18 审计、2 命令、原库存身份和流水，新关联为空，未生成后台任务。真实撤原单后按凭据越库 6，待上架 4，实存与流水净额 10，预占 6。


## 独立部署及运行岗位

2026-12-28，b70eb5f 后本节所在提交的产品文件。按 [安装指引](../../../infra/README.md) 在同一台 Mac 的 Linux Docker 内清洁安装。宿主构建使用现有 Node 22.22.0 锁定依赖。镜像 Python 3.12.16、46 个锁定依赖、pip check、197 个后端源码文件及 76 迁移。容器内无需挂源码或开发虚拟环境，独立网络、空卷、普通数据库账号、仅回环 18763。非物理空机或第三方实施签收。

- 首次构建遗漏子目录，入口导入自检阻止出包，修正忽略文件。第一轮安装在容器无该 UID 的 passwd 记录时，解析显式操作人之前调用 getuser 失败。改成未指定时才取默认值。还修正启动初期连接断开重试和安装自检的空请求体退出方法。原安装恢复后 admin 与 reviewer 通过，approver 登录成功但 /auth/me 返回 404。新建未分仓人员现可读本人资料和改密，业务 DataScope 仍拒绝，授权与撤权按当前会话重判。
- 合成 URL 中 %40 令旧 Alembic ConfigParser 抛出 ValueError 并包含 URL。改为转义插值符，实际库名等价编码测试直达 0076。pytest tests/test_p0008_install.py tests/test_p0008_access.py tests/test_p00051_lifecycle_api.py 在 PostgreSQL 通过 14，退出 0。run3 从新卷安装，site.py init、verify、stop、backup、start、verify 均退出 0。三人经 HTTP 登录核对身份、对应权限及无发运权限并退出。
- 原 Web 全页跳转丢失当前仓库，报表转任务时实际落在另一仓，找不到本仓 PUT 单。现仅在当前标签页、本账号及本会话保留选择，按服务端重新可见的仓及货主实体还原。跨会话、撤权、存储不可用不信任缓存。旧浏览器批次另有设计器 Excel 依赖缺失临时目录，已补目录初始化，串行未执行的场景必须重跑。整改后 typecheck、eslint、Vitest 80、build 退出 0，保留大文件警告。Chromium 在独立库 scu1 跑 access、assistant、console-reports 共 6 过，退出 0，含改密重登、实际仓与准确上架单号。全量浏览器另记。

## 安装交接和真实到期

- 410eef8 试装站。空站启动后在根目录执行 backend/.venv/bin/python backend/tests/p0008_install_flow.py "$专用演练站目录" --synthetic-only，退出 0。仅新建的合成站可用，脚本核对站标、镜像、容器、端口并拒绝覆盖已有岗位文件。用正式登录、岗位、IAM 独立复核、主数据、期初预览、业务独立审批和确认接口建立仓与物料，重复确认。独立只读事务核对 0076、10 主体、55 角色、10 库位、已执行 7 次岗位复核与 1 次建账审批、1 条 CAP-OPEN-002 命令、1 条 opening 流水 +80、1 行在手 80 预占 0 冻结 0、110 条审计。验证用脚本不进入镜像，禁止向交付库灌入演练数据。
- 双进程长跑在 5a9c02f 工作期间启动，启动后未重载模块。沿用多实例测试环境，独立 factoryflow_test_v1_plantwatch3。umask 077，FFWMS_REHEARSAL 指向新私有目录，backend 下先 python -m pytest -q tests/p0008_watch.py 再 python tests/p0008_watch.py。前两次在编排的参数解析和依赖导入失败，修正后新库实测退出 0。两台 Uvicorn、两个真实 duty_worker，首班后滚动重启一个，第三班后全停，按数据库时间跨过下一到期再启动。轮询只用于观测，按持久记录和单调时钟判定。
- 2026-12-28 07:02:49.178585 至 07:33:43.739043 UTC。独立按 duty_record.outcome 分组，31 次 scanned、31 个不同版本，正常班最大延迟 6.813041 秒。第 5 版迟到 64.151 秒，missed 1，重启后在 120 秒内补跑。每轮命中同一风险，仅首轮创建一条，无库存流水。撤销服务角色后独立主管暂停。duty_schedule 为 risk.short / paused / v33 / failures 0，发布与暂停记录各 1。另由撤权反例验证旧身份不能派工。短程可重复工程基准，未声称数月连续稳定。

## 首轮全量观测

325dc0c800466d3dacba192261d76b5ec809fa11 的独立归档，使用 pytest 插件 p0008_effect_probe 和 --effects 记录有身份的网关成功返回及 SQL 写表，make ci 退出 2。编译、文档、能力校验及契约 83 通过，后端 2669 过、1 失败、13 警告，2590.21 秒。test_p0008_readiness.py 的短收就绪检查期望 blocker，实际 pass。见此前记录的审批人夹具污染整改。原始动作统计见 [基线表](effects-325dc0c.csv)，200/216 项、370/456 个不同顶层动作，尚缺读 27 写 59。返回次数包含重放，不等于落库次数。

## 动作补验（410eef8 产品文件）

- backend 下 PYTHONPATH 包含 src、tests，独立 PostgreSQL，python -m pytest -p p0008_effect_probe --effects="$私有目录/actions7.csv" tests/test_p0008_action_receipts.py。13 passed，30.36 秒，退出 0。早期用例将单件串号默认值误作空值、未提供 ABC 活动即期望调位，均按真实证据修正。覆盖配置版本、客户退货收货前驳回、集成拒收、差异核实、堆叠、撤销任务、在途诊断、真实换装、设计器材料。外层命令重放验证不取代独立余额检查。
- web 使用独立 FFWMS_E2E_DATABASE_URL 和 FFWMS_EFFECTS，npm run e2e -- -c effects.config.ts 追加可选用例。仅替换测试进程入口，限定回环专用库。仓级收发存增加期内建账后旧列号读成零，按表头明确核建账 0、流入 13、流出 0 和期末 13，p0007-history.spec.ts 2/2，退出 0。新仓向导原 uncheck 当场报复选框状态未改变，改实际点击文字并核实前后选中态，保留模板、SQL 与审计断言，p0008-readiness.spec.ts --repeat-each=3 在同一站分仓 3/3，退出 0。
- 合并时保留首份列头，后续逐份追加数据行。tools/wms-ops/effect_coverage.py 依身份、契约和动作聚合。每批记录对应 SHA 和退出码，失败批次不充当最终通过依据。

## 浏览器历史批次的边界

b70eb5f 运行全部默认 spec，72 过、7 失败、15 未跑，退出 1。除前述报表联动、Excel、历史列、新仓向导外，路由在累积货主的虚拟列表中只点击当前可见选项，现按码搜索并确认。ui-cleanliness 要求无仓提示，web-console 从零建立单位、第一仓和货主，累积数据下已有默认仓且首屏不一定包含新建货主。按原空库前提单独运行这两份，11/11 通过，退出 0。其余测试在另一连续库运行，不接管已有验收库。

## 8d4c0bf · 现场和委托联验（2026-12-28）

- 隔离站 factoryflow_e2e_v1_clif2，PostgreSQL 16，端口 55499。专用 FFWMS_E2E_DB、FFWMS_E2E_DATABASE_URL、FFWMS_DATABASE_URL 与 FFWMS_TEST_DATABASE_URL 同指该库，FFWMS_E2E_PASSWORD 随机、FFWMS_CLI_TEST_PASSWORD 同值。FFWMS_WEB_DIST 指本轮构建，FFWMS_CLI_TEST_URL 为 http://127.0.0.1:18605，FFWMS_PLANT_PYTHON 是已安装 cli 与 mcp 依赖的独立解释器。仓库根运行 bash web/e2e/prepare-db.sh（仅新建专用回归库），PYTHONPATH 包含 backend/src、backend/tests，backend/.venv/bin/python backend/tests/p0008_client.py。脚本预占专用端口并传给自己的 uvicorn，结束回收，不接入用户站。
- 首轮 clif1 退出 1。旧脚本只对申请人和代理角色分别复核，敏感委托仍被服务端拦截。补充由 e2e-reviewer 核对委托双方后，原管理人按原申请重提。没有放宽访问规则。clif2 整套退出 0。历史浏览器回归组合岗位只用于该临时库。
- 4 项 CLI 单元、真实 CLI 建双仓计划确认与重取回执、命令冲突、跨入口审批、MCP stdio 协议 2025-11-25。受委托只读主体可见 25 工具，无 RES-015。CLI 预览与 MCP 均拒绝向 RES-013 提交 set_config，原配置前后相同。现场通过 Chromium 打开 Web 单据和手持页。合成出库单 OUT9BF5C3C 实收 10、拣 4 仍 10、发运后原批原托余 6。生产另料 10 供料后实耗 4、退余料后 6。CLI 和 MCP 查询两行相同。报废申请仅建申请不核销。真实独立审批后原命令消费一次、重复重放、撤销委托后再请被拒，库存未变。

## 浏览器追查 · 8d4c0bf 服务

- 410eef8 旧批次执行中测试辅助函数更新，期初未找到 selectOwner、路由旧查找方式在长名单未选到货主。空库两份也与累积测试混跑。总计 83 通过、4 失败、8 未运行，退出 1。8d4c0bf 专库 ui-cleanliness 与 web-console 11 过，1.9 分钟。独立 management.config.ts 模型管理 1 过，18.6 秒。均退出 0。
- huall1 的 console D 检查剩余 6 时读到 10。Playwright 跟踪中正式发运请求开始于 372267.27 毫秒，372305.82 毫秒即查询余额，截图中单据已发运。改等本张发运号的完整成功回执、单据已发运，再验库存、包装与分配明细。huconsole 出库通过，8 过、1 失败，退出 1。
- huconsole 失败的是 HU 实体嵌套。现场页装载后仍显示空箱未定位，独立 PostgreSQL 实查 loading、实际库位与余额 4 一致。详情改为按仓与货主分页精确匹配，输入、范围、成功回执变化均重新取得头部与内容，按稳定标识回读库位和父容器编码。另在原失败库内调用 nest 并强制回滚，确认父框尺寸、重量未知，护栏正确。补录长 80 厘米试件仍因超过 60 厘米货位拒绝，hudetail1 退出 1。保留未知实物拒绝及无关联断言，用 45 厘米子托、60 厘米父框和 10 千克皮重恢复合法作业。hudetail2 在全新库核对装载状态、货位、父码、拆离、拆分、合并及余额，1 过，39.5 秒，退出 0。
- 本轮 HU 界面版本 npm run typecheck、npm run lint、npm run test、npm run build 顺序执行，退出 0，35 文件 80 项通过。静态包仍有大分块提示。

## 候选安装、断库及现场导航复查

2026-12-28，基于 ae0a484，后端业务实现同 8d4c0bf。下列结果对应本节提交的应用文件。运行目录、凭据、完整请求日志、浏览器跟踪与数据库转储只在本机私有保存。命令从仓库根执行，环境按[安装说明](../../../infra/README.md)和[实施指南](../../help/P0008-operations.md)准备。

- huall1 最终 74 通过、3 失败、7 项未运行，退出 1。发运问题见上。期初用例原期望重载后丢失范围，与同会话保留范围的现行行为冲突。新断言验证刷新仍可核对期初，显式清除后必须提示并隐藏明细，重选再核。路由用例在长货主列表未能定位离屏货主，增加顶部货主按显示名和编码过滤，实际授权仍由服务端核对。ownretry 沿用原失败库，不重置，运行 p0008-opening 和 p0008-route，2 过、40.6 秒、退出 0。
- ownerfront 顺序运行 npm run typecheck、lint、test、build，35 个文件 80 项通过，退出 0。静态资源 index-9I2oWyOc.js、index-BoJ2rKxj.css。保留构建大分块提示。clif3 用该静态目录、同版服务和另一专库重跑上面的 p0008_client.py，CLI 和 MCP 一致，审批消费一次，撤销后拒绝，退出 0。
- 本机 Docker Desktop 首轮在用户目录的凭据 bind mount 无响应，另一次在新临时目录的 site7 亦超出 150 秒，安装退出 1。确认没有业务数据。安装器改用创建后复制数据库口令、独占连接卷和进程标准输入交接初始岗位。数据库与应用均无需挂载用户目录。新构建镜像 ID sha256:0835579226cec6eb2ed8f0442770b55048018280a5c3e3c16a0250999ba18710，在同机全新命名卷、独立容器和网络验证。没有使用新购裸机。
- 18768 专用演练站。infra/site.py init、verify 均退出 0，空库迁移至 0076，admin、reviewer、approver 分权正确。运行 backend/.venv/bin/python backend/tests/p0008_install_flow.py "$SITE" --synthetic-only，16 个独立人员、主数据和 10 个位置经正式接口创建。期初批准前库存 0，实际建账及原命令重放后 MAT01 仅 1 行，在库及可用各 80，退出 0。
- 仅在上述一次性 Docker 演练站运行 backend/.venv/bin/python backend/tests/p0008_site_recovery.py "$SITE" "$PREFIX" --stop-disposable-db。核对站号、容器、网络、卷、端口与初始角色文件后，保持原 Web 进程运行，停专库。就绪接口 503、database unavailable、taskOutcome unknown，monitor 从 0 转为 1。数据库再次就绪后原会话查询完全一致。报告岗改密，两份旧会话分别 401，新会话仍为 80。monitor 回到 0，演练退出 0。随后 site.py stop、backup、start、verify、monitor、stop 依次退出 0。未轮换客户证书和商业模型密钥。
- 独立个人体验站选 18762，数据库专用回环端口 55518。安装恢复仅对已核实空卷执行。初版含中文工作树的进程匹配失败，修正为 UTF-8 读实际进程，复测重复启动、停机、备份、重启、核验与巡检均退出 0。该站为本机虚拟环境和容器专库组合，不依赖上述应用镜像运行。其备份在独立恢复容器还原，16 人、55 个实际角色（含实施组合）、16 次授权复核消费、10 库位、1 次期初审批消费、1 笔库存流水、80 件、0 预占、0 冻结，库存不变量零违反。实际岗位登录 reports、advisor、dispatcher、admin、publisher。Ollama qwen3.5:0.8b 用中文目标查原始库存，限定仓货主后仅 MAT01 80 件。独立 Chromium 在最终静态包登录 advisor，核对 RAW、FACTORY、标准件 80 件和“开仓交班核对”会话，退出接口 200。站点保留，试用活动会增加审计和改变业务数据。

- 同版双进程争用再验。numrace 非 plant 前缀被专库护栏拒绝，退出 1。改用 factoryflow_test_v1_plantnumrace，20 过。收紧重复单号回执检查后，plantfinalrace 因预期对象漏列 retryable=false，18 过、1 失败，退出 1。补齐该字段并保留并发唯一冲突与业务已有单号两种精确 409 结构。factoryflow_test_v1_plantrelease 运行 python -m pytest -vv --tb=short tests/p0008_races.py -x -s，20 过、90.73 秒、退出 0。十轮同一业务编号不同数量，每轮两个实例仅一张单，明细数量等于胜方，请求重放沿用原命令和审计，无库存流水。另十轮每轮均核同一上架、报废批准与库存预占。

## 归并动作下的不同输入 · ec87d1f

[按分支观察](variants-ec87d1f.csv)补充按动作计数。同一契约的多种输入形式可能都没有 action。9 个这样的契约有 20 个互斥输入分支，折叠后会少 11 行。独立用 jsonschema Draft 2020-12 逐次匹配成功请求的 oneOf 位置，核实恰好命中一支。仅采集有调用上下文的返回，统计 SQLAlchemy 写表，不保存参数或票据。与动作表有重叠，不能重复累加。

从 backend 目录运行，PYTHONPATH 含 src、tests。每组两项数据库 URL 指向同一组全新 PostgreSQL 专库，每组输出到不同不存在的文件。下列命令用 Bash 展开。

```bash
.venv/bin/python -m pytest -vv --tb=short -p p0008_shape_probe --shapes="$T/forms1.csv" tests/test_p0007_{master_import,document_review,production,printing,production_reservation,production_notice,reverse,combined,supply}.py -x
.venv/bin/python -m pytest -vv --tb=short -p p0008_shape_probe --shapes="$T/forms5.csv" tests/p0008_variant_receipts.py -x
```

- forms1 为 44 过，196.63 秒，退出 0。另 5 个输入未从这组样本观测到。补用真实身份提交产品模板、工作簿和等价行预演，以及出库和工单的本人申请列表。补测初稿 forms2 将原始输入“是”误当作落库布尔值，forms3 将操作事件误当申请，forms4 未计列表额外的仓、货主和物料行，分别退出 1。核对实现后同时检查原始文本、相同摘要、正式确认前零产品、确认后批次开关为真，逐字段比较整份申请与详情及附加归属，另一个同岗账号看不到，未产生流水。
- forms5 为 3 过，10.55 秒，退出 0。只汇总 forms1 和 forms5，以契约和从 1 起算的 oneOf 序号为键，必填字段及声明须一致。次数累加、写表取并集。20 支均有实测，共 146 次成功返回。18 支读取无观察写表，2 支生产通知有入库草稿、生产单据和审计，无库存余额写入。此项不声称覆盖所有字段枚举。
- 早于最终业务修复的独立归档 siteci（410eef8474d9497eb94aec465470400ff142542d）make ci 退出 0，契约 83 过、后端 2674 过，13 个后端警告，4388.45 秒。该批仅作阶段对照。浏览器 release84（不含最后的货主搜索）83 过、1 失败，退出 1，35.0 分钟，路由在长名单中未找到目标货主。期初脚本在该轮运行期间更新，不把该轮作为最终结果。

## 候选版本封存检查

业务和交付介质取 ec87d1fff8e388151bd9d84d25c193720c26d6d5，Alembic 0076。4030a09 只增验收脚本和文档。以下结果以实际受测文件为准。

- 镜像 sha256:0835579226cec6eb2ed8f0442770b55048018280a5c3e3c16a0250999ba18710 在禁网、只读、无额外能力的容器内遍历 /srv。以该目录为相对根，launch.py 对应 infra/launch.py。对照 Git 管理的应用、迁移、CLI、运行入口和最终浏览器静态包。286 文件，缺失、多余、内容不同均为 0，命令退出 0。按相对路径字典序，逐项拼接小写 SHA-256、两个空格、路径和 LF，UTF-8 文件清单再做 SHA-256 为 460e8e186eedd46f019ca8d7129566c94fb5d6bcf5f9084a70d6963674fe2790。此指纹只覆盖应用文件，不含基础系统和依赖。
- 18762 站点复核 rolepilot。每个岗位独立 Chromium 会话，经本人登录页和 /v1/auth/me 核对身份、必要权限、实际 URL 和可见页面，再退出。advisor、reports 进入库存，dispatcher、sales、shipping 进入出库，picker、keeper 分别进入任务与现场，receiving、quality 进入入库和待检，planner 进入生产，opening、installer 进入初始化，approver 进入审批，admin、publisher 进入管理，reviewer 进入独立授权复核。三名管理及复核人员无审批决定、库存读及出库写权限。16 份会话退出成功，程序退出 0。本站未逐岗重复写入业务单据。
- Playwright 使用 npm run e2e，零重试、单 worker。v1empty 使用单独空库运行 -c effects.config.ts e2e/ui-cleanliness.spec.ts e2e/web-console.spec.ts，11 过、1.8 分钟。v1manage 另库运行 -c management.config.ts，1 过、10.8 秒。v1touch 另库设置 FFWMS_FIELD_TEST=1 运行 e2e/field.spec.ts，手机/平板盘点接续、丢响应查证、上架确认与过账 3 过、50.3 秒。三组退出 0。触屏重测与主套件有交集，不重复计入用例总数。

- 在另两套回归专库仍活跃时，以最终应用复测相同事前负载门槛。核实隔离的 factoryflow_test_v1_plantvolume1 无活动连接且 0076、52,000 余额、52,000 流水，createdb -T 复制为新的 factoryflow_test_v1_plantvolume8。两项应用 URL 指向新副本，复用只读账户清单，另设空样本目录，运行 python tests/p0008_pressure.py。批次 3c2c0feffb064ee6b7f9cda632f70d45，两个独立应用进程，12 会话。75.637 秒、15.865 请求/秒、0 异常、退出 0。960 次授权读取 p50/p95/p99/最长分别为 0.873/1.279/1.437/1.586 秒，240 次建单及取消为 0.298/0.605/0.755/0.900 秒。120 单全部核实人员及取消态。余额仍为 5,026,000，预占冻结为零、流水仍 52,000 行。

- v1all 以同一份最终 Web 构建和累积专库运行 npm run e2e -- -c effects.config.ts --grep-invert 'ui-cleanliness\.spec|web-console\.spec'，84 项通过、32.3 分钟、退出 0。与上面独立空库 11 项合计 95 项，含发运、HU 操作、刷新后范围恢复和长名单路由。另有模型管理 1 项。按脚本、行号和用例名去重并校验脚本集合，覆盖 e2e 下 51 个 spec 与 management 的模型脚本，96 个独立场景，[含触屏复测的 99 条结果](browser-ec87d1f.csv)。Designer 文件耗时 6.6 分钟，Playwright 提示慢文件。
- 上述浏览器验证先从 web 目录为每组分别配置独立 FFWMS_E2E_DB、专容器和实际登录信息，设 FFWMS_E2E_DATABASE_URL、FFWMS_DATABASE_URL、FFWMS_TEST_DATABASE_URL 为该组回环库。只在新建测试库运行 bash e2e/prepare-db.sh。应用目录由 FFWMS_E2E_ISOLATED=1、FFWMS_WEB_DIST 指向同一个已构建副本，证据输出 FFWMS_EVIDENCE 单独隔离。两个 effects.config.ts 批次分别指定全新 FFWMS_EFFECTS 观察文件，管理用例独立更换模型，不污染其他组。

## D0052 拒绝语义接续

截至本节父版本，上述 286 个文件和浏览器结果作为安装和交互基准。8d4c0bf 后端全量 huci 在 test_w4_1b_capability_review.py::test_hu007_nested_child_of_another_owner_is_refused 报错。另库 mixprobe 同名测试独立复现，1 失败、退出 1。原设备规则应拒绝跨货主混装。新增更早的锁内检查直接抛 ConflictError，阻止了嵌套，但领域调用不能按 EquipmentError 识别。

保留原拒绝位置和授权、过账边界。领域专用 NestingOwnerConflict 继承 EquipmentError，内部原因仅陈述 different owners，不含货主标识、内容和数量。授权网关只将这一种已授权对象间的冲突转为原有中文 CONFLICT 409，其他设备错误及不可见对象仍走原通道。补验 HTTP 报错对象、失败后空父框、子容器未绑定和流水行数。mixfixed 以全新专库 pytest tests/test_w4_1b_capability_review.py tests/test_p0008_hu_position.py tests/test_p00052_hu_types_carriers.py tests/test_p00053_final_fixes.py，33 过、19.50 秒、退出 0。

## a5ad208 · 候选版本复验

前次 huci（8d4c0bf）最终结果为契约 83 过，后端 2,689 过、1 失败、13 警告，4509.28 秒，make ci 退出 2。唯一失败即上节的设备拒绝语义。下列复验均指 a5ad208c90cc47438bdcafce2648339a7589f6ab，日期 2026-12-28，迁移 0076。沿用上文同一预设门槛和隔离方法。

### 安装、账号和服务中断

- 安装镜像 sha256:450e3214bd8b395257d19e2a763d1bb6bb8d3c5382d0775740c8d82b024e9a78。按上节方法比对 286 个文件，差异 0，应用清单 SHA-256 为 151ba6357982b968e74c4116455ba3ca97302ee5132a2c4a602e237edff6b867。构建与核对均退出 0。
- site9，独立 Docker 演练站 18769，新卷初始化、三个治理岗位验证、建仓开仓和独立审批、重放与 80 件核对均退出 0。仅在此演练站运行 backend/tests/p0008_site_recovery.py 的停库场景。断库就绪 503、执行结果未知、monitor 退出 1。恢复后原应用进程接续，轮换只读合成账号口令，两个旧会话均失效，可用量仍 80，monitor 退出 0，演练程序退出 0。再按 stop、backup、start、verify、monitor、stop 顺序逐项执行 infra/site.py，均退出 0。该次 start 使用原卷。异实例实际恢复见前文和三厂接班。
- 个人验收站 18762 使用独立本机应用与专库。核实 0076、活动登录、运行中助手和其他活跃数据库请求均为零后，仅重启本站 Web。监控六项均为零。按上节 rolepilot 方法再次核对 16 个岗位的有效权限、页面及退出（zpilot）。advisor 另核对 RAW、FACTORY、MAT01、80 件和留存的“开仓交班核对”会话，退出登录 200。两次浏览器程序均退出 0。该站保留运行，口令仅见本机私有目录。

### 带数接续与独立客户端

- xdoldz9 重走上文升级步骤。71602b8 实际运行旧版 0072 用例，1 过、12.50 秒。以本版直升 0076，127 张旧表（34 张非空）原行内容一致，原收货、待上架、出库、预占与 2 条命令、18 条审计未改。撤原单后越库 6、待上架 4、预占 6、实存及流水净额 10，组合程序退出 0。
- backend/tests/p0008_client.py 首次使用 zcli，临时库不满足客户端专库 cli 前缀守卫，应用启动前退出 1。另建 cliz9 通过同一守卫。4 项单元、协议 2025-11-25、25 个可见工具、越权写拒绝、Web 和 PDA 拣货、MCP 与 CLI 库存一致、独立批准后一次消费和重放、撤权后库存不变，退出 0。SDK 对不在发现清单中的 CAP-MD-012 提示未作客户端校验，服务端拒绝已验证。

### 多实例与连续运营

- plantracez9 按 plantrelease 方法执行 pytest -vv --tb=short tests/p0008_races.py -x -s。20 项通过，54.07 秒，退出 0。十轮同上架任务、同核损批准、同库存预占，另十轮同一出库单号竞争。结果按双方回执及事务后事实核对。
- [三厂重跑](factories.md)六次完整接班及两次综合仓续班均通过。[逐库结果](plant-summary-a5ad208.csv)保留仍有预占、冻结的在办状态，按库存键未见账实差异。

### 规模复验与异实例接班

- plantvolume9 沿用上文 52,000 键及 52,000 行流水模板，新副本上双实例运行 tests/p0008_pressure.py，完整后端及浏览器回归在其他库同时运行。批次 139eb486499c43899822a17bd7fbfecf，12 会话，1,200 次，53.975 秒，22.232 请求/秒，0 异常。960 次读 p50/p95/p99/最长依次为 0.596/0.897/1.818/2.014 秒，240 次出库建单与取消为 0.213/0.424/0.541/0.692 秒。120 组业务结果、余额、占用、流水均核实，程序退出 0。仅代表本机既定混合负载。
- 停压后核实源库无会话，目的库不存在。依上文运行 plant_restore.sh，55499 的 plantvolume9 到 55509 的 plantrecovered9（均加 factoryflow_test_v1_ 前缀）。131 张表、123 个序列，两次源端和目标内容一致，恢复核对 14 秒。再运行 tests/p0008_recovered.py，两应用进程按授权查询并分别重放原撤单，一端新建、另一端取消。恢复前后 52,000 个键，数量总计 5,026,000，位置、身份、物料、仓、单位、占用及净额核对无差异。含恢复、探活、重放和接班共 22 秒，组合退出 0。两个 PostgreSQL 实例位于同一物理主机。

### 前端和触屏

Node 22.22.0，web 目录内 npm run typecheck、npm run lint、npm run test、npm run build -- --outDir 独立新目录，随后 diff -qr 对比本次浏览器使用的静态包，整组退出 0。35 文件 80 项通过，保留 Vite 大分块提示。按上文零重试口径，zempty 空库 11 过、1.4 分钟，zmanage 模型管理 1 过、8.1 秒，ztouch 手机及平板 3 过、35.3 秒，三组均退出 0。

zall 按 v1all 的独立专库和脚本选择方式运行，84 项通过，24.1 分钟，退出 0。与上面的 zempty、zmanage 合并，按脚本、行和标题去重核对 51 份 e2e 脚本与 1 份 management 脚本，96 个独立场景全部通过，另含 3 项触屏复测。见[逐项 99 条结果](browser-a5ad208.csv)。使用 Chromium，工业实机及客户现场仍需另验。

### 最终完整回归与读写核对

zci，2026-12-28。git archive a5ad208 解出独立目录，使用本轮已安装的 Python、rcs-mock 和 Web 依赖。两项数据库 URL 指向 factoryflow_test_v1_zci，已验证为 127.0.0.1:55499 的本轮 PostgreSQL，PYTHONPATH 使用归档里的 backend/src、backend/tests、cli/src。T 为本轮独立目录，采集文件须原先不存在。根目录运行

```sh
make ci PYTEST="backend/.venv/bin/python -m pytest -vv --tb=short -p p0008_effect_probe --effects=$T/zci.csv"
```

- 退出 **0**。契约 83 过，1.18 秒，1 个 Starlette 客户端弃用提示。后端 2,690 过，2452.32 秒，含上次失败的 test_hu007_nested_child_of_another_owner_is_refused。13 个警告中，12 个是辅助类 TestAdmissionClient 有构造器的收集提示。另一个是历史 /health 在 api/health.py 和 api/routes.py 同名注册，两处均返回相同存活结果，OpenAPI 快照验证通过。生产判就绪用 /health/ready，不能仅看 /health。
- 在 zci、zall、zempty 分别退出 0 后，按此顺序将三份抓取 CSV 仅保留一次表头合并为 zchecked.csv。PYTHONPATH=backend/src backend/.venv/bin/python tools/wms-ops/effect_coverage.py "$T/zchecked.csv" "$T/zchecked-effects.csv" 退出 0。[动作表](effects-a5ad208.csv)有 216 个契约、456 个不同的契约及动作组合，均出现带身份的成功返回，共 10,066 次。read 143、write 297、draft 2、high_risk 14。未合入无关批次或触屏重复组。
- 143 个读组合累计 3,447 次返回，探针未观察到写表。RES-013 的四个动作合计 25 次，ANA-001 两个动作 5 次。正式 RES-015、ANA-002 分别观察到策略、ABC 与审计。32 个按契约声明为写的动作没有观察到写表，涉及混合契约下的列表、查询、模板、预览和路径计算等，不能据此降低整项资格。无显式动作的分支按上文独立记录。
- 本表按成功调用期间当前上下文中的 SQL 归集，重放、重复场景和最后回滚的测试事务也可能产生成功返回。无法覆盖其他连接、外设和全部外部 I/O。实际提交、拒绝无副作用、库存净额及实物责任须结合对应专项、审批回执和三厂末班核对，不据此推断各入口各岗位的全部排列均已执行。

### 交付核实

个人站 Web /app/ 返回 200，/health/ready 返回 ready、database ok，infra/site.py monitor 退出 0。按站点专属标识核对后只读复核 0076，16 个账号、10 个库位，80 件期初一笔、预占及冻结均 0。期初命令一次，期初审批消费一次，IAM-REVIEW 消费 16 次。四个 .command 文件均有执行权限并通过 zsh -n。此处是个人体验起点，不用于验收重置。临时安装站已停止。为保留复审原始数据，本轮两个隔离测试容器（回环 55499、55509）仍保留，使用自动移除模式，停止前须核实留存要求。它们不参与个人站运行。

最后文档更新后重新运行岗位矩阵生成、make capabilities docs-check，未产生矩阵漂移。运行资格表逐项计数为查询 85、数字提案 35、独立审批 2、人工 94。与产品地图、Proposal、交接和操作指南相关的仓内链接已核对。
