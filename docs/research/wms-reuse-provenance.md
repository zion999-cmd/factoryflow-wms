# 复用来源与许可证记录（Reuse Provenance）

> 状态：P0004-R00 / R00.1 交付物。**区分「已实际复制的代码」与「仅实现等价设计」**，
> 维护许可证与来源可追溯性。业务代码本轮零改动，本文件记录**设计与既有实现**的来源。

## 0. 判定口径

| 类别 | 定义 | 义务 |
|------|------|------|
| **COPIED** | 实际把对方源码（或其改写）落到本仓库 | 必须保留版权声明 + 许可证文本 + 逐处标注来源 |
| **ADAPTED_CODE** | 以对方实现为蓝本改写成本仓库风格（结构/命名/流程可辨认） | 同上，且标注"Derived from" |
| **EQUIVALENT_DESIGN** | 只借鉴业务语义与规则，代码独立编写 | 文档标注参考来源，代码无需许可证头（但不得宣称是原创思想） |
| **NOT_USED** | 评估后不采用 | 记录拒绝原因 |

## 1. 已实际落地的代码来源（COPIED / ADAPTED_CODE）

> 这些是 **P0003 之前已完成**的实现，本轮未改动。

| 本仓库模块 | 来源 | 类别 | 许可证 | 标注状态 |
|-----------|------|------|--------|----------|
| `backend/src/factoryflow/domain/posting.py` | Q7 `api/wms/services/ledger.py`（`post()` / `rebuild_balances()` / `with_for_update` 模式） | **ADAPTED_CODE** | MIT（Copyright 2026 Q7 Technology） | 文件 docstring 已写 "derived from Q7 Simple WMS (MIT, commit d0b1cbe)" ✅ |
| `backend/alembic/versions/0001_initial.py`（`block_change()` + `stock_ledger_append_only` 触发器） | Q7 `alembic/versions/0001_skeleton.py:347-366` | **COPIED**（SQL 触发器模式） | MIT | 迁移注释已说明 "append-only: a mistake is corrected by a new row" ✅ |
| `backend/src/factoryflow/domain/models.py`（`StockLedger` / `StockBalance` 结构） | Q7 `api/wms/models/stock.py` | **ADAPTED_CODE** | MIT | 字段语义一致；FactoryFlow 已简化为 3 属性键（待 P0004.1 扩为 7） |
| `backend/src/factoryflow/domain/posting.py`（`PostingCommand` 幂等） | Q7 无；源自 D0006（P0003.1 自研） | **EQUIVALENT_DESIGN** | 自有 | — |

**MIT 义务履约清单**：

- [x] 保留版权声明（`Derived from Q7 Simple WMS (MIT, commit d0b1cbe)`，见 `posting.py` docstring）
- [x] `docs/research/q7-reuse-manifest.md` 记录逐模块分类（P0003 交付）
- [x] 仓库根 `THIRD_PARTY_NOTICES.md` 已建立（P0004.1 交付）
- [ ] **待办（P0004.1）**：FactoryFlow 自身许可证仍未决定（D 决策待批），在此之前不添加产品 LICENSE

## 1.5 P0004.1 新增实现（2026-11-30）

