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
