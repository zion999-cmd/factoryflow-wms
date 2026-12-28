# P0008 实施验证

## D0034 · 策略与 ABC

基于 0b70a52 的本节同提交变更，0072，PostgreSQL 16 独立容器，每组新库。Python 3.12.12，Node 22.22.0。每组取进程退出值，集合有重叠。

复现使用 test_p00051_capability_http_matrix 的 scene、http、operator，仅授 stock.read 和本仓本货主。修复前 RES-013 set_config 写 distance=80，HTTP 200，从无到版本 1。ANA-001 compute 在无历史时没有分类行，改用 test_p00054_space_abc_slotting 的 _ship 实发 3 后，同一只读角色能创建一行。ABC 发运、拣货聚合原先缺仓或货主条件，重算会覆盖人工决定。

修复后按 test_p0008_strategy.py 重演。旧写动作 400，新写无权 404，业务表无变化。写入另需 strategy.manage。授权人同键重放不递增，版本冲突 409，停用保留值，重新启用至 v3。用 pg_blocking_pids 证实竞争等待。异仓同货主分类为空，跨仓调整拒绝，人工 C 重算后同一行仍为 C。读处理器注入误写会被网关拦截。防线覆盖受认证处理器在当前连接上的 SQLAlchemy DML/DDL（允许追加审计），不将此当作对原生 SQL、外部 I/O 或所有动作业务效果的证明。

- backend 下 .venv/bin/python -m pytest -vv --tb=short，以下为 tests/ 下文件名（省略 test_ 与 .py）。
- p0008_strategy（当时四例）、p00051_capability_matrix、p00051_capability_http_matrix、p00054_acceptance、p00054_space_abc_slotting、p00065_agents、p00065_runtime、p00065_rework，613 passed，239.69s，退出 0。此批早于网关通用拦截。
- 增加拦截后 p0008_strategy（六例）、p0007_alerts、p0007_combined、p0007_printing、p0007_production_execution、p00065_agents、p00065_runtime、p00065_rework，46 passed，84.65s，退出 0。含真实处理器与声明一致性检查。
- 隔离 Uvicorn，FFWMS_AUTH=database，真实 ffwms preview。按仓和货主对 RES-013 get_config 返回 0，旧 set_config 退出 3（contract_violation），新 RES-015 写预览退出 3（READ_ONLY_REQUIRED），逐次查策略行均为 0。首轮未设置数据库认证得 401，不计作验证。
- web 的 npm run typecheck、lint、build 退出 0，大包警告保留。独立 e2e 库 Chromium console-strategy.spec.ts 一项通过，28.3s，退出 0，提交后读回作用域和持久化版本。此处用历史综合测试账号，最小授权依据后端专项。
- make capabilities 导出 189。docs-check 首次发现契约清单、静态风险表及帮助版本缺漏，按一行一契约修订。历史 187 项审查截面保留。后续仍需全量 CI、MCP 及各入口权限回归。

## D0035 · 正式初始化和会话生命周期

基于 83099f1 的同提交变更，迁移仍为 0072。旧 bootstrap_admin 在独立空库中给两个账号各 58 项相同权限（含发运、独立审批和平台管理），重置密码后原会话 revoked_at 仍为空。旧脚本复现为临时 PostgreSQL 探针，退出 0 表示重现问题。未接触旧站。

- 同上 pytest 方式。test_p00051_{identity_gaps,identity_api,lifecycle_api,third_review,management_api,http_refusals}、test_p0007_foundation、test_p00065_{agents,rework} 共 68 passed，39.12s。首管测试随后改为独立空库，避免其他测试先创建的管理账号污染前提。
- test_p0008_install 共 3 passed，19.18s。真实命令拒绝复用口令，旧命令与正式入口同源，重复安装不重置凭据或启用人员，旧角色额外授权出现在预览，持有旧摘要拒绝，更新摘要后新旧人员并存。停用、重置及回滚核查原人和代理会话，重建委托不会复活旧令牌。
- test_p00051_{approval_authorization,identity_gaps}、test_p0008_install、test_p0007_review_concurrency 合跑 24 passed，34.81s。含 PostgreSQL 并发管理变更及首次管理员的精确权限断言。
- Chromium console-strategy.spec.ts 在新 E2E 专用账号初始化后 1 passed，19.0s。以上退出值均为 0。bash -n tools/wms-ops/trial.sh 和 make docs-check 通过。未执行旧试用脚本或改动试用站。岗位授权复核操作及完整岗位矩阵另验。

## D0035 · 敏感授权、独立复核与实际执行

基于 8572a27 同提交，0072 / 189，增加两条管理 API 和前端类型，不增加业务能力编号。旧管理入口允许管理员把现成业务岗位分给自己，修改自己已有岗位时只对两种扩权字段设限。现在服务端重新核对有效会话和权限，识别所有实际持有人。涉敏变更首次请求只创建复核待办。账号停用、撤销授权、业务过账不走此待办，不替代单据或库存强制审批。操作步骤见[实施清单](../../help/foundation-onboarding-guide.md)。

- test_p0008_access、test_p00051_{http_contract,management_api,lifecycle_api,approval_authorization}、test_p0007_review_concurrency、test_p00065_{agents,rework,runtime} 同组 59 passed，52.72s，退出 0。独立库 28 passed，24.48s，退出 0（access、p0007_reports、p00063_query、p00051_http_contract）。保留 health 重复 operation id 警告。身份复核与业务审批隔离到 SQL 查询，含报表和总览。pg_locks 证实申请排队后撤权，授权被拒且不落待办。发放后注入事务失败，权限和核销都回滚，可重试。验证了变更版本、复核后范围变化、本人自授、本人角色增权及再启用、敏感密码重置、重放和拒绝。
- 初跑 21 通过 2 失败，原夹具未取得敏感岗位复核，改为先设置范围再用真实复核人通过 HTTP 办理，原断言保留。之后组合回归曾各有一项失败（39/40、58/59），旧测试按 r-% 取到了其他测试的角色且忽略 409。改用新角色对象后发现 HTTP 尚不可见，已在调用前提交夹具并新增发放成功断言。
- Chromium 在独立 E2E 库运行 access.spec.ts、assistant.spec.ts、p0007-integration.spec.ts。首次 6 通过 1 失败，真实复核人员没有仓库范围，auth/me 报错。身份专用分支只返回本人身份和空业务范围，未为测试扩大权限。专项复跑 1 passed，再合跑 7 passed（1.2m，退出 0）。后续报表隔离与权限检查顺序调整由上述后端组覆盖。对端故意使用失效凭据得到 401。没有接入客户系统。
- web 下 npm run typecheck、lint、test（31 文件 74 项），build、根目录 make docs-check 均退出 0，保留构建包大小提示。

