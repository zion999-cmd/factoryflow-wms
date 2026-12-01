# RP-01 W4 — 45 项 Capability 授权接线事实清单

> **状态：W4 Inventory Only / Not Implemented。** 本文件只记录源码事实，**不定义授权规则**、
> 不提出权限架构、不改业务代码、不做 W4 接线。基线 `f5cad4baa0b1f504c13a2af121fcd680fae89981`。

事实来源：`factoryflow.capabilities.contracts.build_registry()` 契约对象、`make_handlers()` 源码、
`factoryflow.services.*` 的 `inspect.signature`、`backend/tests/` 中能力 ID 的出现位置。

**统计（客观，脚本按契约与源码计算）**：45 项 = **已接线 13 项** + **未接线 32 项**；
**HIGH_RISK 6 项**（`CAP-CNT-009`、`CAP-IN-011`、`CAP-INV-016`、`CAP-MV-002`、`CAP-RET-002`、
`CAP-RET-004`，均带 `approval_scope_fields`）；`backend/tests/` 中**直接引用能力 ID** 的 **23 项**，
**无任何引用**的 **22 项**。

## 一、总览

| Capability | Side Effect | 动作权限 | W3 授权 | 审批绑定字段 | 测试引用 |
|---|---|---|---|---|---|
| `CAP-CNT-001` | WRITE | `count.write` | ❌ 未接线 | — | ❌ |
| `CAP-CNT-002` | WRITE | `count.execute` | ❌ 未接线 | — | ❌ |
| `CAP-CNT-003` | WRITE | `count.review` | ❌ 未接线 | — | ❌ |
| `CAP-CNT-008` | READ | `count.read` | ❌ 未接线 | — | ❌ |
| `CAP-CNT-009` | HIGH_RISK | `count.approve` | ❌ 未接线 | `variance_id` | ❌ |
| `CAP-CNT-010` | WRITE | `count.post` | ❌ 未接线 | — | ❌ |
| `CAP-CNT-011` | WRITE | `count.write` | ❌ 未接线 | — | ❌ |
| `CAP-HU-007` | READ | `stock.read` | ✅ 已接线 | — | ✅ |
| `CAP-IN-005` | READ | `inbound.read` | ❌ 未接线 | — | ✅ |
| `CAP-IN-006` | WRITE | `inbound.write` | ✅ 已接线 | — | ✅ |
| `CAP-IN-007` | WRITE | `inbound.receive` | ✅ 已接线 | — | ✅ |
| `CAP-IN-008` | WRITE | `inbound.receive` | ✅ 已接线 | — | ✅ |
| `CAP-IN-009` | READ | `inbound.read` | ❌ 未接线 | — | ✅ |
| `CAP-IN-010` | WRITE | `inbound.decide` | ❌ 未接线 | — | ✅ |
| `CAP-IN-011` | HIGH_RISK | `inbound.decide.over_receipt` | ❌ 未接线 | `variance_id` | ✅ |
| `CAP-INV-014` | READ | `stock.read` | ✅ 已接线 | — | ✅ |
| `CAP-INV-015` | DRAFT | `stock.read, stock.reconcile` | ❌ 未接线 | — | ✅ |
| `CAP-INV-016` | HIGH_RISK | `stock.reconcile, stock.reconcile.apply` | ❌ 未接线 | `run_id`, `digest`, `mismatch_count` | ✅ |
| `CAP-MD-001` | READ | `stock.read` | ✅ 已接线 | — | ✅ |
| `CAP-MD-008` | DRAFT | `masterdata.write` | ❌ 未接线 | — | ✅ |
| `CAP-MV-001` | WRITE | `task.post` | ✅ 已接线 | — | ✅ |
| `CAP-MV-002` | HIGH_RISK | `task.compensate` | ❌ 未接线 | `task_id` | ❌ |
| `CAP-MV-003` | WRITE | `task.write` | ✅ 已接线 | — | ❌ |
| `CAP-OUT-001` | WRITE | `outbound.write` | ✅ 已接线 | — | ❌ |
| `CAP-OUT-002` | WRITE | `outbound.allocate` | ✅ 已接线 | — | ❌ |
| `CAP-OUT-003` | WRITE | `outbound.reserve` | ❌ 未接线 | — | ❌ |
| `CAP-OUT-004` | WRITE | `task.execute, task.post` | ❌ 未接线 | — | ❌ |
| `CAP-OUT-005` | WRITE | `outbound.ship` | ✅ 已接线 | — | ❌ |
| `CAP-OUT-008` | WRITE | `outbound.cancel` | ❌ 未接线 | — | ❌ |
| `CAP-OUT-009` | READ | `outbound.read` | ❌ 未接线 | — | ❌ |
| `CAP-PA-004` | WRITE | `task.write` | ✅ 已接线 | — | ✅ |
| `CAP-PA-005` | WRITE | `task.post` | ✅ 已接线 | — | ✅ |
| `CAP-PA-006` | READ | `task.read` | ❌ 未接线 | — | ✅ |
| `CAP-RET-001` | WRITE | `return.write` | ❌ 未接线 | — | ❌ |
| `CAP-RET-002` | HIGH_RISK | `return.supplier` | ❌ 未接线 | `document_id` | ✅ |
| `CAP-RET-003` | WRITE | `return.receive` | ❌ 未接线 | — | ❌ |
| `CAP-RET-004` | HIGH_RISK | `return.scrap` | ❌ 未接线 | `document_id` | ✅ |
| `CAP-RET-005` | WRITE | `return.quality` | ❌ 未接线 | — | ❌ |
| `CAP-RET-006` | READ | `return.read` | ❌ 未接线 | — | ❌ |
| `CAP-TASK-004` | WRITE | `task.execute` | ❌ 未接线 | — | ✅ |
| `CAP-TASK-008` | WRITE | `task.write` | ❌ 未接线 | — | ✅ |
| `CAP-TASK-009` | WRITE | `task.write` | ❌ 未接线 | — | ✅ |
| `CAP-TASK-010` | WRITE | `task.execute` | ❌ 未接线 | — | ✅ |
| `CAP-TASK-011` | WRITE | `task.execute` | ❌ 未接线 | — | ❌ |
| `CAP-TASK-012` | READ | `task.read` | ❌ 未接线 | — | ❌ |

