# Standard WMS 产品验收体系（P0005-D1 / D2）

> 基线 `e38648e`；P0005.2 结案后能力基线 **53/75（70.7%）**。前置：P0005-A（能力基线 49/75，P0005.2 后 53/75）、P0005-B（AI `READY = 0`）、P0005-C（操作面）。
> **本文件定义的是"产品发行所需场景"，不是"已通过场景"。**
> 既有工程验收结果保持：目录口径 **15/19**、严格业务场景 **15/18**（S-13 为独立工程基线）。
> 状态取值：`PASS`（有真实 PG 证据）/ `PARTIAL`（有领域原语或部分证据）/ `GAP`（未实现）/ `DEP`（依赖未就绪能力）。

## 一、标准业务场景（PS-01～PS-15）

每行给出：前置条件 · 输入事实 · 操作步骤 · 预期状态 · 库存真值 · 禁止行为 · 异常恢复 · 现有证据 · 状态 · 依赖。

| ID | 场景 | 前置条件 | 输入 / 步骤 | 预期状态 | 库存真值 | 禁止行为 | 异常恢复 | 现有证据 | 状态 | 依赖 |
|----|------|----------|-------------|----------|----------|----------|----------|----------|------|------|
| PS-01 | 常规入库 + 部分收货 + 差异裁决 + 上架 | 仓库/货主/物料/库位就绪 | 建单→到货→分两次收货→（可选差异裁决）→上架 | 单据 `partially_received→received`；任务 `posted` | 收货库位 +N，上架后守恒；余额 = 流水 | 不经裁决把超收入库；直接写余额 | 命令重放幂等；失败整事务回滚 | S-01/S-02；`test_inbound_*`、`test_putaway_tasks` | **PASS** | 无 |
| PS-02 | 多 SKU 多批次 HU 混装 + 拒绝规则 | HU 存在、混装策略启用 | 装载 3 个身份→（单品托应拒绝第 2 个 SKU）→封箱→上架 | HU `sealed→stored` | 3 条独立身份余额，合计守恒 | 用单身份余额代表整托；无策略仍装载 | 装载失败留痕 | 多身份同托已验证（`test_acceptance_d`）；**混装策略未实现** | **PARTIAL** | HUType 与 `mixing_policy`（C-01） |
| PS-03 | HU 拆分 / 合并 / 换装 / 箱托关系 | HU 有内容、无冻结 | 拆分→移动→合并/换装 | 关系记录 `hu_relation` | 守恒身份转换；不出现负库存 | 拆出量与内容不符；跨库位拆分 | 占用中拒绝 | `test_domain_foundation`（S7）、`hu_service` | **PARTIAL** | 换装任务化（G-3a） |
| PS-04 | 随机仓双层堆叠 + 可达性 + 重排 | 堆叠模型配置 | 堆叠入库→取上层→重排 | 任务与堆叠状态同步 | 守恒移动 | 越过可达性直接取货；层数/承重超限入库 | 不可达时受控拒绝 | 仅"停用堆叠不可达"测试 | **GAP** | `CAP-RES-005/006/007`、`CAP-IE-004` |
| PS-05 | IBC / 桶 / 笼车等非标准载具 | 载具主数据 | 收货→上架→移库→发运（按载具约束） | 载具与 HU 绑定 | 守恒 | 用标准托规则套用非标载具 | 待定义 | 无 | **GAP** | `CAP-HU-005`、Carrier 主数据 |
| PS-06 | 标准补货 + 线边缓存 + 退料 | 水位/安全库存配置 | 触发补货→补货任务→退料 | 补货任务 `posted` | 移动守恒；水位达成 | 补货直接改余额；依赖 MES 才能补货 | 待定义 | 无（`CAP-IE-001` DESIGNED） | **GAP** | 补货策略（C-04，Core） |
| PS-07 | 出库分配→预占→拣货→暂存→发运 | 库存可用 | 建单→分配→预占→拣货→发运（可部分） | 单据 `shipped/closed`；绑定 `fulfilled` | BIN→STAGE 守恒；发运 −q 全仓 | 未预占直接拣货；从 BIN 直接发运 | 短拣/重复扫描幂等；部分发运保留余额 | S-05/S-06/S-18；`test_outbound` | **PASS** | 无 |
| PS-08 | 跨仓发出 / 在途 / 接收 / 回源 | 目标仓、在途库位 | 发出→在途→到达→（或回源） | 任务 `posted`；在途记录结案 | 源归零、桶中转、目标入库；两段各净额 0 | 在途期间不建桶；双计保护 | 中断保持保护；取消回源守恒 | `test_cross_lifecycle::test_af5_cross_warehouse_full_pallet_completes`（同仓目标位） | **PARTIAL** | 跨仓到达另一仓库（A-F7） |
| PS-09 | 盘点 + 审批 + 调整 + 补偿 | 库位可冻结 | 建计划→实盘→复核→审批→过账→关闭 | 计划 `closed`；差异 `closed` | 调整为不可变流水；冻结无遗留 | 未审批即调整；批量误释放冻结 | 失败回滚；已过账只能补偿 | S-08/S-19；`test_counting` | **PASS** | 生产审批平台（G-5）用于投产 |
| PS-10 | 客户退货 / 供应商退货 / 报废 / 质量转换 | 原发运/收货事实 | 退货→隔离→质检→放行或报废 | 退货单 `closed`；逆向单据 `posted` | 退货 +q 隔离；放行守恒；报废 −q | 直接改原发运；报废无授权 | 重复收货幂等；超额退货拒绝 | S-09/S-12/S-17；`test_returns` | **PASS** | 生产审批平台（G-5） |
| PS-11 | 人工执行 / 异常接管 / 部分完成 / 恢复 | 任务已分配 | 中断→异常→接管→恢复→确认→过账 | `exception→in_progress→confirmed→posted` | 中断不动库存；部分完成按实际过账 | 超时判完成；接管不留痕 | 接管链可复原；补偿不删历史 | `test_recovery`、`test_transfer_transit` | **PASS** | 接管升级策略（G-4） |
| PS-12 | Web/PDA 操作 + 扫码 + 标签 + 离线重放 | 会话与设备 | 登录→领任务→扫码→确认→（离线）重放 | 任务状态一致 | 扫码不写库存 | 界面直写余额；离线重复过账 | 结果未知先查询 | 无 UI 实现；能力层已就绪 | **GAP** | Web/PDA（C-07）、G-6、标签（C-08） |
| PS-13 | 权限隔离 / 多货主 / 审计 / 对账 | 多货主数据 | 跨货主访问应拒绝；对账逐键一致 | — | 逐键流水=余额 | 跨货主读库存；共享操作权限 | 拒绝并审计 | 领域层货主隔离有测试；**能力入口无作用域** | **PARTIAL** | G-6 可信身份与作用域 |
| PS-14 | 无 MES/SAP/RCS/AI 独立运行 | 标准部署 | 全流程人工执行 | — | 不依赖外部系统 | 把 Adapter 当库存事实来源 | — | 527 项测试与 15 场景均无外部系统 | **PASS** | 无 |
| PS-15 | 安装 / 配置 / 升级 / 备份 / 恢复 | 目标环境 | 迁移→配置→备份→恢复演练 | 迁移链 `0017` | 恢复后逐键一致 | 无备份直接升级；跳过迁移校验 | 迁移 downgrade 有阻断保护 | 迁移链与 `reconcile`/`acceptance` 工具 | **PARTIAL** | 安装包/备份恢复（C-11） |