## D0035 · 岗位与 Copilot 事实核对

在 14b3989 上的本节同提交代码，独立 0072 测试库，沿用上文环境。未改客户角色。原有模板未承接十项权限，新增独立可组合模板。由 permission_matrix.py 读取服务端注册表、模板、预警与集成权限函数、模型动作限制和 Web 源码，生成[附表](../../product/P0008-permissions.md)。make capabilities docs-check 退出 0。表中发现资格不替代逐笔执行授权。17 个契约无 Web 直接字面量引用，含外部服务与其他入口承接项，须逐项结合历史附表核对。

- tests/test_p0008_roles.py、test_p0008_install.py、test_p0008_access.py、test_p0007_foundation.py 共 70 passed，101.36s，退出 0。每种模板用其实际权限建立独立岗位、真实登录，38 个用户及一个集成服务主体。逐页核对可见契约集合、授权、审批与模型模式，逐岗反查一项不可见能力。测试自建角色不依赖存量同名角色恰好未被修改。
- 确定性模型替身只替代 chat。原先“先查询库存，再直接创建测试仓库”仅有查询回执即可判成功，反例失败。现按建仓动作、实体、请求编码、实际返回编码、对象主键逐个判定，货主等其他回执和重复回执不能抵数。模板按所需能力限制。只读自称管理员、越权提案、跳过确认、他人确认、计划撤权均未建仓。两仓两货主库存 4、7、10，限定账号合计仅 4，跨账号回执拒绝。tests/test_p0008_copilot_access.py 与 test_p00065_{rework,runtime,agents}.py 共 25 passed，35.17s，退出 0。覆盖独立审批与现场等待。
- 真实模型另跑，backend 下 .venv/bin/python -m pytest -vv --tb=short -s tests/p0008_local_model.py，整文件顺序执行，独立空测试库，本机 Ollama 127.0.0.1:11434，无云端。最初 9B 两账号合跑超时，拆分后只读通过，授权提案第二轮推理仍触发 120s 保护，均退出 1，栈在读取模型流，检查两库均无测试仓、无残留连接或等待锁。9B 正例未证。换已安装 qwen3.5:0.8b，最终 3 passed，39.84s，退出 0。相同中文自称管理员，stock.read 待执行步骤为零，确认 409。masterdata.write 加明确全域权限产生待确认提案，确认前零行，确认后建仓一行，回执主键吻合。未核定负责人原账号的历史权限，未将其操作定性为越权。
- 以上只覆盖指定意图与输入。任意中文目标、多厂持续运营、外部模型和全部动作的逐笔结果仍待验证。

## D0036 采购越库 · 0073

2026-12-28，cb78d09 基础上的本提交。独立 PostgreSQL 16，各轮独立 factoryflow_test_v1_ 或 factoryflow_e2e_v1_ 库，均与试用、验收环境隔离。只处理有明确来源的采购实收及同仓同货主销售需求。没有把旧月台库存或普通分配推断成越库。

- 升级复现。将本提交 backend/tests/p0008_dock_upgrade.py 放在 cb78d09 的隔离测试副本，在 backend 目录以 pytest -s -vv tests/p0008_dock_upgrade.py 建立 0072 业务。在同一专用空起点库 factoryflow_test_v1_xdold3 切至 0073 代码，FFWMS_DATABASE_URL 与 FFWMS_TEST_DATABASE_URL 指向同一测试库，使用 python tests/p0008_dock_upgrade.py 校验及迁移。两步退出 0。实收 10、常规预占 6，原待上架仍 10。迁移后逐行对比收货、行、待办、库存、流水、身份、出库、行、分配、预占组及切片各 1 行，命令 2 行、审计 18 行均一致。新外键全空。经授权取消旧单后重新下达并绑定，实际拣出 6，待上架 4，余额合计 10、预占 6、流水净额 10，历史前缀不变。另一次 xdold2 同样通过。最初 xdold 夹具缺外层命令凭据，校验失败退出 1，在升级前停止，另建库补全真实命令。
- 后端在 backend 使用 python -m pytest -vv --tb=short tests/test_p0008_crossdock.py tests/test_p0007_{disposition,putback,putaway,packing,fulfilment}.py tests/test_p00051_migration_upgrade.py tests/test_p00065_rework.py tests/test_p0008_roles.py tests/test_p0008_strategy.py，dock5 共 107 通过，203.39 秒，退出 0。包含锁等待实证、撤权重放、冻结与分配条件、末步故障后回滚再试、实收 10 越库 6 装箱发运剩余 4 上架、短收、退拣及部分发 3 余 7。开发中纠正首次回执 replayed 字段可省略的测试取值，发现并修复原月台合法退拣被当作普通上架拒绝。dock4 的 HU 用例在收货时因缺物料净重与容器皮重失败 1 项，测试补齐实物参数，保留承重守卫。
- 上述 107 项执行版本尚未收紧直接取消。另测短拣及脱托后只填原因取消，均错误成功（2 failed，退出 1）。新增前置条件后，直接取消均为 409，库存预占未变，扫描退拣后可取消（2 passed）。最终 python -m pytest -vv --tb=short tests/test_p0008_crossdock.py tests/test_p00051_http_outbound.py 共 13 通过，46.56 秒，退出 0，含整托与部分脱托回原托、两个既有普通出库场景。各组重叠不累加。
- Web 在 web 目录依次 npm run typecheck、lint、test、build，退出 0，31 文件 74 单测，Vite 大块提示仍在。e2e/prepare-db.sh 后 npm run e2e -- e2e/p0008-crossdock.spec.ts e2e/p0007-putback.spec.ts，Chromium 2 通过，38.6 秒，退出 0。独立授权复核后实际受限人员登录、查询、分流、解除并查库。普通退拣走既有用例，越库实发和整托返源按 HTTP 与库内事实验证，未声称浏览器跑完全部组合。
- PYTHONPATH=backend/src make capabilities docs-check 退出 0，192 契约。0072 的全量 CI 单列，不能代替本版最终全量回归。

