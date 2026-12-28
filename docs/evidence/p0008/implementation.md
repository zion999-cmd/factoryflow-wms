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
