# P0006.4 / P0006.5 现场与助手交付证据

环境为本机独立工作树、Python 3.12、独立 Node 22、PostgreSQL 16、真实 Chromium。
验收库 factoryflow_pda_accept，升级原库 factoryflow_pda_dev 恢复到 factoryflow_pda_upgrade。
空厂复跑库 factoryflow_pda_repeat。均为本批创建的 ff-pda-65 实例，不用旧交付或试用库。
原始日志与退出码保存在该工作树忽略目录 tmp/terminal 下，按下述短名取 .log、.rc。
含合成数据和本机会话信息的材料禁止随 Git 传播。测试执行不经过截断输出的管道。

## 基线与运行方式

- 接续 3cd4e97，fc8784e 登记授权，f55daad CLI、MCP、委托身份，27c188a 现场端，
  82b9d65 助手与 0072，4152d8f 优化手机触控及侧栏、增加代理审批实测与站点指南。
- CLI 使用独立 Python 环境安装 `pip install './cli[mcp]'`。真实验收脚本只接受本机隔离服务。
  新库核对 current_database()、容器 ID 和端口后迁移并执行 tools/wms-ops/bootstrap_admin.py，
  以 database 认证和 web/dist 启动；合成验收账号与口令仅从受控环境注入。
  设置 FFWMS_CLI_TEST_URL 和 FFWMS_CLI_TEST_PASSWORD 后，
  `python cli/tests/flow.py` 经 CLI、Playwright 和独立 MCP 客户端验证连续业务。
  `python cli/tests/live.py` 验证基础客户端。已准备实际库存的隔离升级站，
  通过 TEST_WAREHOUSE 和 TEST_OWNER 选择范围，再执行 `python cli/tests/approval.py`。
  这些脚本会真实创建业务，请勿在正式环境中运行。
- 后端定向测试在 backend/ 下用 `.venv/bin/pytest -x -vv --tb=short`。
  FFWMS_DATABASE_URL 与 FFWMS_TEST_DATABASE_URL 同指当次独立测试目标。
  专项 ai3 涵盖 test_p00065_runtime.py、test_p00051_migration_upgrade.py 和
  test_p00051_http_contract.py，13 通过。ai4 加入异常回滚及兼容格式传输测试后运行
  test_p00065_runtime.py 和 test_p00065_agents.py，8 通过。均为退出 0，存在重叠，不累加。
- 每组浏览器用独立新库分别升级、引导、传入 FFWMS_E2E_DATABASE_URL、
  FFWMS_E2E_DB、FFWMS_E2E_CONTAINER、FFWMS_E2E_PASSWORD、FFWMS_E2E_PORT 和
  FFWMS_EVIDENCE。使用 web 的 Playwright 配置及 list 报告。浏览器模拟键盘回车与设备宽度。

## 委托 A–F 与关键事实

|要求|真实执行与判断依据|证据|
|---|---|---|
|A 空厂配置|经 CLI 建仓、区、库位、月台、分配属性、货主、单位、两种物料、批次、HU 类型及实例、载具、独立人员与委托角色。仅引导账号由运维工具初始化|flow1、repeat6 均退出 0|
|B 收发|10 件入托上架，在 Web 读 CLI 原单，手机用真实任务扫码确认 4 件并单独过账。部分脱托、实际装箱和封箱、关联发运、复核装车，发运前在库 10，发运后原批次原托 6，单据 shipped|OUT9F3A444、PICK-OUT9F3A444；第二次独立空库 OUTA8E6FFC|
|C 生产|仓库管理线边，另收原料 10，备料、送达和交接 6 后仍 10，消耗 4、退回 2 后仍 6，5 项事件。退回仍保留原需求占用，未当作额外可用量|flow1、repeat6 原工单 1、任务 4，原始 read 接口逐步断言|
|D 异常与盘点|使用既有真实多岗位流程，登记冻结、独立判定、同位换装、核销、现场处置、盲盘认领、复核、独立审批、差异过账及关闭|p0007-incidents.spec.ts、p0007-counting.spec.ts，参见最终浏览器清单|
|E 同一业务事实|CLI 创建，Web 定位原单，PDA 拣货，MCP 委托主体逐行与 CLI 比较，两种物料各余 6。本机模型读回同仓物料 LOT53D274A、批次 BATCH542D34F 余 6，程序断言工具回执|flow1、factsE、siteui2 均退出 0|
|F 故障及授权|提交前注入审计故障时单据和命令均未提交，原键恢复只建一次；提交后丢响应原单已存在，恢复不重建。事件屏障控制停止和撤权，两个同版本确认仅一个 200，另一个 409。跨账号不可读，权限变化旧历史不可见|ai3、ai4，均用真实 PostgreSQL，模型由确定性输入替代|
|F 真实代理|独立 Python SDK 协商 stdio 2025-11-25，查询岗位发现 15 项含状态工具，写入和登出后拒绝。另一委托验证禁直接过账、申请、分别查询待审批、独立审批、核销、原键重放、撤权后拒绝，库存未动|live1、live2、grant1、repeat6 退出 0。非商业客户端或设备现场验收|

