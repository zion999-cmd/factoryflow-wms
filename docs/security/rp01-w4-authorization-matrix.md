# RP-01 W4 — 授权矩阵归档与安全准入门槛（W4-0）

> **状态**：W4-0 已实施；W4-1～W4-5 **未授权、未开始**。
> **基线**：`60c592b7417b41009d31d7b43dd498da2ee8a2ec`（W4 Inventory REVIEWED / PASS）。
> **归档范围**：本文件只归档本轮下发的裁决与源码事实。**Pi 不新增权限架构**；
> 凡指令未给出的要素，在表中标为「待裁决」，并在 §六 以 Design Blocker 形式报告。

## 一、五类检查的区分（本轮裁决要点）

| 类别 | 含义 | 现有实现 | 不等价于 |
|------|------|----------|----------|
| **Action Permission** | 主体能否执行某类动作（`stock.read` 等） | `CapabilityContract.permissions` + `authorise()` | 不证明对象属于该主体 |
| **Business Scope（warehouse / owner）** | 主体的仓库、货主授权集合 | `AuthorizationContext.warehouse_ids/owner_ids` | 不是「角色」；空集合即拒绝 |
| **Object 关联授权** | 具体对象及其引用对象是否在范围内 | `authorize_object(s)` / `authorize_task` / `authorize_transfer_order` / `authorize_putaway_demands` / `authorize_hu` | 不是 SQL 过滤 |
| **Query 过滤** | 数据库执行阶段就限定范围 | `DataScope.predicates` / `scoped_query` | 不是「先查全量再裁剪」 |
| **审批 Approval** | 谁批准了某件对象的特定动作 | `ApprovalGrant` + `approval_scope_fields` | **不证明调用者有权碰该对象** |
| **安全准入 Admission（本轮新增）** | 该能力是否已通过 W4 批次验收、可进入 Handler | `security.ADMITTED_CAPABILITIES` + `require_admission()` | **不是**授权判定；准入后仍必须执行上述全部检查 |

## 二、45 项逐项授权关系

图例：**准入** = 当前是否在 `ADMITTED_CAPABILITIES`（初始 = W3 已接线 13 项）；
**关联对象** 与 **阻断原因** 取自 `rp01-w4-capability-inventory.md` 的源码事实；
**批次** 一列指令未逐项指定，除 W4-0（准入闸门）外均标「待裁决」。

### 2.1 已接线 13 项（W3 复审 PASS，W4-0 准入门槛复核）

| Capability | 动作权限 | 范围维度 | 关联对象校验现状 | 准入 | 批次 |
|---|---|---|---|---|---|
| `CAP-MD-001` | `stock.read` | warehouse + owner（**双维必需**） | SQL 谓词（`stock_by_product(scope=)`） | ✅ | 已交付 |
| `CAP-INV-014` | `stock.read` | warehouse + owner | 对象级：`Location` + `InventoryIdentity` | ✅ | 已交付 |
| `CAP-HU-007` | `stock.read` | warehouse + owner | SQL 谓词（HU 查询内过滤） | ✅ | 已交付 |
| `CAP-IN-006` | `inbound.write` | warehouse + owner | 参数级：`warehouse_id` + `owner_id` | ✅ | 已交付 |
| `CAP-IN-007` | `inbound.receive` | warehouse + owner | 对象级：`InboundOrder` + dock `Location` | ✅ | 已交付 |
| `CAP-IN-008` | `inbound.receive` | warehouse + owner | 对象级：`ReceiptLine` + 逐 `HandlingUnit` | ✅ | 已交付 |
| `CAP-PA-004` | `task.write` | warehouse + owner | 对象级：`authorize_putaway_demands`（与候选集对齐） | ✅ | 已交付 |
| `CAP-PA-005` | `task.post` | warehouse + owner | 对象级：`authorize_task`（全行/HU） | ✅ | 已交付 |
| `CAP-MV-001` | `task.post` | warehouse + owner | 对象级：`authorize_task` | ✅ | 已交付 |
| `CAP-MV-003` | `task.write` | warehouse + owner | 对象级：`authorize_transfer_order` | ✅ | 已交付 |
| `CAP-OUT-001` | `outbound.write` | warehouse + owner | 参数级 | ✅ | 已交付 |
| `CAP-OUT-002` | `outbound.allocate` | warehouse + owner | 对象级：`OutboundOrder` | ✅ | 已交付 |
| `CAP-OUT-005` | `outbound.ship` | warehouse + owner | 对象级：`Shipment → OutboundOrder` | ✅ | 已交付 |

### 2.2 未接线 32 项（W4-0 起在可信路径一律拒绝）

| Capability | 权限 | 关联对象（源码事实） | 阻断原因（源码证据） | 准入 | 批次 |
|---|---|---|---|---|---|
| `CAP-CNT-001` | `count.write` | warehouse、`locations[]`、`stock_hold` | `create_count_plan` 签名无 scope；**授权前即写冻结** | ❌ | 待裁决 |
| `CAP-CNT-002` | `count.execute` | plan / location / identity | `record_count` 无归属校验 | ❌ | 待裁决 |
| `CAP-CNT-003` | `count.review` | variance → CountScope → identity | 未有货主推导 | ❌ | 待裁决 |
| `CAP-CNT-008` | `count.read` | plan 全量视图 | `plan_view` 无 SQL 过滤 | ❌ | 待裁决 |
| `CAP-CNT-009` | `count.approve`（HIGH_RISK） | `ApprovalGrant(variance_id)` | 有审批、**无对象授权** | ❌ | 待裁决 |
| `CAP-CNT-010` | `count.post` | `adjustment_id` → 库存过账 | handler 内**无任何授权调用** | ❌ | 待裁决 |
| `CAP-CNT-011` | `count.write` | plan | close/cancel 无授权，关闭释放冻结 | ❌ | 待裁决 |
| `CAP-IN-005` | `inbound.read` | receipt / order / warehouse | 三分支无过滤；`pending_putaway(warehouse_id)` 返回该仓**全部货主** | ❌ | 待裁决 |
| `CAP-IN-009` | `inbound.read` | receipt → variances | 无过滤 | ❌ | 待裁决 |
| `CAP-IN-010` | `inbound.decide` | variance | 仅按 id，无货主校验 | ❌ | 待裁决 |
| `CAP-IN-011` | `inbound.decide.over_receipt`（HIGH_RISK） | `ApprovalGrant(variance_id)` | 有审批、无对象授权 | ❌ | 待裁决 |
| `CAP-INV-015` | `stock.read`+`reconcile`（DRAFT） | 整仓余额/身份 | **整仓跨货主扫描** | ❌ | 待裁决 |
| `CAP-INV-016` | `stock.reconcile.apply`（HIGH_RISK） | `run_id/digest/mismatch_count` | 同上 + 写路径无货主范围 | ❌ | 待裁决 |
| `CAP-MD-008` | `masterdata.write`（DRAFT） | warehouse | 无仓库范围校验 | ❌ | 待裁决 |
| `CAP-MV-002` | `task.compensate`（HIGH_RISK） | 审批绑定**补偿事实摘要**（task_id/task_no/action/digest） | **W4-5 收口**：锁内构建实际补偿集合（多 Transit），逐行 identity/HU/双向库位/CONFIRMED Transit/原始流水/回填预占授权；未过账 PENDING 保护与 TransferLine 亦授权 | ✅ | PASS（`verify` 见 Handoff §W4-5） |
| `CAP-OUT-003` | `outbound.reserve` | order → 预占 | 无授权；写预占 | ❌ | 待裁决 |
| `CAP-OUT-004` | `task.execute`+`task.post` | task / line / 拣货过账 | 无授权；写过账 | ❌ | 待裁决 |
| `CAP-OUT-008` | `outbound.cancel` | order → 释放预占 | 无授权 | ❌ | 待裁决 |
| `CAP-OUT-009` | `outbound.read` | order 视图 | `order_view` 无过滤 | ❌ | 待裁决 |
| `CAP-PA-006` | `task.read` | task / warehouse | `open_tasks(warehouse_id)` 返回该仓**全部货主** | ❌ | 待裁决 |
| `CAP-RET-001` | `return.write` | warehouse / owner / shipment | 无校验 | ❌ | 待裁决 |
| `CAP-RET-002` | `return.supplier`（HIGH_RISK） | `document_id`、receipt、identity/location | 审批仅绑 document_id；**无货主校验** | ❌ | 待裁决 |
| `CAP-RET-003` | `return.receive` | return order / location | 无授权；写库存 | ❌ | 待裁决 |
| `CAP-RET-004` | `return.scrap`（HIGH_RISK） | `document_id`、identity/location | 同 RET-002；写库存 | ❌ | 待裁决 |
| `CAP-RET-005` | `return.quality` | identity / location | 无授权；身份转换写库存 | ❌ | 待裁决 |
| `CAP-RET-006` | `return.read` | return / reverse document 视图 | 无过滤 | ❌ | 待裁决 |
| `CAP-TASK-004` | `task.execute` | task → 接管/暂停/异常 | 无授权；接管即执行权转移 | ❌ | 待裁决 |
| `CAP-TASK-008` | `task.write` | task / assignee / device | 无授权 | ❌ | 待裁决 |
| `CAP-TASK-009` | `task.write` | task / demand 释放 | 无授权；释放需求/预占 | ❌ | 待裁决 |
| `CAP-TASK-010` | `task.execute` | task / line / to_location | 无授权；写在途 | ❌ | 待裁决 |
| `CAP-TASK-011` | `task.execute` | task → 开始位移 | 无授权；在途锁定库存 | ❌ | 待裁决 |
| `CAP-TASK-012` | `task.read` | task | 无授权（只读，跨货主可见） | ❌ | 待裁决 |

## 二之三、W4-1A 实施状态（六项只读，已接线，**准入待复审**）

| Capability | SQL 授权边界（实际实现） | 复合对象一致性 | 正常/拒绝测试 | 准入 |
|---|---|---|---|---|
| `CAP-IN-005` | 按分支：`Receipt` 对象授权；`InboundOrder` 对象授权；`PendingPutaway` 走 `PutawayDemand` 谓词（`warehouse_id ∈ scope` **且** `identity_id → InventoryIdentity.owner_id ∈ scope`） | 单一单据，无跨货主混合 | 正常 / 跨货主 / 跨仓 / SQL 过滤 | ❌ 待复审 |
| `CAP-IN-009` | `ReceiptVariance` 谓词：`receipt_id → Receipt(warehouse_id, owner_id)` 子查询 | — | 正常 / 跨货主 / SQL 过滤 | ❌ 待复审 |
| `CAP-OUT-009` | `OutboundOrder` 对象授权 + 逐 `OutboundAllocation`/`StagingBinding` 身份归属校验（`assert_related_owner`） | **越权关联即整单拒绝**，不裁剪 | 正常 / 跨货主 / 跨仓 / 越权关联拒绝 | ❌ 待复审 |
| `CAP-PA-006` | `authorize_task()`（task_id）；列表用 `WarehouseTask` 谓词：仓库 ∈ scope **且** 不存在 `TaskLine → identity.owner ∉ scope` | **混合货主任务对部分授权者完全不可见** | 正常 / 混合任务不可见 / 列表 SQL 过滤 / 缺 owner 范围拒绝 | ❌ 待复审 |
| `CAP-RET-006` | `ReturnOrder` 对象授权；`ReverseDocument` 逐行身份/库位 + 原收货单货主一致性 | 多货主逆向单据**整体拒绝** | 正常 / 跨货主 / 越权逆向行拒绝 | ❌ 待复审 |
| `CAP-TASK-012` | 先 `authorize_task()` 全对象校验，再 `diagnose_stalled()` | 诊断仅限该任务 | 正常（`concludes_arrival=False`）/ 跨货主拒绝 | ❌ 待复审 |

**准入规则**：本轮**未**修改 `ADMITTED_CAPABILITIES`；测试通过受控装配
（`factoryflow.testing.test_admission`，仅测试进程、生产禁用）验证，六项仍为未准入。

## 二之四、W4-1A.1 收口（本轮整改）

| 项 | 整改 | 证据 |
|---|---|---|
| **F01 无进程全局测试准入** | 删除 `security._TEST_ADMISSION`；`require_admission()` **只**读正式 `ADMITTED_CAPABILITIES`；`CapabilityClient.check_admission()` 为实例级调用点（生产实现固定）；测试改用 `factoryflow.testing.TestAdmissionClient` **实例级**覆盖，**不修改任何全局状态**；构造函数无 `admitted`/`skip_admission` 等绕过参数 | 两个测试客户端准入互不影响、同进程普通 client 仍拒两项、生产环境下测试装配 `RuntimeError`、13 项 allowlist 断言、构造参数无绕过项 |
| **F02 任务列表严格授权** | `WarehouseTask` 谓词改为 SQL `EXISTS`/`NOT EXISTS`：仓库 ∈ scope、至少一行、每行 identity 有效且货主 ∈ scope、来源/建议/实际库位都存在且在 scope、非空 HU 存在且货主与 identity 一致、仓库合法 | 无行/双货主/越权建议目标/越权实际目标/HU 异货主 → 不可见；合法多行 → 可见；SQL 文本断言含 `identity_id IS NULL` 与 `NOT (EXISTS` |
| **F03 逆向单据完整检查** | `CAP-RET-006` 的 ReverseDocument 分支：逐行 identity 货主、库位仓库（并与单据仓库一致）、`authorize_hu()`、有 `receipt_id` 时核对收货单仓库/货主及行归属；**无 receipt 也必须**全部行归属一致；空行或缺失对象 fail-closed | 他人收货单、行与收货单不一致、越权库位、跨货主 HU、跨仓 HU、混合货主、空行 → 拒绝；合法单据正常返回 |
| **F04 恢复 CAP-IN-005 返回契约** | `receipt_id → {"kind":"receipt","document":…}`；`inbound_order_id → {"kind":"inbound_order","document":…}`；`warehouse_id → {"kind":"pending_putaway","document":{"demands":[…]}}` | 三分支精确结构断言（`set(keys)` 级），授权与 SQL 过滤保留 |