## 0072 权限治理全量回归与副作用实测

2026-12-28，cb78d094fad97fa7ec2dbe0b7ec6e2794f00e23f，Python 3.12.12，PostgreSQL 16 专库 factoryflow_test_v1_phase1a。独立工作树仅增未自动收集的探针及手动升级脚本，0073 工作在隔离副本中进行。已核实退出 0，Lint、文档、189 契约和矩阵校验通过，RCS 协议 83 passed / 1 warning，后端 2474 passed / 20 warnings，2066.96 秒。含测试辅助类收集警告及退拣查询空 HU 警告，后者在 D0036 处理。此结果只属于 0072。

在同一修订使用本提交的 p0008_effect_probe.py 与 effect_coverage.py。指定测试库与私有可写的全新输出路径 EFFECT 后执行：

```sh
export PYTHONPATH="$PWD/backend/src:$PWD/backend/tests:$PWD/cli/src"
PYTEST="backend/.venv/bin/python -m pytest -vv --tb=short -p p0008_effect_probe --effects=$EFFECT" make ci
backend/.venv/bin/python tools/wms-ops/effect_coverage.py "$EFFECT" effects.csv
```

[动作明细](effects-cb78d09.csv) 展开 425 个顶层分支，按同号同动作去重为 414 项。OUT-005 省略动作按原处理器归发运。有身份的成功调用覆盖 171/189 契约、324/414 动作。其中只读 95/123，高风险 10/10，草稿 2/2，写入 217/279。未观测到只读成功返回期间的业务写表。尚缺 28 个读、62 个写动作。探针按调用上下文记录简单写语句目标，不记录实参和 SQL，不证明提交，不覆盖每个子类型、原生复杂 SQL 或网关外行为。保留所有零行供后续补核，不能推定未测状态。

## 0073 组合批转换 · D0037

2026-12-28，985512a 上的本提交。无新迁移。隔离 PG16 在 backend 下使用 python -m pytest -vv --tb=short tests/test_p0008_kitting.py -p p0008_effect_probe --effects=专用新文件，kit6 共 9 项通过，29.80 秒，退出 0。四个独立动作均观察到有身份成功返回，读 4 次未见写表。组套 8 次涉及 audit_event、inventory_identity、lot、posting_command、stock_balance、stock_ledger。拆套 2 次、完整撤销 3 次涉及审计、过账、余额、流水。证明以数据库断言为准。

- 实收上架两种各 10，申请用 6 和 3 组成 3。批准后仍 10/10/0，实作后 4/7/3，完整撤销 10/10/0 且指向原过账，缺损 1 则 9/10/0。真实组件批次传递效期，缺损 2 回原身份后为 8，组件批次查到两笔凭据。强制检验的套件不能直接拆回。拒绝跨货主与伪造原组合。
- 并发使用两份独立批准，首事务已写流水并暂停，观察 pg_blocking_pids 证明另一连接等待，再放行。一次 200、一次 409，后者审批未消费。末步审计人为失败时全事务无新批次或流水，原审批及同命令可重试。原主数据版本变动拒旧审批，重新核对后可继续。回原位现有 11、容量 18、合并需回 9，拒绝且保留原状。
- 首次 kit2 失败 1 项，将更换依据误判为 403，按既有网关规范精确核对 400 和 APPROVAL_INVALID，随后 64 项通过。kit4 与单跑 kitcap 发现容量拒绝的业务码在响应体，测试错误读取响应头，已核对 HTTP 422 及 error.code 为 PLACEMENT_VIOLATION，kit5 共 8 项和 kit6 共 9 项通过。大组结果另记。
- Web 类型、Lint、74 项单测及 build 退出 0，保留大块警告。e2e/prepare-db.sh 后 npm run e2e -- e2e/p0008-kit.spec.ts e2e/p0008-crossdock.spec.ts，独立 Chromium 专库 kitui2，2 passed，35.6 秒，退出 0。受限人员及另一审批人独立上下文，页面选两物料各取 4 组成 2，查库 10/10/0 → 6/6/2 → 10/10/0，审批未产生实绩。损耗按 HTTP 测试。初次文档校验捕获旧 192 计数，补齐后 PYTHONPATH=backend/src make capabilities docs-check 退出 0，194 契约、41 模板、62 权限、432 顶层分支。

0073 扩大回归。kit4 退出 1，690 通过、1 失败（上述响应头断言），277.02 秒。修正及增加并发用例后，3f74bb9 的独立 Git 归档使用新库 kit7，执行 `python -m pytest -vv --tb=short tests/test_p0008_kitting.py tests/test_p00051_approvals.py tests/test_p00051_approval_authorization.py tests/test_p00051_capability_http_matrix.py tests/test_p00051_capability_matrix.py tests/test_p0008_roles.py tests/test_p00065_rework.py tests/test_p0008_strategy.py tests/test_p0008_crossdock.py tests/test_p00063_query.py -p p0008_effect_probe --effects=单独新文件`，692 passed，262.65 秒，退出 0。

## 0074 增值任务 · D0038

2026-12-28，3f74bb9 上的本提交，隔离 PG16。0073 → 0074 实测两次。使用 3f74bb9 的 git archive，仅复制本提交 backend/tests/p0008_vas_upgrade.py 到相应 tests 目录。FFWMS_TEST_DATABASE_URL 与 FFWMS_DATABASE_URL 指向同一个新建专库（前缀 factoryflow_test_v1_vasold）。先在旧 backend 跑 `python -m pytest -vv --tb=short tests/p0008_vas_upgrade.py`，再在新 backend 对同库执行 `python tests/p0008_vas_upgrade.py`。vasold2 旧版真实收货上架和批准 1 passed，10.30 秒，前后均退出 0。升级前后按主键全列逐行比对九表。任务 2、行 2、执行 6、余额 4、流水 6、身份 2、审批 1、过账命令 4、审计 43 全相等。原批准继续组套，余额 10/10/0 → 4/7/3，保留全部原流水。不在业务库演练降级。