## 运行时与界面

- 本机已安装 Ollama qwen3.5:9b，通过原生流式工具接口，未调用收费云模型。
  real2 按仓 3、货主 4 核对在库 13，write1 中文提案核对 create、warehouse、编码及名称，
  本人确认后从 /v1/auth/me 的仓库列表核实新增仓库。均 2 轮，退出 0。
  panel1 以此模型运行 assistant.spec.ts，最小化、导航到现场、全屏、换设备、换人隔离通过。
  未配置模型的分支单独在全量浏览器验证，不把离线错误当作真实推理。
- 现场专项 field4 运行 field.spec.ts 和 p0007-picking.spec.ts，3 通过。
  断线移除实时数据，错扫拒绝、重扫不重复写、截断已提交响应后从原命令查证。
  行确认后库存流水增量 0，按任务过账后增量 2，扫描证据仅一条。
  siteui2 在独立终端实际启动的 18366 上重登 field、checker、admin，
  核对容器入口、批次 6 件、盲盘账号只有一个现场模块、同一助手回执恢复、宽屏侧栏不遮住作业区。
- 兼容 OpenAI 格式的分片、限流和中断通过固定数据流测试，没有向托管服务发送业务事实。
  工业扫描头、相机、蓝牙设备、真实客户网络、商用 AI 客户端和多实例压测未验证。

## 0071 到 0072

在原代码运行的 0071 服务用 CLI 创建在办单，计划 17 实收 13。
停止本次开发监听，用 pg_dump -Fc 备份并 pg_restore --exit-on-error 到另一空库。
alembic upgrade head 后从两库分别读取每张原表 `select to_jsonb(r)::text from ... r order by 1`，
除 alembic_version 外 125 张表共 398 行完全一致。仅增加 assistant_thread、assistant_run。
含 1 行库存余额、1 行流水、1 行上架需求、19 条命令、84 条审计、6 个主体及委托记录。
原收货单继续接收 4，按相同引用 --recover 后 replayed 为真且在库 17。
备份、up72、continue71 退出 0。恢复前后均运行 verify_invariants.py、reconcile.py --check all。
独立验收站截至联验后，余额 7 行、流水 16 行，库存和入库违规及冻结不一致均为 0。
注意余额包含零量身份。验收站保留，不把恢复副本覆盖回原库。

## 已整改与诊断

- agred 复现代理身份和委托人丢失。改为真实委托与资格准入后 agents 24 通过。
- w1、w2 类型及 lint 错误修复。field2 误把行确认等同过账，按实际生命周期纠正。
- seedold 收货缺少业务命令号。CLI 在契约必填且未传时复制稳定外层号，seedold2 在原收货单成功。
- genai 初次比较未做 JSON 规范化，genai2 核对所有旧路径无变更后增补新路径和类型。
- ai1 空范围按网关隐藏返回 404，改用另一有效货主证实运行中范围变化；ai2 发现等待状态误识别，
  按正式 requested 状态修正三入口，独立审批及不扣账均实测。