| 本仓库模块 | 来源 | 类别 | 许可证 |
|-----------|------|------|--------|
| `backend/src/factoryflow/services/masterdata_service.py` | Q7 `models/structure.py`（结构词汇、`Zone.kind`、`Location.access/mixing/capacity`） | **ADAPTED_CODE** | MIT |
| `backend/src/factoryflow/services/hu_service.py` | Q7 `services/containers.py`（`CAN_HOLD`、`nest` 环检测、family move、`contents` 由流水推导、`sscc_check_digit`） | **ADAPTED_CODE** | MIT |
| `backend/src/factoryflow/services/reservation_service.py` | Q7 `services/reservations.py`（重建语义、FEFO→FIFO 排序、`with_for_update`） | **ADAPTED_CODE**（**否决** clamp 与全量清零） | MIT |
| `backend/src/factoryflow/services/inventory_service.py` | Q7 `stock.py` + InvenTree `unallocated_quantity` 计算属性思路 | **EQUIVALENT_DESIGN** | MIT / MIT |
| `backend/src/factoryflow/domain/masterdata.py` | Q7 `structure.py` / `product.py` 字段语义 | **ADAPTED_CODE** | MIT |
| `backend/src/factoryflow/domain/hu.py` | Q7 `documents.py:Container` | **ADAPTED_CODE** | MIT |
| `backend/src/factoryflow/domain/reservation.py` | 无直接来源（R00.2 F05 两层模型自研） | **EQUIVALENT_DESIGN** | — |
| `backend/src/factoryflow/capabilities/*` | 无来源（P0004.1 §六 自研） | **EQUIVALENT_DESIGN** | — |
| `backend/alembic/versions/0005_*.py` | 无来源 | **EQUIVALENT_DESIGN** | — |
| `tools/wms-ops/*.py` | 无来源 | **EQUIVALENT_DESIGN** | — |

所有 ADAPTED_CODE 文件均在模块 docstring 中写明 `Derived from Q7 Simple WMS
(MIT, commit d0b1cbe)`。集中声明见根目录 `THIRD_PARTY_NOTICES.md`。

## 1.6 P0004.2-A 收货与入库（A 包新增）

复用审查对象：**Q7 Simple WMS（MIT，commit `d0b1cbe`）的收货实现**，
按 P0004.2-A §3 要求逐点分析 `tasks.py` 的收货确认与 Documents/Receipt 模型。

| 本仓库模块 | 来源 | 类别 | 许可证 | 复用了什么 / 改变了什么 |
|-----------|------|------|--------|--------------------------|
| `domain/inbound.py` `Receipt` / `ReceiptLine` | Q7 `api/wms/models/documents.py:Receipt/ReceiptLine` | **ADAPTED_CODE** | MIT | 单据头字段组合（`owner`/`external_ref`/`kind`/`dock`/`carrier`/`arrived_at`/`closed_at`）、行上的 `expected_qty` + 累计 `received_qty`、生命周期词汇 `expected/arrived/receiving/complete/closed_short/cancelled`。**改变**：拆成"实到"与"入库"两个累计量（Q7 只有 `actual_qty`），新增 `ReceiptVariance`、`ReceiptHuAllocation`、`PutawayDemand`，身份走 `resolve_identity` 而非 `batch` 字符串列。 |
| `services/inbound_service.py:confirm_receipt_line` | Q7 `api/wms/services/tasks.py:_confirm_receive` | **ADAPTED_CODE** | MIT | 逐条保留 Q7 的现场规则：**必须给收货库位**、批次必须匹配行且批次管理物料必须扫批次、数量必须 > 0、混放检查（`check_mixing`）、超出自设容差需要主管权限、`line.actual_qty` 累计、达到需求量即 `done`、发事件 + 完成钩子。**改变**：① 超容差改为"生成 `ReceiptVariance` 等待**服务端核验的**审批凭证"，取代 Q7 的 `actor.supervisor` 布尔自证；② 入库按 `hu_allocations` 逐 HU 过账；③ 幂等由 `ReceiptConfirmation(command_ref)` + `PostingCommand` 双重保证；④ 事件改为 `audit_event` 表。 |
| `services/inbound_service.py:adjudicate_variance` | Q7 无对应（Q7 用 `reason="supervisor_override"` 标记流水） | **EQUIVALENT_DESIGN** | 自有 | 差异独立成记录（R00 §五.2 设计），接受超收必须持 `ApprovalGrant`（P0004.1.1 §四规则的复用）。 |
| `services/standard_seed.py` | Q7 `services/settings` 结构词汇 + `NON_PROMISABLE_ZONE_KINDS` | **EQUIVALENT_DESIGN** | MIT（词汇） | 库位物理类型与库区功能类型的区分，沿用 Q7/本仓库既有 `kind` 词汇。 |

**未复用 / 明确否决的部分**：