**准入状态不变**：`ADMITTED_CAPABILITIES` 仍为 13 项，六项**未**准入。

## 二之五、W4-1A.2 一致性整改（R01 / R02）

| 项 | 缺陷（复审认定） | 实际整改 | 证据 |
|---|---|---|---|
| **R01** | 列表 SQL 只校验 HU 属于授权仓库集合，未校验 `HU.warehouse_id == WarehouseTask.warehouse_id`；同时持有 A、B 的主体可能列出 A 的任务却挂着 B 的 HU，而 `authorize_task()` 会拒绝 | 任务谓词中 HU 子查询增加 `HandlingUnit.warehouse_id == WarehouseTask.warehouse_id`（并与 identity 货主一致性、scope 内仓库并列） | 同时持有 A+B 的主体：任务挂 B 仓 HU → 列表**不可见**，`task_id` 单对象路径同样 `SCOPE_VIOLATION`（两路一致）；挂本仓 HU → 可见；谓词 SQL 文本含 `handling_unit.warehouse_id = warehouse_task.warehouse_id` |
| **R02** | 无 Receipt 时逐行校验货主在 scope 内，但未强制整张 ReverseDocument 单一货主；同时持有 X、Y 的主体可能看到混合货主单据 | `CAP-RET-006` 收集全部行的 identity 货主，`len(owners) != 1` → `SCOPE_VIOLATION`；有 Receipt 时还要求行货主集合等于收货单货主 | 同时持有 X+Y：混合货主单据 → 拒绝；单一货主两张行 → 正常返回；行货主与收货单不一致 → 拒绝 |

**说明**：R01 整改过程中发现原 HU 一致性比较使用隐式关联子查询，SQLAlchemy 把 `task_line`
加入子查询 FROM 列表导致谓词实际不相关（生成 `FROM inventory_identity, task_line`）；
已改为显式 `.correlate(...)`，并以"同时持有两仓"的用例证明列表与单对象路径判定一致。

**准入仍为 13 项**，六项未开放。

## 二之六、W4-1A-ADMIT 正式准入（本轮）

**批准依据**：W4-1A.2 经 ChatGPT 独立审核 **PASS**（基线 `4c73c32`）。本轮为**已批准的准入变更**，
不新增授权规则、不改契约权限、不放宽对象授权。

| 项 | 变更 |
|---|---|
| `ADMITTED_CAPABILITIES` | 13 → **19**：新增 `CAP-IN-005`、`CAP-IN-009`、`CAP-OUT-009`、`CAP-PA-006`、`CAP-RET-006`、`CAP-TASK-012` |
| 未准入 | 32 → **26** |

### 真实生产调用路径验证（普通 `CapabilityClient` + 真实验证 context，**非**测试装配）

| 验收 | 结果 |
|---|---|
| 合法主体/权限/范围 → 六项**全部**可调用（`CAP-IN-005` receipt、`CAP-IN-009` receipts、`CAP-OUT-009` order、`CAP-PA-006` task 与 list、`CAP-RET-006` return、`CAP-TASK-012` 诊断） | ✅ |
| 缺少动作权限 → `ContractError: missing permissions`（五项逐一验证） | ✅ |
| 跨货主/跨仓库 → 仍按 W4-1A 规则 `SCOPE_VIOLATION` 或 SQL 隔离 | ✅ |
| 任务列表与单对象授权一致（含混合货主、跨仓 HU） | ✅ |
| 逆向单据不得混合货主 | ✅ |
| 拒绝后业务事实不变（余额/流水/`on_hand`） | ✅ |
| 其余 **26 项**仍因未准入被拒绝（`CAP-INV-015`、`CAP-OUT-003` 代表） | ✅ |

## 二之七、W4-1B 13 项深度复核（本轮）

- 复核文档：`docs/security/rp01-w4-1b-13-capability-review.md`（10 项不变量、13 项逐项链路含代码行号）。
- 结论：F-01（`CAP-OUT-005`）复审判定为**阻断问题**，已由 **W4-1B.1** 修复：
  新增 `_prepare_shipment()` 整批前置校验（身份货主、分配归属、身份一致、预留组归属、HU 货主/仓库）
  并**先验证后过账**；O-01（`Product.owner_id` 无授权规则）仍为观察项。
- 证据：`backend/tests/test_w4_1b_capability_review.py` 16 项真实 PG 正反例
  （`include_nested` 不放大授权、双维不跨货主汇总、两货主持有仍拒绝错配 HU、多行任务第二行越权拒绝、
  拒绝后事实不变、审计不含他人 owner）。
- **准入名单保持 19 项**。

## 二之八、W4-2A 三项基础写能力接线（本轮，**未准入**）

| Capability | 实际归属链（数据库事实） | Handler 授权点 | 测试证据 |
|---|---|---|---|
| `CAP-MD-008` | `Warehouse.id`（Zone 为共享主数据，**不虚构 owner 维度**） | `_require_scope()` → `session.get(Warehouse)` → `assert_warehouse` | 合法创建 / 跨仓拒绝 / 空仓库范围拒绝 / 缺权限拒绝；拒绝后 `Zone` 计数不变 |
| `CAP-IN-010` | `ReceiptVariance → Receipt → InboundOrder`（并校验 `ReceiptVariance.receipt_line_id` 属于该 Receipt） | 状态取 `ReceiptVariance`，逐级解析真实 `warehouse_id`/`owner_id`；多货主授权仍按对象归属判定 | 合法裁决 / 跨货主拒绝 / 跨仓拒绝 / 关联错配拒绝 / 双货主仅动本单；差异状态与库存事实不变 |
| `CAP-RET-001` | `payload.warehouse_id/owner_id`；可选 `Shipment → OutboundOrder`（仓库+货主必须与新单一致）；`ShipmentLine` 必须属于该 Shipment 且商品与退货行一致 | 先 `assert_warehouse`+`assert_owner`，再对每条引用做对象校验，**全部早于** `create_return_order` | 合法关联退货 / 无 Shipment 合法退货 / 跨货主 Shipment / 跨仓 Shipment / 他单行 / 混合行；拒绝后 `ReturnOrder`/`ReturnLine` 计数不变 |

### W4-2A.1 收口（`CAP-RET-001` 关联完整性）

| 项 | 补充校验 | 反例证据 |
|---|---|---|
| **R01** Shipment 仓库一致性 | `shipment.warehouse_id == origin.warehouse_id == payload.warehouse_id`；任一不符即在创建前拒绝 | 双仓均授权、单据与退货单在 A、`Shipment.warehouse_id=B` → `SCOPE_VIOLATION`，`ReturnOrder`/`ReturnLine`/`StockLedger`/`on_hand` 不变；同仓 Shipment 仍可用 |
| **R02** ShipmentLine 身份链 | ① 属于所指定 Shipment ② `InventoryIdentity` 存在 ③ `identity.owner_id == origin.owner_id` ④ `identity.product_id == 退货行 product_id` ⑤ `StagingBinding` 必须属于**本单**的 `OutboundLine` ⑥ `ShipmentLine.identity_id == StagingBinding.identity_id` | 身份属他货主（双货主均授权）→ 拒绝；line 与 binding 身份不一致 → 拒绝；binding 属另一张出库单的行 → 拒绝；全部合法 → 正常创建；混合明细 → **整单不创建** |

- **准入**：由 **W4-2A-ADMIT** 正式准入（见 §二之九）；专项测试已切换为**普通
  `CapabilityClient` + `StaticTokenVerifier`** 的生产路径。
- 未改契约 Action Permission 或返回 Schema；未改 Posting Core / 库存状态机 / 迁移；
  未触碰其他 42 项能力。
- 证据：`backend/tests/test_w4_2a_write_authorization.py`（18 项，真实 PG，2 仓 × 2 货主 × 同 SKU）。

## 二之九、W4-2A-ADMIT 正式准入（本轮）

**批准依据**：W4-2A.1 经 ChatGPT 独立复审 **PASS**（基线 `c03c4a5`）。

| 项 | 变更 |
|---|---|
| `ADMITTED_CAPABILITIES` | 19 → **22**：新增 `CAP-MD-008`、`CAP-IN-010`、`CAP-RET-001` |
| 未准入 | 26 → **23** |

### 生产路径验收（普通 `CapabilityClient` + `StaticTokenVerifier`，**非**测试装配）

| 验收 | 结果 |
|---|---|
| 三项在合法权限/范围内成功调用并写入真实事实 | ✅ Zone 落库在授权仓库；variance → `rejected`；ReturnOrder 落库 |
| 缺原有动作权限 | ✅ 三项均 `missing permissions`，事实不变 |
| `CAP-MD-008` 跨仓 / 缺仓库范围 | ✅ `SCOPE_VIOLATION`，`Zone` 计数不变 |
| `CAP-IN-010` 跨货主 / 跨仓 / 方差-明细关联不一致 | ✅ 拒绝，方差仍 `open`，事实不变 |
| `CAP-IN-010` 拒绝差异无需额外 `ApprovalGrant` | ✅ 契约仍为 `WRITE`（非 HIGH_RISK） |
| `CAP-RET-001` 跨货主 / 跨仓 / 行属他单 | ✅ 拒绝，单据计数不变 |
| 退货单创建**不产生库存过账** | ✅ `StockLedger` 与 `on_hand` 不变 |
| 其余 **23 项**仍未准入 | ✅ `CAP-INV-015`/`CAP-OUT-003`/`CAP-CNT-001` 均被拒 |
| 原 19 项保持可用 | ✅ `CAP-MD-001` 正常返回 |

## 二之十、W4-2B 任务生命周期写能力接线（本轮，**未准入**）

四项统一复用已审核通过的 `authorize_task()`（不重写弱化版），授权全部早于 Service 副作用。

| Capability | 校验集合 | 额外校验 | 真实 PG 证据 |
|---|---|---|---|
| `CAP-TASK-008` assign | `authorize_task()`：仓库 + **全部** TaskLine 的 identity 货主 + 来源/建议/实际库位 + 行内 HU（与 identity 货主一致） | — | 合法分配；第二行他货主 → 拒绝且任务仍 `created`；HU 属他货主（双货主均授权）→ 拒绝 |
| `CAP-TASK-009` cancel | 同上 | `release_demand=True` 时逐行核对 `PutawayDemand`：存在、`identity_id == line.identity_id`、`warehouse_id == task.warehouse_id`（不释放非本任务资源） | 合法取消（任务与行 → `cancelled`）；第二行他货主 → 拒绝；挂他人需求的 claim → 拒绝且需求仍 `claimed` |
| `CAP-TASK-010` confirm | 同上 | `to_location_id` 单独校验：存在、属于授权仓库、**且在任务自身仓库内**（两次判定） | 合法确认（`posted=false`，`actual_to_location_id` 写入）；越权目标 → 拒绝；双仓均授权但目标在另一仓 → **仍拒绝**；`posted` 状态任务 → 仍按状态机 `TaskStateError` |
| `CAP-TASK-004` recover | 同上（`pause`/`resume`/`exception`/`takeover` 均先授权） | — | 合法 pause→resume；第二行他货主 → 拒绝；他人 transfer 任务 takeover → 拒绝 |

- 拒绝后 `WarehouseTask`/`TaskLine`/`TaskExecution`/`StockLedger`/`on_hand` **全部不变**（每项均有事实断言）。
- **准入**：四项**未加入** `ADMITTED_CAPABILITIES`（保持 **22 项**）；专项测试用
  `TestAdmissionClient`（实例隔离、生产禁用）。未改契约权限/响应 Schema、Posting Core、
  状态机、迁移；未实施 `CAP-TASK-011` 及其余写能力。
- 证据：`backend/tests/test_w4_2b_task_authorization.py`（15 项，真实 PG，2 仓 × 2 货主 × 同 SKU）。

## 二之十一、W4-2B.1 取消任务的 Demand 认领归属（本轮整改）

**缺陷（复审认定，已复现）**：`PutawayDemand` **没有认领列**（D-7：认领由
`TaskLine.putaway_demand_id` 表达）。原 `CAP-TASK-009` 仅校验 `identity_id` 与 `warehouse_id`，
**同仓、同货主、同 Identity 但被另一存活任务认领**的 Demand 会被错误释放：另一任务的 claim
被退回 `pending`，其后续上架可能被第三个任务抢走。

**当前认领归属的判定（用现有模型，不加字段/迁移）**

```text
current claimant(demand) = { task.id | ∃ TaskLine(task_id, putaway_demand_id = demand)
                             ∧ task.state ∈ ("created","assigned","in_progress","confirmed") }
```