- real1 使用 qwen3.5:0.8b 重复发现工具，未完成查询。明确点名的工具按允许集合收窄，
  改用本机 9b 验证，不主张小模型或任意模型稳定完成。
- webai、front2、front4 发现浏览器类型或 Node 全局声明问题。修正代码后再次执行完整 Web 检查。
- taskstatus1 发现 CLI 状态命令给出在途诊断而非完整任务行。改用任务详情，诊断独立保留。
  taskstatus2 与原拣货任务详情相等，单测 4 通过，repeat6 在全新业务中再次验证，均退出 0。
- 运行期间主动停止的本次临时 uvicorn 监听收到 TERM（143），与测试退出码分开记录。

## 多步查询、实际中断与对象定位

- 首次明确指定出库与库存查询时，模型只调用第一个工具，文字表示稍后再查，测试拒绝通过。
  调整运行时，成对传递函数调用和回执，点名但无回执的动作不得被当作完成。
  ai5 运行 test_p00065_runtime.py、test_p00065_agents.py、test_p00051_http_contract.py，
  15 通过，退出 0。包括连续两次只给出文字时任务未完成、部分实绩仍可读。
- 升级库中真实本机 9b 模型经过三轮返回入库与库存。twoin 首次独立校验将入库当作平铺 rows，
  退出 1。按 orders.rows 在同一已持久化任务重新校验，verifyin 退出 0。入库 INf1b0d5e、
  收货 Rf1b0d5e，物料 Pf1b0d5e 在库 17。未改动实绩。
- 验收库 twoout 模型首步出库查询成功，第二步本机 Ollama 连接中断，任务 failed，脚本退出 1。
  原账号在同一任务按当前 revision 继续，resumeout 退出 0。四轮中共两条实际工具回执，
  出库 OUT9F3A444 为 shipped，BATCH542D34F 余 6。保留原失败事件，未重复首次调用。
- links1/2 链接已定位单号，但登录默认仓与目标仓不同，未见对应行。按回执中仓和货主在
  当前授权清单内定位，并在同一路由切换单据时重读。links3 在 18365 先点入库单再点收货单，
  校验地址、仓库 waf1b0d5e、货主 owf1b0d5e、两张单据各自可见。siteui3 在 18366 验证
  field 现场扫码、checker 盲盘入口、admin 由双回执进入发运原单和批次库存。均退出 0。
  front6 运行 make web-check 与 npm run build（隔离输出后复制到站点），72 单测及构建通过，退出 0。
- surface1、surface2 和 finalweb3 三组浏览器 11、10、58 通过，按文件、位置与用例名称
  比对 39 文件 79 个唯一用例，覆盖原始清单。回执导航变更后另以 webonlyfull 进行全量复测。
- ci65 与 finalci 分库并行时同一 PostgreSQL 实例在 11:15:49–53 拒绝 9 次连接。
  记录对应失败，另用相同镜像的独立实例重新完整运行 make ci，不修改测试或连接限制。

## 新会话与中文查库

- b5d9478 实机首次快速输入时发送不可用。draftred 将实际新会话响应暂留到填完输入，
  实证收到回执后文字丢失（1）。新会话未就绪期间禁用编辑，draftgreen 同一屏障实测通过（0）。
  natural2–5 辅助脚本分别遇到列表未就绪、同名选项及刷新按钮定位冲突、重复进入 web 目录，
  已更正脚本。正式 Playwright 场景保留实际响应屏障、禁用断言，并在恢复后发送和核对目标。
- natural6（1）普通中文查询时本地模型自行要求 limit=500。traceq 只读复现并独立校验
  JSON Schema，最大值 200。维持拒绝，不改业务契约。natural7（0）用 auditor 本人、仓 WD6072C9、
  货主 O9F888DD 在浏览器按指南用中文指定默认分页，无能力编号，得到两行。compare6（0）
  只读比较该任务结果及 stock_balance 联接 inventory_identity、product 的在库正量记录，
  核对总数、仓、货主、库存身份、物料、库位、单位、在库、预占及冻结。身份 1 的 LOT53D274A
  为 6/0/0，身份 4 的 RAW1B4E997 为 6/2/0。无真实客户数据。
