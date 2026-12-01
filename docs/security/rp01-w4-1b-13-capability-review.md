# RP-01 W4-1B — 已准入 13 项 Capability 深度安全复核

> 基线 `46c23b4269de5941963399a57f9cdb48113723e4`。**本文件是复核与证据，不新增授权规则、
> 不修改授权模型、不改动准入名单（仍 19 项）。** 逐项链路：Contract → Handler → Service →
> 实际数据库访问/副作用 → 响应/审计。

## 一、不变量核对矩阵

| # | 不变量 | 13 项现状 | 证据 |
|---|---|---|---|
| 1 | 动作权限不能代替对象归属 | ✅ | `authorise()` 只做权限；每一项另有对象/参数/SQL 校验（下表） |
| 2 | 库存数据需仓库 + 货主双维 | ✅ | `_require_stock_scope()`（`authorization.py`）；`CAP-MD-001`/`CAP-INV-014`/`CAP-HU-007` 均双维 |
| 3 | 单据全部明细符合归属 | ✅ | `CAP-IN-007/008` 由 service 逐行校验；`CAP-OUT-002` 分配按 `order.owner_id` 取库存 |
| 4 | 任务检查全部行/身份/库位/HU | ✅ | `authorize_task()`（`authorization.py:524`） |
| 5 | HU 仓库与货主与业务对象一致 | ✅ | `authorize_hu()` + `inbound_service` 的 D-2 规则（`inbound_service.py:855-864`） |
| 6 | 授权先于副作用 | ✅ | handler 在调用 service 前完成校验（下表 handler 行号） |
| 7 | 执行集合 ⊆ 授权集合 | ✅（含 1 项**隐式**防线，见 F-01） | `CAP-OUT-002` 候选按 owner 过滤；`CAP-OUT-005` 由预留履行规则兜底 |
| 8 | 拒绝后事实不变；审计不泄露他人 | ✅ | 每个反例均断言 `facts` 不变；`audit_event` 不含其他货主 id |
| 9 | 复合响应不泄露未授权嵌套对象 | ✅ | `CAP-HU-007` 嵌套内容按 `owner_id` 过滤（`hu_service.py:488-493`） |
| 10 | 并发行为据实记录 | ✅（单线程测试**不**证明并发安全） | 见 §四 |

## 二、逐项链路

| Capability | Handler | Service | 实际数据库访问 / 副作用 | 授权位置 |
|---|---|---|---|---|
| `CAP-MD-001` | `contracts.py:2174` | `inventory_service.stock_by_product(scope=)` | 读 `StockBalance` JOIN `InventoryIdentity`（SQL 谓词双维） | `_require_scope()` |
| `CAP-INV-014` | `:2182` | `inventory_service.available` | 读余额/冻结/预占/在途 | `_authorize(Location)` + `_authorize(InventoryIdentity)` |
| `CAP-HU-007` | `:2212` | `hu_service.contents` | 读 `StockLedger` 汇总 + `InventoryIdentity`；`include_nested` 走 `descendants()` | HU 查询 SQL 内过滤（`DataScope.apply`） |
| `CAP-IN-006` | `:2354` | `inbound_service.create_inbound_order` / `dispatch_inbound_order` | 写 `InboundOrder`/`InboundLine` | `assert_warehouse` + `assert_owner`（参数级） |
| `CAP-IN-007` | `:2389` | `create_receipt` / `register_arrival` | 写 `Receipt`/`ReceiptLine` | `_authorize(InboundOrder)` + `_authorize(dock Location)`；service 再验 dock 仓库（`:408`） |
| `CAP-IN-008` | `:2424` | `confirm_receipt_line` | 写 `StockLedger`/`StockBalance`/`ReceiptHuAllocation`/`ReceiptVariance`（**有过账副作用**） | `_authorize(ReceiptLine)` + 逐 `_authorize(HandlingUnit)`；service D-2 验 HU 仓库+货主（`:855-864`） |
| `CAP-PA-004` | `:2536` | `task_service.create_putaway_tasks` | 写 `WarehouseTask`/`TaskLine`，改 `PutawayDemand.state` | `authorize_putaway_demands`（候选集与执行集对齐） |
| `CAP-PA-005` | `:2600` | `task_service.post_task` | **过账**：`StockLedger`/`StockBalance`、任务状态 | `authorize_task`（全行/库位/HU） |
| `CAP-MV-001` | `:2691` | `transfer_service.post_transfer_task` | **过账**：在途结算、余额 | `authorize_task` |
| `CAP-MV-003` | `:2660` | `transfer_service.create_transfer_task` | 写 `WarehouseTask`/`TaskLine` | `authorize_transfer_order`（`authorization.py:578`） |
| `CAP-OUT-001` | `:2763` | `outbound_service.create_outbound_order` | 写 `OutboundOrder`/`OutboundLine`；校验 staging 库位仓库 | `assert_warehouse` + `assert_owner` |
| `CAP-OUT-002` | `:2794` | `outbound_service.allocate_order` | 写 `OutboundAllocation`/`OutboundAllocationCommand`；`acquire_scope_lock` | `_authorize(OutboundOrder)`；候选按 `owner_id=order.owner_id` |
| `CAP-OUT-005` | `:2841` | `outbound_service.ship` | **过账**：`−q @ STAGE`，履行 `ReservationAllocation`，写 `StagingBinding.shipped_qty` | `_authorize(Shipment → OutboundOrder)`；service `_assert_binding_belongs`（`:898`） |