**统计（按上表逐行结果，不手工累加）**：

| 状态 | 数量 | 场景 |
|---|---:|---|
| PASS | **6** | PS-01、PS-07、PS-09、PS-10、PS-11、PS-14 |
| PARTIAL | **5** | PS-02、PS-03、PS-08、PS-13、PS-15 |
| GAP | **4** | PS-04、PS-05、PS-06、PS-12 |
| DEP | **0** | — |

> 上一版摘要写成 PASS 7 / PARTIAL 5 / GAP 3，与逐行不符，已更正。
> 上述统计**不是** S-01～S-19 的替代口径，两套口径并存并分别报告。

### 1.1 证据层级与产品级边界（D-F02）

`PASS` 在上表中**仅表示"业务服务 + PostgreSQL 验收"这一层通过**，不代表产品级可用。
下表逐项给出层级与产品级状态，避免把未实现的产品条件读成 PASS。

| 场景 | 后端（服务+DB） | 人工/Web/PDA 端到端 | 生产级权限与审批 | 部署与发行 | 说明 |
|----|-----------------|----------------------|------------------|------------|------|
| 场景 01 | ✅ PASS（S-01/S-02 真值） | ❌ 无界面（PS-12） | ⚠️ 无行级作用域（G-6） | ❌ | 后端子场景成立；产品级不成立 |
| 场景 07 · 出库五步 | ✅ PASS（S-05/S-06/S-18） | ❌ 无界面 | ⚠️ G-6 | ❌ | 同上 |
| 场景 09 · 盘点审批调整 | ✅ PASS（S-08/S-19） | ❌ 无界面 | ⚠️ **审批平台缺失（G-5）**：现有测试用 `InMemoryApprovalRegistry`，**不能替代生产审批验收** | ❌ | 调整与冻结逻辑通过；审批链未验收 |
| 场景 10 · 逆向与质量 | ✅ PASS（S-09/S-12/S-17） | ❌ 无界面 | ⚠️ **G-5**：报废/供应商退货依赖 grant 核验，生产发行/核销未实现 | ❌ | 逆向业务逻辑通过；审批链未验收 |
| 场景 11 · 接管与恢复 | ✅ PASS（`test_recovery`、S-10） | ❌ 无界面 | ⚠️ G-6 | ❌ | 接管与补偿逻辑通过；无现场端 |
| 场景 14 · 无外部系统独立运行 | ✅ PASS（Core 不依赖 MES/SAP/RCS/AI） | ⚠️ **不适用**：人工端由 PS-12 承担，527 项后端测试**不证明**人工操作端已实现 | ✅ 不涉及 | ❌ | 仅证明 Core 独立性，不证明可交付人工方案 |