## 二、逐项事实

### `CAP-CNT-001` — Open count plan (freezes the area)

- **Side Effect**：`write`；**动作权限**：`count.write`
- **Handler**：`make_handlers().open_count_plan`
- **调用的业务 Service**：`count_service.create_count_plan`
- **输入引用**：`plan_no`, `warehouse_id`, `locations`, `method`, `review_threshold`, `note`
- **涉及对象引用**：`locations`, `plan_id`, `warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `count_service.create_count_plan` 只接收 `warehouse_id`，签名**无 scope 参数**；`locations` 可由调用方自报跨货主范围
  - 该路径在授权前即写 `stock_hold`（冻结），库存副作用早于对象归属校验

### `CAP-CNT-002` — Record a count result

- **Side Effect**：`write`；**动作权限**：`count.execute`
- **Handler**：`make_handlers().record_count_result`
- **调用的业务 Service**：`count_service.record_count`
- **输入引用**：`plan_id`, `location_id`, `identity_id`, `counted_qty`, `command_ref`, `uom`, `counted_by`, `evidence_ref`, `recount`
- **涉及对象引用**：`identity_id`, `location_id`, `plan_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `record_count(plan_id, location_id, identity_id, …)` 无对象归属校验：同一计划内他人货主身份可被记录

### `CAP-CNT-003` — Review a variance

- **Side Effect**：`write`；**动作权限**：`count.review`
- **Handler**：`make_handlers().review_count_variance`
- **调用的业务 Service**：`count_service.review_variance`
- **输入引用**：`variance_id`, `reviewed_by`, `reason_code`, `evidence_ref`, `accept`
- **涉及对象引用**：`variance_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `review_variance(variance_id)` 仅按 id 定位，货主归属需经 CountScope→identity 推导，handler 未做

### `CAP-CNT-008` — Query count plan and evidence

- **Side Effect**：`read`；**动作权限**：`count.read`
- **Handler**：`make_handlers().query_count_plan`
- **调用的业务 Service**：`count_service.plan_view`
- **输入引用**：`plan_id`
- **涉及对象引用**：`plan_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `plan_view(plan_id)` 返回整计划（含全部库位/身份），**无 SQL 范围过滤**

### `CAP-CNT-009` — Approve an adjustment (authorised)