实现：`services/task_service.py::demand_claiming_tasks()`；被两处复用——

| 位置 | 作用 |
|---|---|
| `capabilities/contracts.py::cancel_task` | `authorize_task()` 之后、`cancel_task` 之前，逐行核对 `claimants - {task.id} == ∅`，否则 `SCOPE_VIOLATION` |
| `services/task_service.py::cancel_task` | 释放点**纵深守卫**：同样判据，命中则 `TaskStateError`（不经 handler 的调用方也受保护） |

已取消/已关闭任务的旧行**不计入**认领，因此"取消后重新生成任务"不会被历史引用阻断。

### 证据（真实 PG，`tests/test_w4_2b_task_authorization.py` 新增 4 项）

| 测试 | 结果 |
|---|---|
| 同仓同货主同 Identity、Demand 被另一存活任务认领 | handler `SCOPE_VIOLATION`；**直接调 service 亦 `TaskStateError`**；Demand 仍 `claimed`，事实不变 |
| 合法任务取消 | 自身 Demand 退回 `pending` |
| 取消后重新生成任务 | 历史行不阻断；新任务正常认领，再次取消仍正常释放 |
| 拒绝后 | `WarehouseTask`/`TaskLine`/`TaskExecution`/`StockLedger`/`on_hand` 与 `demand_claiming_tasks()` 集合全部不变 |

## 二之十二、W4-2B.2 F01/F02 收口（本轮）

| 项 | 修复 | 证据 |
|---|---|---|
| **F01.1 认领状态集合** | 删除手写 `LIVE_TASK_STATES` 字面量，改为 **复用领域 `TASK_OPEN`**（`created/assigned/in_progress/paused/exception/confirmed/partially_posted`）。**暂停、异常、部分过账任务不再隐式失去认领**；`cancelled`/`closed`/`abandoned`/`posted` 仍属历史 | pause/exception/partially_posted 三种认领者各一例：他人取消被拒、Demand 仍 `claimed` |
| **F01.2 守卫前移** | 新增 `_assert_own_demand_claims()`，在 `cancel_task` **任何**状态/行/`TaskExecution`/Demand 修改之前对**全部行**校验；释放点保留廉价复核 | 直接调 Service 被拒后**未 rollback** 即断言任务/行/执行记录/Demand/库存全不变；多行任务最后一行冲突时前置行也未产生取消副作用 |
| **F01.3 重复取消幂等** | 旧任务（已 `cancelled`）重复取消保持既有幂等返回，**不释放新任务认领** | 新任务认领后重复取消旧任务：事实不变、新任务仍 `created`、Demand 仍 `claimed` |
| **F02 任务编号冲突** | 新增 `_next_task_no()`：保留 `<prefix>-<receipt_no>-<n>` 形式与收货单可追溯性，占用则 `n` 递增；**不删历史任务、不动唯一约束、不加字段/迁移** | 同收货单连续三次生成 → `-1/-2/-3`；正式能力路径 generate → cancel → regenerate → cancel 全通，旧任务编号与 `cancelled` 状态保留 |

## 二之十三、W4-2B.3 F01.3 与 F02 并发收口（本轮）

| 项 | 修复 | 证据 |
|---|---|---|
| **F01.3 幂等路径** | `cancel_task` handler：**始终**先 `authorize_task()`；若 `task.state == "cancelled"`，在授权通过后**直接**走 Service 的既有幂等返回，**不再**校验历史 Demand 的当前认领 | 新任务认领后经 `client.invoke("CAP-TASK-009")` 重复取消旧任务 → 返回 `cancelled`、`TaskExecution` 计数不变、新任务未取消、Demand 仍 `claimed` |
| **F01.3 授权不可绕过** | 越权 caller（owner 不在范围）→ `SCOPE_VIOLATION`；缺权限 → `ContractError`；两者都进不到幂等分支 | 两项断言 |
| **F01.3 `release_demand=false`** | 认领校验仅在 `release_demand=True` 时执行（Service 与 Handler 同判据）→ 不释放即不受他任务认领阻断 | `release_demand=false` 取消成功，他任务 Demand 仍 `claimed` |
| **F02 并发串行化** | `create_putaway_tasks` 在**候选查询之前**取 `acquire_scope_lock(warehouse_id)`（**EXCLUSIVE** `pg_advisory_xact_lock`，`RESERVATION_LOCK_NS`），锁覆盖「读 pending Demand → 认领 → 分配任务编号」；并在候选行上加 `FOR UPDATE` 行锁 | 两独立连接 + 屏障并发：同一 Demand 只有一个认领者；同仓两收货单并发生成编号不冲突、无唯一约束异常、无孤立任务 |

**锁与事务边界（据实）**

- 类型：`pg_advisory_xact_lock(ns=0x5253, key=warehouse_id)`（事务级，**独占**），既有机制
  `locks.acquire_scope_lock`；同一 namespace 下全局仅有 **这一把** 键（按仓库），
  加锁点之后不再申请第二把 → 无反向加锁顺序，无死锁环。
- 位置：`services/task_service.py::create_putaway_tasks`，位于 `session.get(Warehouse)` 之后、
  `select(PutawayDemand …)` **之前**。
- 边界：与调用方同一事务；锁在提交/回滚时自动释放。`acquire_write_lock` 是**共享**锁，
  不能阻止并行写入，因此这里改用它无法解决的问题所对应的独占锁 —— 未引入全局锁，
  也未改编号系统。
## 二之十四、W4-2B.4 授权集合 = 认领集合（本轮）

**问题**：`CAP-PA-004` 的 handler 在 Service 取独占锁**之前**执行 `authorize_putaway_demands()`。
等待锁期间，候选集合可能**变大**（他事务把 B 货主的 Demand 退回 `pending`，或新增 B 的 pending
Demand），于是"已授权集合"可能小于"实际认领集合"。

**修复（锁内对实际候选集合授权）**

| 位置 | 变更 |
|---|---|
| `security/authorization.py::authorize_putaway_demand_rows()` | 新增：对**显式给定的 demand 行**套用**同一套**规则（identity 货主、demand 仓库、库位仓库、HU 一致性），不新增第二套授权 |
| `services/task_service.py::create_putaway_tasks(..., scope=None)` | 在**独占锁已持有**且**候选集合已确定**之后、任何业务修改之前，若 `scope` 非空则对该集合逐条授权；任一越权 → `ScopeViolation`，**整批拒绝**（保留全批次语义） |
| `capabilities/contracts.py::create_putaway_task` | 将 `_require_scope()` 传入 Service（handler 的原校验保留为快速失败，不再是唯一依据） |

- `None` 与 `[]` 语义保持不变（`None` = 该仓全部 pending；`[]` = 空集合，`return []`）。
- 复用既有授权逻辑与既有锁；Service 事务边界未变（无内部 `commit()`）。
- 未把 handler 校验"搬到锁后"了事——`authorize_putaway_demand_rows()` 依据的是**锁内确定的实际候选行**，
  因此等待锁期间新增/退回 `pending` 的对象同样会被校验。

### 并发/交错验收（真实 PG，`tests/test_w4_2b3_concurrent_claims.py` 6 项）

| 场景 | 结果 |
|---|---|
| **A** 同仓 A/B 货主、调用者仅授权 A，B 的 Demand 在授权快照之后退回 `pending` | 锁内重新授权 → `ScopeViolation`；B 的 Demand 仍 `pending`、A 的也未被认领；**未创建任何任务**（任务数不变） |
| **A'** 经正式能力路径（`client.invoke("CAP-PA-004")`）在 B 的 Demand 已 `pending` 时调用 | 拒绝；两货主 Demand 均未被认领 |
| **B** 同一收货单两个 pending Demand，两独立连接 + 屏障、分别指定不同 `demand_ids` 并发生成 | **两事务均成功**；编号不同且均含同一收货单号；每个 Demand **仅一个**认领者；无唯一约束异常；无孤立任务；线程全部结束 |
| 同一 Demand 竞争（既有） | 仅一个事务创建任务，另一空结果，Demand 仅一条 TaskLine 引用 |
| 顺序 generate→cancel→regenerate（既有） | 仍通过 |

## 二之十五、W4-2B-ADMIT 正式准入（本轮）

**批准依据**：W4-2B 核心实现通过独立源码审查（基线 `45deaec`）。

| 项 | 变更 |
|---|---|
| `ADMITTED_CAPABILITIES` | 22 → **26**：新增 `CAP-TASK-008`、`CAP-TASK-010`、`CAP-TASK-009`、`CAP-TASK-004` |
| 未准入 | 23 → **19** |

### 2.1 授权规则统一

`authorize_putaway_demands()` 保留仓库范围检查与候选查询（`warehouse_id` + `state='pending'` +
可选 `demand_ids`），逐行授权**统一委托**给 `authorize_putaway_demand_rows()`。
授权规则、异常语义（`ScopeViolation`）、候选集合语义、`None`/`[]` 区别均未改变。

### 2.2 真实 Capability 交错验证

新增确定性测试 `test_capability_path_reauthorises_after_the_first_check`：
`CAP-PA-004` → handler 初步授权通过 → **测试专用钩子**在此时以独立事务提交释放 B 货主 Demand →
Service 取锁、读取候选并重新授权 → **整批拒绝**（`ScopeViolation`）。
验证：A、B 的 Demand 均保持 `pending`；任务数不变（仅被取消的原任务）；无新任务/任务行/执行记录；
无库存流水变动。钩子只替换测试进程内的模块属性，**未修改任何生产接口**。

### 准入后验收（普通生产 `CapabilityClient`）

四项专项测试（`tests/test_w4_2b_task_authorization.py`，19 项）已切换为普通 client：

| 验收 | 结果 |
|---|---|
| 合法分配 / 确认 / 取消 / 恢复 | ✅ 且状态机与过账语义不变（确认仍 `posted=false`） |
| 缺动作权限 | ✅ `missing permissions` |
| 跨仓（目标库位）、跨货主、混合货主任务 | ✅ 拒绝 |
| 取消认领保护（paused/exception/partially_posted 认领者） | ✅ 拒绝，Demand 仍 `claimed` |
| 取消幂等（已取消任务重复取消） | ✅ 返回 `cancelled`，不释放新认领，执行记录不增 |
| `release_demand=false` | ✅ 不被他人认领误阻断 |
| 拒绝后事实不变 | ✅ 任务/行/执行/余额/流水/认领集合全部不变 |
| 重新生成与并发编号 | ✅ F02 专项保留 |
| registry 权限一致性 | ✅ 四项权限与契约一致 |

## 二之十六、W4-3 出库与移动执行接线（本轮，**未准入**）

| Capability | 授权集合（真实对象链） | 早于何副作用 | 证据 |
|---|---|---|---|
| `CAP-OUT-003` 预占 | `OutboundOrder` 授权 **+ 每个 `OutboundAllocation` 的 `InventoryIdentity`（货主 == 订单货主且 ∈ scope）与 `Location`（== 订单仓库）** | 早于 `create_reservation` / `ReservationGroup` 写入 | 合法预占；他人订单、跨仓订单、**订单内分配指向他货主库存**（双货主均授权）→ 拒绝且 `ReservationGroup`/`ReservationAllocation` 计数不变；缺权限拒绝 |
| `CAP-OUT-004` 拣货 | `authorize_task()`（全部行/身份/HU/来源与目标库位） | 早于行确认、预占变化与 `post()` | 合法确认+过账；他人任务、**第二行他货主**→ 拒绝且 `StockLedger`/余额不变 |
| `CAP-OUT-008` 取消 | `OutboundOrder` 授权 **+ 每个 `StagingBinding` 的身份（货主 == 订单货主）、staging 库位（== 订单仓库）、与 `allocation.identity_id` 一致** | 早于 `pick_reverse` 过账与预占释放 | 合法取消；他人订单、**绑定指向他货主库存**（双货主均授权）→ 拒绝且流水/余额不变 |
| `CAP-TASK-011` 开始位移 | `authorize_task()` | 早于 `TaskTransit` 创建、执行记录与状态变更 | 合法开始（任务 → `in_progress`）；他人任务、**混合货主任务**、缺 owner scope → 拒绝且 `TaskTransit` 计数不变 |

- **准入**：四项**未加入** `ADMITTED_CAPABILITIES`（保持 **26 项**）；专项测试用实例隔离的
  `TestAdmissionClient`（生产禁用）。
- 未改 Posting Core、权限契约、响应 Schema、状态机、迁移；未实施盘点/逆向/HIGH_RISK/整仓重建。
- 证据：`backend/tests/test_w4_3_outbound_movement.py`（16 项，真实 PG，2 仓 × 2 货主 × 同 SKU）。

### 前序测试收尾（W4-2B 项下，不重开准入）

`test_capability_path_reauthorises_after_the_first_check` 已修正：删除无效的
`StockLedger count >= 0` 断言；钩子在**独立事务释放 B 货主 Demand 之后、返回 Handler 之前**记录
`TaskLine` / `TaskExecution` / `StockLedger` / `on_hand` 快照；拒绝后逐项比较，从而把
**独立事务的合法取消**与被拒绝调用的副作用区分开（前者计入快照，后者必须为零差异）。

## 二之十七、W4-3.1 资源归属与集合一致性（本轮，**未准入**）

