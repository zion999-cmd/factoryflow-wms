# 流程编排证据

## 图检查和存储基础

起点 3267e6e。统一 TEST 与临时迁移库。体验服务仍是 0079，未连接到本轮测试库。

- `./wms test -vv --tb=short tests/test_p0009_flow_graph.py` 7 项通过，退出 0，0.42 秒。验证四种申请的最终签核与消费等待、分支合流、十进制精度、单位不符、缺失事实、循环和孤立节点、隐藏参数及收货三种质量路线。纯图测试不代替业务审批。
- `./wms test -vv --tb=short tests/test_p0009_flow_graph.py tests/test_p00051_migration_upgrade.py` 9 项通过，退出 0，20.14 秒。新空库验证 0080 和三张流程表，历史 0017 已有数据经完整链升级，原测试对库存事实快照逐行核对。未由此推断 0079 在办流程、原审批接续或最终 0077 升级演练通过。

## 原审批、敏感授权及收货后续

2026-12-29，885222f 之后的本节同提交，迁移 0080，216 项契约，481 项顶层动作。使用本机专用 PostgreSQL 16，统一 TEST 上各次重置串行。以下为专项检查，不替代最终整库 CI 和三厂连续运行。

### 状态与业务事实

- 期初切换的两人并签、末级独签，前序不可签发批准。旧申请在新规则发布或停用后仍按原版处理。真实账号覆盖拒绝与退回、重新申请、撤权和撤销。持有方先写意见，回滚后核对进度未变。第二次在数据库观察到等待方被当前连接的咨询锁阻塞，再提交持有方。过期票明确返回 409，没有重复投票。
- 在测试事务中将指定步骤的提醒起点移至过去。确认接管人提前处理被拒，逾期后的普通同岗人员依旧被拒，指定接管人处理有记录。签核后撤去原岗位资格，业务执行失败，凭证未消费，未产生期初流水。没有用进程存活或睡眠判定业务状态。
- 盘点按原职责实盘、复核、审批、批准调整、执行。余额 10 → 10 → 7，重复命令仅一条 -3 的调整流水。其余相符身份也逐项复核后关闭。库存报废另验证原案签核、实际库存与实物处置。敏感授权复核未集齐前原管理变更不落地。
- 待检 6，部分放行 4，混选 4 与待检 2 整体拒绝。分两次各上架 2，原库位剩 2。质量冻结的异常登记必须完全匹配原份额，恢复后仍需结案。越库场景 10 件实收，6 件越库发运、4 件实际上架。只由各自实际动作产生对应完成记录。
- `./wms test -svv --tb=short tests/p0009_flow_upgrade.py`，1 过，19.94 秒，退出 0。用 3267e6e 原后端创建 0079 真实入库、上架和已批准未消费期初。0080 升级前后，1 张原申请、3 个主体、28 条审计、1 张入库单及十表库存快照逐行一致，含 3 条流水、2 行余额及 1 个身份。新发布双岗会签后，原批准无虚构流程，可按原申请建账。新会签办理一票后停用规则，另起进程重新登录并按原版签核，最终两份期初均核销，2 行各 12 件、冻结 2 件。
- 过程失败保留原因。最初新增盘点测试从外层读取业务重放标志且缺少相符项目复核，按原业务契约及真实审批补齐。前端 Lint 报两处浏览器全局标识未定义，改用 React 元素类型和 window。一次后端回归 85 过 1 失败退出 1，OpenAPI 检出了审批请求结构变化。比较全部路径及组件后，仅增加可选的 flow_version、send_back、seat_index，已按实际结构更新快照并保留完整比较断言。

### 运行命令

`backend/.venv/bin/python tools/wms-ops/permission_matrix.py && make capabilities docs-check lint && ./wms web-check`，退出 0，类型、ESLint、37 个测试文件 85 项通过。另用隔离输出目录执行 npm run build 成功，保留主包超过 500 kB 的提示。FastAPI 原有 health 路由操作标识重复告警仍在。

`./wms browser --build e2e/p0009-flows.spec.ts e2e/p0008-opening.spec.ts e2e/access.spec.ts e2e/p0007-{incidents,inspection,putaway}.spec.ts e2e/p0008-crossdock.spec.ts`，10 过，2.6 分钟，退出 0。含原敏感授权、报废与换装、检验、上架、越库、期初及新增两项。新增浏览器测试经真实管理入口创建两位复核岗，配置发布、登记期初、停用、双人签核、原人建账。另一场景通过画布模拟、发布，收货待检分流，核实剩余 2 件不可选，4 件创建任务、实作、过账。前端构建及测试服务与 DEV 隔离。现场设备、客户系统及真实生产没有参与。

`./wms test -vv --tb=short tests/test_p0009_flow_receipts.py tests/test_p0009_roles.py tests/test_p0009_flow_{runtime,graph,rules}.py tests/test_p0007_{document_review,putaway,receipt,incidents,incident_repack}.py tests/test_p0008_crossdock.py tests/test_p00051_http_contract.py tests/p0009_flow_upgrade.py tests/test_p0008_{approval_inbox,access,opening,receipt_access}.py tests/test_p00051_{approvals,approval_authorization}.py`，135 过，192.79 秒，退出 0。含 OpenAPI、审批授权、超时接管、历史在办升级、撤权与库存相关领域。其后收货岗位增加了收货时资格核实和剩余席位匹配，盘点新增实际条件通知断言，相关用例另行复跑。

`./wms test -vv --tb=short tests/test_p0009_flow_{runtime,graph,rules,receipts}.py tests/test_p00051_http_contract.py tests/test_p0007_putaway.py tests/test_p0007_document_review.py`，45 项通过，63.15 秒，退出 0。验证了实盘短少条件实际触发通知，收货岗撤权后续收货失败，库存和上架份额均未增加。

### 统一 DEV

切换前检查工作目录、端口、所属实例、0079 版本和当前无活动业务。受控停止原 DEV 后运行 `./wms migrate`，退出 0。已核对本机私有备份 factoryflow_dev-20261229-132654.dump 归档目录。DEV 0079 和 0080 均为 3 个主体、18 条定义、0 行余额。运行 `./wms dev` 后检查 18800 端口 /health/ready 就绪，数据库检查正常，/app/ 加载 index-DqQxMuqW.js。只涉及本机统一开发实例。远端 main、p0006.3、p0008-v1 仍分别为 201427d、38c4416、2f46afa。

最终工作树执行 `./wms browser --build e2e/p0009-flows.spec.ts e2e/access.spec.ts`，Chromium 4 项通过，48.5 秒，退出 0。覆盖独立授权、新账号、停用后双岗接续和收货检验分流。[流程设计器](designer.png)截自本次 TEST 回归。