- **Side Effect**：`high_risk`；**动作权限**：`count.approve`
- **Handler**：`make_handlers().approve_count_adjustment`
- **调用的业务 Service**：`count_service.approve_adjustment`
- **输入引用**：`variance_id`, `command_ref`, `reason`
- **涉及对象引用**：`variance_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：✅ `_require_approval` + `approval_scope_fields=['variance_id']`
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `approve_adjustment(variance_id)` 有 `ApprovalGrant(variance_id)`，但**无对象授权**：可批准他人货主的差异

### `CAP-CNT-010` — Post a count adjustment

- **Side Effect**：`write`；**动作权限**：`count.post`
- **Handler**：`make_handlers().post_count_adjustment`
- **调用的业务 Service**：`count_service.post_adjustment`
- **输入引用**：`adjustment_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `post_adjustment(adjustment_id)` 直接过账库存，**handler 内无任何授权调用**——未接线写路径中风险最高

### `CAP-CNT-011` — Close or cancel a count plan

- **Side Effect**：`write`；**动作权限**：`count.write`
- **Handler**：`make_handlers().close_count_plan`
- **调用的业务 Service**：`count_service.cancel_plan`, `count_service.close_plan`
- **输入引用**：`plan_id`, `close`, `reason`
- **涉及对象引用**：`plan_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `close_plan`/`cancel_plan` 按 `plan_id`，无授权；关闭会释放冻结

### `CAP-HU-007` — Query HU contents

- **Side Effect**：`read`；**动作权限**：`stock.read`
- **Handler**：`make_handlers().query_hu_contents`
- **调用的业务 Service**：`hu_service.contents`
- **输入引用**：`hu_code`, `include_nested`
- **涉及对象引用**：`hu_code`
- **W3 授权**：✅ `_require_scope()` + `DataScope.apply()` 直接过滤 HU 查询（SQL 谓词）
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_object_authorization.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-IN-005` — Query inbound documents

- **Side Effect**：`read`；**动作权限**：`inbound.read`
- **Handler**：`make_handlers().query_inbound`
- **调用的业务 Service**：`inbound_service.pending_putaway`, `inbound_service.receipt_view`
- **Handler 内直接读取对象**：`session.get(InboundOrder)`
- **输入引用**：`receipt_id`, `inbound_order_id`, `warehouse_id`
- **涉及对象引用**：`inbound_order_id`, `line_no`, `order_no`, `owner_id`, `product_id`, `receipt_id`, `warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_domain_hardening.py`, `backend/tests/test_inbound_capabilities.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - 三分支均无过滤：`receipt_view`、`inbound_order` 直读、`pending_putaway(warehouse_id)` 返回该仓**全部货主**的需求

### `CAP-IN-006` — Create inbound order (demand)

- **Side Effect**：`write`；**动作权限**：`inbound.write`
- **Handler**：`make_handlers().create_inbound_order`
- **调用的业务 Service**：`inbound_service.create_inbound_order`, `inbound_service.dispatch_inbound_order`
- **输入引用**：`order_no`, `owner_id`, `warehouse_id`, `kind`, `supplier_ref`, `note`, `dispatch`, `lines`
- **涉及对象引用**：`inbound_order_id`, `line_no`, `order_no`, `owner_id`, `product_id`, `warehouse_id`
- **W3 授权**：✅ `assert_warehouse(payload.warehouse_id)` + `assert_owner(payload.owner_id)`（参数级）
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_inbound_capabilities.py`, `backend/tests/test_object_authorization.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-IN-007` — Register arrival

- **Side Effect**：`write`；**动作权限**：`inbound.receive`
- **Handler**：`make_handlers().register_arrival`
- **调用的业务 Service**：`inbound_service.create_receipt`, `inbound_service.register_arrival`
- **Handler 内直接读取对象**：`session.get(InboundOrder, Location)`
- **输入引用**：`receipt_no`, `inbound_order_id`, `dock_location_id`, `supplier_ref`, `note`
- **涉及对象引用**：`inbound_order_id`, `receipt_id`
- **W3 授权**：✅ `_authorize(InboundOrder)` + `_authorize(dock Location)`（对象级）
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_inbound_capabilities.py`, `backend/tests/test_object_authorization.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-IN-008` — Confirm receipt line

- **Side Effect**：`write`；**动作权限**：`inbound.receive`
- **Handler**：`make_handlers().confirm_receipt_line`
- **调用的业务 Service**：`inbound_service.confirm_receipt_line`
- **Handler 内直接读取对象**：`session.get(HandlingUnit, ReceiptLine)`；`session.execute` 1 处
- **输入引用**：`receipt_id`, `line_no`, `qty`, `command_ref`, `lot_code`, `quality_status`, `note`, `hu_allocations`
- **涉及对象引用**：`hu_id`, `line_no`, `receipt_id`, `receipt_line_id`
- **W3 授权**：✅ `_authorize(ReceiptLine)` + 逐 `_authorize(HandlingUnit)`（对象级）
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_inbound_capabilities.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-IN-009` — Query receipt variances