### 共用授权函数（F03）

新增 `security/authorization.py::authorize_outbound_resources(session, scope, *, order_id)`，
**由 `CAP-OUT-003`/`CAP-OUT-004`/`CAP-OUT-008` 共用**，避免三个 handler 各自维护不同规则。

它校验并返回的链条：

```text
OutboundOrder → OutboundLine → OutboundAllocation → ReservationGroup → ReservationAllocation
                                        ↘ StagingBinding（binding.line 属于本单、binding.identity == allocation.identity）
```

逐项判定依据：`allocation.identity.owner_id == order.owner_id` 且 ∈ scope；`allocation.location.warehouse_id ==
order.warehouse_id`；`group.source_type == "outbound_allocation"` **且** `group.source_id == allocation.id`
（证明该认领**就是**这条分配的认领，而非"同仓/同货主/同身份"的相似认领）；
每个 `ReservationAllocation.identity_id == allocation.identity_id` 且其库位在本单仓库。

`authorize_task_outbound_resources()` 另用于拣货：逐 TaskLine 解析 `outbound_allocation_id` → allocation →
outbound line，要求行与 allocation 的 identity/来源库位一致，并断言**任务只跨一个订单**，最后调用上面的函数。

### 覆盖的两条取消路径（F01）

| 路径 | 受检对象 |
|---|---|
| 已拣货：反向过账 + 预占释放 | order / line / allocation / **binding（含 allocation 归属与 identity 一致）** / group / reservation slice / 身份 / staging 与**退回库位** |
| 未拣货：分配预占释放 | order / line / allocation / **group 的 `source_type`+`source_id` 归属** |

### 证据（真实 PG，`tests/test_w4_3_outbound_movement.py` 25 项，本轮 +9）

| 用例 | 断言方式 |
|---|---|
| 未拣货订单的 allocation 指向**其他订单的 ReservationGroup** | `ScopeViolation`；受害订单字段级快照（order/line/allocation/binding/group/slice/按 `location_id+identity_id` 的 `StockBalance`/`StockLedger`）**完全不变** |
| `StagingBinding` 指向其他订单 allocation | 同上 |
| 反向过账退回库位越权（另一仓） | 同上，且无反向过账 |
| 拣货任务行跨**两个订单** | `ScopeViolation`（"several outbound orders"），受害订单快照不变、任务未过账 |
| 拣货任务行的 allocation 指向他单 group | 快照不变 |
| 同仓同货主同 Identity 的两个订单 | 上述用例即此构造（两单共享仓库/货主/身份），互不释放 |
| 合法：预占、拣货过账、已预占取消、已拣货取消、重复取消 | 全部通过 |
| 候选资源在授权后变化（分配改为他货主身份，双货主均授权） | 拒绝且订单快照不变 |
| 合法开始位移 | `TaskTransit` 与 TaskLine 的 identity/来源/目标/数量**逐字段**一致，`quantity_source ∈ {FREE,RESERVED,IN_TRANSIT}`，保护数量合计 == 行数量，来源可用量 < on_hand |

**拒绝断言口径**：比较字段值（状态与数量），不只比较行数或全局总量。

## 二之十八、W4-3.2 事务内授权（本轮，**未准入**）

### 加锁位置与授权位置（实际源码）

| Service | 加锁（既有机制，未新增） | 授权位置 | 授权对象 = 修改对象 |
|---|---|---|---|
| `reserve_order(scope=)` | `acquire_scope_lock(order.warehouse_id)` | ① 锁前早退路径（`if not pending`）之前；② **锁内**以 `with_for_update()+populate_existing` 重新读取分配、`expire_all()` 后再次授权 | 授权的是将被 pin 的 `OutboundAllocation` 及其 group/slice |
| `confirm_pick_line(scope=)` | `acquire_scope_lock(task.warehouse_id)` | 状态机前置检查之后、任何写入之前，`expire_all()` 后授权 | 该任务全部行引用的 allocation/order 资源 |
| `post_pick_task(scope=)` | `acquire_scope_lock(task.warehouse_id)` | **锁内**、`post()` 与预占履行之前 | 实际过账的行与绑定 |
| `cancel_outbound_order(scope=)` | `acquire_scope_lock(order.warehouse_id)` | **锁内**、反向过账与释放之前 | 将被释放的 binding/allocation/group/slice |

Handler 不再自带重复查询，改为把 `_require_scope()` 传入 Service（Service 侧为权威判定）。

### F02 任务原始业务来源

`authorize_task_outbound_resources()` 现在要求：`task.source_type == "outbound_order"`、
`task.source_id` 可解析且指向**存在**的 `OutboundOrder`、订单仓库 == 任务仓库、**每一行**的
allocation 属于该订单、行与 allocation 的 identity 与来源库位一致。「所有 allocation 恰好同属一单」
不再是充分条件。

### F01 关联收尾

`authorize_outbound_resources()` 增加：allocation 的 `hu_id` 经 `authorize_hu()`（货主与仓库）、
`binding.outbound_line_id == allocation.order_line_id`、binding 的 `hu_id` 经 `authorize_hu()`。
既有的 `ReservationGroup` 业务来源校验未改动。

### 证据（真实 PG，`test_w4_3_outbound_movement.py` 27 项）

| 用例 | 结果 |
|---|---|
| 同仓/同货主/同 Identity/同库位两单，任务唯一 allocation 换成他单的 | 确认与过账**两个分支均拒绝**（"another order"），A/B 两单字段级快照不变 |
| 任务 `source_id` 指向不存在的订单 | 拒绝，订单快照不变 |
| allocation 的 HU 属他货主（双货主均授权） | 拒绝 |
| binding 的 HU 属另一仓库 | 拒绝 |
| 既有 22 项（合法预占/拣货/取消/幂等/隔离/TASK-011 在途保护） | 全部通过 |

### W4-3.3 收口：交错验证已补齐

W4-3.2 登记的交错验证缺口已关闭。方法：`monkeypatch` 拦截 `outbound_service.acquire_scope_lock`
（模块属性，真实调用点）→ 记录抵达 → 用**独立 Session B** 修改资源或状态并 `commit` → 调用真实锁 →
同一次 Capability 调用继续。每个用例断言钩子**实际触发**（`reached >= 1`、`mutated == 1`）。

| 用例 | 交错内容 | 结果 |
|---|---|---|
| OUT-003 | 等待锁期间 allocation 被挂上**他单的 ReservationGroup** | 锁内刷新+授权 → `ScopeViolation`；B 的提交可见，被拒调用未写入 |
| OUT-004 | 等待锁期间任务行 `outbound_allocation_id` 改为**他单 allocation** | 拒绝；受害订单字段快照不变、任务未 `posted` |
| OUT-008 | 等待锁期间订单被置为 `shipped`（不可取消） | 锁内重新判断状态 → `OutboundError: not an undo`；状态保留 B 的 `shipped` |

**R01（返回路径授权）**：`cancel_outbound_order` 的已取消幂等返回**之前**先授权；未授权主体重复取消
已取消订单 → `ScopeViolation`；合法重复取消仍返回 `cancelled` 且无副作用（Schema 未变）。

**R02（锁内确定执行条件）**：四个 Service 均在锁内重新读取并重判——`reserve_order` 重算 pending 与早退、
`confirm_pick_line` 重验任务/行状态与存在性、`post_pick_task` 重建 `actionable` 集合、
`cancel_outbound_order` 重判 `cancelled`/`shipped`。拣货路径在锁内复用 `authorize_task()` +
出库资源关联授权；并补充 `TaskLine.hu_id == allocation.hu_id` 一致性检查。

## 二之十九、W4-3-ADMIT 正式准入（本轮）

**批准依据**：W4-3.3 收口通过（基线 `87b6dd4`）。

| 项 | 变更 |
|---|---|
| `ADMITTED_CAPABILITIES` | 26 → **30**：新增 `CAP-OUT-003`、`CAP-OUT-004`、`CAP-OUT-008`、`CAP-TASK-011` |
| 未准入 | 15 |

### A. 拣货锁内完整任务授权

`confirm_pick_line` 与 `post_pick_task` 在**锁内刷新**后同时执行
`authorize_task()`（全部行/身份/HU/来源与两个目标库位）**和** `authorize_task_outbound_resources()`
（出库资源链）。未新增授权规则，只是把既有整任务授权补回到锁内路径。

交错反例：等待锁期间把**实际/建议目标库位**替换为越权库位 → 拒绝，无过账、任务未 `posted`。

### B. 取消锁内业务条件

`cancel_outbound_order` 刷新订单后**先授权**，再：已取消 → 保持原有幂等响应结构；`shipped`/`closed` → 拒绝；
否则**重新执行 `shipped_qty > 0` 检查**（不以订单状态替代），部分发货后禁止取消的既有规则保持。

交错反例：等待期间把某行 `shipped_qty` 置为 1（订单状态仍非 `shipped`）→ 拒绝（"shipped quantity"），
订单未被取消。

### C. 测试证据收尾

OUT-003 交错用例中无效的 `ReservationGroup count >= 1` 断言已替换为**事务 B 提交后的字段级快照比较**
（`_detail_in`：订单/行/分配/绑定/组/切片/按 `location_id+identity_id` 的余额/流水）；复用既有
`_lock_hook()` 与快照机制，旧的无结论 hook 已删除。

### 准入后验收

`tests/test_w4_3_outbound_movement.py`（**35 项**）已切换为**普通生产 `CapabilityClient`**，
保留全部合法操作、拒绝、资源归属、在途保护与事务交错用例；未准入断言改为 30/15。

## 二之二十、W4-4 盘点与普通逆向（本轮：**前序收尾已完成，九项未实施**）

### 已完成：W4-4 §2 前序收尾

| 项 | 结果 |
|---|---|
| 统一 `cancel_outbound_order` 幂等返回结构 | 新增 `_cancelled_response()`，锁前与锁内返回同一结构（`order_id/state/released_groups/returned/replayed`），契约不变 |
| OUT-003 交错快照时点 | 快照在竞争事务 B 提交后、原调用 A 恢复前取得（由锁钩子内完成），不再事后补拍 |
| OUT-004 无效断言 | 删除 `StockLedger count >= 1`，改为前后比较 `order_state`、行数量与分配状态 |
| 准入闸门三类代表 | READ `CAP-INV-015` / WRITE `CAP-CNT-002` / HIGH_RISK `CAP-INV-016`（均为未准入），不再使用已准入的 `CAP-OUT-003`，无 `skip` |

### 九项能力接线（本轮已完成）

### `CAP-CNT-001` 裁决与实施（整库位语义保持不变）

**裁决后实施**：`create_count_plan(..., scope=)` 在**既有仓库独占锁内**、创建 `CountPlan`/`CountScope`/
`StockHold` **之前**调用 `authorization.authorize_count_range()`：校验仓库 ∈ scope、每个库位存在且属于该仓、
**库位内全部库存余额对应的货主**均在 scope 内。任一越权 → 整项拒绝（无计划、无范围、无冻结、无余额变化）。
整库位语义、库位级唯一约束、冻结数量规则均未变。

### 其余八项接线与授权边界

| Capability | 授权点 |
|---|---|
| `CAP-CNT-002` | `authorize_count_plan(plan)` + 目标库位仓库、身份货主 ∈ scope |
| `CAP-CNT-003` | 差异 → `plan_id` → `authorize_count_plan` |
| `CAP-CNT-008` | `authorize_count_plan`（复合计划视图） |
| `CAP-CNT-009` | 差异 → 计划授权（**审批与对象授权叠加**，`ApprovalGrant` 契约未变） |
| `CAP-CNT-010` | 调整单 → 计划授权，**早于**过账 |
| `CAP-CNT-011` | 关闭/取消前 `authorize_count_plan`（冻结释放前） |
| `CAP-RET-003` | `authorize_return_resources(order)`，早于过账与数量变更 |
| `CAP-RET-005` | 来源身份货主 + 目标库位仓库 ∈ scope |

验证覆盖：`CAP-CNT-001`/`CAP-CNT-008` 的真实 PG 用例 9 项（单货主合法、混合货主部分授权拒绝、
混合货主全授权成功、多库位任一越权整项拒绝、已存在他货主冻结仍阻断、空库位边界、跨仓查询拒绝、
未准入断言）。其余七项**尚未补充专项 PG 用例**，仅完成接线与全量回归，**待复审后可追加**。

## 二之二十一、W4-4.1（本轮：仅完成 §7，F01–F06 未实施）

### 已完成：§7 OUT-003 快照时点

`tests/test_w4_3_outbound_movement.py::_lock_hook()` 新增 `after_commit` 测试回调：
竞争事务 B `commit()` → **采集快照** → 恢复调用 A → 真实加锁 → 调用继续。用例断言
`state["snapshot"]` 非空（快照确已采集），并与拒绝后的事实**逐字段比较**（订单/行/分配/绑定/组/切片/
按 `location_id+identity_id` 的余额/流水）。不再修改注释充数。

### W4-4.1 第一批（F01 + F03）已完成