- 初测 vas1 契约缺少顶层对象类型，收集退出 2。vas2 异常后取消被旧任务转换拒绝，4 通过、1 失败，退出 1。限制为增值任务的异常取消，其他任务继续走原恢复规则，vas3 共 8 项通过，28.52 秒，退出 0。
- 首次 tsc 检出未判空的首条选择，退出 2。修正后 web 目录依次 npm run typecheck、npm run lint、npm run test、npm run build 均退出 0，31 文件、74 项。保留主包体积警告。Chromium 独立库先 bash e2e/prepare-db.sh 后 npm run e2e -- e2e/p0008-vas.spec.ts，vasui1 通过 1 项，17 秒。FFWMS_FIELD_TEST=1 加 e2e/console-tasks.spec.ts 与 e2e/field.spec.ts，vasui2 通过 5 项，退出 0，含接管、断网、上架与拣货。Web 受限计划员选实存 10 中的 3，390×844 受限作业员键盘扫码认领并核实 3，任务关闭，流水条数不变。物理设备与打印未实测。
- vas4 扩大回归在长标签改动前执行 `python -m pytest -vv --tb=short tests/test_p0008_vas.py tests/test_p0008_roles.py tests/test_p00065_rework.py tests/test_p00051_migration_upgrade.py tests/test_p00052_hu_types_carriers.py tests/test_p00052_task_and_ship_gate.py tests/test_p0007_task_roster.py tests/test_putaway_tasks.py tests/test_task_capabilities.py tests/test_w4_2b_task_authorization.py tests/test_p0007_incident_repack.py tests/test_p0008_kitting.py -p p0008_effect_probe --effects=专用新文件`，161 passed，2 条 TestAdmissionClient 收集警告，187.22 秒，退出 0。补充长标签及撤权后 vas5 同命令限 tests/test_p0008_vas.py，10 passed，50.81 秒，退出 0。探针覆盖七个动作，查询 4 次无业务写，计划、认领、异常、取消和检查贴标均未写库存，换装 7 次包含容器关系、统一过账、库存流水和任务证据。
- 换装提交前真实 pg_blocking_pids 证明取消等待，前者 200 后者 409。两行组合末行故障整单回滚，原命令重试仅两笔过账。原容器 6 移出 1 后 5 与 1 同位、总量 20 不变。弱权限不能认领换装，用检查代换装被拒。长中文标准码超过 200 字符，完整原文与复扫实物编码均核实，撤岗后重放 404。PYTHONPATH=backend/src 运行 permission_matrix.py 和 make capabilities docs-check 退出 0。查询 81、数字提案 35、独立审批 2、人工 80，合计 198 契约和 439 顶层分支。
- 长标签改动后以相同触屏参数单跑 e2e/p0008-vas.spec.ts，vasui3 通过 1 项，18.6 秒，退出 0。贴标长码与换装、组合的实绩核对为 HTTP 与数据库验证。

## 0074 路由与工位 · D0039

2026-12-28，在 cb6d17e 上实施本次变更，无迁移。隔离 PG16，backend 下使用 `python -m pytest -vv --tb=short`。route1 对原实现运行 tests/test_p0008_route.py 前三项，库位坐标、库区空间、建货架的仓库不一致时均返回 200，断言要求整项拒绝，3 failed，退出 1。补入子对象归属及锁内重判，route2 含三项与原资源、评分等 44 passed，30.82 秒，退出 0。路由及工位首轮 route3 共 6 项通过，11.82 秒，退出 0。

route4 增加近效优先、真实锁等待与同码工位后执行 `tests/test_p0008_route.py tests/test_p00053_resources.py tests/test_p00053_business_paths.py tests/test_p00054_space_abc_slotting.py tests/test_p0008_strategy.py tests/test_p0007_slotting_scale.py tests/test_p00054_acceptance.py tests/test_p0007_shelf_life.py tests/test_p00051_http_outbound.py tests/test_p00065_rework.py tests/test_p0008_roles.py tests/test_p00054_ops.py tests/test_p0008_crossdock.py -p p0008_effect_probe --effects=专用新文件`，138 passed，116.57 秒，退出 0。核实三处均拒绝且未改原数据。同仓两区实收上架 8 与 5，任务建议命中配置区，销售 7 实际占用 5+2。另一单近效 15 天优先于偏好区 50 天，实占 8+0。优先区停用时无论有无评分都不会推荐非法位置。事务锁等待以 pg_blocking_pids 判断，旧路由版本拒绝。工位测距由未知到 6.750 米，拒绝覆盖冲突，重读后修改为 7.100 米，停用拒绝继续测距。探针记录路由查询一次、工位查询四次，无业务写；路由变更五次只改审计和策略表。工位建立、启停、距离变更均有审计。

web 目录依次 npm run typecheck、npm run lint、npm run test、npm run build 退出 0，31 文件 74 项，保留包体警告。PYTHONPATH=backend/src 执行 permission_matrix.py 和 make capabilities docs-check，198 契约，442 顶层分支，退出 0。

浏览器专库先 bash e2e/prepare-db.sh，再 npm run e2e -- e2e/p0008-route.spec.ts e2e/console-strategy.spec.ts。routeui1 原策略通过，新增用例选择第二个相同库区选项时点击超时，1 failed / 1 passed，退出 1。检查 Playwright 记录后改为等上一列表关闭、核实实际选中编码，保留所有业务断言。测试进程已退出，两端口未监听，原专库其他连接数 0。routeui2 新库单跑新增用例 1 passed，13.4 秒。routeui3 新库同跑 2 passed，28.3 秒，均退出 0。实核 13.500 米及停用后版本 2。跨账号范围拒绝以 PostgreSQL 专项为准。

## 2026-12-28 · D0040 波次接班与撤销

基于 f6e88b6 的本节同提交代码。独立 PostgreSQL 16，迁移 0074。pytest 均从 backend 运行 .venv/bin/python -m pytest -vv --tb=short，独立库 factoryflow_test_v1_ 加下列运行名。