## 三、复核证据（真实 PostgreSQL，`tests/test_w4_1b_capability_review.py`，16 项）

两仓库 × 两货主 × 同 SKU；单据含合法/越权明细；多行任务第二行越权；HU 跨货主/跨仓。

| 测试 | 断言 |
|---|---|
| `test_hu007_nested_child_of_another_owner_leaks_nothing` | 合法父 HU 下挂**他人货主**的 tote（含 7 EA），`include_nested=True` 返回的身份货主 ⊆ 本人，数量仍 40（**嵌套不放大授权**） |
| `test_hu007_foreign_root_hu_is_refused` | 他人根 HU → `SCOPE_VIOLATION` |
| `test_md001_never_aggregates_across_owners` | 只返回本货主 40 EA，不跨货主汇总 |
| `test_inv014_requires_both_dimensions` | 本仓库位 + 他人身份 → 拒绝 |
| `test_in006_permits_only_in_scope_document` | 合法可建单；越权 owner → 拒绝且事实不变 |
| `test_in007_dock_of_another_warehouse_is_refused_by_the_service` | handler 对象授权先拒（`SCOPE_VIOLATION`）；**直接调用 service** 亦被 `_check_dock` 拒绝（双层） |
| `test_in008_hu_of_another_owner_is_refused_even_when_both_owners_are_in_scope` | **同时持有两货主**也不接受错配 HU（service `ReceiptRuleError`），无过账 |
| `test_task_with_second_line_of_another_owner_is_refused[CAP-PA-005]` / `[CAP-MV-001]` | 第二行他人货主 → 拒绝，余额/流水/分配计数不变 |
| `test_pa005_legal_task_still_posts` | 加严后合法任务仍能过账（`posted_lines` 非空） |
| `test_mv003_transfer_order_line_of_another_owner_is_refused_before_task` | 建任务前拒绝，`WarehouseTask` 计数不变 |
| `test_out002_allocates_only_the_order_owners_stock` | 分配身份货主集合 == `{order.owner}` |
| `test_out005_foreign_binding_is_refused_and_stock_stays` | 绑定指向他货主身份 → `OutboundError`，**无过账**，事实不变 |
| `test_out001_out005_legal_flow_still_ships` | 合法流程分配正常 |
| `test_refusal_audit_names_the_principal_but_no_foreign_owner` | 审计含 principal 与 `SCOPE_VIOLATION`，**不含他人 owner id** |
| `test_concurrency_behaviour_is_documented_not_assumed` | 仅断言存在 `acquire_scope_lock` / `_lock_target_locations`，**不声称并发已验证** |

## 四、并发（不变量 10，据实）

- `outbound_service.allocate_order` / `ship`、`task_service.post_task` 等在**写路径**调用
  `services/locks.py::acquire_scope_lock`（仓库级 exclusive advisory lock）；
- 任务服务对目标库位按 id 升序取行锁（`_lock_target_locations`）；
- 预占/履行使用 `with_for_update()` 的行锁查询（`ship` 内 `fulfil_stmt`）。
- **本节与上面的 16 项测试都不能证明并发安全**；并发证据独立存在于
  `tests/test_concurrency.py`（P0004.3-C），本复核未重新运行并发场景，也未新增并发主张。

## 五、发现的缺陷（提交裁决，不自行改规则）

### F-01 · `CAP-OUT-005` 发货未显式校验绑定身份的货主归属 —— **已修复（W4-1B.1）**

**状态：CLOSED**（基线 `174c607` 复审认定 F-01 为阻断问题，W4-1B.1 已整改）。整改内容见 §七。

整改前的记录（保留供追溯）：

- **代码位置**：`services/outbound_service.py:931`（`ship`）→ `_assert_binding_belongs`（`:898`）。
  该校验覆盖 binding→outbound line→order 链、shipment line 与 binding 的身份一致性、
  staging 库位仓库；**未显式校验** `InventoryIdentity.owner_id == OutboundOrder.owner_id`。