- **Side Effect**：`read`；**动作权限**：`inbound.read`
- **Handler**：`make_handlers().query_variances`
- **调用的业务 Service**：`inbound_service.open_variances`
- **输入引用**：`receipt_id`, `variance_id`
- **涉及对象引用**：`receipt_id`, `variance_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_inbound_capabilities.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `open_variances(...)` 无授权/无过滤

### `CAP-IN-010` — Decide a receipt variance

- **Side Effect**：`write`；**动作权限**：`inbound.decide`
- **Handler**：`make_handlers().decide_variance`
- **调用的业务 Service**：`inbound_service.adjudicate_variance`
- **输入引用**：`variance_id`, `reason_code`, `note`
- **涉及对象引用**：`variance_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_inbound_capabilities.py`, `backend/tests/test_inbound_receiving.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `adjudicate_variance(variance_id)` 仅按 id，无货主校验

### `CAP-IN-011` — Accept over-receipt (authorised)

- **Side Effect**：`high_risk`；**动作权限**：`inbound.decide.over_receipt`
- **Handler**：`make_handlers().accept_over_receipt`
- **调用的业务 Service**：`inbound_service.adjudicate_variance`
- **输入引用**：`variance_id`, `reason`, `note`
- **涉及对象引用**：`variance_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：✅ `_require_approval` + `approval_scope_fields=['variance_id']`
- **测试位置**：`backend/tests/test_counting.py`, `backend/tests/test_domain_hardening.py`, `backend/tests/test_inbound_capabilities.py`, `backend/tests/test_inbound_receiving.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）

### `CAP-INV-014` — Query available quantity

- **Side Effect**：`read`；**动作权限**：`stock.read`
- **Handler**：`make_handlers().query_available`
- **调用的业务 Service**：`inventory_service.available`
- **Handler 内直接读取对象**：`session.get(InventoryIdentity, Location)`
- **输入引用**：`location_id`, `identity_id`, `protected_free`
- **涉及对象引用**：`identity_id`, `location_id`
- **W3 授权**：✅ `_require_scope()` + `_authorize(Location)` + `_authorize(InventoryIdentity)`（对象级（库位仓库 + 身份货主））
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_domain_foundation.py`, `backend/tests/test_object_authorization.py`, `backend/tests/test_security_context.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-INV-015` — Rebuild reserved (dry run)

- **Side Effect**：`draft`；**动作权限**：`stock.read, stock.reconcile`
- **Handler**：`make_handlers().rebuild_dry`
- **调用的业务 Service**：`reservation_service.rebuild_reserved`, `reservation_service.record_run`
- **输入引用**：`warehouse_id`, `threshold`
- **涉及对象引用**：`warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_domain_hardening.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `rebuild_reserved(warehouse_id)` 整仓扫描，**跨货主读取全部余额**

### `CAP-INV-016` — Rebuild reserved (authorised apply)

- **Side Effect**：`high_risk`；**动作权限**：`stock.reconcile, stock.reconcile.apply`
- **Handler**：`make_handlers().rebuild_apply`
- **调用的业务 Service**：`reservation_service.rebuild_reserved`, `reservation_service.record_run`
- **输入引用**：`warehouse_id`, `threshold`, `reason`, `approved_run_id`, `approved_digest`, `approved_mismatch_count`, `authorized_by`
- **涉及对象引用**：`warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：✅ `_require_approval` + `approval_scope_fields=['run_id', 'digest', 'mismatch_count']`
- **测试位置**：`backend/tests/test_domain_foundation.py`, `backend/tests/test_domain_hardening.py`, `backend/tests/test_inbound_capabilities.py`, `backend/tests/test_inbound_receiving.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - 同 dry-run，且为 HIGH_RISK 写：批准绑 `run_id/digest/mismatch_count`，但**无货主范围**