| Q7 机制 | 决定 | 原因 |
|---------|------|------|
| `receipt_tolerance_pct` 容忍阈值 | **未移植**（记为待办） | 需要按仓库配置 + 审批联动；A 包先用"超出需求余量即差异"的硬规则，避免引入未经验证的可配置阈值 |
| `actor.supervisor` 布尔权限 | **否决** | 调用方自证权限（P0004.1.1 §四）；改为服务端核验的 `ApprovalGrant` |
| `_confirm_receive` 只写一个 `movement_type="receipt"` 流水 | **变更** | 需要区分"需求内入库"与"授权接受的超收"（`receipt_over_accepted`），报文与决策可追溯 |
| Q7 的 `task` 驱动收货（收货即任务确认） | **不采用** | FactoryFlow 的 `WarehouseTask` 属 B 包；A 包只产生 `putaway_demand`，Core 不依赖执行方 |

**MIT 义务**：`domain/inbound.py` 与 `services/inbound_service.py` 的模块 docstring 均已写明
"Reuse (Q7 Simple WMS, MIT, commit d0b1cbe)" 及逐条改变点；本表为第二处记录。

## 1.7 P0004.2-B 上架与任务（B 包新增）

复用审查对象：**Q7 Simple WMS（MIT，`d0b1cbe`）的上架/任务确认实现**
（`api/wms/services/tasks.py:_confirm_putaway`、`models/documents.py:Task/TaskLine`）。

| 本仓库模块 | 来源 | 类别 | 许可证 | 复用了什么 / 改变了什么 |
|-----------|------|------|--------|--------------------------|
| `domain/task.py` | Q7 `Task`/`TaskLine`（`status`、`actual_qty`、`to_location_id`、`container_id`） | **ADAPTED_CODE** | MIT | 任务/行结构与"确认即累计"的思路。**改变**：`suggested_location_id` 与 `actual_to_location_id` 分成两列；`confirmed_at`/`posted_at` 明确分离；新增 `TaskExecution`/`TaskEvidence` 追加表。 |
| `services/task_service.py:confirm_task_line` | Q7 `_confirm_putaway`（目的地必填、容量检查、混放检查、`check_mixing`） | **ADAPTED_CODE** | MIT | 现场校验的规则集合。**改变**：确认**不写库存**（Q7 确认即过账）；放置校验在确认与过账各执行一次；身份一致性（HU↔identity）为新增规则。 |
| `services/task_service.py:post_task` | Q7 确认即过账 | **EQUIVALENT_DESIGN** | 自有 | 拆成独立过账步骤，复用本仓库 `post()` 与 `hu_service.move()`。 |
| `services/task_service.py:suggest_placement` | Q7 `storage.suggest_location`（同 SKU 合并优先、空位优先） | **EQUIVALENT_DESIGN** | MIT（思路） | 目的：空位优先 → pick_sequence → code；容量/混放/可分配过滤。未移植 Q7 的站点特定规则。 |

**明确否决**：Q7 的"任务确认即过账"（会破坏 `confirmed ≠ posted` 的审计分界）；
Q7 的 `actor.supervisor` 布尔自证（沿用 P0004.1.1 §四 的核验式授权）。

## 1.8 P0004.2-C 库内移动与在途（C 包新增）

复用审查对象：Q7 `api/wms/services/transfers.py`（跨仓调拨的真实在途桶）与
`reservations.py`（预占随库存移动）。

