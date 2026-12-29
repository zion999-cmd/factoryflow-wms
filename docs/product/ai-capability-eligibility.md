# AI Capability Eligibility（P0005-B1，R1～R5 收口）

> 来源：`backend/src/factoryflow/capabilities/contracts.py` 实际注册表（脚本导出 **222** 项，含 P0007 经营情报 22 项、盘点闭环 4 项、P0006.2 Designer 契约 9 项、P0006.3 控制台契约 17 项、P0007 基础配置契约 9 项、业务审批 8 项、出库履约 2 项、余量处置 2 项、装卸复核 1 项、退拣 2 项、短收 2 项和到货预约 2 项），与 `docs/contracts/capability-manifest.json` 同源。
> 早期审计起点 `6f447ce`。**分类＝业务性质；就绪度＝当前能否安全向 AI 开放。两者独立，结论：`READY = 0`。**

当前 0083 的可调用动词与确认方式见[运行时逐项资格](P0006-runtime-eligibility.md)。下表保留历史静态审核口径。

## 一、分类规则（唯一口径，`docs-check` C25 按此逐行复算）

| 序 | 条件 | 类别 |
|---|---|---|
| 1 | `side_effect = read` | `READ_ONLY_ELIGIBLE` |
| 2 | `side_effect = high_risk` | `APPROVAL_REQUIRED` |
| 3 | `side_effect ∈ {write, draft}` 且 `effects ∩ {write:stock, write:stock_reserved} ≠ ∅` | `APPROVAL_REQUIRED` |
| 4 | 其余 `write` / `draft` | `HUMAN_ONLY` |

> `HUMAN_ONLY` 语义（R4）：**本期**的成因是只有写 Handler、没有无副作用提案路径，因此不可向 AI 开放执行；
> 这**不表示**业务上永久必须人工操作。若后续提供 P-01（无副作用提案契约）与 P-02（提案-执行参数绑定），
> 该类别可升为 `PROPOSAL_ONLY`。业务上确需人工决策的项（如报废审批、接管决定）无论是否提供提案路径都保持人工决策。

> 全部 222 项就绪度均为 `NOT_READY`：仅按冻结期静态规则评估，实际准入见文末。资格不替代人员权限与操作审批。

## 二、历史 B-F01 与当前边界

下表及旧行中的 CallContext、B1 为当时发现。现有人员入口使用可信主体和 DataScope，
query_hu_contents 使用 data_scope.apply，stock_by_product 在 SQL 限定范围并按指定货主取交集。
身份校验见 security/authorization.py 和 test_object_authorization.py。
旧阻断描述不代表当前人员接口失效。未为 AI 重新认证任何操作。

| 事实 | 证据 | 影响 |
|---|---|---|
| 只读契约 `CAP-MD-001`：`owner_id` 未进入查询 | `contracts.py::query_product_stock` 只传 `product_id`；`inventory_service.stock_by_product(product_id)` 仅按 product 过滤 | 返回跨货主余额行，越权读取 |
| 只读契约 `CAP-HU-007`：仅按 `hu_code` 全局查找 | `query_hu_contents` 用 `HandlingUnit.code == payload['hu_code']` 直接查 | 任一货主可读他人 HU 内容与位置 |
| `authorise()` 仅校验权限字符串 | `capabilities/__init__.py::authorise` 只做 `permissions - granted`；`CallContext` 仅含 `user_id/service_id/session_id` | 无仓库/货主作用域，无行级过滤 |

## 三、222 项逐项审计