### `CAP-MD-001` — Query product stock

- **Side Effect**：`read`；**动作权限**：`stock.read`
- **Handler**：`make_handlers().query_product_stock`
- **调用的业务 Service**：`inventory_service.stock_by_product`
- **输入引用**：`product_id`, `owner_id`
- **涉及对象引用**：`owner_id`, `product_id`
- **W3 授权**：✅ `_require_scope()` + `inventory_service.stock_by_product(scope=)`（SQL 谓词（仓库 + 货主双维度））
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_domain_foundation.py`, `backend/tests/test_domain_hardening.py`, `backend/tests/test_object_authorization.py`, `backend/tests/test_security_context.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-MD-008` — Create inventory zone

- **Side Effect**：`draft`；**动作权限**：`masterdata.write`
- **Handler**：`make_handlers().create_zone`
- **调用的业务 Service**：`masterdata_service.create_zone`
- **输入引用**：`warehouse_id`, `code`, `name`, `kind`
- **涉及对象引用**：`warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_domain_foundation.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `create_zone(warehouse_id, code, name, kind)` 无仓库范围校验（W3 未接线）

### `CAP-MV-001` — Post transfer (conserving movement)

- **Side Effect**：`write`；**动作权限**：`task.post`
- **Handler**：`make_handlers().post_transfer`
- **调用的业务 Service**：`transfer_service.post_transfer_task`
- **Handler 内直接读取对象**：`session.get(WarehouseTask)`
- **输入引用**：`task_id`
- **涉及对象引用**：`task_id`
- **W3 授权**：✅ `authorize_task(...)`（对象级（全行））
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_object_authorization.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-MV-002` — Compensate a posted movement

- **Side Effect**：`high_risk`；**动作权限**：`task.compensate`
- **Handler**：`make_handlers().compensate_movement`
- **调用的业务 Service**：`transfer_service.compensate_transfer_task`
- **输入引用**：`task_id`, `reason`
- **涉及对象引用**：`task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：✅ `_require_approval` + `approval_scope_fields=['task_id']`
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `compensate_transfer_task(task_id)` 无授权；HIGH_RISK 批准绑 `task_id`，任务归属未校验

### `CAP-MV-003` — Create transfer task

- **Side Effect**：`write`；**动作权限**：`task.write`
- **Handler**：`make_handlers().create_transfer_task`
- **调用的业务 Service**：`transfer_service.create_transfer_task`
- **Handler 内直接读取对象**：`session.get(TransferOrder)`
- **输入引用**：`order_id`, `task_no`
- **涉及对象引用**：`order_id`, `task_id`
- **W3 授权**：✅ `authorize_transfer_order(...)`（对象级（真实字段 + 逐行 + HU））
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-OUT-001` — Create outbound order

- **Side Effect**：`write`；**动作权限**：`outbound.write`
- **Handler**：`make_handlers().create_outbound_order`
- **调用的业务 Service**：`outbound_service.create_outbound_order`
- **输入引用**：`order_no`, `warehouse_id`, `owner_id`, `customer_ref`, `staging_location_id`, `note`, `lines`
- **涉及对象引用**：`order_id`, `order_no`, `owner_id`, `product_id`, `warehouse_id`
- **W3 授权**：✅ `assert_warehouse` + `assert_owner`（参数级）
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-OUT-002` — Allocate outbound demand

- **Side Effect**：`write`；**动作权限**：`outbound.allocate`
- **Handler**：`make_handlers().allocate_outbound`
- **调用的业务 Service**：`outbound_service.allocate_order`
- **Handler 内直接读取对象**：`session.get(OutboundOrder)`
- **输入引用**：`order_id`, `command_ref`, `lines`
- **涉及对象引用**：`order_id`
- **W3 授权**：✅ `_authorize(OutboundOrder)`（对象级）
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-OUT-003` — Reserve allocated stock

- **Side Effect**：`write`；**动作权限**：`outbound.reserve`
- **Handler**：`make_handlers().reserve_outbound`
- **调用的业务 Service**：`outbound_service.reserve_order`
- **输入引用**：`order_id`, `command_ref`
- **涉及对象引用**：`order_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `reserve_order(order_id)` 无授权；预占产生库存预留