**结论**：6 项 `PASS` 全部限定在"后端业务服务与 PostgreSQL 验收"层；**没有任何一项达到产品级**
（Web/PDA 端到端、生产级审批、部署发行）。PS-09/PS-10 的测试**不能**替代生产审批平台验收。

## 二、八个产品级验收维度（严格分开，禁止互相替代）

| # | 维度 | 当前值 | 依据 | 距"可发行" |
|---|------|--------|------|-----------|
| 1 | Business Capability Coverage | `STANDARD` **74/75**（98.7%），1 PARTIAL（`CAP-IN-004`） | 能力矩阵 | 需补 14 项中的 Core 缺口 |
| 2 | Business Scenario Acceptance | 目录 **15/19**、严格业务 **15/18**（S-13 独立）；产品场景 **6 PASS / 5 PARTIAL / 4 GAP**（仅后端层） | 场景文档 + 测试 | 需 PS-04/05/06 与产品级条件 |
| 3 | Interaction Surface Readiness | **0**（无 Web/PDA 实现） | P0005-C 设计 | 需 C-07 + G-6 |
| 4 | Security & Approval Readiness | **0**（无生产审批平台；无行级作用域） | P0005-B/C、G-5/G-6 | 硬阻断 |
| 5 | Integration Readiness | RCS **Mock only**（HMAC 验签 NOT_IMPLEMENTED）；无 MES/SAP | `docs/status.md`、`tools/rcs-mock` | 需 Adapter 阶段 |
| 6 | AI Tool Eligibility & Readiness | **`READY = 0`**（45 项全部 NOT_READY） | `ai-capability-eligibility.md` | 需 G-6 + T-01～T-05 |
| 7 | Copilot Scenario Acceptance | **0/12** 运行通过（仅设计） | 本文件 §三 | 需 6 之后 |
| 8 | Deployment & Release Readiness | **未评估**（无安装包/备份恢复演练/发布流水线） | 本文件 PS-15 | 需发行工程 |