| Contract | 业务能力 | 操作 | Side Effect | Permissions | Approval | Identity & Scope | AI Eligibility | Readiness | Blockers | Verification |
|---|---|---|---|---|---|---|---|---|---|---|
| `CAP-CNT-001` | CAP-CNT-001 | Open count plan (freezes the area) | write | count.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-CNT-002` | CAP-CNT-002 | Record a count result | write | count.execute | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-CNT-003` | CAP-CNT-003 | Review a variance | write | count.review | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-CNT-008` | CAP-CNT-001 | Query count plan and evidence | read | count.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-CNT-009` | CAP-CNT-005 | Approve an adjustment (authorised) | high_risk | count.approve | 是（variance_id） | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验（已声明审批绑定字段） | `make capabilities`；manifest |
| `CAP-CNT-010` | CAP-CNT-004 | Post a count adjustment | write | count.post | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-CNT-011` | CAP-CNT-007 | Close or cancel a count plan | write | count.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-CNT-012` | CAP-CNT-012 | Count worklist (blind execution view) | read | count.execute | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-CNT-013` | CAP-CNT-013 | Count progress and accuracy | read | count.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-CNT-014` | CAP-CNT-014 | Assign a count task | write | count.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-CNT-015` | CAP-CNT-015 | Claim a count task | write | count.execute | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-HU-007` | CAP-HU-007 | Query HU contents | read | stock.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串）；仅按 hu_code 全局查找 | `make capabilities`；manifest |
| `CAP-HU-008` | — | Maintain HU types | write | hu.write | 否 | 无需库存作用域（主数据） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：主数据写入，无『不落库』提案路径 | `tests/test_p00052_http_equipment.py` |
| `CAP-HU-009` | — | Carrier lifecycle | write | carrier.write | 否 | 需仓库/货主作用域（HU 归属） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：载具绑定改变 HU 事实，无『不落库』提案路径；B1 身份与范围 | `tests/test_p00052_http_equipment.py` |
| `CAP-MD-009` | CAP-MD-007 | Packaging specs and conversion | write | masterdata.write | 否 | 无需库存作用域（主数据） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：主数据写入，无提案路径 | `tests/test_p00052_masterdata_packaging.py` |
| `CAP-MD-010` | CAP-MD-004 | UoM conversion maintenance | write | masterdata.write | 否 | 无需库存作用域（主数据） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：主数据写入，无提案路径 | `tests/test_p00052_masterdata_packaging.py` |
| `CAP-MD-011` | CAP-MD-005 | Batch and serial master data | write | masterdata.write | 否 | 无需库存作用域（主数据） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：主数据写入，无提案路径 | `tests/test_p00052_masterdata_packaging.py` |
| `CAP-OUT-012` | CAP-OUT-006 | Packing unit lifecycle | write | outbound.write | 否 | 需仓库/货主作用域（经 HU 授权） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：改变发运容器与库存位置，无『不落库』提案路径；B3 影响面 | `tests/test_p00052_packing_units.py` |
| `CAP-MD-012` | CAP-MD-003 | Warehouse structure maintenance | write | masterdata.write | 否 | 需仓库作用域（库区/库位） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：主数据写入，无提案路径 | `tests/test_p00052_masterdata_packaging.py` |
| `CAP-MD-013` | CAP-MD-001 | Product master data | write | masterdata.write | 否 | 无需库存作用域（主数据） | HUMAN_ONLY | **NOT_READY** | P0005.2 新增：主数据写入，无提案路径 | `tests/test_p00052_masterdata_packaging.py` |
| `CAP-RES-008` | CAP-RES-001 | Warehouse resource hierarchy and physical attributes | write | masterdata.write | 否 | 需仓库作用域（库位/巷道/货架） | HUMAN_ONLY | **NOT_READY** | P0005.3 新增：资源主数据写入，无提案路径 | `tests/test_p00053_resources.py` |
| `CAP-RES-009` | CAP-RES-002 | Location availability and legal candidates | read | stock.read | 否 | 需仓库作用域 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读且不改库存；B1 身份与范围可绑定，缺 Copilot 运行时不构成只读准入阻塞，但当前未准入 | `tests/test_p00053_resources.py` |
| `CAP-RES-010` | CAP-RES-007 | Physical stacking configuration and occupancy | write | hu.write | 否 | 需仓库/货主作用域（经 HU） | HUMAN_ONLY | **NOT_READY** | P0005.3 新增：改变物理堆叠事实，无提案路径 | `tests/test_p00053_stacking.py` |
| `CAP-RES-011` | CAP-RES-006 | Accessibility and removal tasks | write | task.write | 否 | 需仓库/货主作用域（经 HU） | HUMAN_ONLY | **NOT_READY** | P0005.3 新增：创建并执行搬运任务，无提案路径 | `tests/test_p00053_stacking.py` |
| `CAP-RES-012` | — | Warehouse space model and distances | write | masterdata.write | 否 | 需仓库作用域 | HUMAN_ONLY | **NOT_READY** | P0005.4 新增：空间主数据写入，无提案路径 | `tests/test_p00054_space_abc_slotting.py` |
| `CAP-VAS-001` | — | 增值作业与实绩 | read | task.read, stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 授权任务与现场证据 | `tests/test_p0008_vas.py` |
| `CAP-VAS-002` | — | 下达或取消增值任务 | write | task.read, stock.read, task.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 按实物计划组织 | `tests/test_p0008_vas.py` |
| `CAP-VAS-003` | — | 认领、报告异常或登记贴标检查 | write | task.read, stock.read, task.execute | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 本人核实，换装认领另查过账与容器权限 | `tests/test_p0008_vas.py` |
| `CAP-VAS-004` | — | 同位换装或简单组合 | write | task.read, stock.read, task.execute, task.post, hu.write | 否 | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 实际转换，仅限认领人 | `tests/test_p0008_vas.py` |
| `CAP-AIM-001` | — | 模型登记、版本及运行诊断 | read | admin.model, admin.identity | 否 | 全局本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 全局管理，匿名统计 | `tests/test_p0008_models.py` |
| `CAP-AIM-002` | — | 检测模型连接及工具兼容性 | write | admin.model, admin.identity | 否 | 全局本人 | HUMAN_ONLY | **NOT_READY** | 全局本人，固定探测 | `tests/test_p0008_models.py` |
| `CAP-AIM-003` | — | 发布模型或停用推理 | write | admin.model, admin.identity | 否 | 全局本人 | HUMAN_ONLY | **NOT_READY** | 全局本人，启用须核对检测版本 | `tests/test_p0008_models.py` |
| `CAP-AIM-004` | — | 核对本人模型与发送范围 | read | copilot.use | 否 | 本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 使用人核对，远程另需逐次授权 | `tests/test_p0008_models.py` |
| `CAP-KB-001` | — | 检索产品规则、岗位与操作手册 | read | copilot.use | 否 | 本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 授权参考，不提供实时事实 | `tests/test_p0008_knowledge.py` |
| `CAP-KB-002` | — | 核实知识包与发布历史 | read | admin.knowledge, admin.identity | 否 | 全局本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 全局本人，核对来源与适用版本 | `tests/test_p0008_knowledge.py` |
| `CAP-KB-003` | — | 发布已核实的知识包 | write | admin.knowledge, admin.identity | 否 | 全局本人 | HUMAN_ONLY | **NOT_READY** | 全局本人，核对版本和知识包摘要 | `tests/test_p0008_knowledge.py` |
| `CAP-SCH-001` | — | 查看值守排程与发布影响 | read | schedule.read | 否 | 本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 本人主管按来源授权 | `tests/test_p0008_duty.py` |
| `CAP-SCH-002` | — | 发布、暂停或补跑值守 | write | schedule.manage | 否 | 本人 | HUMAN_ONLY | **NOT_READY** | 责任签发需本人 | `tests/test_p0008_duty.py` |
| `CAP-SCH-003` | — | 领取到期值守票据 | read | schedule.run | 否 | 本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 限值守服务 | `tests/test_p0008_duty.py` |
| `CAP-SCH-005` | — | 确认整位盘点建议并冻结 | write | count.read, count.write, outbound.read, schedule.manage, schedule.read, stock.read | 否 | 本人 | HUMAN_ONLY | **NOT_READY** | 主管重判后整位冻结 | `tests/test_p0008_cycle.py` |
| `CAP-SCH-004` | — | 按票据执行到期值守 | write | schedule.run | 否 | 本人 | HUMAN_ONLY | **NOT_READY** | 限值守服务，禁止现场执行 | `tests/test_p0008_duty.py` |
| `CAP-OPEN-001` | — | 期初预演 | read | stock.read, opening.post | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 涉及外部完整凭据，运行时人工 | `tests/test_p0008_opening.py` |
| `CAP-OPEN-002` | — | 期初建账 | high_risk | stock.read, opening.post | 是（仓货主、截止凭证、明细、汇总和版本摘要） | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 独立审批后本人确认 | `tests/test_p0008_opening.py` |
| `CAP-OPEN-003` | — | 期初追溯 | read | stock.read, opening.post | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读 | `tests/test_p0008_opening.py` |
| `CAP-KIT-001` | — | 组拆套追溯 | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读 | `tests/test_p0008_kitting.py` |
| `CAP-KIT-002` | — | 组拆套 | high_risk | stock.read, kit.execute | 是（action、warehouse_id、owner_id、kit、components、basis） | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 独立审批后实作 | `tests/test_p0008_kitting.py` |
| `CAP-XD-001` | — | 越库候选 | read | inbound.read, outbound.read, stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅查询 | `tests/test_p0008_crossdock.py` |
| `CAP-XD-002` | — | 越库预占 | write | inbound.read, outbound.read, stock.read, outbound.allocate, outbound.reserve | 否 | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 人员核实占用 | `tests/test_p0008_crossdock.py` |
| `CAP-XD-003` | — | 越库解除 | write | inbound.read, outbound.read, stock.read, outbound.cancel | 否 | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 人员核实实物 | `tests/test_p0008_crossdock.py` |
| `CAP-ANA-001` | — | ABC classification and turnover | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅查询，写入另列 | `tests/test_p00054_space_abc_slotting.py` |
| `CAP-ANA-002` | — | ABC 分类计算与人工覆盖 | write | stock.read, strategy.manage | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 授权人员本人提交 | `tests/test_p0008_strategy.py` |
| `CAP-RES-013` | CAP-RES-002 | 上架评分、工位及路由 | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读推荐且不改库存；改策略另列 | `tests/test_p00054_space_abc_slotting.py` |
| `CAP-RES-015` | — | 上架策略与路由配置 | write | stock.read, strategy.manage | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 授权人员本人提交 | `tests/test_p0008_strategy.py` |
| `CAP-IE-006` | CAP-IE-001 | 补货策略和交接任务查询 | read | task.read, stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 当前策略和任务 | `tests/test_p0008_replenishment.py` |
| `CAP-IE-007` | CAP-IE-001 | 确认补货或退回储备位的实物移交 | write | task.read, stock.read, task.execute, task.post | 否 | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 本人交接与过账 | `tests/test_p0008_replenishment.py` |
| `CAP-IE-001` | CAP-IE-001 | Replenishment and put-back | write | task.write | 否 | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 仅评估、建任务可提案，实物交接仅本人 | `tests/test_p00054_rework.py` |
| `CAP-OUT-022` | — | 波次接续与拣选实绩 | read | outbound.read, task.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 订单与实际任务 | `tests/test_p0008_waves.py` |
| `CAP-OUT-014` | CAP-OUT-001 | Wave planning and zone picking | write | outbound.write, outbound.read | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 释放波次会分配与预占库存，无提案路径 | `tests/test_p00054_waves.py` |
| `CAP-RES-014` | CAP-IE-004 | Layout optimisation and relocation | write | task.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 生成并执行移库任务，无提案路径 | `tests/test_p00054_optimization.py` |
| `CAP-IE-002` | CAP-IE-002 | Stock freeze and unfreeze | write | count.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 冻结改变可用量，无『不落库』提案路径 | `tests/test_p00055_freeze_quality.py` |
| `CAP-IE-003` | CAP-IE-003 | Quality-status conversion | high_risk | return.quality | **是**（隔离→可用、可用→冻结） | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 高风险质量放行必须人工审批；Copilot 不得决定放行 | `tests/test_p00055_freeze_quality.py` |
| `CAP-MD-006` | CAP-MD-006 | Serial-number control | write | masterdata.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 策略维护写库；追溯为只读但未接入运行时 | `tests/test_p00055_serial_trace.py` |
| `CAP-INV-001` | CAP-INV-001 | Business trace of stock facts | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读追溯，符合 AI 只读准入；Copilot 运行时未接入 | `tests/test_p00055_serial_trace.py` |
| `CAP-INV-012` | CAP-INV-012 | Position discrepancy reconciliation | write | stock.reconcile | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 核销改变对账状态，须人工核实 | `tests/test_p00055_mismatch.py` |
| `CAP-AUD-003` | CAP-AUD-003 | Business status and execution history | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读历史（审计事件/任务执行），符合 AI 只读准入；运行时未接入 | `tests/test_p00055_serial_trace.py` |
| `CAP-AUD-004` | CAP-AUD-004 | Original and compensating command trace | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读命令追溯（compensates_command_id/approval_ref），符合 AI 只读准入 | `tests/test_p00055_serial_trace.py` |
| `CAP-IE-005` | CAP-IE-005 | Cross-warehouse receipt and return to source | write | task.execute, task.post | 否 | 需来源+目标仓范围 | APPROVAL_REQUIRED | **NOT_READY** | 到达确认与过账分离，实返回仓须核实原位及凭据，未开放自主执行 | `tests/test_p00055_cross_warehouse.py` |
| `CAP-INV-008` | CAP-INV-008 | Reservations follow the stock | read | stock.read, stock.reconcile | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读预占核对，符合 AI 只读准入 | `tests/test_p00055_cross_warehouse.py` |
| `CAP-INV-011` | CAP-INV-011 | In-transit stock management | read | task.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读在途查询与诊断 | `tests/test_p00055_cross_warehouse.py` |
| `CAP-TASK-002` | CAP-TASK-002 | Task and document lifecycle | read | task.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读生命周期与一致性视图 | `tests/test_p00055_cross_warehouse.py` |
| `CAP-TASK-005` | CAP-TASK-005 | Execution evidence, takeovers and loss handling | high_risk | task.execute | **是**（mark_lost / write_off_loss） | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 库存核销必须人工审批；AI 不得判定丢失或核销 | `tests/test_p00055_cross_warehouse.py` |
| `CAP-RPT-001` | CAP-RPT-001 | Operations overview | read | stock.read, task.read, inbound.read, outbound.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读概览，符合 AI 只读准入；运行时未接入 | `tests/test_p0006_1_web.py` |
| `CAP-RPT-016` | CAP-RPT-016 | 生产交换 | read | integration.read, production.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_integration.py` |
| `CAP-RPT-017` | CAP-RPT-017 | 供应交换 | read | integration.read, inbound.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_integration.py` |
| `CAP-RPT-018` | CAP-RPT-018 | 库存对账 | read | integration.read, stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_integration.py` |
| `CAP-RPT-019` | CAP-RPT-019 | 设备反馈 | read | integration.read, task.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_integration.py` |
| `CAP-RPT-020` | CAP-RPT-020 | 载具流转 | read | stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_carriers.py` |
| `CAP-RPT-021` | CAP-RPT-021 | 货主空载具记录 | read | carrier.write | 否 | 限货主无仓记录 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_carriers.py` |
| `CAP-RPT-022` | CAP-RPT-022 | 物料综合档案 | read | stock.read, production.read, inbound.read, outbound.read, task.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_profile.py` |
| `CAP-RPT-023` | CAP-RPT-023 | 受控报表设计与查询 | read | stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 按数据集追加读权，运行时按表准入 | `backend/tests/test_p0009_report_design.py` |
| `CAP-RPT-024` | CAP-RPT-024 | 报表模板、运行证据与排程预演 | read | stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 委托仅可查当前有效模板 | `backend/tests/test_p0009_report_library.py` |
| `CAP-RPT-025` | CAP-RPT-025 | 维护报表、生成文件与管理排程 | write | report.design, stock.read | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 共享与文件生成限本人。D0059 仅开放新个人方案确认提案 | `backend/tests/test_p0009_report_library.py` |
| `CAP-RPT-026` | CAP-RPT-026 | 企业对账查询、预览及导出 | read | masterdata.read, report.statement, return.read, stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅查伙伴、模板、批次和明细，按方向验读权 | `backend/tests/test_p0009_statements.py` |
| `CAP-RPT-027` | CAP-RPT-027 | 发布对账模板与导入对账单 | write | masterdata.read, report.statement, return.read, stock.read | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 按方向验读权，发布需共享权，导入需文件权 | `backend/tests/test_p0009_statements.py` |
| `CAP-RPT-028` | CAP-RPT-028 | 独立复核对账批次 | write | masterdata.read, report.statement, report.verify, return.read, stock.read | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 按方向验读权，导入人不得复核 | `backend/tests/test_p0009_statements.py` |
| `CAP-RPT-015` | CAP-RPT-015 | 库存健康与载具绑定 | read | stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_stock_history.py` |
| `CAP-RPT-005` | CAP-RPT-005 | 入库与收货达成 | read | inbound.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-006` | CAP-RPT-006 | 出库履约 | read | outbound.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-007` | CAP-RPT-007 | 任务与人员效率 | read | task.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-008` | CAP-RPT-008 | 盘点准确率 | read | count.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-009` | CAP-RPT-009 | 异常与损耗 | read | incident.read, stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-010` | CAP-RPT-010 | 质量转换 | read | stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-011` | CAP-RPT-011 | 客户与供应商退回 | read | return.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-012` | CAP-RPT-012 | 生产工单供料 | read | production.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-013` | CAP-RPT-013 | 制造退料与完工 | read | production.read, inbound.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-014` | CAP-RPT-014 | 本人业务审批时效 | read | approval.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_metrics.py` |
| `CAP-RPT-004` | CAP-RPT-004 | 突发订单和生产供需测算 | read | stock.read, production.read, inbound.read, outbound.read, task.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_supply.py` |
| `CAP-RPT-002` | CAP-RPT-002 | 历史收发存与库龄 | read | stock.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_stock_history.py` |
| `CAP-RPT-003` | CAP-RPT-003 | 实际消耗分期 | read | stock.read, production.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅授权范围，运行时未接入 | `backend/tests/test_p0007_stock_history.py` |
| `CAP-DSN-001` | CAP-DSN-001 | Warehouse structure read | read | designer.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 结构读取，只读；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-002` | CAP-DSN-002 | Design preview | read | designer.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 预览只读，不写库；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-003` | CAP-DSN-003 | Design apply | write | designer.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 写资源，禁止 AI 自行应用；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-004` | CAP-DSN-004 | Design drafts (read) | read | designer.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读草稿/底图；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-005` | CAP-DSN-005 | Spreadsheet exchange | write | designer.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 批量写，禁止 AI 应用；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-006` | CAP-DSN-006 | DXF parsing | read | designer.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读解析；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-007` | CAP-DSN-007 | Occupancy view | read | designer.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读占用；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-008` | CAP-DSN-008 | Location labels | read | designer.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 只读标签；运行时未接入 | `tests/test_p00062_designer.py` |
| `CAP-DSN-009` | CAP-DSN-009 | Design drafts, underlays and withdrawal (write) | write | designer.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 写设计元数据并可撤回配置；不向 AI 开放 | `tests/test_p00062_designer.py` |
| `CAP-IN-005` | CAP-IN-001 | Query inbound documents | read | inbound.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-IN-006` | CAP-IN-001 | Create inbound order (demand) | write | inbound.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-IN-007` | CAP-IN-001 | Register arrival | write | inbound.receive | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-IN-008` | CAP-IN-001 / CAP-IN-002 | Confirm receipt line | write | inbound.receive | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-IN-009` | CAP-IN-003 | Query receipt variances | read | inbound.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-IN-010` | CAP-IN-003 | Decide a receipt variance | write | inbound.decide | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-IN-011` | CAP-IN-003 | Accept over-receipt (authorised) | high_risk | inbound.decide.over_receipt | 是（variance_id） | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验（已声明审批绑定字段） | `make capabilities`；manifest |
| `CAP-INV-017` | CAP-INV-017 | 按库存身份和实际来源查询保护及释放历史 | read | stock.read, count.write | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 库存保护，运行时冻结 | `backend/tests/test_p0007_inventory_protection.py` |
| `CAP-INV-014` | CAP-INV-014 | Query available quantity | read | stock.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-INV-015` | CAP-INV-015 | Rebuild reserved (dry run) | draft | stock.read, stock.reconcile | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；CAP-INV-015 的 dry-run 仍写 rebuild_run；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-INV-016` | CAP-INV-016 | Rebuild reserved (authorised apply) | high_risk | stock.reconcile, stock.reconcile.apply | 是（run_id,digest,mismatch_count） | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验（已声明审批绑定字段） | `make capabilities`；manifest |
| `CAP-MD-001` | CAP-MD-001 | Query product stock | read | stock.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串）；handler 忽略 owner_id | `make capabilities`；manifest |
| `CAP-MD-008` | CAP-MD-008 | Create inventory zone | draft | masterdata.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-MV-001` | CAP-MV-001 | Post transfer (conserving movement) | write | task.post | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-MV-002` | CAP-MV-002 | Compensate a posted movement | high_risk | task.compensate | 是（task_id） | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验（已声明审批绑定字段） | `make capabilities`；manifest |
| `CAP-MV-003` | CAP-MV-001 | Create transfer task | write | task.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-OUT-001` | CAP-OUT-001 | Create outbound order | write | outbound.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-OUT-002` | CAP-OUT-002 | Allocate outbound demand | write | outbound.allocate | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-OUT-003` | CAP-OUT-003 | Reserve allocated stock | write | outbound.reserve | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-OUT-004` | CAP-OUT-004 | Confirm and post a pick | write | task.execute, task.post | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-OUT-005` | CAP-OUT-005 | Ship staged stock | write | outbound.ship | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-OUT-008` | CAP-OUT-008 | Cancel outbound order | write | outbound.cancel | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-OUT-009` | CAP-OUT-009 | Query outbound order and bindings | read | outbound.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-PA-004` | CAP-PA-004 | Create putaway task from demand | write | task.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-PA-005` | CAP-PA-004 | Post putaway task (stock movement) | write | task.post | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-PA-006` | CAP-TASK-001 | Query task and placement state | read | task.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-RET-007` | CAP-RET-007 | 可退来源与逆向追溯 | read | return.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 运行时冻结，退供分步发运另需原单独立批准 | `backend/tests/test_p0007_reverse.py` |
| `CAP-RET-008` | CAP-RET-008 | 退货拒收与关闭 | write | return.write | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 运行时冻结，退供分步发运另需原单独立批准 | `backend/tests/test_p0007_reverse.py` |
| `CAP-RET-009` | CAP-RET-009 | 退供拣发及反馈 | write | return.supplier | 否 | 仓库及货主 | APPROVAL_REQUIRED | **NOT_READY** | 运行时冻结，退供分步发运另需原单独立批准 | `backend/tests/test_p0007_reverse.py` |
| `CAP-RET-010` | CAP-RET-010 | 原实收检验与处置 | write | return.quality | 否 | 仓库及货主 | APPROVAL_REQUIRED | **NOT_READY** | 运行时冻结，退供分步发运另需原单独立批准 | `backend/tests/test_p0007_reverse.py` |
| `CAP-OPS-001` | CAP-OPS-001 | 扫描与预览 | read | task.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 仅人员本人，另需来源读权限 | `backend/tests/test_p0007_printing.py` |
| `CAP-IGW-001` | CAP-IGW-001 | 收发集成消息 | write | integration.exchange | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 仅限已绑定服务身份，禁止代理 | `backend/tests/test_p0007_integration.py` |
| `CAP-IGW-002` | CAP-IGW-002 | 查询集成及映射预览 | read | integration.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 人员本人及来源权限 | `backend/tests/test_p0007_integration.py` |
| `CAP-IGW-003` | CAP-IGW-003 | 发布集成路由 | write | integration.read, integration.configure | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 人员本人及来源权限 | `backend/tests/test_p0007_integration.py` |
| `CAP-IGW-004` | CAP-IGW-004 | 处理业务消息 | write | integration.read, integration.process | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 人员本人及来源权限 | `backend/tests/test_p0007_integration.py` |
| `CAP-ALR-001` | CAP-ALR-001 | 查询预警 | read | alert.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 限人员本人及实际业务读权 | `backend/tests/test_p0007_alerts.py` |
| `CAP-ALR-002` | CAP-ALR-002 | 发布规则或分派 | write | alert.read, alert.configure | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 限人员本人及实际业务读权 | `backend/tests/test_p0007_alerts.py` |
| `CAP-ALR-003` | CAP-ALR-003 | 检查预警 | write | alert.read, alert.scan | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 限人员本人及实际业务读权 | `backend/tests/test_p0007_alerts.py` |
| `CAP-ALR-004` | CAP-ALR-004 | 登记处置与复查 | write | alert.read, alert.handle | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 限人员本人及实际业务读权 | `backend/tests/test_p0007_alerts.py` |
| `CAP-OPS-003` | CAP-OPS-003 | 按任务查询执行人 | read | task.read | 否 | 仓库及货主 | READ_ONLY_ELIGIBLE | **NOT_READY** | 另需任务分派或接管权 | `backend/tests/test_p0007_task_roster.py` |
| `CAP-OPS-002` | CAP-OPS-002 | 标签与业务单据打印登记 | write | task.read, task.print | 否 | 仓库及货主 | HUMAN_ONLY | **NOT_READY** | 仅人员本人，另需来源读权限 | `backend/tests/test_p0007_printing.py` |
| `CAP-RET-001` | CAP-RET-001 | Create customer return (against a shipment) | write | return.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-RET-002` | CAP-RET-002 | Create and post a supplier return | high_risk | return.supplier | 是（document_id） | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验（已声明审批绑定字段） | `make capabilities`；manifest |
| `CAP-RET-003` | CAP-RET-003 | Receive a customer return into quarantine | write | return.receive | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-RET-004` | CAP-RET-004 | Scrap stock (authorised) | high_risk | return.scrap | 是（document_id） | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验（已声明审批绑定字段） | `make capabilities`；manifest |
| `CAP-RET-005` | CAP-RET-005 | Quality decision (quarantine → available/blocked) | write | return.quality | 否 | 无（CallContext 无 warehouse/owner） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台；B3 受控入口；B5 结果核验；B4 契约无 approval_scope_fields | `make capabilities`；manifest |
| `CAP-RET-006` | CAP-RET-003 | Query return and reverse documents | read | return.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-TASK-004` | CAP-TASK-004 | Pause / resume / exception / takeover | write | task.execute | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-TASK-008` | CAP-TASK-008 | Assign a warehouse task | write | task.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-TASK-009` | CAP-TASK-009 | Cancel a warehouse task | write | task.write | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-TASK-010` | CAP-TASK-010 | Confirm task line (field fact) | write | task.execute | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-TASK-011` | CAP-TASK-006 | Start movement (in-transit protection) | write | task.execute | 否 | 无（CallContext 无 warehouse/owner） | HUMAN_ONLY | **NOT_READY** | B2 无『不落库』提案路径（handler 直接写业务表）；B1 身份与范围 | `make capabilities`；manifest |
| `CAP-TASK-012` | CAP-TASK-007 | Diagnose a stalled movement | read | task.read | 否 | 无（CallContext 无 warehouse/owner） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 缺可信身份与作用域（CallContext 无 warehouse/owner；authorise 仅权限字符串） | `make capabilities`；manifest |
| `CAP-CFG-001` | CAP-CFG-001 | Business definitions (read) | read | masterdata.read | 否 | 已声明（DataScope 在 SQL 内过滤） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-002` | CAP-CFG-002 | Business definitions (maintain) | write | config.manage | 否 | 已声明（DataScope 在 SQL 内过滤） | HUMAN_ONLY | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-003` | CAP-CFG-003 | Master data query | read | masterdata.read | 否 | 已声明（DataScope 在 SQL 内过滤） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-004` | CAP-CFG-004 | Configuration impact preview | read | masterdata.write | 否 | 已声明（DataScope 在 SQL 内过滤） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-005` | CAP-CFG-005 | Initialisation templates and checks | read | masterdata.read | 否 | 已声明（DataScope 在 SQL 内过滤） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-006` | CAP-CFG-006 | Apply an initialisation template | write | config.manage, masterdata.write | 否 | 已声明（DataScope 在 SQL 内过滤） | HUMAN_ONLY | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-007` | CAP-CFG-007 | Business partners (maintain) | write | masterdata.write | 否 | 已声明（DataScope 在 SQL 内过滤） | HUMAN_ONLY | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-008` | CAP-CFG-008 | Master data import preview | read | masterdata.write | 否 | 已声明（DataScope 在 SQL 内过滤） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-CFG-009` | CAP-CFG-009 | Master data import apply | write | masterdata.write | 否 | 已声明（DataScope 在 SQL 内过滤） | HUMAN_ONLY | **NOT_READY** | B1 身份与范围已接入，AI 运行时未交付（P0007 冻结） | `make capabilities`；manifest |
| `CAP-DOC-001` | CAP-DOC-001 | 业务审批待办与已处理记录 | read | approval.read | 否 | 仓库和货主范围，限本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-002` | CAP-DOC-002 | 入库单送审、撤回和催办 | write | inbound.write | 否 | 仓库和货主范围，限本人 | HUMAN_ONLY | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-003` | CAP-DOC-003 | 出库单送审、撤回和催办 | write | outbound.write | 否 | 仓库和货主范围，限本人 | HUMAN_ONLY | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-004` | CAP-DOC-004 | 当前步骤的本人签核 | write | approval.decide | 否 | 仓库和货主范围，限本人 | HUMAN_ONLY | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-005` | CAP-DOC-005 | 审批岗位、条件及规则变更预览 | read | config.manage | 否 | 仓库和货主范围，限本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-006` | CAP-DOC-006 | 按已核对的影响应用审批规则 | write | config.manage | 否 | 仓库和货主范围，限本人 | HUMAN_ONLY | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-007` | CAP-DOC-007 | 入库单签核进度与历史 | read | inbound.read | 否 | 仓库和货主范围，限本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-008` | CAP-DOC-008 | 出库单签核进度与历史 | read | outbound.read | 否 | 仓库和货主范围，限本人 | READ_ONLY_ELIGIBLE | **NOT_READY** | 单据业务审批，运行时冻结 | `backend/tests/test_p0007_document_review.py` |
| `CAP-DOC-009` | CAP-DOC-009 | 生产需求送审、撤回和催办 | write | production.write | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 生产需求，运行时冻结 | `backend/tests/test_p0007_production.py` |
| `CAP-DOC-010` | CAP-DOC-010 | 生产需求签核进度与历史 | read | production.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 生产需求，运行时冻结 | `backend/tests/test_p0007_production.py` |
| `CAP-INC-001` | CAP-INC-001 | 查询库存异常与处置历史 | read | incident.read, stock.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 库存异常，运行时冻结 | `backend/tests/test_p0007_incidents.py` |
| `CAP-INC-002` | CAP-INC-002 | 登记隔离、调查、恢复、实物处置与结案 | write | incident.read, stock.read, incident.write, count.write | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 库存异常，运行时冻结 | `backend/tests/test_p0007_incidents.py` |
| `CAP-INC-004` | CAP-INC-004 | 按异常判定实际装入或更换容器 | write | incident.read, stock.read, incident.write, count.write, hu.write | 否 | 仓库和货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 异常换装，运行时冻结；effects 含 `write:stock`（过账换装），按规则第 3 条归此类别，B4 契约无 `approval_scope_fields` | `backend/tests/test_p0007_incident_repack.py` |
| `CAP-INC-003` | CAP-INC-003 | 独立判定异常恢复、换装、报废或退回重查 | write | incident.read, stock.read, incident.decide | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 库存异常，运行时冻结 | `backend/tests/test_p0007_incidents.py` |
| `CAP-PROD-001` | CAP-PROD-001 | 按仓库货主查询工单与展开物料需求 | read | production.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 生产需求，运行时冻结 | `backend/tests/test_p0007_production.py` |
| `CAP-PROD-002` | CAP-PROD-002 | 登记、修订、取消草稿及下达工单需求 | write | production.write | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 生产需求，运行时冻结 | `backend/tests/test_p0007_production.py` |
| `CAP-PROD-003` | CAP-PROD-003 | 工单齐套与突发物料需求只读测算 | read | production.read, stock.read, inbound.read, outbound.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 生产需求，运行时冻结 | `backend/tests/test_p0007_production.py` |
| `CAP-PROD-004` | CAP-PROD-004 | 按工单预占、补占及释放未执行占用 | write | production.write, stock.read | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 生产物流，运行时冻结 | `backend/tests/test_p0007_production_reservation.py` |
| `CAP-PROD-005` | CAP-PROD-005 | 按工单备料、送达、交接、消耗与退料 | write | production.write, stock.read, task.execute, task.write, task.post | 否 | 仓库和货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 生产物流，运行时冻结 | `backend/tests/test_p0007_production_execution.py` |
| `CAP-PROD-006` | CAP-PROD-006 | 核对生产可备实物与任务交接记录 | read | production.read, stock.read, task.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 生产物流，运行时冻结 | `backend/tests/test_p0007_production_execution.py` |
| `CAP-PROD-007` | CAP-PROD-007 | 登记完工或制造退回并关联入库草稿 | write | production.write, inbound.write, stock.read, task.read | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 生产物流，运行时冻结 | `backend/tests/test_p0007_production_notice.py` |
| `CAP-PROD-008` | CAP-PROD-008 | 按工单核实完工与退料入库进度 | read | production.read, inbound.read, stock.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 生产物流，运行时冻结 | `backend/tests/test_p0007_production_notice.py` |
| `CAP-PROD-009` | CAP-PROD-009 | 预览生产停供与结单影响及处置历史 | read | production.read, stock.read, inbound.read, task.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 生产物流，运行时冻结 | `backend/tests/test_p0007_production_settlement.py` |
| `CAP-PROD-010` | CAP-PROD-010 | 停止生产供料、撤销未实作需求或核清结单 | write | production.read, stock.read, inbound.read, task.read, production.close | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 生产物流，运行时冻结 | `backend/tests/test_p0007_production_settlement.py` |
| `CAP-OUT-015` | CAP-OUT-015 | 订单行履约与占用分析 | read | outbound.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 履约跟进，运行时冻结 | `backend/tests/test_p0007_fulfilment.py` |
| `CAP-OUT-016` | CAP-OUT-016 | 登记或解除订单未发原因 | write | outbound.write | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 履约跟进，运行时冻结 | `backend/tests/test_p0007_fulfilment.py` |
| `CAP-OUT-017` | CAP-OUT-017 | 核对出库剩余处置影响 | read | outbound.read、outbound.cancel | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 余量处置，运行时冻结 | `backend/tests/test_p0007_disposition.py` |
| `CAP-OUT-018` | CAP-OUT-018 | 处理出库剩余需求或未预占计划 | write | outbound.read、outbound.cancel | 否 | 仓库和货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 余量处置，运行时冻结 | `backend/tests/test_p0007_disposition.py` |
| `CAP-OUT-019` | CAP-OUT-019 | 发运实物复核与装卸交接 | write | outbound.read、outbound.ship | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 装卸复核，运行时冻结 | `backend/tests/test_p0007_dispatch.py` |
| `CAP-OUT-020` | CAP-OUT-020 | 核对退拣实物和原货位 | read | outbound.read、outbound.cancel、task.execute、task.post | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 退拣，运行时冻结 | `backend/tests/test_p0007_putback.py` |
| `CAP-OUT-021` | CAP-OUT-021 | 退拣回原货位并保留原单预占 | write | outbound.read、outbound.cancel、task.execute、task.post | 否 | 仓库和货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 退拣，运行时冻结 | `backend/tests/test_p0007_putback.py` |
| `CAP-IN-014` | CAP-IN-014 | 安排到货、调整预约、撤销或登记实到 | write | inbound.receive | 否 | 仓库和货主范围 | HUMAN_ONLY | **NOT_READY** | 预约及实到，运行时冻结 | `backend/tests/test_p0007_arrival.py` |
| `CAP-IN-015` | CAP-IN-015 | 到货计划及月台预约进度 | read | inbound.read | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 预约进度，运行时冻结 | `backend/tests/test_p0007_arrival.py` |
| `CAP-IN-012` | CAP-IN-012 | 批准后短收并关闭入库需求 | high_risk | inbound.receive | 是（receipt_id、digest、reason） | 仓库和货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 短收，运行时冻结 | `backend/tests/test_p0007_receipt.py` |
| `CAP-IN-013` | CAP-IN-013 | 核对原单短收影响与本人申请 | read | inbound.receive | 否 | 仓库和货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 短收，运行时冻结 | `backend/tests/test_p0007_receipt.py` |
| `CAP-WEB-001` | CAP-WEB-001 | Inbound document console | read | inbound.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-002` | CAP-WEB-002 | Outbound document console | read | outbound.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-003` | CAP-WEB-003 | Stock workbench | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-004` | CAP-WEB-004 | Task centre | read | task.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-005` | CAP-WEB-005 | Counting console | read | count.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-006` | CAP-WEB-006 | Returns console | read | return.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-007` | CAP-WEB-007 | Movement and transfer console | read | task.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-008` | CAP-WEB-008 | Business object picker | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-009` | CAP-WEB-009 | Operational reports | read | stock.read | 否 | 需仓库/货主范围 | READ_ONLY_ELIGIBLE | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-010` | CAP-WEB-010 | Create shipment from staged bindings | write | outbound.ship | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-011` | CAP-WEB-011 | 结束本批收货或正常关闭 | write | inbound.receive | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-012` | CAP-WEB-012 | Close a shipped outbound order | write | outbound.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-013` | CAP-WEB-013 | Dispatch an inbound order | write | inbound.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-014` | CAP-WEB-014 | Create a pick task from reserved allocations | write | task.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-015` | CAP-WEB-015 | Create a transfer order (internal move or cross-warehouse) | write | task.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-016` | CAP-WEB-016 | Handling-unit lifecycle | write | hu.write | 否 | 需仓库/货主范围 | APPROVAL_REQUIRED | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |
| `CAP-WEB-017` | CAP-WEB-017 | Create a receiving dock or staging position | write | masterdata.write | 否 | 需仓库/货主范围 | HUMAN_ONLY | **NOT_READY** | 控制台读写面；未向 AI 开放 | `backend/tests/test_p00063_query.py`、`web/e2e/console.spec.ts` |

## 四、分类统计（由表格逐行计算，非硬编码）

| AI Eligibility | 数量 |
|---|---:|
| `READ_ONLY_ELIGIBLE` | 101 |
| `APPROVAL_REQUIRED` | 34 |
| `HUMAN_ONLY` | 87 |
| `PROPOSAL_ONLY` | 0 |
| `NOT_EXPOSED` | 0 |

| **合计** | **222** |

| Readiness | 数量 |
|---|---:|
| READY | 0 |
| PARTIAL | 0 |
| NOT_READY | 222 |
| NOT_APPLICABLE | 0 |

> 与上一版摘要（10/23/12）不一致的原因：上一版按人工判断逐项标注，未由规则复算；
> 现统一为上述四条规则并由 C25 复算。独立复审观察到的 10/17/18/0 与本节差异，
> 源于 `write` 类只有 `effects` 明确含 `write:stock*` 的才判 `APPROVAL_REQUIRED`；
> 建单、任务确认/取消、盘点记录等虽然直接落库但无审批语义，归 `HUMAN_ONLY`。以规则结果为准。

## 五、READY 的前提（六项全部满足）
1. 可信主体与代理链；2. 仓库/货主作用域由服务端校验（含行级过滤）；3. 只读能力只返回范围内数据且有越权测试；
4. 写能力具备审批绑定字段且审批平台可发行/核销；5. 结果核验（读回真实业务事实）；6. 逐契约明确幂等或恢复语义。

当前 222 项均未同时满足 → `READY = 0`（Designer、控制台与基础配置契约同样未向 AI 开放）。

## 六、只读与提案层候选（不新增 CAP、不改 75 分母）

| 候选 | 内容 |
|---|---|
| T-01 | 审计事件检索（带会话范围） |
| T-02 | 预占/冻结明细查询 |
| T-03 | 库存流水查询 |
| T-04 | 单据全链路追溯 |
| T-05 | 作用域感知包装（warehouse/owner 强制注入 + 行级过滤） |
| P-01 | 无副作用提案契约（建议移库/补货/重排） |
| P-02 | 提案-执行参数绑定（对象 id + digest 比对） |


## P0006.5 运行时增量

上述 READY=0 和 HUMAN_ONLY 为冻结期静态业务风险基线，保留 C25 原检查。
2026-12-27 起受控执行资格以 api/tool_policy.py 的显式名单、契约副作用、强制审批字段、
在线准入、当前委托与作用域共同决定，发现响应新增 model_policy 及 contract_version。
query 为可查询，proposal 仅可提案待人确认，approval 仅独立审批及原契约限定动作，
human 不提供模型工具。未列出、新增及混合契约不自动开放。

0072 全目录按网关实际分类为 query 61、proposal 7、approval 1、human 118。
这是上限，查询仍由当前角色、数据范围及实际参数逐项收窄。内部助手提案限新增仓库结构及物料、
入库需求、出库需求、分配、建立拣货任务和开盘。独立审批仅报废申请且 post=false。
外部委托代理仅能发现并使用经授权的 query 与 approval，禁止自行决定审批。

分配出库需求（CAP-OUT-002）仅产生分配计划和缺口，不能代替确认预占（CAP-OUT-003）。
确认预占及现场操作仍由相应岗位通过原业务入口办理。回执链接按仓库与货主逐项显示，
跳转只使用当前会话已授权的筛选项，并重新从服务端读取，不从模型文字构造业务对象。

## D0033 多入口复审覆盖记录

以上 61/7/1/118 是 4cedd6d 当时的资格快照。现行逐项结论见
[运行时资格与动作边界](P0006-runtime-eligibility.md)。共 77 项查询、35 项需本人确认的
数字业务、2 项独立审批、73 项人工办理。业务契约 187 项不变。既有 B1 风险标记保留，
高风险混合接口按子动作筛选。代理须由原委托人确认数字计划，原网关不接受代理直接执行提案。

## D0034 策略分离

上段为 D0033 的 187 项截面。现行 222 项，88 查询、36 提案、2 独立审批、96 人工或服务专属（含越库、组合与增值作业）。详情见[运行时表](P0006-runtime-eligibility.md)。