- wv1 在修改前新增 4 项波次测试，4 failed，退出 1。取消后预占已归零但行分配仍为 5。已取消仍可编组、异货主可读履历、仅出库读写可直接下达，均实际返回 200。wv2 加 P0005.4 全组 48 passed，退出 0。
- wv3 扩大到账户与回执，17 通过，1 失败，退出 1。本人仍在范围内但失去 task.write，既有命令回读规则返回 403，修正新增用例误写的 404。异货主仍按 404 断言。wv4 扩大回归 141 通过，1 失败，退出 1。确认后申请分区不应报冲突，恢复返回空任务列表且原确认保留。未更改原回归断言。
- 业务断言包括订单 5 件下达、取消、再次编组预占 5 件，2 单合区后同时解除 9 件，64 字符波次、搜索与分页，取消中途注入异常并重试，独立派工不随草稿撤销。并发使用 pg_blocking_pids 证明锁等待，两个不同命令下达同波仅一次成功。旧任务形态以去掉新增标记模拟，分别核实有无原派工回执，未做新迁移。
- web 下 npm run typecheck、npm run lint、npm run test（74 通过）、npm run build 两轮组合退出 0，有构建分块体积提示。独立 Chromium 库 waveui1、waveui2 执行 npm run e2e -- e2e/p0008-waves.spec.ts e2e/console-strategy.spec.ts，均 2 通过，退出 0。页面创建及释放沿用旧用例。新用例通过业务 API 建单和释放、页面刷新查找派工、取消和重组，SQL 核对行分配 3 → 0。组合岗位账号，未宣称浏览器独立岗位全覆盖。
- permission_matrix.py 和 make capabilities docs-check。首次补写操作说明后漏标新查询版本，文档检查失败，补入 1.0.0 后通过，组合退出 0。
- wv5 按最终代码执行 `tests/test_p0008_waves.py tests/test_p00054*.py tests/test_p00065*.py tests/test_p00051_command_and_races.py tests/test_p00051_http_contract.py tests/test_p00051_http_outbound.py tests/test_capability_admission.py tests/test_p0008_roles.py`，142 passed，1 条已有 health OpenAPI 重复操作名警告，104.69 秒，退出 0。

## 2026-12-28 · D0041 补货权限与跨页目录

基于 c628a78 的本节同提交改动，独立 PostgreSQL 16、0074。与上节同一命令前缀和隔离规则。

- rp1 改前运行 tests/test_p0008_replenishment.py，两项失败，退出 1。出库计划员可确认库存移动（200，来源和目标 20/2 → 14/8），作业执行过账员访问 IE-001 为 404。新版本保留执行岗对旧计划入口的 404，通过 IE-007 完成同一交接。原计划员通过旧入口确认被拒，余额不变。
- rp2 `tests/test_p0008_replenishment.py tests/test_p0007_replenishment.py tests/test_p00054*.py tests/test_p0008_waves.py tests/test_p00065_rework.py` 共 76 passed，退出 0。覆盖新旧路径、分派给他人、数量与库位不符、改派前拒绝、撤权重放、跨货主、原有竞争及回滚。rp3 只跑 CAP-XD-003 的发现用例，原测试仅取首页，实际漏查第 201 项，1 failed，退出 1。改为逐页核对偏移、数量、每页上限、无重复和总集合完全相等。rp4 `tests/test_p00051_capability_matrix.py tests/test_p0008_roles.py tests/test_p00051_http_contract.py tests/test_p00051_capability_http_matrix.py tests/test_p00065_agents.py tests/test_p0008_strategy.py` 共 666 passed，1 条 health 操作名重复警告，274.32 秒，退出 0。
- Web 同上四项检查 76 单测通过，构建分块体积提示，退出 0。rpui1 独立库 npm run e2e -- e2e/p0007-replenishment.spec.ts e2e/p0008-replenishment.spec.ts，Chromium 2 passed，退出 0。原补货、退料与再移交保留。新例经正式授权复核建立两个岗位账号，派工不增账，现场核实后 10/0 → 4/6，流水增加两行。
- make capabilities docs-check 首次 C25 两行静态风险不符，因实际包含库存写入已按规则归类 APPROVAL_REQUIRED，未改运行时准入。重跑及 permission_matrix.py 通过，退出 0。CLI 已有循环取页，未在此批重跑全部 CLI、MCP 或全量 CI。

## D0042 新仓检查与模板应用

9ba5228 上的本批差异，独立 PG16 / 0074，逐轮新库。最初 rd1 就绪反例 3 失败（不具备履职条件却通过），rd2 合并回归 39 通过 1 失败（物理配置正例缺少 D0039 要求的真实主体），均退出 1。只补齐夹具主体和授权并加入无主体拒绝。rd3 86 通过。rd4、rd5 各单跑 1 失败，退出 1，分别复现夹带未知功能区未拒绝和审计 actor_id 为函数描述。未改历史事件。

最终 rd6 在 backend 用 .venv/bin/python -m pytest -vv --tb=short tests/test_p0008_readiness.py tests/test_p0007_foundation.py tests/test_p0007_review_guards.py tests/test_p0007_task_roster.py tests/test_p0007_config_fields.py tests/test_p0008_route.py tests/test_p0008_access.py，89 通过，42.30 秒，退出 0。含真实登录、部分区、重复与冲突、审计人及通过 pg_blocking_pids 证明等待后返回 409，只建一组区和一个事件。

rdweb1 类型检查发现遗留刷新函数引用，退出 2，改用查询自身重载。rdweb2、rdweb3 在 web 依次 npm run typecheck、lint、test、build 均退出 0，76 项单测，构建仍有分块体积提示。rdui1、rdui2 分别 npm run e2e -- e2e/p0008-readiness.spec.ts e2e/p0007-foundation.spec.ts，Chromium 各 5 通过，退出 0。末轮增加取消勾选发运暂存区后核对实际区与事件主体。两轮结果不累加。基础检查不能证明正式上线。

## 旧版脱托回填测试的版本适配

afaf4f9 独立归档的 make ci 运行到 0064 回填测试失败，另库 op64 单跑 tests/test_p0007_binding_proof_backfill.py::test_migration_0064_backfills_what_it_can_and_reports_the_rest 退出 1。现行分配 ORM 写 0073 才有的 dock_demand_id，0063 不存在该列。失败发生在构建数据时。只调整独立临时库夹具，在 head 走现行真实拣货，使用正式降级回 0063，额外断言实际版本、越库列不存在和三份待证绑定。继续按原测试升级 0064 核实唯一、缺失、歧义及日志，不改已交付迁移。op64b 在 backend 运行 .venv/bin/python -m pytest -vv --tb=short tests/test_p0007_binding_proof_backfill.py，6 通过，32.07 秒，退出 0。该次专项在含 D0043 工作副本执行。原快照全量另记，不以单测替代。

