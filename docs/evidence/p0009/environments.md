# 统一环境核查与验证

2026-12-29。P0008 原分支 2f46afa，产品 47e53da，迁移 0077。只读核对 git worktree list、git ls-remote、docker ps -a、卷与端口、lsof、各在线实例 postgres 维护库的 pg_database 和活动连接统计。未访问 factoryflow_trial 业务库。单次快照不代表长期空闲。

## 旧环境及处置

本机私有目录 ~/.local/share/factoryflow-wms/history-20261229 的 databases.csv 逐库列实例、名称、属主、连接和建议。仅统计匹配产品的在线库，排除其他项目和系统库。合计 467 条，19 条保护，15 条保留，433 条仅供归属和备份核查。均未删除。仅有测试命名不足以证明可删除。

|实例或站点|目录证据与处理|
|---|---|
|postgres 5433|126 个匹配库。保护 trial、既有同名 dev/test、e2e、迁移及研究库。后缀明确的测试库按清单逐项核对创建人、引用、备份及恢复，不接管共享实例|
|ff-pda-65 55485|25 个。18366 有监听，accept 有 3 条连接。保留体验、升级、重复验证和使用中的库。其余测试与浏览器库列入候选|
|ff-pda-rework 55488|16 个。历史复审明确保留。18365 本次未见监听，不能据此清理|
|ff-p8v1-6f5b974 55499|296 个。234 个测试、61 个浏览器库待逐项核实，默认库保留。涉及三厂、接班和发布证据须先对应归档|
|ff-p8v1-recovery-6f5b974 55509|3 个。两次恢复演练先核对原始备份和复验脚本|
|ffwms-be5d20e0e8f4-postgres 55518|warehouse 有 4 条连接，18762 正在监听。只保留 0076 用途，不代表 0077 或 P0009|
|未运行的历史实例|ff-astra-eval、ff-astra-final、ff-p0007-eval、ffwms-codex-p0007 未启动。另有 ffwms 前缀 f277489359d6、2b0ab5f77863、58b1ede31271、e0e80123bc97、1b44725a444f、ae4c57df4f66 的旧安装容器与卷及停止的 ffwms-redis。未挂载或启动检查内部库，保留并待核实|

扫描本机项目工作树、个人体验站及 ff 临时目录，找到 52 份 .dump。个人体验站 17 份，临时验证目录 28 份，其他项目工作目录合计 7 份。逐份执行 pg_restore -l，52 份目录可读且列出库存流水。dumps.csv 记录路径、来源库、大小和 SHA-256。将位于系统临时目录的 28 份保存在上述私有目录 archives 下，以哈希命名，逐件回读一致。没有删除原件。未证明所有库都有可恢复备份，也未逐一恢复。原始档案可能含账号及业务资料，不入 Git。

回收前逐项核实业务负责人和原提交，确认无活动使用者、留存需求和未归档增量。按[恢复说明](../../../infra/local.md)使用原版代码与短期库验证。涉及历史验收、用户数据、试用或归属不明对象须先确认，再处置。

## 统一环境验证

本机 Docker PostgreSQL 16，127.0.0.1:55680。Python 3.12.12，Node 22.22.0。依赖使用本机缓存及旧版锁定版本，新工作树独立安装。未修改系统 Node。./wms init、./wms build 均退出 0，DEV 空库到 0077，三名初始人员独立安装。前端有大分包提示。

- ./wms test -vv --tb=short tests/test_p0009_environment.py tests/test_testing_guard.py tests/test_p00051_migration_upgrade.py 初轮 20 过，37.80 秒，退出 0。
- ./wms browser e2e/p0008-duty.spec.ts 首次父进程未收到实例标识，在重置前拒绝，退出 1。将已核实的标识传给持锁进程后，Chromium 值守授权、派工、重启复查、暂停 1 过，35.0 秒，退出 0。
- 追加名称混淆和超长名称拒绝，执行 `./wms test -vv --tb=short tests/test_p0009_environment.py tests/test_config.py tests/test_testing_guard.py tests/test_p00051_migration_upgrade.py tests/p0008_receipts_live.py`。88 过，42.15 秒，退出 0。含两进程 HTTP 及跨版本迁移。自动化仅操作 TEST 与明确短期库。
- ./wms backup 退出 0，DEV 归档可列目录。./wms dev 的 /health/ready、/app/ 均 200。三个独立人员账号登录、读取 /v1/auth/me、注销均成功。admin 只有全局范围、身份管理和主数据读权，reviewer 仅授权复核，approver 仅审批决定、审批读取和主数据读取。

## P0008 同机性能对照

2026-12-29，环境代码 91970bc。运行 `backend/.venv/bin/python tools/wms-ops/local_profile.py 2f46afad37d0375b50861e020e724ab9e6b4112e`，退出 0。原版代码取自 Git 归档，在同一实例的短期对照库实施。1000 库位、2000 物料、52000 个身份及过账，建样 1 项通过（14.79 秒）。建样期与 TEST 专项有重叠，负载测量期间该专项已结束。

运行 7c3530904eeb4c07b9daea82b2eefcd6。两个 API 进程，12 个会话，47.979 秒完成 1200 个请求，25.01 次/秒，零异常。120 张取消单及库存余额、占用、流水对账通过。时延单位毫秒。

|请求|数量|P50|P95|P99|最大|
|---|---:|---:|---:|---:|---:|
|读|960|553.20|788.82|870.18|1031.61|
|写|240|182.07|339.19|557.10|709.62|

子进程退出，临时库已删除。再次核实只剩 DEV 和 TEST，TEST 连接及锁均为零。此表仅是原版对照，最终候选仍需同机同数据复测。