- front7 类型、ESLint、72 单测及构建退出 0。paneloff 在独立新库重验类型、助手测试 lint 和
  无模型路径，panel2 在另一空库使用本机 qwen3.5:9b。两次均运行 e2e/assistant.spec.ts、
  e2e/field.spec.ts，各 3 通过、退出 0，含输入保护、最小化、跨设备恢复和不同账号隔离。

## 综合回归中的环境与界面问题

- 旧构建 ci65 退出 2，契约 83，通过 2394、失败 3。库存保护两例取不到 result，批次追溯一例
  收到 401。新后端 finalci 退出 2，契约 83，通过 2392、失败 6。保留字段矩阵中 CNT 011、014，
  DOC 002、003、005、006 在契约校验之前收到 401，原期望 422。两次并行任务共用数据库服务，
  与实例拒绝连接同时发生。cases9 从原日志提取九个 pytest 节点，在新库原断言重跑 9 通过，退出 0。
  仅凭 401 无法证明每条都源于连接上限。完整复测使用单独 PostgreSQL 实例，版本及连接限制不变。
- 额外尝试将所有测试放在同一累积库。webonlyfull 退出 1，60 通过、3 失败、16 项因串行依赖未运行。
  设计器地堆预览返回可应用及 35 个堆叠位置，数据库无锁等待，Playwright 快照中按钮的可访问名称
  滞留为 loading 应 用，trace 显示图标离场动画。原 240 秒保护触发。货架和地堆应用按钮改用
  固定中文可访问名称，忙碌时明确禁用。未变更预览、摘要、应用、库存或权限规则。
- 另两项要求无仓库及首屏出现新建货主，混跑后已有 63 仓，货主按编码排序第 61/62，
  SQL 核实 E2E-OWNER 已持久化。遵循 Makefile 各套件的空库前提重新验证，不删除用例。
  最新前端 front8 经 make web-check、npm run build 退出 0，72 项单测通过，保留 Vite 包体积提示。
  同构建 uiclean 在空库先执行 ui-cleanliness.spec.ts、web-console.spec.ts，11 通过。
  designfinal 另一空库跑 designer.spec.ts，10 通过，均退出 0。混跑复测也已通过原地堆用例。

## 末次界面复核

- aeb11c7 后，初轮正式分库 uiclean、designfinal、routesfinal 依次 11、10、58 通过，均退出 0。
  原单库混跑 browserfinal 地堆通过，合计 69 通过、2 失败、8 因串行依赖未执行，退出 1。
  两项均为上述空厂数据前提。finalsite 经 ffwms 1.0.0 用 auditor 登录和退出，发现并执行
  库存查询，与 compare6 一致。再以现场、盲盘及管理员三角色检查实际站点，退出 0。
- 仅助手分析文字显示继续修正。原截图的表格分隔符在手机和侧栏换行后无法对应列名。
  front9 发现 TypeScript 判空问题，front10 测试误匹配外层容器，修成比较所有列名。
  front11 的 make web-check 和独立目录构建通过，74 单测，退出 0。show1 对同一真实任务
  以 390 和 1400 宽度恢复，逐行断言物料、在库、预占、工具批次及面板无横向溢出，退出 0。
  panel3 本机 qwen3.5:9b + 新库运行助手、现场 3 项，再次退出 0。分析文字未变更业务事实。
- 本机隔离合成数据截图见[现场查库](field.png)、[盲盘空队列](checker.png)、
  [同一账号在手机上恢复查库分析](assistant.png)。空队列仅证明岗位视图，盲盘业务见独立多账号用例。

## 交付核验（2026-12-27）

产品提交 63615b1b4d32a89d650f11d2a0edf214e9cebb6f。基线 3cd4e97。运行环境和开发分支见交接。