| 项 | 实施 |
|---|---|
| **F01 统一计划授权** | `authorize_count_plan()` 改为**依据持久化事实**授权：`CountPlan`/`CountScope` 的仓库与库位、`CountResult`/`CountVariance`/`CountAdjustment` 的 identity 与库位、`StockHold`/`StockHoldAllocation` 的 identity 与库位。**不再依赖 `CountScope.identity_id`**（整库位盘点时为空）。任一越权 → 整单拒绝 |
| **F03 冻结资源授权** | 新增 `authorize_count_freezes()`：hold 必须属于本计划的 scope、位于该 scope 的库位与仓库、其切片 identity 与库位合法。`close_plan(scope=)` / `cancel_plan(scope=)` 在**既有仓库独占锁内**刷新后执行计划授权 + 冻结授权，再释放；已关闭的提前返回路径同样先授权 |
| 事务边界 | 锁内 `expire_all()` → 重读计划 → `authorize_count_plan` → `authorize_count_freezes` → 释放/关闭；未新增锁层级、未加内部 `commit()` |

**验证**（`tests/test_w4_4_counting_returns.py`，16 项，本轮 +7）：单货主计划合法查询/关闭/取消；
混合货主计划在部分货主权限下查询、关闭、取消**均拒绝**且计划/范围/冻结/冻结分配/余额/流水不变；
全货主权限正常关闭；**历史计划在库存变化后仍按持久化事实拒绝**部分授权主体；
**无关质量冻结**在合法关闭后保持 `open`；错位冻结（属于本 scope 但库位不符）不会被释放。

### W4-4.1 第二批（F02 + 第一批收尾）已完成

| 项 | 实施 |
|---|---|
| 收尾 1 | `authorize_count_plan()` 对**活动** `CountScope` 追加 `authorize_count_range()`（整库位当前库存），同时保留持久化事实授权 |
| 收尾 2 | 历史计划仍按持久化事实判定（库存移出不改变结论），有专项用例 |
| 收尾 3 | `StockHold.count_scope_id` 必须指向本计划 scope；`StockHoldAllocation.identity_id` 必须等于其 hold 的 identity（两处共用检查） |
| 收尾 4 | `close_plan`/`cancel_plan` 锁内 `expire_all()` 后重判计划状态与业务条件（状态机与未过账/未处理规则未改） |
| **F02 · CNT-002** | `authorize_count_recording()`：库位必须是本计划的**活动** scope、identity 货主 ∈ scope；**允许账外库存**（无 `StockBalance` 不构成拒绝） |
| **F02 · CNT-003** | `authorize_count_variance()`：差异必须对应真实 `CountResult`，plan/location/identity/`delta == counted-book` 全部一致 |
| **F02 · CNT-009** | 同上差异关联授权 **+** 既有 `ApprovalGrant` 校验；**审批不替代对象授权** |
| **F02 · CNT-010** | `post_adjustment(scope=)`：锁内 `expire_all()` → `authorize_count_adjustment()`（调整→差异→计划→冻结）→ 释放仅本调整对应盘点冻结 → 既有 `post()` |

**验证**：`tests/test_w4_4_counting_returns.py` 16 项全通过；本批新增/加强：活动 scope 整库位保护、
hold 来源与切片 identity 一致性、错位冻结**显式 `ScopeViolation`**（不再以"关闭但未释放"替代）、
全量回归 809 passed。

### W4-4.1 第三批（F04 + F05）已完成

| 项 | 授权位置 | 加锁位置 | 早于 |
|---|---|---|---|
| **F04 `CAP-RET-003`** | `authorization.authorize_return_receipt_resources()`：`ReturnOrder`(仓库/货主) → 全部请求行属于该单 → 有 `shipment_id` 时校验 `Shipment → OutboundOrder` 仓库/货主一致、`ReturnLine.shipment_line_id` 属于该 Shipment 且身份货主合法 → 收货库位属于该单仓库 | `return_service.receive_return` 内既有 `acquire_scope_lock(order.warehouse_id)` | `ReturnReceipt` 创建、库存过账、数量修改 |
| **F05 `CAP-RET-005`** | `authorization.authorize_quality_release()`：来源身份与货主、库位仓库、非空 HU（货主/仓库/与身份一致）；锁内重判 `quality_status == QUARANTINE` | `return_service.release_quarantine` 内既有 `acquire_scope_lock(warehouse_of(location))` | 身份转换与过账 |

两者均在锁内 `expire_all()` 后刷新并重判（订单状态、身份质量状态、幂等条件）。未新增身份转换规则：
`QUARANTINE → AVAILABLE/BLOCKED` 仍由既有守恒过账完成，目标身份继承来源货主/产品/批次/HU。

**验证**（`tests/test_w4_4_1_returns.py`，13 项真实 PG）：合法退货收货生成 QUARANTINE；无原始发货关联
退货仍合法；跨货主订单拒绝；跨仓收货库位拒绝（服务层与授权层双层）；行不属于本单拒绝（上述均比较
收货记录/身份/余额/流水字段不变）；合法质量放行（来源身份保留历史、目标 AVAILABLE 继承批次）；
质量拒绝 → BLOCKED；他人身份、跨仓库位、HU 属他货主（双货主均授权）均拒绝且事实不变；
非 QUARANTINE 身份拒绝；两项仍未准入断言。

### W4-4.1 第四批（三个函数的事务修复）已完成

| 函数 | 加锁 | 授权 | 状态判断 |
|---|---|---|---|
| `post_adjustment`（`count_service.py:449`） | `:471 acquire_scope_lock(plan.warehouse_id)`（定位、初步 `assert_warehouse` 之后） | `:482 authorize_count_adjustment()`（锁内 `expire_all()` 重读之后） | `:488 posted 幂等` / `:490 not approved` —— **均在授权之后** |
| `close_plan`（`:572`） | `:602`（有 scope）/`:607`（无 scope，锁内判断） | `:591`（已关闭提前返回仍授权）、`:605 authorize_count_plan`、`:644 authorize_count_freezes` | `:612 closed`、`:615 unposted`、`:627 pending variances` —— 全部在锁内刷新之后 |
| `cancel_plan`（`:678`） | `:695 acquire_scope_lock` | `:698 authorize_count_plan` | `:688` 预检 + `:700` **锁内重判** `closed` |

**专项测试**（`tests/test_w4_4_1_counting_locking.py`，5 项真实 PG）：
`test_posted_adjustment_replays_for_an_authorised_caller`（合法重放成功、无二次释放/过账）、
`test_posted_adjustment_replay_is_refused_for_an_outsider`（**未授权重放拒绝**，幂等路径不绕过授权）、
`test_adjustment_changed_while_waiting_is_refused`（等待锁期间结果身份变化 → 拒绝，快照于竞争事务提交后采集）、
`test_close_refused_when_a_variance_appears_while_waiting`（等待期间出现未处理差异 → `CountError`，冻结不变）、
`test_cancel_refused_when_plan_closed_while_waiting`（等待期间计划被关闭 → `already closed`）。

### W4-4.1 盘点关联链收尾（本轮）已完成

修改仅限 `backend/src/factoryflow/security/authorization.py` 三个函数：

| 函数 | 新增校验 |
|---|---|
| `authorize_count_variance()` | `CountResult.scope_id` 必须指向真实 `CountScope`；该 scope 的 `plan_id`/`location_id` 必须与结果一致；差异与结果的 **UOM、`book_qty`、`counted_qty`、`delta`** 必须一致（保留原计划/身份/库位授权） |
| `authorize_count_adjustment()` | `approval_grant_id` **不得为空**且必须与差异的审批标识**一致**；`uom` 必须与差异一致（保留原数量/身份/库位/冻结授权） |
| `authorize_count_freezes()` | `StockHold.reason_code` 必须为 **`count_freeze`** —— 质量/手工冻结即使被挂上 `count_scope_id` 也不得释放（保留 scope/库位/身份/切片一致性检查） |

**专项测试**（`tests/test_w4_4_1_count_chain.py`，9 项真实 PG，同仓同货主，拒绝原因只能是业务关联错误）：
`test_result_scope_of_another_plan_is_refused`、`test_variance_with_wrong_quantity_is_refused`、
`test_variance_with_wrong_uom_is_refused`、`test_adjustment_with_mismatched_approval_is_refused`、
`test_variance_without_approval_id_is_refused`、`test_adjustment_with_wrong_uom_is_refused`、
`test_non_counting_hold_attached_to_a_scope_is_refused`（质量冻结保持 `open`）、
`test_legal_adjustment_and_close_still_work`（合法过账 + 幂等重放 + 关闭）。

### W4-4.1 盘点写服务事务收尾（本轮）已完成

三个 Service 改为与 `post_adjustment` 相同的事务模式，`DataScope` 由 Handler 传入：

| 函数 | 初步范围检查 | 加锁 | 刷新 | 授权 | 状态/幂等判断 | 首次写入 |
|---|---|---|---|---|---|---|
| `record_count`（`:212`） | `:237 assert_warehouse` | `:238` | `:241 expire_all` + 重读 | `:243 authorize_count_recording` | `:248 plan.state`、`:251 command_ref 幂等` | 其后 |
| `review_variance`（`:354`） | 前置 `assert_warehouse` | `:376` | `:377` | `:379 authorize_count_variance` | `:381 variance.state != "open"` | 其后 |
| `approve_adjustment`（含 `data_scope`） | 前置 `assert_warehouse` | `:433` | `:434` | `:438 authorize_count_variance` | `:440 state != "reviewed"` → 再判 `ApprovalGrant` 范围 | 其后 |

命名风险已规避：`DataScope` 参数命名为 **`data_scope`**，与函数内既有的审批范围变量 `scope` 不冲突。

**专项测试**（`tests/test_w4_4_1_count_writes.py`，8 项真实 PG）：
`test_record_count_and_idempotent_replay`、`test_record_count_off_book_stock_is_allowed`（合法账外库存）、
`test_record_count_refused_when_plan_closed_while_waiting`（等待期间计划关闭 → 拒绝，快照采集于竞争事务提交后）、
`test_review_variance_is_authorised`、`test_review_refused_when_result_changes_while_waiting`（差异保持 `open`）、
`test_approve_with_a_valid_grant_succeeds`、`test_approve_with_valid_grant_but_foreign_scope_is_refused`
（**有效审批不替代对象授权**）、`test_approve_refused_when_variance_state_changes_while_waiting`（无调整单产生）。

### W4-4.1 盘点完整闭环验收（本轮）已完成

**§1 内部调用事务收尾**：`record_count` / `review_variance` / `approve_adjustment` 的
**加锁与刷新与授权分离**——无论是否传入 `DataScope`，均执行 `acquire_scope_lock` +
`expire_all()` + 重读；仅当传入 `DataScope` 时执行完整对象授权。内部调用路径因此也获得
同一事务协调，未新增锁层级。

**发现并定点修复的生产缺陷**：`CAP-CNT-009` 经 `CapabilityClient` 调用时，客户端按被调用能力
（`CAP-CNT-009`）校验审批绑定，而 `count_service` 只接受绑定在 `CAP-CNT-005` 上的授权，
导致**该能力无法通过正式调用路径完成审批**（既有测试全部直调 Service 因而未暴露）。
定点修复：`approve_adjustment` 接受绑定在这两个能力之一的授权（同一 subject、同一 scope），
不放宽审批范围。新增常量 `APPROVE_CAPABILITY`。

**完整闭环**（`tests/test_w4_4_1_counting_e2e.py`，7 项真实 PG，**全部经 `CapabilityClient.invoke()`**）：
`test_seven_capabilities_complete_one_counting_loop` —— CNT-001 建计划（冻结生效，余额 10）→
CNT-002 记录 8（余额仍 10）→ CNT-003 复核（余额仍 10）→ CNT-009 用真实审批凭证审批
（`approval_grant_id` 落库，余额仍 10）→ CNT-010 过账（**余额 8**，`count_adjustment` 流水 **-2**）→
CNT-008 读回事实（调整 `posted`）→ CNT-011 关闭（**本计划冻结全部 `released`**，
`StockLedger` 恰好 +1 行）。
其余：`test_unrelated_hold_survives_the_whole_loop`（无关质量冻结保持 `open`）、
`test_create_and_cancel_through_the_capability`（合法取消 `cancelled` 且冻结释放）、
`test_approve_with_valid_grant_but_outsider_is_refused`（**有效审批 + 对象越权 → 拒绝**，无调整单）、
`test_missing_permission_is_refused`、`test_idempotent_replay_and_its_refusal`（合法重放同一 `result_id`；
越权重放 `ScopeViolation`）、`test_capabilities_remain_unadmitted`。

### W4-4.1 退货最终收口（本轮）已完成

| 项 | 实际位置与修复 |
|---|---|
| **RET-003 幂等授权** | `return_service.receive_return`：**加锁 + `expire_all()` + 重读订单 + 状态检查 + 对象授权全部移到幂等查询之前**；已有 `ReturnReceipt` 的重放现在也必须通过授权才返回。响应结构未变 |
| **RET-003 关联补齐** | `authorize_return_receipt_resources`：新增 `shipment.warehouse_id == origin.warehouse_id`；`ShipmentLine → InventoryIdentity` 必须存在、货主等于退货单货主、产品等于退货行产品；`StagingBinding` 必须存在且 `identity_id` 与 ShipmentLine 一致；非空 HU 经 `authorize_hu()`。无原始发货的退货路径保持合法 |
| **RET-005 锁内重判** | `release_quarantine`：删除锁前的数量/held/reserved 检查（其中含无效死代码，已清理），改为**锁内重读 `StockBalance`** 后检查 `QUARANTINE`、`on_hand >= qty`、`held == 0`、`reserved == 0`，再执行既有守恒转换 |