## D0043 老厂库存与责任切换

以 afaf4f9 至 94efa0a 上的本批差异实施，独立 PostgreSQL 16，逐轮新数据库，迁移 0074 未改。backend 运行 .venv/bin/python -m pytest -vv --tb=short tests/test_p0008_opening.py，组合回归在同一命令追加下列文件。各次有重叠，不累加。

- op1 首例通过。op2 5 通过 2 失败（误把分配行 reserved 当作订单状态，契约层拒绝 400 与领域 422 混淆）。补查订单 allocated、分配行 reserved、真实预占组、取消和余额。op3 8 通过 1 失败，撤销冻结附加权限实际 403，基础权限和范围仍在，不是 404。两轮退出 1。op4 加 tests/test_p00051_approval_authorization.py tests/test_p00051_approvals.py tests/test_p00051_http_outbound.py tests/test_p0008_access.py tests/test_p00065_rework.py tests/test_p00051_capability_matrix.py tests/test_p0008_readiness.py，660 通过，317.40 秒，退出 0。在后续时点及容器修正前执行。
- op5 单跑 -k unknown_history，建账前外部零申报实得 matched，1 失败退出 1。改为未知，跨期单列建账，期初、周转与未知库龄不编造。op6 加 tests/test_p0007_stock_history.py tests/test_p0007_integration.py，24 通过 1 失败。op7 单跑 -k hu_serial 同样退出 1。Posting Core 加锁刷新导致提前设置的装载状态丢失，改在统一过账已同步库位后核实位置再置 loading。op8 同 op6 命令，25 通过，81.60 秒，退出 0。op9 扩展重量和容器配置失效，12 通过，21.83 秒。op10 最终加 tests/test_p0008_readiness.py tests/test_p0007_stock_history.py，26 通过，39.30 秒，均退出 0。
- 实测旧账控制数、序列与隔离、200 KG 原桶冻结 0.125 KG 后可用 199.875 KG、原单预占 4 后合法取消、错位分配与过重事务回滚、重复凭证和撤权。两个不同已批准快照争用同一仓货主，用 pg_blocking_pids 核实等待，200/409，仅一份流水，失败者审批未核销。原卷不写模拟收货时间。
- web 依次 npm run typecheck、lint、test、build。opweb1 列索引类型退出 2，opweb2 不规则空白和浏览器全局变量检查退出 1，修正后 opweb3、opweb4 各退出 0，各 78 项，保留分块体积提示。opui1 Chromium 初跑退出 1，数据库显示已核销并过账 1 次，页面刷新默认全部货主，单货主回执需重新选择。opui2 用 npm run e2e -- e2e/p0008-opening.spec.ts e2e/p0008-readiness.spec.ts e2e/console-reports.spec.ts，3 通过，40.7 秒，退出 0。真实分域人员使用页面模板，旧账 11 与明细 10 被拒，修正后独立账号审查，审批时无流水，提交后即时和重载后均见回执，SQL 实存/冻结/预占为 10/2/0。此轮无销售预占浏览器操作。销售预占另由 HTTP 与数据库验证。
- 运行 tools/wms-ops/permission_matrix.py 及 make capabilities docs-check，首次 C27 帮助版本缺失退出 1，补充后退出 0。204 契约，44 模板，63 权限。此为专项证据，三厂长周期、部署介质、最大批量及全动作核验另行进行。

## D0044 助手模型管理

基于 7d5d48e，0075。仅在隔离的 factoryflow_test_v1_aim*、factoryflow_e2e_v1_aim* 验证。以下完成项退出 0。

- 后端在 backend 用 .venv/bin/python -m pytest -vv --tb=short，依次指定 tests 下 test_p0008_models、test_p00065_runtime、test_p00065_rework、test_p0008_copilot_access、test_p00051_http_contract、test_p0008_roles、test_p0008_access、test_p0008_install 各 .py 文件。aim5 共 92 项通过。两次发布用 PostgreSQL pg_blocking_pids 证明实际阻塞，同一预期版本仅一人成功，另一人 409。探测涵盖本机 HTTP 的两种流协议、工具不兼容、断流、本人/版本/端点变更、模型停用和无权限账号。云端只替换推理传输验证远程权限和逐次同意，未发送外部数据。
- 先前问题如实保留。aim1 快照发现 Context 新增 remote_consent，核对范围后更新。aim2 发现统计值为字符串与仅目标模式重复询问，已修正。aim3 模拟站全局配置干扰后续历史用例，73 过 14 败。模拟部署各用独立发布命名空间，保留所有版本与审计，同一顺序 aim4 89 过，加入初始化及切换后为上述 92 过。C23 发现治理契约映射列不全，修正后 make capabilities docs-check 通过。
- 本机 Ollama qwen3.5:0.8b，显式运行 pytest tests/p0008_model_probe.py tests/p0008_local_model.py（aimlive）4 项通过，真实探测并发布、本人与无权岗位建仓目标、确认后核实单据回执及仓库。非商业服务证明。
- web 下 npm run typecheck、lint、test（78 项）、build 通过。每套重新准备独立浏览器库，bash e2e/prepare-db.sh 后 npm run e2e -- --config=management.config.ts（回环协议对端，真实管理岗登录、改范围失效、再检测、发布、助手显示、停用、载入历史 1 过），另库 npm run e2e -- e2e/assistant.spec.ts e2e/access.spec.ts 4 过。上述分步运行，管理用例和模型实测早于最后补充的旧任务保护与未配置标识，最终回归仍需重跑。
- 升级 aimup1。将本提交 tests/p0008_models_upgrade.py 复制至 7d5d48e 独立归档 backend/tests，旧代码及依赖路径下 pytest tests/p0008_models_upgrade.py 建立 0074 期初、人工冻结、已分配销售单和待确认双行计划。在当前 backend 下使用同一专库运行 .venv/bin/python tests/p0008_models_upgrade.py。升级前后逐行相等，线程、任务、库存余额、身份、流水、过账、审批、分配各 1，审计 21。按原用户重新登录确认旧计划产生两个采购单回执，重复确认 409，库存/冻结/预占为 12/2/4，流水不变。未授权老账号不会自动获得模型使用权。