|目标|最后执行记录|结果|
|---|---|---|
|后端和契约|independent，独立 PostgreSQL 16.16，make ci。后端、CLI 和工具与 b5d9478 无差异|退出 0，后端 2398 通过、20 条警告，契约 83 通过、1 条警告，包含文档和能力检查|
|CLI、MCP、助手|真实委托、独立审批及原键恢复见前文。finalsite 校验实际客户端，panel3 真实推理，show1 双屏恢复|均退出 0|
|Web|front11，make web-check，再从 web 执行 npm run build -- --outDir ../tmp/terminal/web-front11|类型、ESLint、31 文件 74 测试、构建退出 0。产物同步 dist，服务根文档用 cmp 与本次构建比对一致|
|最终浏览器|release11、release10、release58 各自独立新库，各自主机回环端口 18368、18369、18370|三次退出 0，11 + 10 + 58 = 79，见[逐项清单](browser.md)|
|升级和接续|backup71、up72、continue71，原版本真业务、备份恢复、逐表比较、续收和重放|均退出 0。旧库 125 张既有业务表 398 行一致|
|验收站|18366，factoryflow_pda_accept，0072。末次健康、Web、现场台和 OpenAPI 均 HTTP 200|7 行余额、16 行流水、302 条审计。verify_invariants 和 reconcile --check all 退出 0，违规和差异均 0|

### 浏览器复跑

先构建 Web。每组都用新建空库、独立引导账号和可校验的数据库地址，按前文运行迁移和引导后，
在 web 目录按以下组合调用 Playwright。禁止把正式数据、历史验收库或本次产品验收库作为清理目标。
沿用 Makefile 各套件独立前提。第三组包含现场、助手、控制台业务、经营、集成与验收流程，
同库累积。真实模型路径需另传模型配置，默认分组覆盖未配置提示。每组开始前分别设置本组的
FFWMS_E2E_DB、FFWMS_DATABASE_URL、FFWMS_E2E_DATABASE_URL、FFWMS_E2E_CONTAINER、
FFWMS_E2E_PASSWORD、FFWMS_E2E_PORT 和 FFWMS_EVIDENCE。

```bash
# 第一库
node_modules/.bin/playwright test e2e/ui-cleanliness.spec.ts e2e/web-console.spec.ts --reporter=list
# 第二库
node_modules/.bin/playwright test e2e/designer.spec.ts --reporter=list
# 第三库，当前文件名不含空格
node_modules/.bin/playwright test $(find e2e -name '*.spec.ts' ! -name 'web-console.spec.ts' ! -name 'ui-cleanliness.spec.ts' ! -name 'designer.spec.ts' | sort) --reporter=list
```

### 保留边界

- 真实本机 Provider 可用，不保证每条自然语言请求都能生成合法参数。分页请给出范围，
  文字答复不参与库存对账，命令与回执逐步核实。当前模型资格不覆盖实物确认或代人审批。
- 保留已有健康端点 operation ID 警告、退拣空 HU 的 SQLAlchemy 提示、测试辅助类收集及
  Starlette 兼容提示、前端体积与安装时 npm 依赖提示。未放宽业务断言或关闭告警。
- 临时测试实例 ff-pda-65-ci-only 和 ff-pda-65-web-only 已核对 ID、端口、无业务连接后停止并自动移除。
  保留 ff-pda-65、升级原库与副本、本次验收站。原始日志和 .rc 仅留本机，未上传账号或密钥。
  真实工业硬件、客户内网、云端供应商和具体商业 Agent 客户端未联调。

## 4cedd6d 复审整改 · 成因及分层证据

仅使用 Docker 容器 ff-pda-rework（127.0.0.1:55488）与独立的 ff-pda-rework-ci（55489）。
应用库 factoryflow_pda_rework，测试库 factoryflow_test_pda_<批次>，浏览器每批独立
factoryflow_e2e_pda_<批次>。沿用 0072，无迁移，不使用试用库或既有验收库。下列简称对应隔离工作树
tmp/terminal 下的日志和真实退出码。日志含本机运行信息，不提交原始跟踪包、口令或会话凭据。

