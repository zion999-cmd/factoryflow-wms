# P0009 企业原因与仓储策略发布定点整改

2026-12-30，p0009-enterprise，原交付 24b8218ce9058e1f793312bb6a6aee4b75285eea。实施范围见 [D0060](../../decisions.md#d0060--企业原因引用与仓储策略发布p0009-定点整改)、[八类用途](../../product/P0009-configuration.md#按操作引用企业原因)、[仓储策略发布](../../product/P0009-flows.md#仓储策略发布)。本次未扩展产品领域或新增数据库迁移。

## 先复现

原交付上先执行新增的 test_requirement 和 test_approval_topic，2 项失败，退出 1。原定义有可用冻结原因，HTTP 不传分类也能成功冻结，读取分类清单无 requirement，无法声明强制要求。原企业流程不支持 strategy，读取该主题报契约错误 400。旧行为有兼容价值，不从现有分类数量推断企业意图。

## 可重现的处理与断言

- 在真实 PostgreSQL 上用已授权账号创建选项，预览后改变选项集合，旧摘要被拒。启用后，分别验证库存冻结、收货差异、任务异常、任务取消、盘点差异、客户退货、生产退料、库存异常判定。先省略并检查无成功命令，再按合法引用办理。任务异常还先停用所有选项，确认必选仍在，缺项和已停用版本都拒绝，增加有效项后同一任务可以继续。冻结负例覆盖伪造字符串、错组、未知编码、过期版本、越出货主范围和撤权回读。分类快照与实际说明分开，历史命令可按原条件重放。
- 通过独立连接观察停用事务阻塞冻结命令，提交后旧引用被拒，库存 10、冻结 0。策略发布在两份独立批准后竞争同一版本，观察 pg_blocking_pids 和 pg_locks 中仓库及管理锁的真实等待链。释放后恰好一次 200、一次 409，仅一条版本历史，一张凭证核销。超时只用作故障保护。
- 无流程按原规则操作。新流程发布后旧预览和无凭证直发被拒。审批提交、退回、拒绝和批准均不写策略。改目标、换操作者、撤销经办或签核资格均阻止发布。审批原图在新版流程发布后仍可接续，恢复合格角色后按原摘要执行。验证事件父子关系为提交审批 → 审批决定 → 使用批准凭证 → 仓储策略正式发布。原分配与上架任务沿用旧版本记录。
- 用户计划和外部委托计划测试在确认前后切换客户退货必选要求，均由真实网关拒绝缺项，数据库无退货单。重新提交正确引用成功关联原发运。该测试用可重复的计划输入，未把计划夹具计作真实模型自主办理。
- Web 由同一有权账号选择主题、编排、预览并发布流程，再提出物料路由变更，审批人另开会话核对范围和目标，批准后查库仍为版本 0。由原申请详情执行后版本为 1 且凭证 consumed。HTTP 回归另以配置、经办、审批三个独立账号验证职责。冻结分类由界面切换为必选，选择后核对库存 10、冻结 3、原名称及版本 1，再切回可选并查使用记录。

## 带数据接续与库存对账

在统一 TEST 下执行 `./wms test -vs --tb=short tests/p0009_rework_upgrade.py`，1 通过，退出 0。临时数据库迁移到 0083，从 Git 归档启动原提交的应用及夹具，建实际库存和冻结、发布上架评分。跨进程改用整改程序，启用必选后按原身份回读及重放旧冻结和策略命令，无分类新命令拒绝，策略 1 → 2。十张库存相关表逐行比较相等，其中流水 3、余额 2、库存身份 1、冻结 1、任务 1，其他五表为空。再次重启后新命令引用有效分类，实存 10、冻结 2 → 3、预占 0，流水保持不变。临时库由原夹具回收。

## 验证记录

各批独立运行，覆盖重叠，不相加。使用 factoryflow-local 的 TEST 串行执行。DEV 只作备份、真实服务切换及只读业务核对。

|命令或用例|实际结果|退出码|
|---|---|---|
|定向验证 rework、roles、flow_runtime、flow_graph、flow_rules、strategy_evidence|29 通过|0|
|rework、business_reasons 扩展验证|15 通过|0|
|`./wms browser --build e2e/p0009-{reasons,strategy-review,flows,quality,config}.spec.ts e2e/p0008-route.spec.ts e2e/field.spec.ts`|21 通过，含依赖和三项手机或平板场景|0|
|`./wms clients`|CLI 单测 4 项及真实服务脚本。生产退料缺分类 409，事件仍为 4 条，补齐后 5 条。消耗后与退回后库存均为 6。委托 MCP 与 CLI 核对 2 条库存，人工发布和实物动作不列入该代理可用工具，含独立审批与撤权回归|0|
|`./wms test -vs --tb=short tests/p0009_local_management.py`|本机 Ollama qwen3.5:0.8b，7 通过。覆盖库存追溯、生产、报表、上线准备、权限及多仓，按原始工具回执检查|0|
|`make web-check` 后在 web 运行 `npm run build -- --outDir ../tmp/site-r9`|TypeScript、ESLint、41 个文件 90 项单测及构建通过。保留已有大包警告|0|

初测曾出现新增动作后仍断言 507 条、按键和动作去重后错误计数、把原契约隐藏的 404 预期为 403、把已变化版本的 409 预期为 400，三轮分别退出 1。按实际分支逐行核对总数 509 及新增两个动作，保留原有检查和明确拒绝状态。首次前端检查因表单规则类型未包含 whitespace 退出 2，补充类型后重跑通过。

未接入客户系统、真实设备或生产数据。原有三厂、性能、全浏览器证据仅对应历史基线。本轮未重复执行全部历史用例。

## 关联回归

从工作树根目录执行以下命令，134 通过，退出 0。有一项原健康检查的 OpenAPI 操作名重复提示。随后在统一 TEST 执行 `make invariants`，违规 0，退出 0。`make docs-check capabilities` 退出 0，222 契约、509 顶层动作分支、75 权限、61 模板。新增动作限 CAP-CFG-002.set_requirement 及 CAP-RES-013.preview_change。

```zsh
./wms test -vv --tb=short tests/test_p0009_{rework,business_reasons,roles,configuration,partners,dictionary_workbook,flow_graph,flow_rules,flow_runtime,flow_receipts,strategy_evidence,quality_policy,events,assistant}.py tests/test_p0008_{route,strategy,receipt_access}.py tests/test_p00051_{approvals,approval_authorization,http_contract}.py tests/test_p00065_rework.py tests/test_p0007_inventory_protection.py
```