| 本仓库模块 | 来源 | 类别 | 许可证 | 复用了什么 / 改变了什么 |
|-----------|------|------|--------|--------------------------|
| `services/transfer_service.py` 跨仓桶 | Q7 `transfers.py`（into_transit / out_of_transit 两段过账） | **ADAPTED_CODE** | MIT | 用真实 `in_transit` 位置桶表达跨仓在途的思路与两段式过账。**改变**：桶按 `Zone.kind='in_transit'` 解析且必须存在；同一事务内不施加 `protected_free`（ADJ-4 明确禁止双计）。 |
| `services/transfer_service.py` 预占迁移 | Q7 `reservations.relocate` + 本仓库 `hu_service.relocate_reserved_with_stock` | **ADAPTED_CODE** | MIT | "预占随库存走"的实现：`ReservationAllocation.location_id` 改位置、两端 `stock_balance.reserved` 同步。 |
| `services/transfer_service.py` 在途保护 | 本仓库 §6.4 设计（Q7 无对应） | **EQUIVALENT_DESIGN** | 自有 | 仓库内位移不建桶、改用 `TaskTransit` 保护，避免短移产生大量空桶。 |
| 恢复动词（pause/resume/exception/takeover/compensate） | 本仓库 S-10/S-04e 设计 | **EQUIVALENT_DESIGN** | 自有 | 中断不影响库存事实；已过账只能补偿。 |

**明确否决**：Q7 的"调拨即过账进桶"用于**仓库内**短移（会产生滞留空桶）；
Q7 无"在途保护"概念，故其 `transfers.py` 不用于内部移动。

## 2. 仅实现等价设计（EQUIVALENT_DESIGN）

> **没有任何代码被复制**。以下均为 P0004 设计层的语义借鉴，实现须独立编写。

| 设计对象 | 参考来源 | 借鉴的具体内容 | 未借鉴的部分 |
|---------|----------|---------------|-------------|
| `InventoryIdentity`（7 属性） | Q7 `stock.py`（4 属性键）、InvenTree `stock/models.py`（状态在 item 上） | "键即身份" + "状态参与身份区分" | Q7 把状态放在 Batch；InvenTree 一物一行 |
| `ReservationGroup` + `ReservationAllocation` + `ReservationCommand` | Q7 `reservations.py` | 预占可从开放记录重建；FEFO→FIFO→路径排序；`with_for_update` | `max(0, …)` clamp 释放语义（**否决**，F01）；全量清零重建（**否决**，F06）；Q7 的"一行一预占"粒度（**否决**，F05 改两层以支持跨余额键分配） |
| `TaskTransit`（`quantity_source`） | Q7 `transfers.py`（在途桶） | "跨仓调拨需要真实在途位置" | 仓库内位移用保护而非桶（P0004 自定） |
| `StagingBinding` | Q7 `outbound.py`（`staging_location_id` + `stranded_at_staging` + 取消回架） | 暂存库存必须能追溯到出库单；取消时回架 | 显式行级绑定（Q7 靠 delivery 关联推导） |
| HU 内容由流水推导 | Q7 `containers.py:contents()` | `SUM(qty_change) HAVING <> 0`、`MIN(received_at)`、BFS descendants | `container_id` 字符串关联（改用 `hu_id` 外键） |
| `hu_relation`（拆分/合并/换装追溯） | 无（Q7 只有 `parent_id` 当前态） | — | 完全自研 |
| `Zone.promisable` | Q7 `promisable(zone_kind)` + `HELD_ZONE_KINDS` | 区域级不可分配名单 | 增加受控覆盖与 `in_transit` 禁改约束 |
| `StorageStack` / `Accessibility` | **无参考**（四候选均无） | — | 完全自研 |
| `UomConversion` | **无参考** | Q7 `decimals_allowed` 仅作输入 | 自研可逆换算链 |
| `StockHold` | 无（Q7 用区域替代） | — | 自研（轻量） |
| 质量状态 4 门槛 + `reason_code` | InvenTree `StockStatus` 8 值 | 状态细分词汇 | 不采用 8 值门槛（避免状态机爆炸） |
| 序列号条件唯一 + 建号锁 | InvenTree `StockConstraints` + `_lock_serial_numbers()` | 条件唯一、NULL 排除、锁后建号 | Django 特定实现（改用 SQLAlchemy `pg_advisory`/`FOR UPDATE`） |
| Owner 位置继承 | InvenTree `get_location_owner()` | 未指定 owner 时沿位置树向上取 | Owner 同时进身份键（取自 Q7 语义） |

## 3. 明确未使用（NOT_USED）