**专项测试**（`tests/test_w4_4_1_returns.py` 增至 16 项）：
`test_f04_idempotent_replay_of_a_receipt`（合法重放同一 `receipt_id`、事实不变）、
`test_f04_replay_from_an_outsider_is_refused`（**越权重放拒绝**）、
`test_f05_freeze_appearing_while_waiting_stops_the_transition`（等待期间出现冻结 → 拒绝，快照于竞争事务提交后采集）、
`test_f05_quantity_dropping_while_waiting_stops_the_transition`（等待期间数量降至不足 → 拒绝）。

### W4-4.1 退货定点修复（本轮）已完成

| 项 | 实际位置与修复 |
|---|---|
| **RET-005 内部调用** | `return_service.release_quarantine`：`acquire_scope_lock` + `expire_all()` + 重读 `InventoryIdentity`/`StockBalance` + `QUARANTINE`/数量/`held`/`reserved` 校验**改为无条件执行**；仅 `authorize_quality_release()` 依赖 `scope`。删除锁前冗余余额查询与无效 `ScopeGate` 导入 |
| **RET-003 原始发货关联** | `authorize_return_receipt_resources`：`binding.outbound_line_id → OutboundLine.order_id == origin.id`；`binding.allocation_id → OutboundAllocation.order_line_id == out_line.id` 且身份一致；`staging_location.warehouse_id == origin.warehouse_id`。复用现有出库关联规则，无原始发货的退货仍合法 |

**专项测试**（`tests/test_w4_4_1_returns.py` 增至 18 项，本轮 +2 并通过）：
`test_f05_internal_call_without_scope_still_refuses_a_frozen_identity`（无 scope 内部调用仍拒绝
冻结库存，`ReturnError: held or reserved`）、
`test_f05_internal_call_without_scope_still_refuses_insufficient_stock`（数量不足仍拒绝）。

**缺口已关闭（本轮）**：改用**直接持久化**的已发运事实（`OutboundOrder`/`OutboundLine`/
`OutboundAllocation`/`StagingBinding`/`Shipment`/`ShipmentLine`，满足真实约束与业务关联），
不再重放出库生命周期。同时补齐 `authorize_return_receipt_resources` 的 **HU 血缘**：
`ShipmentLine.hu_id`、`StagingBinding.hu_id`、`OutboundAllocation.hu_id` 与 `InventoryIdentity.hu_id`
必须一致，非空 HU 经 `authorize_hu()`（货主 + 原始仓库）；**关联存在但 `shipment_line_id` 缺失
不再静默跳过**（`ScopeViolation: return line has no shipment line for its shipment`）。

新增 3 项真实 PG：`test_f04_legal_lineage_receipt_succeeds`（合法血缘收货成功，断言实际
`ReturnReceipt`、QUARANTINE 身份、库位与 `+2` 流水）、
`test_f04_binding_of_another_order_is_refused`（同仓同货主同身份、Binding 属另一订单 →
`ScopeViolation: another outbound order`，事实不变）、
`test_f04_mixed_lines_reject_the_whole_receipt`（合法行 + 错误关联行 → 整批拒绝，无收货记录）。

### W4-4.1 准入前最终收口（本轮）已完成

**§1 CNT-009 审批数量绑定（闭合绕过）**

| 位置 | 变更 |
|---|---|
| `capabilities/client.py::_require_approval` | 对 `CAP-CNT-009` 从数据库**解析 `delta`/`action`/`plan_id`** 加入审批比对集合，使"绑定数量"的凭证可被出示——**未改对外 Schema** |
| `services/count_service.py::approve_adjustment` | 锁内以最新事实要求 `grant.scope["delta"] == str(variance.delta)` 且 `action == "adjust"`，否则 `CountError`；仅绑定 `variance_id` 的凭证**不再通过**。`CAP-CNT-005`/`CAP-CNT-009` 兼容语义保留 |

专项（`tests/test_w4_4_1_count_chain.py` +3）：`test_partial_approval_binding_the_variance_only_is_refused`、
`test_approval_bound_to_a_different_quantity_is_refused`、`test_fully_bound_approval_succeeds`；
完整闭环测试改为签发完整绑定凭证。

**§2 RET-003 HU 一致性判定**：`outbound_service.allocate_order` 在分配时从身份取 `hu_id`（散货为空），
而 `StagingBinding.hu_id` 记录实际拣货落托的 HU——**分配 HU 为空、绑定 HU 非空属正常生命周期**，
故仅当分配携带 HU 时才比较。专项 `test_f04_allocation_without_hu_is_accepted_when_binding_has_one`。

**§4 九项证据映射**

| Capability | 正向闭环 | 对象授权/错误关联 | 事务并发 | 幂等/拒绝无副作用 |
|---|---|---|---|---|
| CNT-001 | `test_cnt001_single_owner_count_succeeds`、`test_cnt001_mixed_owner_location_with_full_authority_succeeds` | `..._with_partial_authority_is_refused`、`..._one_unauthorised_location_rejects_the_whole_plan`、`test_cnt001_existing_freeze_of_foreign_stock_still_blocks` | — | 拒绝后 `_facts()` 不变 |
| CNT-002 | `test_seven_capabilities_complete_one_counting_loop`、`test_record_count_off_book_stock_is_allowed` | `authorize_count_recording`（活动 scope + 货主） | `test_record_count_refused_when_plan_closed_while_waiting` | `test_record_count_and_idempotent_replay`、越权重放拒绝 |
| CNT-003 | `test_review_variance_is_authorised`、`test_review_variance_is_authorised`（e2e 内） | `test_result_scope_of_another_plan_is_refused`、`..._wrong_quantity`、`..._wrong_uom` | `test_review_refused_when_result_changes_while_waiting` | 拒绝后差异仍 `open` |
| CNT-008 | e2e 读回 `posted` | `test_cnt008_foreign_plan_is_refused`、部分授权读拒绝 | — | — |
| CNT-009 | `test_fully_bound_approval_succeeds`、e2e | `test_partial_approval_binding_the_variance_only_is_refused`、`..._different_quantity`、`test_approve_with_valid_grant_but_outsider_is_refused` | `test_approve_refused_when_variance_state_changes_while_waiting` | 无调整单产生 |
| CNT-010 | e2e（余额 10→8、`-2` 流水） | `test_adjustment_with_mismatched_approval_is_refused`、`..._wrong_uom`、`..._without_approval_id` | `test_adjustment_changed_while_waiting_is_refused` | `test_posted_adjustment_replays_...` |
| CNT-011 | e2e 关闭释放冻结、`test_legal_adjustment_and_close_still_work` | `test_non_counting_hold_attached_to_a_scope_is_refused`、`test_f03_hold_at_another_location_is_refused` | `test_close_refused_when_a_variance_appears_while_waiting`、`test_cancel_refused_when_plan_closed_while_waiting` | 冻结不变 |
| RET-003 | `test_f04_legal_lineage_receipt_succeeds`、`test_f04_legal_receipt_enters_quarantine` | `test_f04_binding_of_another_order_is_refused`、`test_f04_mixed_lines_reject_the_whole_receipt`、`test_f04_other_owner_order_is_refused` | `test_f05_*` 交错（同族锁） | `test_f04_idempotent_replay_of_a_receipt`、越权重放拒绝 |
| RET-005 | `test_f05_legal_release_changes_only_the_quality_status`、`..._quality_rejection_goes_to_blocked` | `test_f05_other_owner_identity_is_refused`、`..._location_of_another_warehouse`、`..._hu_of_another_owner` | `test_f05_freeze_appearing_while_waiting...`、`..._quantity_dropping_while_waiting...`、内部调用两项 | 拒绝后身份/余额/流水不变 |

### W4-4.1 测试证据定点整改（本轮，仅测试）

| 文件 | 实际改动（`git diff --stat`） |
|---|---|
| `backend/tests/test_w4_4_1_returns.py` | +40/-… ：`_facts()` 现含 `ReturnReceipt`/`ReturnLine`/`InventoryIdentity`/`StockLedger`/`StockBalance(on_hand, reserved, held)`/`StockHold`/`StockHoldAllocation` 关键字段；收货与质量用例改用字段级比较 |
| `backend/tests/test_w4_4_1_counting_locking.py` | +19 ：`_facts()` 增加余额 `reserved`/`held`、流水字段与冻结 `allocated_qty`；调整交错改为 `assert _facts(db) == state["snapshot"]`；取消交错终态 `== "closed"` |
| `backend/tests/test_w4_4_counting_returns.py` | +39 ：`test_cnt001_existing_freeze_of_foreign_stock_still_blocks` 改为**质量冻结 + 明确 `ScopeViolation`**，断言拒绝信息含 `owner`，并先证明该库位**不存在任何盘点计划**（排除计划冲突作为通过原因） |

**专项结果**：三个文件 `43 passed`；全量 `backend 862 passed`、contract 83、docs-check C1–C26。
**未改生产代码**（三个 Service、授权函数、契约均未改动）。

### W4-4.1 最后定点收尾（本轮）已完成

| 项 | 实际改动 |
|---|---|
| §1 HU 一致性 | `authorization.py`：`if allocation.hu_id is not None and …` → **`if allocation.hu_id != binding.hu_id`**（分配与绑定必须同 HU；无拣货换装步骤）；删除 `test_f04_allocation_without_hu_is_accepted_when_binding_has_one`，替换为 `test_f04_hu_mismatch_between_allocation_and_binding_is_refused`，**调用前断言夹具确有 HU 差异** |
| §2 冻结交错 | `pytest.raises(rs.ReturnError, match="held or reserved")`；拒绝回滚后 **`assert _facts(db) == state["snapshot"]`**（整表比较竞争提交后快照） |
| §2 数量交错 | `pytest.raises(rs.ReturnError, match="cannot release")`；补采竞争提交后快照并 **整表比较** |
| §2 正向质量转换 | 使用返回的 `from_identity_id`/`to_identity_id`/`qty`/`quality_status`；断言来源余额 **5→0**、目标余额 **0→5**，以及货主/产品/批次/HU/UOM **继承** |
| §3 CNT-001 并发 | 新增 `test_cnt001_foreign_stock_appearing_while_waiting_is_refused`：竞争事务经**真实 `domain.posting.post`** 写入他货主库存并提交 → 锁内整范围授权 `ScopeViolation`，并比较快照证明**未创建计划/范围/冻结** |
| §4 审批绑定 | `approve_adjustment` 现显式要求 `grant.scope["variance_id"] == variance.id` **且** `delta`、`action`；新增反例 `test_approval_without_variance_binding_is_refused` |

**锁协议核实**：`domain.posting.post` 本身不取仓库 advisory 锁；本用例的竞争写入在**提交后**才释放，
被测调用取锁后重新读取，因此拒绝基于最新事实。该路径与业务写入一致（入库/出库服务在调用 `post`
前各自取锁），**未发现缺口**，未改动 Posting Core。

### W4-4-ADMIT 九项正式准入（本轮）

| 项 | 变更 |
|---|---|
| `ADMITTED_CAPABILITIES` | 30 → **39**：新增 `CAP-CNT-001/002/003/008/009/010/011`、`CAP-RET-003/005` |
| 未准入 | 15 → **6**：`CAP-INV-015`、`CAP-INV-016`、`CAP-MD-008`*、`CAP-MV-002`、`CAP-OUT-009`*、`CAP-RET-*` 其余（*见下方实测名单） |
| §1 CNT-001 并发用例 | 改用 **`single` 库位 + 收货码头** 作为盘点范围；竞争事务经**真实 `inbound_service.confirm_receipt_line`**（该路径先取仓库**共享锁** `acquire_write_lock`）写入第二货主库存并提交；断言竞争前仅授权货主、竞争后**两货主共存**，原调用的独占锁内整范围授权拒绝；比较 `plans`/`scopes`/`holds`/`balances`/`ledger` 快照 |
| §3 调用路径 | 九项专项测试全部切换为**普通生产 `CapabilityClient`**；`TestAdmissionClient` 仅保留于 `test_w4_2b`/`test_w4_3` 的"实例隔离"自测与少量夹具 |
| §4 F06 | 七项盘点闭环（`test_w4_4_1_counting_e2e`）、退货收货入 QUARANTINE 与质量放行/拒绝、原始发货关联、对象授权/审批/幂等/事务重判/拒绝无副作用 —— 证据见下方矩阵 |

**准入闸门复核**：`test_capability_admission.py` 的 READ/WRITE/HIGH_RISK 三个代表改为仍未准入的
`CAP-INV-015` / `CAP-MV-002` / `CAP-INV-016`，其余五个测试文件的"未准入代表"同步替换，无 `skip`。

### W4-5 超额收货与移动补偿（本轮，未准入）