## 三、AI Copilot 产品验收（AI-S01～AI-S12）

> **继承 P0005-B：AI `READY = 0`。** 下表"设计判据"存在，但**运行状态一律 NOT_READY**，
> 不得把设计完成写成 Copilot 场景通过。

| ID | 场景 | 对应能力 / 工具 | 权限与作用域 | 人工作业 / 审批 | 验收判据 | 阻断条件 |
|----|------|----------------|--------------|------------------|----------|----------|
| AI-S01 | 实时库存查询（含货主范围） | `CAP-MD-001`/`CAP-INV-014` + T-05 | `stock.read` + 货主/仓库范围 | 无 | 只返回范围内行；越界被拒并审计 | **G-6**：`CAP-MD-001` 忽略 `owner_id` |
| AI-S02 | 单据异常解释 | `CAP-IN-005`/`CAP-OUT-009`/`CAP-PA-006` | `*.read` + 单据范围 | 无 | 解释引用真实单据字段与状态 | G-6 + 只读范围 |
| AI-S03 | 冻结/预占/质量/在途原因诊断 | `CAP-INV-014` + T-02 | `stock.read` | 无 | 能区分四类原因并给证据 | T-02（预占明细）未实现 |
| AI-S04 | 上架库位建议 | `CAP-PA-006` + 提案层 P-01 | `task.read` | 建议需人工确认后执行 | 建议不产生业务事实 | P-01 未实现 |
| AI-S05 | 堆叠重排建议 | 依赖 `CAP-RES-006` | — | 人工 | 建议可由确定性规则复算 | 可达性算法未实现（PS-04 GAP） |
| AI-S06 | 标准补货建议 | 依赖 `CAP-IE-001` | — | 人工 | 建议基于水位规则 | 补货策略未实现（C-04） |
| AI-S07 | 未授权操作拒绝 | `authorise()` | 权限集合 | 无 | 越权 100% 拒绝并审计 | G-6（无范围校验则只能拒权限） |
| AI-S08 | 经批准的受控操作 | `CAP-IN-011`/`CAP-CNT-009`/`CAP-RET-00x` | + `ApprovalGrant` 绑定 | 必须审批 | 无 grant 不可达；scope 不匹配拒绝 | G-5 生产审批平台 |
| AI-S09 | 幂等重试 / 结果未知恢复 | `command_ref` + digest（部分契约） | — | 无 | 重放不重复过账；未知先查询 | B6：非全部契约具备 |
| AI-S10 | 恶意内容与提示注入隔离 | 架构约束（内容≠指令） | — | 无 | 文档中的指令不触发执行 | 需实现期验证 |
| AI-S11 | 模型不可用时人工业务正常 | 人工路径独立 | — | 人工 | 移除 AI 后全流程可完成 | 无 |
| AI-S12 | 跨 MES/SAP/RCS 受控协作 | Adapter 契约 | Adapter 服务身份 | 人工 | Adapter 不改库存事实 | Adapter 未实现 |

## 四、口径声明

1. **产品发行就绪度 ≠ 能力覆盖率 ≠ 后端测试通过率**：三者分别报告（§二）。
2. 新增 PS/AI-S 编号**不改变** S-01～S-19 与 75 项 STANDARD 分母。
3. 状态为 `GAP`/`PARTIAL`/`NOT_READY` 的项**不得**在任何汇报中计为通过。

## P0005.3 仓储资源及物理存储 — 验收记录（REVIEWED / PASS / CLOSED）