| 项目/模块 | 原因 |
|-----------|------|
| Q7 `apps/`（React/Vite/Scanner PWA 前端） | FactoryFlow 前端另起（非本阶段范围） |
| Q7 `services/printing.py`、`sso.py`、`totp.py` | 本阶段不涉及 |
| Q7 `api/wms/api/routes/*` | 路由层与 FactoryFlow 设计不同（仅实现 /health + 只读查询） |
| GreaterWMS 全部 | 计数器库存、无流水、无并发控制、前端 AGPL-3.0 |
| ModernWMS 全部 | 计数器库存、无有效测试、无并发版本字段 |
| InvenTree `plugin/`（Django 插件体系） | 技术栈不同；仅借鉴语义 |
| InvenTree `machine/`（Machine API） | 仅借鉴"设备集成框架"概念 |

## 4. 许可证兼容性结论

| 来源 | 许可证 | 与 FactoryFlow 的兼容性 | 义务 |
|------|--------|------------------------|------|
| Q7 Simple WMS | MIT | ✅ 兼容（含商业闭源使用） | 保留版权与许可声明 |
| InvenTree | MIT | ✅ 兼容 | 保留版权与许可声明（本轮无代码复制） |
| GreaterWMS | Apache-2.0（后端）+ **AGPL-3.0（前端）** | 后端兼容；**前端 AGPL 有传染风险** | 未使用，无需履约 |
| ModernWMS | Apache-2.0 | ✅ 兼容 | 未使用 |

> **注意**：FactoryFlow 自身许可证**仍未决定**。在上述决策作出前，
> 不得删除 Q7/InvenTree 的版权声明，也不得对外宣称 FactoryFlow 为某许可证。

## 5. 维护规则

1. P0004.1 起，**每次引入或改写第三方源码**必须更新本文件（新增行 + 标注类别 + 许可证）。
2. `docs-check` 校验本文件至少包含 COPIED / EQUIVALENT_DESIGN / NOT_USED 三类与许可证表（C17）。
3. 代码文件若含第三方改写，必须在文件头写明 `Derived from <项目> (<license>, commit <sha>)`。
4. 引入 AGPL 代码需单独决策（当前无）。


## 2. P0005.1 标准产品后端的复用判定（2026-12-04）

> 新增原则：每项功能先 DIRECT_REUSE → ADAPT → DESIGN_REUSE → BUILD；本节逐项记录依据。
> 未复制任何第三方业务代码，因此本节全部为 **DIRECT_REUSE（依赖）**、**EQUIVALENT_DESIGN** 或 **BUILD**。

| 交付项 | 判定 | 来源 / 依据 | 许可证 | 备注 |
|---|---|---|---|---|
| 密码哈希 | **DIRECT_REUSE（依赖）** | `argon2-cffi`（Argon2id，参考实现，RFC 9106） | MIT | 禁止自研密码学；D0012 已裁决 |
| 会话令牌 | **DIRECT_REUSE（依赖）** | `secrets.token_urlsafe`（CPython `secrets`，CSPRNG） | PSF | 仅存 SHA-256 摘要，不存明文 |
| Web 框架/路由/校验 | **DIRECT_REUSE（依赖）** | FastAPI + Pydantic v2（已在用） | MIT | 不引入第二套 API 框架；OpenAPI 由框架生成 |
| 关系建模/迁移 | **DIRECT_REUSE（依赖）** | SQLAlchemy 2 + Alembic（已在用） | MIT | 迁移 `0018` 仅增表 |
| RBAC 数据模型 | **EQUIVALENT_DESIGN** | 参考 InvenTree `users/models.py`（角色/权限）与 Q7 的 scope 概念；代码独立编写 | InvenTree MIT | 未复制代码；保留来源说明 |
| 会话/锁定/轮换 | **EQUIVALENT_DESIGN** | 参考业界通行做法（5 次/15 分钟、opaque token）；无具体源码复制 | — | 不引入通用认证服务器 |
| 审批工作流 | **EQUIVALENT_DESIGN + BUILD** | 状态集参考成熟审批语义（申请/批准/拒绝/撤销/过期/核销）；**同事务核销与业务事实绑定为 FactoryFlow 自建**（D0013） | — | 不引入 BPMN/工作流引擎（任务书明确不做） |
| 统一能力 API 信封与幂等 | **BUILD** | 无现成实现满足"能力契约即 API + 可信上下文 + 同事务核销"；`api_command` 为请求级证据，非第二账本 | — | D0010 已定架构 |
| 能力发现过滤 | **BUILD** | 依赖 FactoryFlow 准入集合与权限词汇（RP-01） | — | 无外部对应物 |