| Capability | 授权位置 | 加锁位置 | 状态重判 |
|---|---|---|---|
| `CAP-IN-011` | `authorization.authorize_receipt_variance()`：`ReceiptVariance → ReceiptLine → Receipt → InboundLine → InboundOrder` 全链一致（含产品一致、订单与收货仓库/货主一致）、dock 库位、差异身份（货主/产品）与非空 HU（`authorize_hu`） | `inbound_service.adjudicate_variance` 的 `acquire_write_lock(receipt.warehouse_id)` **之后** | 锁内 `expire_all()` 重读差异并重判 `state == "open"` |
| `CAP-MV-002` | `authorization.authorize_transfer_compensation()`：`authorize_task()` + **每条已过账行**的 identity 货主、来源/实际/建议库位仓库、以及该行 `TaskTransit` 的身份货主 | `transfer_service.compensate_transfer_task` 的 `acquire_scope_lock(task.warehouse_id)` **之后** | 锁内重读任务并重判 `posted/partially_posted` |

审批不替代对象授权（`CAP-IN-011` 的 grant 与 `CAP-MV-002` 的 grant 均由既有客户端校验，随后仍执行对象授权）。

**专项**（`tests/test_w4_5_high_risk.py`，9 项真实 PG）：合法超额收货（`receipt_over_accepted` 流水 +3）、
跨货主拒绝、**同仓同货主但差异行属另一收货单**拒绝、等待锁期间差异状态变化拒绝（快照比较）；
合法补偿（任务 `abandoned`、新增反向流水）、他人任务拒绝、**已过账行身份属他货主**拒绝、
等待锁期间任务状态变化拒绝。两项仍未准入断言。

### W4-5 IN-011 定点收口（本轮，未准入）

| 项 | 实际改动 |
|---|---|
| 审批完整绑定 | `capabilities/client.py::_require_approval` 对 `CAP-IN-011` 从数据库解析 `receipt_line_id`/`qty`/`action="accept"`（加入比对集合，**未改对外 Schema**）；`inbound_service.adjudicate_variance` 在锁内**显式要求**四项全部绑定（仅绑 `variance_id` 或数量不符 → `ReceiptRuleError`） |
| 事务与并发 | `adjudicate_variance` 在 `acquire_write_lock` 之后加 **`SELECT … FOR UPDATE`** 行锁，随后 `expire_all()` 重读 variance/receipt/receipt_line，锁内重判 `state == "open"`、`kind`、数量与审批范围；接受与拒绝共用同一把锁与行锁，避免交叉覆盖 |
| 过账身份一致 | `authorize_receipt_variance()` 增补：身份 `uom` 与收货行一致、批次/质量状态/HU 与差异记录一致（**流水身份 A、需求身份 B 不再可能**） |

**专项**（`tests/test_w4_5_high_risk.py` 16 项，本轮 +7）：完整绑定合法成功（断言 `receipt_over_accepted`
流水身份 == 差异身份、数量 3、dock 库位、余额、`ReceiptVariance.state/accepted`）、仅绑 `variance_id` 拒绝、
数量错误拒绝、**等待锁期间数量变化**后原审批失效、**等待锁期间状态变化** → `InboundStateError`、
缺权限拒绝、身份与差异不一致拒绝。拒绝用例均比较完整业务快照，无 `pytest.raises(Exception)` 宽度断言
（除审批字段不匹配处使用具体消息断言）。

### W4-5 IN-011 最终局部修复（本轮，未准入）

| 项 | 实际改动 |
|---|---|
| 接受/拒绝共用事务保护 | `inbound_service.adjudicate_variance`：`acquire_write_lock` + `SELECT … FOR UPDATE` + `expire_all()` 重读 `variance`/`receipt`/`receipt_line` **提升到 `if accept` 之外**，两条路径共用；锁内重判 `state`；接受分支补 `kind == "over_receipt"` 校验；执行使用**锁后重读的 `line`**；删除 `qty != qty` 无效比较 |
| 批次完整一致性 | `authorize_receipt_variance`：经 `identity.lot_id → Lot.code` 与 `variance.lot_code` **实际比较**（有/无批次不一致同样拒绝） |

**专项**（`test_w4_5_high_risk.py` 20 项，本轮 +4）：
`test_in011_reject_and_accept_share_the_same_lock`（竞争事务经**真实拒绝路径**提交 → 接受被
`InboundStateError: is already rejected` 拒绝，最终状态为 `rejected`，未产生该身份的验收流水）、
`test_in011_identity_in_another_lot_is_refused`（同货主同产品不同真实批次 → `ScopeViolation` 含 `lot`）、
`test_in011_variance_of_another_kind_cannot_increase_stock`（`short_receipt` 不得经 IN-011 增库存）、
`test_in011_positive_path_adds_exactly_the_excess`（余额**恰好 +3**、流水身份/数量/dock 一致、
`ReceiptLine.accepted_qty` 记录、`PutawayDemand.identity_id` 与流水身份一致）。
`_facts()` 补齐 `ReceiptLine`（arrived/accepted/state）、`PutawayDemand`、差异审批字段。

### W4-5 MV-002 定点收口（本轮，未准入）

| 项 | 实际改动 |
|---|---|
| 锁内执行集合 | `transfer_service.compensate_transfer_task`：`acquire_scope_lock` + `expire_all()` + 重读任务**之后**才重判 `posted/partially_posted`、构建 `posted` 集合并执行；实际执行与授权使用**同一集合**（`posted=` 传入） |
| 实际资源关联 | `authorize_transfer_compensation(..., posted=)` 增补：每条已过账行**必须存在 `CONFIRMED_ARRIVAL`**；`transit.identity_id == line.identity_id`；transit 起止库位属于授权仓库；行 HU 经 `authorize_hu`；**未过账行的 `PENDING` transit 身份**同样授权（其保护将被解除） |

**专项**（`tests/test_w4_5_high_risk.py` 25 项，本轮 +5）：transit 身份属他货主拒绝、**等待锁期间任务
状态变化**（`TaskStateError: only posted work can be compensated`，与竞争提交后快照整表比较）、
重复补偿不产生额外流水、他人 owner scope 拒绝、**多 transit 行（FREE+RESERVED）**合法补偿
（任务 `abandoned`、新增反向流水）。

### W4-5 MV-002 最终定点修复（本轮，未准入）

| 项 | 实际改动（`transfer_service._compensation_plan`） |
|---|---|
| 精确原始流水 | 以确定性 `command_ref = transfer:<task_no>:<line_no>` 定位；**删除** LIKE 与 `task_ref` 兜底匹配；校验恰为**一对守恒流水**、`movement_type == "transfer"`、来源 `-posted_qty`、目标 `+posted_qty`、身份与起止库位一致；原始流水只读不改 |
| 预占补偿范围 | 新增可追溯性判定：`RESERVED` 迁出量 = 该行 `RESERVED` transit 之和；**FREE 迁出者在目标持有活动预占时拒绝**（后来新增的预占不得迁回）；`RESERVED` 场景保留既有行为（模型无预占历史表，已在 Handoff 记录限制） |

**专项**（`test_w4_5_high_risk.py` 27 项，本轮 +3）：他行命令流水不可作为证据（`has no original movement`）、
FREE 迁出后新增预占拒绝（`cannot be attributed`）、以及既有 24 项全部保留通过。

### W4-5 MV-002 安全边界收口（本轮，未准入）

**支持边界（据实）**：`CAP-MV-002` 只对**纯 FREE 迁出且目标无活动预占**的已过账移动提供自动补偿。
`RESERVED` 及 `RESERVED/FREE` 混合移动一律拒绝——模型无预占历史，原始预占与后来新增预占不可区分。

| 位置 | 实际改动 |
|---|---|
| `transfer_service._compensation_plan` | `reserved_moved > 0` → `TransitError`（记录"无预占历史"依据）；FREE + 目标有活动预占 → `TransitError` |
| `security.authorization.authorize_transfer_compensation` | 未过账部分真实关联授权：`PENDING` transit 身份**必须等于**所在 `TaskLine.identity_id`；起止库位与行一致且 ∈ 任务仓库；行 HU 经 `authorize_hu`；`TransferLine` 必须属于任务的实际 `TransferOrder`（`_order_for_task`）、身份/来源库位与行一致、其起止库位 ∈ scope |
| `transfer_service._release_facts` / `_cancelled_line_facts` | 摘要覆盖待解除 Transit 的 id/状态/身份/数量/来源类型/起止库位/HU，以及待取消行的 TransferLine（id、order、状态、身份、行号、数量）；无 PENDING 的未过账行单列 `cancelled_lines` |
| `transfer_service._require_compensation_grant` | 显式绑定 `task_id` + `task_no` + `action` + `digest`；`unresolvable:` 摘要不得形成可执行审批 |

**专项**：RESERVED 拒绝、混合 RESERVED/FREE 拒绝、跨仓 transit 拒绝、同货主异身份 PENDING transit 拒绝、
他单 TransferLine 拒绝、审批后解除事实变化（客户端 `ApprovalError` + 服务锁内 `TransitError`）拒绝；
另修正 `test_w4_5_high_risk.py` 中两处同名测试覆盖（改名 `_prelock`）。

### W4-5-ADMIT-1：IN-011 / MV-002 正式准入（39 → 41）

**准入依据**：`CAP-IN-011`、`CAP-MV-002` 已加入 `ADMITTED_CAPABILITIES`（41 项），专项测试改用生产
`CapabilityClient`；剩余 `CAP-RET-002`、`CAP-RET-004`、`CAP-INV-015`、`CAP-INV-016` 仍被
`require_admission()` 拒绝（以真实 SideEffect 能力为代表，不用虚构分类）。

**本轮定点修正**
| 位置 | 改动 |
|---|---|
| `authorize_transfer_compensation` | Transit 的实际 HU 字段是 `from_hu_id` / `to_hu_id`（不是 `hu_id`）；已确认 transit 要求 `to_hu_id == line.hu_id`，PENDING 要求两端 HU 均为行 HU，行无 HU 而 transit 有 HU 亦拒绝。删除 `getattr(..., None)` 静默跳过 |
| `_release_facts` | 摘要记录 `from_hu_id` / `to_hu_id` / `line.hu_id` |
| `compensate_transfer_task` | 执行集合与摘要一致：除释放 PENDING 的行外，**没有 PENDING Transit 的未过账行**也取消，并写 `TaskExecution(kind="cancel")`，同步取消其 `TransferLine` |

**MV-002 支持边界（正式记录）**
- 支持：同仓、可追溯（确定性 `command_ref` 精确流水）、无活动预占冲突的 **FREE** 移动补偿；合法未过账保护解除。
- 拒绝：无法证明预占关联的 **RESERVED 及混合**移动；**跨仓**保管权转移；无法精确关联原始流水的补偿。

### W4-5 第二批：CAP-RET-002 / CAP-RET-004 实施与授权（未准入）

| 位置 | 实际改动 |
|---|---|
| `security.authorization.authorize_reverse_document` | 新增：单据仓库、原始收货（供应商退货必须有 `receipt_id`，且收货仓库/货主 ∈ scope；`source_ref` 单独不足以证明来源）、每条 `ReverseLine` 的身份/货主/库位/仓库/数量/UOM/HU 一致性；**任一行越权即整单拒绝**，不过滤部分执行 |
| `services.return_service.reverse_document_facts / _digest / _scope` | 审批对象 = `doc_no` + `action` + 业务事实 SHA-256（类型、仓库、收货/来源、原因、全部行身份/库位/数量，UOM/HU 由身份解析）；数量归一化以保证过库前后同值 |
| `services.return_service.create/approve/post_reverse_document` | 均接受 `data_scope`：创建前整单授权；批准时重算摘要并逐字段比对 `doc_no`/`action`/`digest`；过账在仓库锁内 `expire_all` 重读、再次整单授权、并按批准时写入 `reverse.approved` 审计的摘要校验事实未变 |
| `capabilities.contracts` | 两项 `approval_scope_fields` 由 `("document_id",)` 改为 `("doc_no", "action", "digest")`（请求 Schema、权限名、`ApprovalGrant` 机制未变） |
| `capabilities.client` | `_require_approval` 为两项解析事实摘要；`_reverse_document` 三步均传 `data_scope` |

**审批与持久化**：摘要不新增列，批准时写入 `reverse.approved` 审计元数据；过账读回该值比对——`post=false`
的批准单据若在批准后被改动（行数量等）即拒绝，不依赖 `approved` 状态直接扣减。

### W4-5 第二批定点收口：来源链、事务、库存保护、执行模式（未准入）

| 位置 | 实际改动 |
|---|---|
| `return_service._assert_receipt_provenance` | 统一来源校验（create/approve/post 复用）：`Receipt` 仓库与单据一致、收货货主 == 身份货主、`ReceiptHuAllocation` 的 `identity_id`/HU/UOM 与身份一致、**累计**已批准/已过账供应商退货量 + 本次请求 ≤ 该收货单已接受量；无 allocation（拆包/重组/身份转换）→ 明确拒绝；`source_ref` 不作来源证据 |
| `return_service._assert_line_shape` | 与 scope 无关的行形态校验（身份/数量/库位/仓库）先行 |
| `return_service._reverse_available` / `_assert_lines_postable` | 锁内整单预检：`on_hand − reserved − held − protected_free_of()`，计入盘点冻结 `scope_gate`；不套用质量门（报废冻结/隔离库存是业务本意），不复用整托搬运限制 |
| `approve_reverse_document` | 加仓库锁 + 单据行锁 + `expire_all` 重读，再来源校验、对象授权、审批摘要比对；**不再在对象授权前返回 approved** |
| `post_reverse_document` | 顺序改为：加锁 → 行锁 → `expire_all` → **重新对象授权** → 来源校验 → 审批事实比对 → 整单库存预检 → 过账/重放返回；重放结论只在锁内重新授权之后给出 |
| `create_reverse_document` | 行形态 + 来源校验在写入前完成；拒绝不留单据 |
| 审批摘要 | 保留 `doc_no + action + SHA-256`，新增 **`mode`** 绑定（`approve` / `post`）：仅批准凭证不得用于"创建+批准+过账"一次调用；`post=false` 后合法独立过账仍用既有持久化审批事实约束 |