| 场景 | 证据（真实业务入口 + HTTP） |
|---|---|
| A 标准货架：层级→容量→收货→上架推荐→确认过账→占用查询→拣货发运→容量释放 | `tests/test_p00053_business_paths.py::test_standard_shelf_receive_putaway_query_ship_releases_capacity` |
| B 双层堆叠：下层被阻挡 → 创建重排任务 → 确认 → 下层实际取货成功 | 同上 `test_stacked_pick_is_blocked_then_unblocked_by_a_removal_task` |
| C 非标准载具：IBC/桶的尺寸、重量、容器容积参与真实判定 | 同上 `test_non_standard_container_limits_apply_in_the_business_path` |
| D 动态库位：固定/随机模式与容量变化影响候选与剩余容量 | `tests/test_p00053_resources.py::test_dynamic_locations_update_candidates_and_occupancy` |
| E 异常与恢复：无合法位置、确认时容量被占、并发同占一位、计划变化、取消、失败回滚 | `tests/test_p00053_business_paths.py`、`tests/test_p00053_physical_limits.py`、`tests/test_p00053_final_fixes.py` |
| F 产品接口：数据范围、权限、审计与真实身份 | `test_resource_operations_over_http`、`test_stacking_and_accessibility_over_http`、`test_accessibility_requires_scope` |

## P0005.4 标准仓储策略与智能优化 — 验收记录（REVIEWED / PASS / CLOSED，APPROVED_SHA `c8f6dac`）

| 场景 | 证据 |
|---|---|
| A 空间与库位推荐进入上架流程 | `test_p00054_acceptance.py::test_a_scored_recommendation_drives_the_putaway_task`（真实收货→上架任务建议按评分；非法库位不得入选） |
| B ABC 参与策略 | `test_b_abc_class_changes_the_recommendation_not_the_stock`（真实发运历史 → A 类 → 选拣选位；库存不变） |
| C 补货/退料/重复触发/预占保护 | `test_c_replenishment_cancel_and_double_trigger`、`test_c_put_back_returns_only_free_stock` + `test_p00054_ops.py` 补货用例 |
| D 波次/分区/暂存汇合/独立发运 + 短拣取消 | `test_d_wave_release_pick_and_independent_shipment`、`test_d_short_pick_and_cancel_keep_the_truth` + `test_p00054_ops.py` 波次用例 |
| E 优化重排真实执行与重新评估 | `test_e_relocation_executes_and_analysis_improves`（计划→任务→过账→重新分析） |
| F 策略配置/运行记录/API 闭环 | `test_f_strategy_runs_are_recorded_and_config_gates_scoring`（版本化配置、停用后仍给合法候选、越权 403/404） |
| 复审 A–G 补充 | `tests/test_p00054_rework.py`：停用策略回退、冻结/隔离库存不补货、单位不累加、整托与拆零执行一致、跨库区独立分区任务、波次取消释放预占、容量变化拒绝、重复计划幂等、越权拒绝 |
| 第三轮执行正确性 | `test_break_bulk_really_moves_between_locations`（拆零真实跨库位：数量增减、新 HU 位置、过账数量、失败回滚）、`test_relocation_break_bulk_...`、`test_wave_zone_conversion_leaves_started_work_alone` |

保留限制（据实）：空间模型无二维/三维坐标；`SHUTTLE_REQUIRED` 受控拒绝；优化不声称全局最优与节省；
补货/重排执行经 API，无 PDA/Web 界面；AI Copilot 运行时未接入（AI Eligibility 与 READY 分离）。

### P0005.4 结案确认

- 批准 SHA `c8f6dacef2d5ed7f15f407d25e23628401744baf`，全量 CI：backend **1404 passed / 0 skipped**、
  contract 83、lint、docs-check C1–C26、capabilities；迁移 head `0038`；契约 63 / 63。
- 标准业务能力 **74 IMPLEMENTED / 1 PARTIAL / 0 DESIGNED = 98.7%**（75 分母不变；D 未复核）。
- 上述智能策略产品能力（空间、ABC、评分、补货、波次、优化）**单独记录验收状态，不计入 75 项分母**。