**待复核（下一检查点）**：45 项能力的 HTTP 证据矩阵拟复用既有各域测试夹具（`tests/` 共享 fixture），
不再另建测试框架；迁移升级验证拟复用 `tools/docs-check` 同级的本地脚本风格。

**拒绝项（NOT_USED）**：Keycloak/Authelia 等独立 IdP 服务（本阶段不引入独立服务）、
Celery/Dramatiq（无需异步工作队列）、通用 BPMN 引擎（任务书 §六.1 明确不做）。

## P0007 基础配置专项（复核记录）

| 能力 | 复用方式 | 依据 |
|---|---|---|
| 定义目录 | DESIGN_REUSE | 借用成熟 WMS「固定枚举 vs 可配置字典」二分（Dynamics 365 / Oracle WMS 文档中的系统定义与用户维护分类之分）；实现为两张小表 + 代码注册表，未引入字典框架或规则引擎。 |
| 主数据分页与选择 | DIRECT_REUSE | 复用现有 `invokeRead`、`ObjectPicker`、`DataScope.predicates`；把作用域注册扩展到 Warehouse/Zone/Owner/Product/Partner。 |
| 影响预览 | DESIGN_REUSE | 复用 Designer 「预览 + digest + 锁内重算」模式与 `resource_service.location_occupancy`；未新造容量算法。 |
| 初始化模板 | DESIGN_REUSE | 借用成熟 WMS 的仓库模板/功能区概念，收敛为「只建库区」的最小实现；物理结构仍由既有 Designer 产生。 |
| 角色与权限 | DIRECT_REUSE | 复用 `AppRole/AppRolePermission/AppPrincipalRole` 与既有授权上下文；新增版本与停用列，权限目录由注册表生成，未引入 IAM 组件。 |
| 业务伙伴 | BUILD | 现有模型只有 `supplier_ref/customer_ref` 文本，无伙伴实体；按设计新建最小 `partner/partner_role/partner_owner`，不引入 CRM/结算。 |
| 批量导入 | DIRECT_REUSE | 复用既有 Excel 解析与「预览—摘要—应用」纪律（Designer Excel、P0006.2），核心为行判定与整批回滚。 |

未引入新第三方依赖；未复制任何外部产品源码。

## P0007 单据与履约选型（2026-12-15）

- DIRECT_REUSE 采用本仓库 38c4416 的角色、作用域、事务审计、命令、Posting Core、设备校验及统一提交生命周期。
- ADAPT 扩展暂存绑定、预占切片与包装接口。Q7 d0b1cbe（MIT）的预占、容器思路已在本地适配，不额外复制第三方源码。
- DESIGN_REUSE 采用[官方对标](P0007-product-benchmark.md) §7 的角色审批、包装区核量、关箱和换装语义。商业产品文档仅用作业务参考，不引入软件、素材或协议 SDK。
- BUILD 限于本项目单据版本和七维库存身份所需的衔接。原操作令牌缺单据意见与分级流转语义，通用装载缺订单归属，无法直接复用两者替代。无新增外部依赖。

## P0007 脱托链与拣货证明（2026-12-21）