### W4-5-ADMIT-2：CAP-RET-002 / CAP-RET-004 正式准入（41 → 43）

| 位置 | 收口改动 |
|---|---|
| `return_service._assert_receipt_provenance` | 按 `identity_id` 汇总**整单**数量后与「历史 approved/posted + 本次」比较；同一 `identity/location` 重复行拒绝；`allocation.hu_id` 与身份 HU **严格相等（含 NULL）**；UOM 相等 |
| `return_service.create_reverse_document` | 先取仓库锁、`expire_all` 重读，再形态/来源校验与创建 |
| `return_service.approve_reverse_document` | 删除锁前 `approved` 直接返回；锁后先对象授权 + 持久化行一致性，再允许 approved 重放 |
| `return_service._document_facts` | 不再以当前 `InventoryIdentity` 覆盖 `ReverseLine` 的 UOM/HU；`_assert_persisted_lines_match_identities()` 要求二者一致 |
| `return_service._assert_approved_facts_unchanged` | 除 digest 外核对审计中的 `grant` == `approval_grant_id`、`doc_no`、`action`，并要求单据确有 grant |
| `return_service._reverse_available` | 计数冻结：open `count_freeze` hold（按 `location_id` 或 `count_scope_id → CountScope.location_id`）单独判定 |
| 准入 | `ADMITTED_CAPABILITIES` 41 → **43**；`CAP-INV-015`/`CAP-INV-016` 仍被 `require_admission()` 拒绝 |

### W4-5 第三批：CAP-INV-015 / CAP-INV-016 整仓授权接线（未准入）

| 位置 | 实际改动 |
|---|---|
| `security.authorization.authorize_reservation_rebuild` | 新增：整仓授权——仓库本身、全部参与计算的 `StockBalance`（含零余额/无差异键）、`balance keys ∪ active allocation keys` 的身份与货主、库位仓库；任一对象越权即整仓拒绝 |
| `reservation_service.rebuild_reserved(data_scope=, grant=)` | 取仓库排他锁后 `expire_all()` 再读取余额与预占；计算集合 = balance keys ∪ allocation keys；`reservation_without_balance` 作为 fatal 报告（`aborted`），不新建余额、不清零；apply 仅改 `reserved`；apply 需 `grant`（可信注入），不再依赖调用方 `authorized_by` |
| `capabilities.contracts` | INV-015/INV-016 handler 传 `_require_scope()`；apply 传已验证 `_approval_grant` |

### W4-5-ADMIT-3：CAP-INV-015 / CAP-INV-016 正式准入（43 → 45）

| 位置 | 收口改动 |
|---|---|
| `reservation_service.rebuild_reserved` | apply 时锁内显式校验 `grant` 绑定 `warehouse_id`/`run_id`/`digest`/`mismatch_count` 与 `grant.covers("CAP-INV-016", scope)`；`authorized_by = grant.approver`（不再信任调用方） |
| 同上（Run 条件） | 原始 Run 必须 `mode=="dry_run"`、`outcome=="ok"`、同仓库、摘要与差异数量一致；原始正数 `threshold` 不得放宽或用 0 绕过；`threshold` 不得为负 |
| `_snapshot_digest` | 显式字符串化 + `fatal` 入序，消除 `None` 与字符串混排的不确定性 |
| `_assert_rebuild_findings_safe` / `_assert_rebuild_protections_safe` | 锁内整仓完整性：身份/库位/仓库可解析、`expected >= 0`、`reserved + held + FREE 在途 <= on_hand`；任何异常 → 整仓 `aborted`，不写余额 |
| 准入 | 注册表 45 与 `ADMITTED_CAPABILITIES` **完全一致**；闸门仍以隔离测试能力 `CAP-TST-999` 证伪 |

### RP-01 W5 验收（45/45）

- 入口条件：`reserved_below_transit_protection`、逐条 allocation/group 校验、跨仓 Run 不泄露拒绝。
- 统一入口六类拒绝与跨业务保护（预占↔重算↔逆向、冻结↔逆向）由 `tests/test_w5_trusted_layer.py` 覆盖。
- **F06 跨能力整体矩阵**：逆向与跨域组合由 W5 集成用例覆盖（预占 ↔ 重算 ↔ 供应商退货/报废；盘点冻结 ↔ 报废过账）。
  证据分级：生产 CapabilityClient / 直接 Service / 持久化夹具 / 真实业务闭环四类，见 W5 Handoff §三；构造预占或
  Transit 的用例不计为完整出库或移动生命周期。

### 未实施（产品层，非 RP-01 范围）

Web 前端、PDA、MCP/AI Copilot 执行面、RCS/MES 真机联调、发行形态。

| 项 | 状态 |
|---|---|
| F02 CNT-002/003/009/010 关联链授权 | **未实施**（仅前一提交的接线） |
| F04 RET-003 退货收货链 | **未实施**（仅前一提交的接线） |
| F05 RET-005 质量处理来源/目标继承 | **未实施**（仅前一提交的接线） |
| F06 九项专项验收矩阵 | **部分**（CNT-001/008/011 与冻结归属已覆盖） |

因此九项**全部保持未准入**，`ADMITTED_CAPABILITIES` 仍为 **30 项**。上一提交登记的"其余七项缺专项用例"
状态**未改变**。F01–F06 的授权边界与事务位置**无可报告结果**。

**为什么不提交半成品**：F01–F03 需要重写盘点授权的对象集合（含 `StockHold`/`StockHoldAllocation` 归属），
F05 需要验证目标身份继承；在缺少配套真实 PG 反例的情况下提交，会与 W4-2B/W4-3 已确立的
"先验证后声明"纪律冲突。

## 三、批次与验收边界（本轮裁决）

| 批次 | 范围 | 验收边界 | 状态 |
|---|---|---|---|
| **W4-0** | 安全准入门槛：可信路径 allowlist = W3 已接线 13 项，其余 32 项在 Handler 前拒绝 | 32 项拒绝（含 READ/WRITE/HIGH_RISK 各≥1）、拒绝后事实不变、13 项不失效、客户端不可扩权、HTTP 隔离回归不变 | **✅ 本轮实施** |
| **W4-1A.1** | W4-1A 定点整改（F01～F04） | 见 §二之四 | ✅ 已实施（复审 REWORK 后由 W4-1A.2 跟进） |
| **W4-1A.2** | 一致性整改（R01 HU 仓库、R02 单据单一货主） | 见 §二之五 | ✅ 已实施（复审 PASS） |
| **W4-1A-ADMIT** | 六项正式准入（13 → 19） | 见 §二之六 | ✅ 已准入（批准依据：W4-1A.2 PASS） |
| **W4-1B** | 已准入 13 项深度复核 | 见 §二之七 | ✅ 复核完成（F-01 提交裁决） |
| **W4-1B.1** | `CAP-OUT-005` 发货前置校验与过账顺序 | `_prepare_shipment()` + `tests/test_w4_1b1_ship_authorization.py` | ✅ F-01 已关闭 |
| **W4-2A** | `CAP-MD-008` / `CAP-IN-010` / `CAP-RET-001` 写能力接线 | 见 §二之八 | ✅ 已接线（复审 REWORK，由 W4-2A.1 跟进） |
| **W4-2A.1** | `CAP-RET-001` Shipment 仓库一致性与 ShipmentLine 身份链 | 见 §二之八 | ✅ 已整改（复审 PASS） |
| **W4-2A-ADMIT** | 三项正式准入（19 → 22） | 见 §二之九 | ✅ 已准入（批准依据：W4-2A.1 PASS） |
| **W4-2B** | 四项任务生命周期写能力接线 | 见 §二之十 | ✅ 已接线（复审整改 → W4-2B.1） |
| **W4-2B.1** | 取消任务的 Demand 认领归属 | 见 §二之十一 | ✅ 已整改 |
| **W4-2B.2** | F01 认领状态与前移守卫、F02 任务编号 | 见 §二之十二 | ✅ 已整改 |
| **W4-2B.3** | F01.3 幂等路径、F02 并发串行化 | 见 §二之十三 | ✅ 已整改 |
| **W4-2B.4** | 锁内授权（授权集合 = 认领集合）+ 两项并发验收 | 见 §二之十四 | ✅ 已整改 |
| **W4-2B-ADMIT** | 四项任务生命周期正式准入（22 → 26） | 见 §二之十五 | ✅ 已准入 |
| **W4-3** | 出库预占/拣货/取消 + 开始位移接线 | 见 §二之十六 | ✅ 已接线 |
| **W4-3.1** | 资源归属、集合一致性、TASK-011 精确验收 | 见 §二之十七 | ✅ 已整改 |
| **W4-3.2** | 事务内授权、任务来源、HU 关联 | 见 §二之十八 | ✅ 已实施（交错缺口由 W4-3.3 关闭） |
| **W4-3.3** | 返回路径授权、锁内条件重判、交错验证 | 见 §二之十八 | ✅ 已收口 |
| **W4-3-ADMIT** | 四项出库/移动正式准入（26 → 30） | 见 §二之十九 | **✅ 已准入** |
| **W4-1A** | 六项只读：`CAP-IN-005`、`CAP-IN-009`、`CAP-OUT-009`、`CAP-PA-006`、`CAP-RET-006`、`CAP-TASK-012` | 每项：正常 / 跨货主 / 跨仓 / 缺范围 / 复合越权 / 事实不变；列表证明 SQL 过滤 | **✅ 已实施，准入待复审** |
| **W4-1B～W4-5** | 逐批把未准入能力接入对象授权并验收（正常 + 拒绝） | 每批须具备：对象归属校验、拒绝后事实不变、真实 PG 正反例、独立复审 → **方可加入 allowlist** | **❌ 未授权** |

**准入 ≠ W4 安全认证**：加入 allowlist 只表示「该能力已通过对应批次的准入验收」，
其后的独立复审与 W4 整体结论另行判定。

## 四、特殊限制（本轮裁决要点，归档不增补）

1. **盘点整区冻结**（`CAP-CNT-001`）：冻结在授权前写 `stock_hold` ⇒ 必须在生成冻结之前完成
   货主/库位授权；不得以「事后对账」替代。
2. **混合货主任务**（`CAP-PA-005`、`CAP-MV-001` 已实现规则）：任务授权必须覆盖**全部** TaskLine
   涉及的货主/库位/HU，任一越权整笔拒绝；不得以抽样单行判定。
3. **整仓库存重建**（`CAP-INV-015/016`）：`rebuild_reserved(warehouse_id)` 跨货主扫描，
   在引入货主范围前**不得**在可信路径开放（当前由准入闸门阻断）。
4. **逆向单据审批**（`CAP-RET-002/004`、`CAP-CNT-009`、`CAP-MV-002`、`CAP-IN-011`、`CAP-INV-016`）：
   `approval_scope_fields` 只绑定批准对象，**不构成**调用者对象授权，二者必须叠加。

## 五、暂不能安全执行的路径（当前由准入闸门阻断）

- **直接库存过账且无任何授权调用**：`CAP-CNT-010`、`CAP-RET-003/004/005`、`CAP-OUT-004`。
- **授权前即产生库存副作用**：`CAP-CNT-001`（冻结）。
- **按仓库返回全部货主数据**：`CAP-IN-005`、`CAP-PA-006`、`CAP-INV-015/016`。
- **跨货主视图无过滤**：`CAP-OUT-009`、`CAP-CNT-008`、`CAP-RET-006`、`CAP-TASK-012`、`CAP-IN-009`。
- **执行权转移类**：`CAP-TASK-004`（接管）、`CAP-TASK-011`（开始位移）。

## 六、Design Blocker（Pi 报告，等待裁决，不自行改矩阵）

| # | 问题 | 源码证据 | 影响 |
|---|---|---|---|
| DB-1 | 指令要求「45 项逐项授权关系」并保留「W4-0～W4-5 批次与验收边界」，但**未给出每项能力所属批次** | 本轮指令 §A.3 只界定批次存在与 W4-0 范围 | 表中「批次」列一律「待裁决」，不代填 |
| DB-2 | 「对象关联」的权威归属维度（单据 / 任务 / HU / 身份 / 库位）未逐项指定 | 各 Service 签名不一致（218 函数仅 4 个带 scope） | 未接线能力仅记录现状，不预设归属规则 |
| DB-3 | `CAP-CNT-001` 的冻结写入发生在授权之前，任何 handler 层校验都无法「先授权后冻结」 | `count_service.create_count_plan` 内直接写 `stock_hold` | 该能力可能需要 service 层改造，超出 handler 接线范畴 |
| DB-4 | `CAP-INV-015/016` 为整仓操作，`rebuild_reserved` 无货主参数 | `reservation_service.rebuild_reserved(warehouse_id, …)` | 需先决定是否允许跨货主重建 |