### `CAP-OUT-004` — Confirm and post a pick

- **Side Effect**：`write`；**动作权限**：`task.execute, task.post`
- **Handler**：`make_handlers().pick_outbound`
- **调用的业务 Service**：`outbound_service.confirm_pick_line`, `outbound_service.post_pick_task`
- **输入引用**：`task_id`, `line_no`, `qty`, `note`, `evidence`
- **涉及对象引用**：`line_no`, `task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `confirm_pick_line(task_id,…)` / `post_pick_task(task_id)` 无授权；拣货过账写库位余额

### `CAP-OUT-005` — Ship staged stock

- **Side Effect**：`write`；**动作权限**：`outbound.ship`
- **Handler**：`make_handlers().ship_outbound`
- **调用的业务 Service**：`outbound_service.ship`
- **Handler 内直接读取对象**：`session.get(OutboundOrder, Shipment)`
- **输入引用**：`shipment_id`
- **涉及对象引用**：`shipment_id`
- **W3 授权**：✅ `_authorize(Shipment → OutboundOrder)`（对象级（经单据推导））
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-OUT-008` — Cancel outbound order

- **Side Effect**：`write`；**动作权限**：`outbound.cancel`
- **Handler**：`make_handlers().cancel_outbound`
- **调用的业务 Service**：`outbound_service.cancel_outbound_order`
- **输入引用**：`order_id`, `reason`
- **涉及对象引用**：`order_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `cancel_outbound_order(order_id)` 无授权；取消释放预占

### `CAP-OUT-009` — Query outbound order and bindings

- **Side Effect**：`read`；**动作权限**：`outbound.read`
- **Handler**：`make_handlers().query_outbound`
- **调用的业务 Service**：`outbound_service.order_view`
- **输入引用**：`order_id`
- **涉及对象引用**：`order_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `order_view(order_id)` 无过滤（跨货主单据视图可读）

### `CAP-PA-004` — Create putaway task from demand

- **Side Effect**：`write`；**动作权限**：`task.write`
- **Handler**：`make_handlers().create_putaway_task`
- **调用的业务 Service**：`task_service.create_putaway_tasks`
- **输入引用**：`warehouse_id`, `demand_ids`
- **涉及对象引用**：`demand_ids`, `task_id`, `warehouse_id`
- **W3 授权**：✅ `authorize_putaway_demands(...)`（候选集与任务服务对齐）（对象级（demand identity 货主 + HU 一致性））
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_task_capabilities.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-PA-005` — Post putaway task (stock movement)

- **Side Effect**：`write`；**动作权限**：`task.post`
- **Handler**：`make_handlers().post_putaway_task`
- **调用的业务 Service**：`task_service.post_task`
- **Handler 内直接读取对象**：`session.get(WarehouseTask)`
- **输入引用**：`task_id`, `command_ref`
- **涉及对象引用**：`task_id`
- **W3 授权**：✅ `authorize_task(...)`（全部行/库位/HU）（对象级（全行））
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_task_capabilities.py`
- **未授权保护的对象关系**：本路径主引用已覆盖；更细的对象关系留待 W4 裁决

### `CAP-PA-006` — Query task and placement state

- **Side Effect**：`read`；**动作权限**：`task.read`
- **Handler**：`make_handlers().query_tasks`
- **调用的业务 Service**：`task_service.open_tasks`, `task_service.task_view`
- **输入引用**：`task_id`, `warehouse_id`
- **涉及对象引用**：`task_id`, `warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_security_context.py`, `backend/tests/test_task_capabilities.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `task_view` / `open_tasks(warehouse_id)` 无过滤：该仓**全部货主**任务可见

### `CAP-RET-001` — Create customer return (against a shipment)

- **Side Effect**：`write`；**动作权限**：`return.write`
- **Handler**：`make_handlers().create_return`
- **调用的业务 Service**：`return_service.create_return_order`
- **输入引用**：`order_no`, `warehouse_id`, `owner_id`, `shipment_id`, `customer_ref`, `note`, `lines`
- **涉及对象引用**：`order_no`, `owner_id`, `product_id`, `shipment_id`, `warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `create_return_order(warehouse_id, owner_id, shipment_id?)` 无仓库/货主校验

### `CAP-RET-002` — Create and post a supplier return