### 业务计划与运行资格

- rrred 在原 4cedd6d 复现。普通中文要求核实出库和库存，只有出库工具结果却结束为成功。
  另一例传入 27 行只保留 12 行，源于把模型用的摘要写成了业务原文。两项均为失败，未改低断言。
- rr2 首次委托确认比对使用了错误的授权快照字段，修正为 unrestricted。rr5 的资格测试只查顶层 properties，
  未覆盖 oneOf，改为逐分支核对动作集合。rr6 在 89eb202 实现上执行，退出 0。
  从 backend 运行 `.venv/bin/pytest -vv --tb=short tests/test_p00065_rework.py tests/test_p00065_agents.py tests/test_p00065_runtime.py tests/test_p00051_http_contract.py`。
  25 项通过。逐项核对 187 项模式和混合动作，实收 14 个不同库存身份，完整回执 14，摘要 12，
  分段 10+4 与原身份相等。越权回读被拒，只有局部事实时拒绝全量结论。多步额度停止、原键恢复、
  审批、撤权、双确认、事务故障、越权中间步停止、前序结果保留、后继不执行，以及拒绝、变更摘要和前向引用均覆盖。
- rcli1 在专用站运行 `python -m unittest discover -v -s cli/tests`（4 通过）、
  `python cli/tests/live.py`、`TEST_WAREHOUSE=7 TEST_OWNER=5 python cli/tests/approval.py`、
  `python cli/tests/flow.py`。四个命令均退出 0。CLI 环境为 tmp/terminal/client，MCP 1.30。
  一次确认创建两仓、原计划重送不重建、代理不可直写、独立审批和撤权后拒绝。
  OUT7545EBC 由 CLI 开单，Web 读取，PDA 扫码拣货与过账，实际装箱发运后结存 6，另一个原料供 6 耗 4 退 2，余额 6，CLI 和 MCP 同范围读一致。

### 本地真实模型与独立核验程序

测试端仅允许本机 18365、FFWMS_AI_ACCEPTANCE=isolated，使用合成编码。Ollama qwen3.5:9b 在
127.0.0.1:11434 运行。没有业务模拟 API。独立测试驱动只通过 HTTP 或 MCP 操作。数据库核验程序另启进程，
确认服务器、端口、库名后只读。重跑使用独立空库、原有迁移及引导工具和新标签，先在本机设置
FFWMS_CLI_TEST_URL、FFWMS_CLI_TEST_PASSWORD 和 FFWMS_DATABASE_URL，口令从私有配置注入。
必须使用有 MCP SDK 的 CLI 虚拟环境及后端虚拟环境。按顺序执行，不并发争抢本机模型。

```bash
FFWMS_AI_ACCEPTANCE=isolated tmp/terminal/client/bin/python cli/tests/ai_chain.py EC04 external
FFWMS_AI_ACCEPTANCE=isolated tmp/terminal/client/bin/python cli/tests/ai_chain.py IC04 internal
backend/.venv/bin/python cli/tests/ai_facts.py IC04:internal EC04:external
backend/.venv/bin/python tools/wms-ops/verify_invariants.py
backend/.venv/bin/python tools/wms-ops/reconcile.py --check all
```

IC01 首轮现场人员缺 task.read，分派拒绝，补齐测试人员岗位并要求助手按真实名册核准整单执行人。
EC02 在创建上架计划时遇到嵌套 Schema 的本地引用解析失败，提取定义到 MCP 参数根。两次失败保留，
不计作完成。IC02、EC03 先后跑通各 28 份回执，rcheck2 双链独立核对退出 0。最终加测让外部模型
在四个计划工具中自行选择，审批后再自动查询库存，当前程序每条要求 29 份回执。外部 EC04 与
reconcileExt 退出 0，仓库 13，货主 8，物料 11，出库单 6，发运 4（均为隔离库内部定位值）。