| 能力 | 复用方式 | 依据 |
|---|---|---|
| 脱托证明 | ADAPT | 复用既有 Posting Core 命令（`posting_command`/`stock_ledger.command_id`）与拣货任务行，仅在 `staging_binding` 记录产生它的拣货命令；未新建证明表、账本或审批路径。 |
| 撤装目标身份 | DIRECT_REUSE | 复用 `staging_pack_event.from_identity_id` 已记录的真实来源身份与 `change_staged` 既有校验；未增加第二套包装状态机。 |
| 退回容器守卫 | DIRECT_REUSE | 复用 `equipment_service.assert_hu_type_active`、`stack_service.assert_reachable`、`hu_service.assert_content_changeable`、`reservation_service` 冻结范围与 `scope_gate`；未自研可达性或冻结判定。 |
| 嵌套容器来源守卫 | DIRECT_REUSE | 复用 `hu_service.descendants`/`parent_hu_id` 既有嵌套事实；未新增嵌套规则。 |

未引入新第三方依赖，未复制任何外部源码。

## P0007 盘点与库存调整闭环（2026-12-21，P0007 §5.12）

| 能力 | 复用方式 | 依据 |
|---|---|---|
| 盘点实体与差异/调整链 | DIRECT_REUSE | 沿用既有 `CountPlan/CountScope/CountResult/CountVariance/CountAdjustment` 五表与 `CAP-CNT-001/002/003/008/009/010/011`；只在迁移 0065 增加范围/策略/分派字段与应盘项目 `count_item`。 |
| 冻结与释放 | DIRECT_REUSE | 复用 `StockHold`（`count_scope_id`）与 `reservation_service.create_hold/release_hold`；关闭/取消只释放本计划作用域冻结。 |
| 审批与过账 | DIRECT_REUSE | 复用 `ApprovalGrant`（high_risk，`variance_id` 绑定）与统一 `post()`；未新建审批或账本。 |
| 范围可见性与控件 | DIRECT_REUSE | 复用 `DataScope` 谓词、`authorize_count_*` 系列、`CAP-WEB-005` 查询与控制台 `ObjectPicker`（新增 `zone` 候选项）。 |
| 盘点任务分派/认领 | BUILD（不套用 WarehouseTask 行） | `TaskLine` 要求非空 `identity_id` 与 `qty>0`，无法表达空库位核实项，且任务行数量会经任务中心向盘点员暴露账面数量；分派/认领保存在盘点计划与审计事件（`count.task_assigned/claimed`）。 |

未引入新第三方依赖，未复制任何外部源码。

P0007 D0029 直接复用 D0027 服务身份、路由版本、事务发件箱和工单链，适配已有规范映射。
沿用项目[集成研究](../product/P0007-integration.md)的消息与业务身份分离。原路由唯一性无法跨源证明同一需求，
以 PostgreSQL 唯一约束及实施确认记录补足。未引入外部代码、运行库或新许可。

## 2026-12-27 P0006.4 / P0006.5

优先复用仓库的 HTTP、Capability、审批、命令、PostgreSQL、React 和 Ant Design。
独立 CLI 使用 Python 3.12 标准库（PSF）。MCP 用官方 [Python SDK](https://github.com/modelcontextprotocol/python-sdk)
1.30.0，安装包 METADATA 标明 MIT，可商业使用，独立可选依赖，保留许可，不复制源代码。
依据 [stdio](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
与[工具接口](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)适配。
参考 [Ollama 模型工具调用](https://docs.ollama.com/capabilities/tool-calling)，只使用已安装模型做本机验证，不发行模型。

## P0009 · 本机环境与角色配置（2026-12-29）

DIRECT_REUSE — 现有 Alembic 链、system_init、PostgreSQL 16、pytest、Playwright、角色模板、IAM 复核与审计。ADAPT — 测试守卫、运行入口和现有权限矩阵按新任务书补入实例核实、套件互斥与角色目录。未复制第三方源码，未增加运行依赖。

### P0009 定点整改（D0060）

企业原因复用本项目共享定义、版本、StrategyConfig 和网关回执。仓储策略复用企业流程、独立签核、ApprovalRequest 和 StrategyRun，适配预览及正式发布两动作。未移植第三方源码或新增依赖。