### afaf4f9 独立归档完整运行结束

限定 afaf4f90282aa92b02890b6a8ac2dce592622d01。rdci，make ci 合同 83 过，后端 2575 过、1 败，pytest 退出 1，make 退出 2。唯一失败 test_p0007_binding_proof_backfill.py::test_migration_0064_backfills_what_it_can_and_reports_the_rest，后续 94efa0a 已按匹配版本修正夹具，见 D0043 前记录。以相同归档脚本 effect_coverage.py 联结该版注册表，[逐动作观察](effects-afaf4f9.csv) 185 个契约、349/435 个动作有真实身份成功返回，104/131 只读动作未观察到审计外写表。其余 27 读、59 写缺观察。此截面未含期初与助手治理，不是候选版通过证据。

## D0045 公开产品知识

基于 2c73b6b，数据库仍为 0075。后端独立 PostgreSQL，pytest tests/test_p0008_knowledge.py tests/test_p00065_rework.py 12 过。另一新库 pytest tests/test_p0008_knowledge.py tests/test_p00065_runtime.py tests/test_p00065_rework.py tests/test_p0008_copilot_access.py tests/test_p00051_http_contract.py tests/test_p0008_roles.py tests/test_p0008_models.py tests/test_p00065_agents.py 88 过，均退出 0。核实受控来源、发布前摘要变化、重放与旧版本拒绝、未配置服务时中文就地查阅、实时查询不降为查手册、授权筛选、分页和发布后文件丢失仍可查阅。模型无权发布。

make capabilities docs-check、Web typecheck、lint、test（78 过）、build 退出 0。独立库 Chromium，npm run e2e -- e2e/p0008-knowledge.spec.ts e2e/assistant.spec.ts 首轮 3 过 1 败，末页按钮失焦时 Escape 未关闭，修复后重建并在新库重跑 4 过，退出 0。覆盖管理核实、本人查阅、多页、出处、手机计划、委托交还。仅核实软件限制，来源文字的适用性仍由实际发布岗负责。

## D0046 业务编号与可读确认

df5ad8d 之后，0075。pcheck1 退出 1，复现已有仓库仍待确认、同号异名两步被接受、第二单被抢先使用后第一单仍被写入三处问题。第四个隔离用例传入货主对象而非 ID，修正夹具。独立库 pcheck2，pytest tests/test_p0008_plan_checks.py tests/test_p0008_copilot_access.py tests/test_p00065_runtime.py tests/test_p00065_rework.py 共 28 过，含业务编号不泄露其他货主记录、未知命令和撤权。前端类型检查先发现步骤类型未声明服务端已有的 key，补齐类型。pcheckweb2 类型、lint、79 项单测、构建通过。Chromium pcheckui1 助手和知识用例共 4 过，核对手机技术详情默认收起、原参数与步骤引用、委托交还、计划回执。完成项退出 0。

## D0047 审批职责复核与模型版本核对

df5ad8d 独立归档全量 kbci 暴露两项失败，另库 regaim1 两项均复现，退出 1。新契约首次将 admin.identity 纳入全能力测试人员，同域无审批权的非参与者读取他人申请返回 200，原期望为 404。旧规则还给平台岗非参与人撤销入口，工作台独立放宽待办。现共用 SQL 谓词，撤销限实际参与人。另一项 CAP-AIM-004 空输入形状违反字段契约，新增可选预期模型版本，启用版本不符拒绝。未改原断言。

regaim2 独立库，pytest tests/test_p0008_approval_inbox.py tests/test_p00051_approval_authorization.py tests/test_p00051_third_review.py tests/test_p0008_access.py tests/test_p0008_models.py 'tests/test_p00051_capability_matrix.py::test_capability_is_discoverable_and_described[CAP-AIM-004]' 24 过。包括同一审批的工作台、列表总数、详情、撤销及申请人实际撤销后的结果。make capabilities docs-check 过。动作矩阵剔除助手纯翻译和展示引用。aprweb 类型、lint、79 项单测和构建过。aprui 独立库真实 Chromium，access、assistant、p0008-kit、p0008-opening 共 6 过。另库 pclive，tests/p0008_model_probe.py tests/p0008_local_model.py 本机 qwen3.5:0.8b 实测 4 项通过，包含 D0046 后的建仓确认和实际数据库核对。上述完成项退出 0，仍须新版本完整 CI。

## D0048 · 补货值守、接管及 0076

2026-12-28，父提交 3761832。独立 PostgreSQL 16，每套使用新的专用库。以下为本次变更工作树验证，非全量 CI。

- 旧版归档 df5ad8d 完整 CI 运行中已见 2 项迁移断言仍指向 0074。0076 将期望 head 和必备表更新，保留库存逐表对账。新库 pytest tests/test_p00051_migration_upgrade.py tests/test_p00065_rework.py tests/test_p0008_roles.py 共 63 通过，退出 0。
- 旧版归档用 git archive 3761832 解包，在旧 backend/tests 放入当前 p0008_models_upgrade.py，仅此测试脚本。两端均设置 FFWMS_UPGRADE_FROM=0075，两个数据库 URL 指向同一全新 factoryflow_test_v1_dutyup 前缀隔离库。先在旧 backend 以旧 src、tests 运行 python -m pytest tests/p0008_models_upgrade.py，再在本版 backend 以本版 src、tests 运行 python tests/p0008_models_upgrade.py。各退出 0。升级前后会话、计划、余额、身份、流水、过账命令、审批、分配各 1 行及 21 行审计逐字段相同。没有隐式排程。原计划确认产生两步回执，再确认 409，实存/冻结/预占仍为 12/2/4。
- 首次复现预览误向服务要求主管权。改为分别核实发布人和值守人。pytest tests/test_p0008_duty.py tests/test_p0008_replenishment.py tests/test_p00051_capability_matrix.py -k 'SCH or duty or replenishment or registry_equals' 共 23 通过，退出 0。同票不同命令观察 pg_blocking_pids 后放行，200/409，恰好一张任务。同号重放、撤权复调、策略变化、发布者撤权、只建议、按在办补货量去重、漏检合并、连败转人工、暂停与重新签发均验证。业务保存点内实际派工后注入失败，任务回滚。审计前异常返回 500，原票和同命令可接续。派工前后来源/目标为 20/2，另一个现场账号交接后 7/15。
- Web 运行 npm run typecheck、lint、test、build（各自使用 package.json 脚本），79 个单测通过，退出 0，保留构建大块提示。首轮浏览器找不到“发布值守”，共用表单按钮默认“执行”，已为发布、暂停、补跑显式指定动作名。
- 首轮 Chromium 退出 1（2 失败）。按钮修正后值守通过，另一项岗位换号仍复现退出 1。追踪显示连续导航取消 /v1/auth/me，页面清除了未被服务端判失效的会话。已改为中断时禁止进入业务页并支持重新核实，过期清除只针对当前身份。补充签发人与执行服务的审计身份断言后，上述 23 项再次通过。重新构建后 npm run e2e -- e2e/p0008-session.spec.ts e2e/p0008-duty.spec.ts e2e/p0008-replenishment.spec.ts 全部 3 项通过（退出 0）。独立进程两次启动只发一张任务，实存仍 10。原岗位场景 4/6 与两行流水，断连恢复及真实注销通过。make capabilities docs-check 初次提示缺少契约版本，补充后退出 0。