最终 IC04 内部链退出 0，仓库 15，货主 9，物料 13，出库单 7，发运 5。rcheck4 对 IC04、EC04
分别只读核对并执行总库不变量和对账，三条命令均退出 0，违反项 0。后端 89eb202，模型驱动及断言见
4892f46 的 [ai_chain.py](../../../cli/tests/ai_chain.py) 和 [ai_facts.py](../../../cli/tests/ai_facts.py)。

| 每条链的业务片段 | 实际执行者和边界 | 独立事实 |
|---|---|---|
| 初始化制造工厂 | 内部通过中文识别目标再由模型填参，外部由模型从四个 MCP 计划工具中选择并填参，确认后执行 18 步 | 2 仓、4 库区、2 物料，身份来自前步返回 |
| 采购入库和销售出库 | 中文目标，模型提案，确认后下达入库单并创建出库单 | 采购 10、销售 4，各一张 |
| 收货、上架、分配 | 另用结构化计划组织上架和出库分配，现场账号登记到货、收货、上架过账和确认预占 | 上架任务 posted，收货 +10，上架 -10/+10 |
| 组织拣货 | 中文目标，模型提出生成任务和分派，执行至等待现场；未过账时再继续仍须等待 | 两次等待审计，任务分派给对应现场人员且最终 posted |
| 装箱发运 | 独立现场岗执行拣货、包装、复核、装载和发运 | 拣货 -4/+4，装箱 -4/+4，发运 -4，出库单和发运单均 shipped |
| 核对出库及库存 | 中文目标，模型发起两次授权查询，无写入 | 8 行流水均为现场人，净增 6，在库 6，预占和冻结均为 0 |
| 独立审批后继续 | 结构化计划发起报废申请，post=false，审批岗另行登录决定，原申请主体续办并复查库存 | 审批 consumed，未执行实物报废，库存未变 |

每条链有 4 个无能力编号的真实模型中文目标和 3 个程序指定的结构化计划，共 7 份成功计划、
29 个互异的成功命令与对应回执。每条链 6 份写计划由驱动模拟人工核对并通过本人会话确认，
外部链另查 6 条委托人决定审计。测试脚本预置现场证据和交接次序，使用实际岗位与受控 API。
模型无审批权，既不产生现场实绩，也不充当对账判据。未验证单条任意自然语言即可全程无人值守。

### 浏览器复现与整改过程

工作树使用 Node 22.22.0（nvm），本机系统 Node 的 llhttp 动态库不匹配，未更改系统依赖。
rw5 执行 `make web-check`、在 web 下 `npm run build -- --outDir ../tmp/terminal/rrweb5` 均退出 0。
类型检查、ESLint、Vitest 31 个文件共 74 项通过，构建保留 Vite 大包提示。独立产物未写入旧站 web/dist。
触摸测试配置更新后 rw6 再次运行 `make web-check`，退出 0。

- rmob1 8 过 3 失败。盘点进度页签超出视口，两个异常用例不能切到库存保护。核对数据库仍有冻结 4，
  没有待授予锁。整改页签换行、分栏和触控区域。rmob2 12 过 1 失败，新增上架测试用字面“过账”定位，
  实际按钮有字间空格，改成按按钮角色和首尾锚定名称匹配，保留过账前后数量和流水断言。rmob3 9 过。
- rmob4 和 rmob5 各 17 过。两版之间调整窄屏明细标签与数值的排版。rdesk4 桌面 13 过。
  进一步核查发现 Desktop Chrome 预设自带 hasTouch=false，以上仅作窄屏或桌面操作证据。
  现于项目级覆盖，现场台入口断言浏览器有触点，作业台链接、拣货上架确认与过账、公共提交使用 tap。
  其余步骤仍有鼠标点击和键盘模拟扫码。无重试，未放宽超时或业务判据。

### 最终现场端与桌面端