- **反例**：构造成熟数据（binding 指向他货主身份 + 该身份在 STAGE 有余额 + 调用者同时持有两货主
  + 订单已预占）→ `CAP-OUT-005` 被 `OutboundError: shipment line 1 needs 5.0000 of reserved stock
  but the order's reservation covers only 0.0000` 拒绝，**无过账**（见
  `test_out005_foreign_binding_is_refused_and_stock_stays`）。
- **为何仍不构成可达缺陷**：`allocate_order` 的候选按 `owner_id=order.owner_id` 取库存，
  发货又强制履行**本单自己的**预留组；他货主身份没有本单预留，因此被下游规则拦住。
- **可能的副作用（若未来放宽预留规则）**：会以本单名义扣减他货主在 STAGE 的库存，
  且过账身份归属他货主 → 跨货主库存变动。
- **是否影响准入资格**：**不影响**当前准入（不可达，且有双层防护）；但**建议**（待裁决）
  在 `_assert_binding_belongs` 增加显式货主一致性校验，使其与
  `CAP-RET-006`/`authorize_hu()` 的口径统一。**本轮未实施**，因属规则新增。

### O-01 · 商品 (`Product.owner_id`) 归属不参与单据校验（**观察，非缺陷**）

- `Product.owner_id` 在模型上可空，`create_inbound_order`（`inbound_service.py:251`）与
  `create_outbound_order`（`outbound_service.py:114`）只校验商品存在。
- 由于商品可跨货主共用，**当前没有"商品归属"这条授权规则**；本复核不主张新增。
  若后续确需按商品归属授权，应作为独立裁决。

## 七、W4-1B.1 整改：发货前置校验与过账顺序

**问题（复审认定）**：A) 发货未显式校验"绑定身份货主 == 单据货主"等关联一致性；
B) 原实现**逐行边验证边过账**，第 N 行失败时前 N-1 行已产生 `StockLedger`/`StockBalance` 变动，
只能依赖调用方 `rollback()` 回滚——这不构成前置校验。

**修正前后的执行顺序**

| 阶段 | 修正前（`ship`） | 修正后（`ship`） |
|---|---|---|
| 1 | `acquire_scope_lock` | `acquire_scope_lock` |
| 2 | 逐行：`_assert_binding_belongs` → **立即 `post()`** → 履行预留 → 更新绑定/明细 | `_prepare_shipment()`：**整批**校验并**一次性规划预留切片**（`with_for_update()`，按 id 升序锁定） |
| 3 | 下一行…（任一失败已留 Posting） | 全部行通过后才进入 Phase 2 |
| 4 | — | Phase 2：逐行 `post()` + 按**已规划的切片**履行预留 + 更新事实 |
| 5 | 更新 Shipment/Order 状态 + 审计 | 同（未变） |

**新增校验（`_prepare_shipment`，`services/outbound_service.py`）**

1. `Shipment.warehouse_id == OutboundOrder.warehouse_id`；
2. binding → outbound line → order 链（沿用 `_assert_binding_belongs`）；
3. `InventoryIdentity` 存在，且 `owner_id == order.owner_id`；
4. `binding.allocation_id` → 有效 `OutboundAllocation`，属于**本单**的 `OutboundLine`；
5. `allocation.identity_id == binding.identity_id`；
6. 预留组存在、`source_type='outbound_allocation'`、`source_id == allocation.id`、状态可用于履行；
7. 非空 HU 存在，且 `owner_id == order.owner_id`、`warehouse_id == order.warehouse_id`；
8. `binding.remaining >= line.qty`；
9. 预留切片**按行顺序分配一次**，同一 `ReservationAllocation` 的剩余量在多行之间**净额扣减**（不重复计数）；
10. 任一行失败 → `OutboundError`，**Phase 2 未开始，零 Posting**。

未改 Posting Core、预留语义、Shipment 生命周期与幂等规则；未在 Service 内新增 `commit()`。

**验收**：`backend/tests/test_w4_1b1_ship_authorization.py`（真实 PG，11 项）覆盖
身份属他货主、绑定/分配身份不一致、预留组非本单、HU 跨货主/跨仓、第二行越权导致首行不过账、
同一绑定两行超额、合法 `allocate→reserve→pick→ship` 闭环（余额/流水/预留履行/Shipment 状态）、
重放不重复扣减、拒绝时 session 未 rollback 即事实不变、准入与隔离保持。测试断言
`StockLedger`/`StockBalance`/`PostingCommand`/`ReservationAllocation`/`StagingBinding`/`Shipment` 事实，
不以异常类型为唯一依据。

## 六、结论

- 13 项在**1–9 项不变量**上均有代码位置与真实 PG 证据支撑；无发现可达的越权路径。
- **F-01 已于 W4-1B.1 关闭**（发货前置校验 + 先验证后过账）；**O-01 仍为观察项**，未主张新增规则。
- 正式 allowlist **仍为 19 项**。