- **Side Effect**：`high_risk`；**动作权限**：`return.supplier`
- **Handler**：`make_handlers().supplier_return`
- **调用的业务 Service**：`return_service.create_reverse_document / approve_reverse_document / post_reverse_document`
- **输入引用**：`doc_no`, `warehouse_id`, `receipt_id`, `source_ref`, `reason`, `post`, `lines`
- **涉及对象引用**：`receipt_id`, `warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：✅ `_require_approval` + `approval_scope_fields=['document_id']`
- **测试位置**：`backend/tests/test_returns.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `create_reverse_document` 仅按 `warehouse_id` + 行 `identity_id/location_id`，**无货主校验**；HIGH_RISK 批准仅绑 `document_id`

### `CAP-RET-003` — Receive a customer return into quarantine

- **Side Effect**：`write`；**动作权限**：`return.receive`
- **Handler**：`make_handlers().receive_return`
- **调用的业务 Service**：`return_service.receive_return`
- **输入引用**：`return_order_id`, `receipt_no`, `location_id`, `command_ref`, `lot_code`, `evidence_ref`, `lines`
- **涉及对象引用**：`line_no`, `location_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `receive_return(return_order_id, location_id)` 无授权；退货入库写库存

### `CAP-RET-004` — Scrap stock (authorised)

- **Side Effect**：`high_risk`；**动作权限**：`return.scrap`
- **Handler**：`make_handlers().scrap_stock`
- **调用的业务 Service**：`return_service.create_reverse_document / approve_reverse_document / post_reverse_document`
- **输入引用**：`doc_no`, `warehouse_id`, `reason`, `post`, `lines`
- **涉及对象引用**：`warehouse_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：✅ `_require_approval` + `approval_scope_fields=['document_id']`
- **测试位置**：`backend/tests/test_consistency.py`, `backend/tests/test_cross_lifecycle.py`, `backend/tests/test_returns.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `create_reverse_document` + `post_reverse_document`，**无货主校验**；报废写库存

### `CAP-RET-005` — Quality decision (quarantine → available/blocked)

- **Side Effect**：`write`；**动作权限**：`return.quality`
- **Handler**：`make_handlers().quality_decision`
- **调用的业务 Service**：`return_service.release_quarantine`
- **输入引用**：`location_id`, `identity_id`, `qty`, `command_ref`, `approve`, `reason`
- **涉及对象引用**：`identity_id`, `location_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `release_quarantine(identity, location)` 无授权；身份转换写库存

### `CAP-RET-006` — Query return and reverse documents

- **Side Effect**：`read`；**动作权限**：`return.read`
- **Handler**：`make_handlers().query_returns`
- **调用的业务 Service**：`return_service.return_view`
- **输入引用**：`return_order_id`, `reverse_document_id`
- **涉及对象引用**：`line_no`, `receipt_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `return_view` / `session.get(reverse_document_id)` 无过滤

### `CAP-TASK-004` — Pause / resume / exception / takeover

- **Side Effect**：`write`；**动作权限**：`task.execute`
- **Handler**：`make_handlers().recover_task`
- **调用的业务 Service**：`transfer_service.mark_exception`, `transfer_service.pause_task`, `transfer_service.resume_task`, `transfer_service.takeover_task`
- **输入引用**：`task_id`, `action`, `reason`, `reason_code`, `from_actor`, `to_actor`
- **涉及对象引用**：`task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_transfer_transit.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `pause_task/resume_task/takeover_task/mark_exception(task_id)` 无授权；接管即执行权转移

### `CAP-TASK-008` — Assign a warehouse task

- **Side Effect**：`write`；**动作权限**：`task.write`
- **Handler**：`make_handlers().assign_task`
- **调用的业务 Service**：`task_service.assign_task`
- **输入引用**：`task_id`, `assignee`, `device`
- **涉及对象引用**：`task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_task_capabilities.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `assign_task(task_id, assignee, device)` 无授权；可把他人任务指派给任意设备

### `CAP-TASK-009` — Cancel a warehouse task

- **Side Effect**：`write`；**动作权限**：`task.write`
- **Handler**：`make_handlers().cancel_task`
- **调用的业务 Service**：`task_service.cancel_task`
- **输入引用**：`task_id`, `reason`, `release_demand`
- **涉及对象引用**：`task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_task_capabilities.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `cancel_task(task_id, release_demand)` 无授权；取消会释放需求/预占