两个批次使用同一 rrweb5 构建。每批使用新建空库，分别校验数据库身份，按项目工具升级到 0072 并引导账号。
在 web 设置 `FFWMS_E2E_ISOLATED=1`、`FFWMS_WEB_DIST` 为独立构建的绝对路径、专库对应的
FFWMS_E2E_DATABASE_URL 和 FFWMS_DATABASE_URL、引导口令与 E2E 口令、独立 FFWMS_EVIDENCE 输出目录。
不要让默认 prepare-db 指向验收站。下列命令各用一库，在测试进程启动前设置好上述变量。

```bash
# factoryflow_e2e_pda_rmob6
FFWMS_E2E_PORT=18369 FFWMS_FIELD_TEST=1 node_modules/.bin/playwright test assistant.spec.ts field.spec.ts p0007-receipt p0007-depallet console-movements p0007-production p0007-counting p0007-reverse p0007-incidents --reporter=list
# factoryflow_e2e_pda_rdesk6
unset FFWMS_FIELD_TEST
FFWMS_E2E_PORT=18368 node_modules/.bin/playwright test p0007-receipt p0007-depallet console-movements p0007-production p0007-counting p0007-reverse p0007-incidents console-outbound.spec.ts console-tasks.spec.ts --reporter=list
```

rmob6 共 17 通过，退出 0。Chromium，390×844 及 820×1180 平板接续。登录、分派和审批使用真实测试账号。
三条助手场景覆盖跨页和换人、计划审阅、逐步回执及委托人决定；三条现场用例覆盖扫码查询、断线恢复、
错码、重扫、拣货提交丢响应后查证和上架先确认再过账。另 11 条保留业务断言，在现场入口完成分批收货和短收、
部分脱托装箱发运、移库补货调拨、生产备料交接耗退、盲盘复盘与独立调整、分批退货和退供、异常隔离与换装。
[扫码核对实际出库单](field-order-rework.png) · [窄屏盘点进度](field-count-rework.png)。

本机复审站 rready5 返回 0。验证六账号实际登录，用 planner 扫描 SOEC03、worker 进入我的任务、
counter 进入盲盘入口。三岗位宽度 390，单号状态已发运。账号、启动脚本和 Web、PDA 链接见
[操作路径](../../help/P0006-terminal.md)。本轮为浏览器触摸模拟，未接工业手持设备、厂商云或客户系统。

rdesk6 桌面 13 通过，退出 0。与最终触屏站共用业务断言，另覆盖出库异常和任务接管。
两批均使用最终触摸配置及 rrweb5。合计 30 次浏览器执行，部分为跨入口重复场景，未重跑上轮其他无关页面。

### 复审整改全量结果

2026-12-27，产品 6eaeb12fb41d040d9f73046480713533ba4dcea8。rrcomplete 在一次性 PostgreSQL 16.16
实例 55489 上运行，已校验库名 factoryflow_test_pda_rrcomplete。使用项目虚拟环境 Python 3.12，
按项目迁移工具建库，仓库根执行 `make ci`。启动时为 89eb202；与最终产品之间
`git diff 89eb202 6eaeb12 -- backend tests tools` 为空。后续 CLI、Web、文档单独按上文验证。

| 验证 | 结果 |
|---|---|
| 编译、文档一致性、能力与帮助目录 | 通过，187 项 |
| tests/contract | 83 通过，1 条 Starlette TestClient 依赖弃用警告 |
| backend | 2408 通过，0 失败，20 条警告，2773.87 秒 |
| make ci | 退出 0，保留原 pytest 限时保护 |

后端警告涉及 TestAdmissionClient 辅助类收集、health 操作名重复、退拣服务空主键读取，未屏蔽。
rfinalcheck 在产品提交后重跑 IC04/EC04 的 ai_facts、verify_invariants、reconcile --check all、
复审站岗位核对与 make docs-check，退出 0。两条链各余 6，无预占或冻结，所有不变量通过。
核对 CI 容器身份、端口和零客户端连接后停止该临时实例。保留本机 18365 复审站及 55488 隔离合成数据，
未操作试用库及原验收库。没有新增迁移，没有重跑旧版升级。待技术复审与产品验收。