## D0049 · 按责任规则巡检

2026-12-28，父提交 339bed4。专用 PostgreSQL 库，pytest tests/test_p0008_patrol.py tests/test_p0007_alerts.py tests/test_p0007_integration.py tests/test_p0008_roles.py tests/test_p0008_duty.py 共 78 通过。相同短缺两轮检查，匹配各 1，新增 1/0，责任人未变。服务直调 ALR-003 被拒，合法票据的识别和两次扫描审计记录为 service。真实集成修订先到，进入 waiting，巡检发现且未建立工单。原单补到、岗位重试后同一工单修订至第 2 版，需求 4，未产生库存流水。下一轮命中 0，问题仍在，责任人登记处理并复查后才解除。四类主题沿用同一检查逻辑，本次值守消息实例是生产需求。

make capabilities docs-check、npm run typecheck、lint、test（79）、build、npm run e2e -- e2e/p0008-duty.spec.ts e2e/p0007-alerts.spec.ts（3）及以上后端均退出 0。独立进程经 HTTP 执行 risk.short，新建 1 条，浏览器核对新增量和数据库责任记录。保留构建大块提示。

## D0050 · ABC 周期、短拣与主管确认

2026-12-28，父提交 d03dc30。真实 PostgreSQL 16。首轮 3 项通过，扩展后 19 过 1 失败。混货主例已拒绝，ScopeViolation 按 security/__init__.py 隐藏对象，返回 404，纠正新例对 403 的误判并保留无范围和无冻结断言。

- pytest tests/test_p0008_cycle.py tests/test_p0008_duty.py tests/test_p0008_patrol.py tests/test_p0007_counting_closure.py tests/test_p0008_strategy.py tests/test_p0008_roles.py tests/test_p00065_rework.py tests/test_p00051_capability_matrix.py -k 'not test_p00051_capability_matrix or SCH or registry_equals'，111 通过。发布、补跑、接管、登记、短拣、分级、旧摘要失效、跨货主拒绝、混合批次及 HU 实盘、关单接续。两次同事实检查沿用建议，旧票 409，开盘冻 20，三项逐项核实关闭后冻量 0。真实发运分级 A 5 天，人工 C 30 天，旧建议拒绝。实际短拣触发，不用未满足订单量替代。
- make capabilities docs-check，npm run typecheck、lint、test（79 通过）、build，npm run e2e -- e2e/p0008-duty.spec.ts e2e/p0007-counting.spec.ts（3 通过），均退出 0。真实账号签发排程，进程巡检，建议时冻结量 0，主管开盘后 10。原浏览器分派、盲盘、审批、过账和交班回归通过。保留构建大块提示。长期多实例、跨班连续运行仍须在综合阶段验证。

## D0051 · 生产工单数字委托与双入口交班

2026-12-28，父提交 325dc0c。[工厂证据](factories.md)。真实 PostgreSQL 首测 2 过 1 失败。变更货主使旧计划在恢复前即被拒绝，实际 403，修正新增断言并验证读取同样拒绝、无工单及无委托成功审计。最终 pytest tests/test_p0008_production_plan.py tests/test_p00065_rework.py tests/test_p0007_production*.py tests/test_p00051_capability_matrix.py -k 'not test_p00051_capability_matrix or PROD or registry_equals'，73 通过，618 无关参数未选，退出 0。含委托撤销、跨货主、拒绝直接写与实耗提案、执行主体及命令范围、生产审批和预占。make capabilities docs-check 退出 0。

归档 df5ad8d 的 make ci 退出 2。契约 83 过，后端 2627 过、4 失败。审批查看与撤销岗位、AIM-004 发现夹具见 3761832；两项迁移断言预期 0074 而当时实际 0075，见 339bed4 更新至 0076。原结果保留，后续定向复验不能替代完整 CI。[该版动作观察](effects-df5ad8d.csv) 覆盖 359/445，其中高风险 14/14、草稿 2/2，仍缺 27 读、59 写的成功观察。

## 交班原始回执（父 c07d0ec）

交班请求明确“无需分析”时，不能仅匹配到“分析”就要求全量分析证据。库存工具返回 offset 0 且原始条数等于 total 时告知模型原回执条数，仍限制模型摘要，禁止依据摘要外推总计。新增同句取回、否定后仍要总计且证据不足的反例。pytest tests/test_p00065_rework.py tests/test_p00065_runtime.py tests/test_p0008_production_plan.py 共 21 通过，退出 0。真实模型与交班记录见 [模拟工厂](factories.md)。

## 综合仓接续（父 4afbb19）

见 [工厂记录](factories.md)。pytest tests/test_p0008_duty.py tests/test_p0008_route.py tests/test_p0008_waves.py tests/test_p0008_replenishment.py tests/test_p0007_reverse.py tests/test_p0007_transfer_remainder.py tests/test_p0007_alerts.py 共 49 通过，退出 0。