### `CAP-TASK-010` — Confirm task line (field fact)

- **Side Effect**：`write`；**动作权限**：`task.execute`
- **Handler**：`make_handlers().confirm_task_line`
- **调用的业务 Service**：`task_service.confirm_task_line`
- **输入引用**：`task_id`, `line_no`, `to_location_id`, `qty`, `device`, `note`, `evidence`
- **涉及对象引用**：`line_no`, `task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：`backend/tests/test_task_capabilities.py`
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `confirm_task_line(task_id, line_no, to_location_id)` 无授权；确认写任务状态与在途

### `CAP-TASK-011` — Start movement (in-transit protection)

- **Side Effect**：`write`；**动作权限**：`task.execute`
- **Handler**：`make_handlers().start_movement`
- **调用的业务 Service**：`transfer_service.start_transfer_task`
- **输入引用**：`task_id`, `device`
- **涉及对象引用**：`task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `start_transfer_task(task_id)` 无授权；开始位移会在途锁定库存

### `CAP-TASK-012` — Diagnose a stalled movement

- **Side Effect**：`read`；**动作权限**：`task.read`
- **Handler**：`make_handlers().diagnose_movement`
- **调用的业务 Service**：`transfer_service.diagnose_stalled`
- **输入引用**：`task_id`
- **涉及对象引用**：`task_id`
- **W3 授权**：❌ 未调用 `require_*` / `authorize_*` / `DataScope`
- **原有审批校验**：—
- **测试位置**：❌ 无
- **未授权保护的对象关系**：该路径引用的全部对象关系均未校验（见 Design Blocker）
- **Design Blocker（源码证据）**：
  - `diagnose_stalled(task_id)` 无授权（只读，但跨货主任务可见）

## 三、横切事实（全部 45 项共享）

1. **Service 层基本无范围参数**：`inspect.signature` 扫描 12 个 service 模块共 **218 个模块级函数**，
   仅 4 个带 `scope` 形参：`inventory_service.stock_by_product`、`reservation_service.create_hold`、
   `reservation_service._hold_candidates`、`reservation_service._hold_scope_warehouses`（后两个为私有）。
   因此对象授权目前只能在 handler 层逐个对象断言，或在 W4 引入 scoped 查询。
2. **只读路径普遍无 SQL 过滤**：10 项 READ 契约中仅 3 项已接线（`CAP-MD-001`、`CAP-INV-014`、
   `CAP-HU-007`）。`CAP-IN-005`、`CAP-IN-009`、`CAP-OUT-009`、`CAP-PA-006`、`CAP-CNT-008`、
   `CAP-RET-006`、`CAP-TASK-012` 直接调用 `*_view` / `open_*` 且结果未经 `DataScope`，
   其中 `CAP-IN-005`（`pending_putaway(warehouse_id)`）与 `CAP-PA-006`（`open_tasks(warehouse_id)`）
   按仓库返回该仓**全部货主**数据；`CAP-INV-015/016` 为整仓重建。
3. **库存副作用点**：`CAP-CNT-001/009/010`（冻结/调整）、`CAP-IN-008/010/011`（入库过账）、
   `CAP-MV-001/002`、`CAP-PA-005`、`CAP-OUT-003/004/005/008`、`CAP-RET-002/003/004/005`、
   `CAP-INV-016` 均会在授权未覆盖时直接改写 `StockBalance`/`StockLedger`/`Reservation*`。
4. **审批 ≠ 授权**：6 项带 `approval_scope_fields` 的 HIGH_RISK 契约只证明「谁批准了哪件对象」，
   不证明「调用者是否有权碰该对象」；两者在 W4 中必须叠加。
5. **测试空白**：**22 项**能力 ID 在 `backend/tests/` 中**无任何引用**（见总览 ❌），
   即这些路径既无正常闭环证据，也无拒绝证据。

## 四、本文件不做的决定

- 不指定哪一维（warehouse / owner / 单据 / 任务）在每项能力中是权威归属。

## 五、W4 前置未决（供授权矩阵设计使用，非本文件结论）

- 上述 Design Blocker 的处置顺序、以及 `CAP-CNT-010` 等直接过账路径的优先级别。
- 45 项中未接线 32 项的分类（可参数级校验 / 需对象级 / 需 SQL 过滤 / 需服务层改造）。

