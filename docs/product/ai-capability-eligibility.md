# AI Capability Eligibility（P0005-B1，安全准入复审后）

> 来源：`backend/src/factoryflow/capabilities/contracts.py` 实际注册表脚本导出（45 项），非文档转写。
> 基线 `2c8ef8a`。**分类＝业务性质；就绪度＝当前能否安全向 AI 开放。两者独立。**
> 复审结论：**没有任何一项契约当前满足 AI 安全开放条件**——业务可调用 ≠ 可开放（B-F01/B-F02/B-F03）。

## 一、复审发现的三处安全事实（B-F01）

| 事实 | 证据 | 影响 |
|---|---|---|
| `authorise()` 仅校验权限字符串 | `capabilities/__init__.py::authorise` 只做 `permissions - granted`；`CallContext` 仅含 `user_id/service_id/session_id` | **无仓库/货主作用域**，也无行级过滤 |

> 因此 10 项只读契约的“业务可调用”成立，但“AI 安全开放”**均不成立**。

## 二、45 项逐项审计

| Contract | 业务能力 | 操作 | Side Effect | Permissions | Approval | Idempotency | Identity & Scope | AI Eligibility | Readiness | Blockers | Verification |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 只读契约 `CAP-MD-001`：`owner_id` 未进入查询 | `capabilities/contracts.py::query_product_stock` 只传 `product_id`；`inventory_service.stock_by_product(product_id)` 仅按 product 过滤 | 返回**跨货主**余额行 → 越权读取 |
| 只读契约 `CAP-HU-007`：仅按 `hu_code` 全局查找 | `query_hu_contents` → `select(HandlingUnit).where(HandlingUnit.code == payload['hu_code'])` | 任一货主可读他人 HU 内容与位置 |
| `CAP-CNT-001` | CAP-CNT-001 | Open count plan (freezes the area) | write | count.write | 否 | by plan_no (duplicate → CONFLICT); scope claim is atomic | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-cnt-001-open-plan.md` |
| `CAP-CNT-002` | CAP-CNT-002 | Record a count result | write | count.execute | 否 | by command_ref (a repeated scan is a replay) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-cnt-002-record-count.md` |
| `CAP-CNT-003` | CAP-CNT-003 | Review a variance | write | count.review | 否 | state-guarded (a reviewed variance cannot be re-reviewed) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-cnt-003-review.md` |
| `CAP-CNT-008` | CAP-CNT-001 | Query count plan and evidence | read | count.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-cnt-008-query.md` |
| `CAP-CNT-009` | CAP-CNT-005 | Approve an adjustment (authorised) | high_risk | count.approve | 是（variance_id） | per variance (one adjustment per variance) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台（发行/核销/撤销/跨节点）缺失；B5 结果核验依赖只读契约（其本身未就绪）；B6 恢复语义（非全部契约具备 command_ref+digest） | `make capabilities`；`docs/help/capabilities/cap-cnt-009-approve.md` |
| `CAP-CNT-010` | CAP-CNT-004 | Post a count adjustment | write | count.post | 否 | by adjustment state and posting command ref | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-cnt-010-post.md` |
| `CAP-CNT-011` | CAP-CNT-007 | Close or cancel a count plan | write | count.write | 否 | closing a closed plan returns it unchanged | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-cnt-011-close.md` |
| `CAP-HU-007` | CAP-HU-007 | Query HU contents | read | stock.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-hu-007-query-hu-contents.md` |
| `CAP-IN-005` | CAP-IN-001 | Query inbound documents | read | inbound.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-in-005-query-inbound.md` |
| `CAP-IN-006` | CAP-IN-001 | Create inbound order (demand) | write | inbound.write | 否 | by order_no (duplicate → CONFLICT) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-in-006-create-inbound-order.md` |
| `CAP-IN-007` | CAP-IN-001 | Register arrival | write | inbound.receive | 否 | by receipt_no (duplicate → CONFLICT) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-in-007-register-arrival.md` |
| `CAP-IN-008` | CAP-IN-001 / CAP-IN-002 | Confirm receipt line | write | inbound.receive | 否 | by command_ref (replay returns the original result) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-in-008-confirm-receipt-line.md` |
| `CAP-IN-009` | CAP-IN-003 | Query receipt variances | read | inbound.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-in-009-query-variances.md` |
| `CAP-IN-010` | CAP-IN-003 | Decide a receipt variance | write | inbound.decide | 否 | not idempotent (a decided variance cannot be re-decided) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-in-010-decide-variance.md` |
| `CAP-IN-011` | CAP-IN-003 | Accept over-receipt (authorised) | high_risk | inbound.decide.over_receipt | 是（variance_id） | by variance id (a decided variance cannot be re-decided) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台（发行/核销/撤销/跨节点）缺失；B5 结果核验依赖只读契约（其本身未就绪）；B6 恢复语义（非全部契约具备 command_ref+digest） | `make capabilities`；`docs/help/capabilities/cap-in-011-accept-over-receipt.md` |
| `CAP-INV-014` | CAP-INV-014 | Query available quantity | read | stock.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-inv-014-query-available.md` |
| `CAP-INV-015` | CAP-INV-015 | Rebuild reserved (dry run) | draft | stock.read, stock.reconcile | 否 | idempotent (same snapshot → same report) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表（`CAP-INV-015` 的 dry-run 仍写 `rebuild_run`）；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-inv-015-rebuild-reserved-dry-run.md` |
| `CAP-INV-016` | CAP-INV-016 | Rebuild reserved (authorised apply) | high_risk | stock.reconcile, stock.reconcile.apply | 是（run_id,digest,mismatch_count） | idempotent (per-key absolute assignment) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台（发行/核销/撤销/跨节点）缺失；B5 结果核验依赖只读契约（其本身未就绪）；B6 恢复语义（非全部契约具备 command_ref+digest） | `make capabilities`；`docs/help/capabilities/cap-inv-016-rebuild-reserved-apply.md` |
| `CAP-MD-001` | CAP-MD-001 | Query product stock | read | stock.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-md-001-query-product-stock.md` |
| `CAP-MD-008` | CAP-MD-008 | Create inventory zone | draft | masterdata.write | 否 | rejected on duplicate (code, warehouse) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-md-008-create-zone.md` |
| `CAP-MV-001` | CAP-MV-001 | Post transfer (conserving movement) | write | task.post | 否 | per line via the posting command ref | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-mv-001-post-transfer.md` |
| `CAP-MV-002` | CAP-MV-002 | Compensate a posted movement | high_risk | task.compensate | 是（task_id） | by line command ref (a second compensation cannot double-reverse) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台（发行/核销/撤销/跨节点）缺失；B5 结果核验依赖只读契约（其本身未就绪）；B6 恢复语义（非全部契约具备 command_ref+digest） | `make capabilities`；`docs/help/capabilities/cap-mv-002-compensate.md` |
| `CAP-MV-003` | CAP-MV-001 | Create transfer task | write | task.write | 否 | not idempotent (creating a task twice creates two tasks) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-mv-003-create-transfer-task.md` |
| `CAP-OUT-001` | CAP-OUT-001 | Create outbound order | write | outbound.write | 否 | by order_no (duplicate → CONFLICT) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-out-001-create-order.md` |
| `CAP-OUT-002` | CAP-OUT-002 | Allocate outbound demand | write | outbound.allocate | 否 | by command_ref and per line (an allocated line is never re-allocated) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-out-002-allocate.md` |
| `CAP-OUT-003` | CAP-OUT-003 | Reserve allocated stock | write | outbound.reserve | 否 | by command_ref per allocation (a live group is returned, not duplicated) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-out-003-reserve.md` |
| `CAP-OUT-004` | CAP-OUT-004 | Confirm and post a pick | write | task.execute, task.post | 否 | per line via the posting command ref (a re-scan does not re-pick) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-out-004-pick.md` |
| `CAP-OUT-005` | CAP-OUT-005 | Ship staged stock | write | outbound.ship | 否 | by shipment state and per-line posting command ref | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-out-005-ship.md` |
| `CAP-OUT-008` | CAP-OUT-008 | Cancel outbound order | write | outbound.cancel | 否 | cancelling a cancelled order returns it unchanged | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-out-008-cancel.md` |
| `CAP-OUT-009` | CAP-OUT-009 | Query outbound order and bindings | read | outbound.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-out-009-query.md` |
| `CAP-PA-004` | CAP-PA-004 | Create putaway task from demand | write | task.write | 否 | claiming the demand once (pending → claimed) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-pa-004-create-putaway-task.md` |
| `CAP-PA-005` | CAP-PA-004 | Post putaway task (stock movement) | write | task.post | 否 | per line via the posting command ref | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-pa-005-post-putaway-task.md` |
| `CAP-PA-006` | CAP-TASK-001 | Query task and placement state | read | task.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-pa-006-query-tasks.md` |
| `CAP-RET-001` | CAP-RET-001 | Create customer return (against a shipment) | write | return.write | 否 | by order_no (duplicate → CONFLICT) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-ret-001-create-return.md` |
| `CAP-RET-002` | CAP-RET-002 | Create and post a supplier return | high_risk | return.supplier | 是（document_id） | by doc_no and per-line posting command ref | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台（发行/核销/撤销/跨节点）缺失；B5 结果核验依赖只读契约（其本身未就绪）；B6 恢复语义（非全部契约具备 command_ref+digest） | `make capabilities`；`docs/help/capabilities/cap-ret-002-supplier-return.md` |
| `CAP-RET-003` | CAP-RET-003 | Receive a customer return into quarantine | write | return.receive | 否 | by receipt_no (a replay stocks nothing) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-ret-003-receive-return.md` |
| `CAP-RET-004` | CAP-RET-004 | Scrap stock (authorised) | high_risk | return.scrap | 是（document_id） | by doc_no and per-line posting command ref | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B2 生产审批平台（发行/核销/撤销/跨节点）缺失；B5 结果核验依赖只读契约（其本身未就绪）；B6 恢复语义（非全部契约具备 command_ref+digest） | `make capabilities`；`docs/help/capabilities/cap-ret-004-scrap.md` |
| `CAP-RET-005` | CAP-RET-005 | Quality decision (quarantine → available/blocked) | write | return.quality | 否 | per posting command ref | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | APPROVAL_REQUIRED | **NOT_READY** | B1 身份与范围；B4 写库存契约缺审批绑定字段；B2 生产审批平台缺失 | `make capabilities`；`docs/help/capabilities/cap-ret-005-quality-decision.md` |
| `CAP-RET-006` | CAP-RET-003 | Query return and reverse documents | read | return.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-ret-006-query.md` |
| `CAP-TASK-004` | CAP-TASK-004 | Pause / resume / exception / takeover | write | task.execute | 否 | state-guarded (an already-paused task cannot be paused again) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-task-004-recovery.md` |
| `CAP-TASK-008` | CAP-TASK-008 | Assign a warehouse task | write | task.write | 否 | idempotent for the same assignee | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-task-008-assign-task.md` |
| `CAP-TASK-009` | CAP-TASK-009 | Cancel a warehouse task | write | task.write | 否 | cancelling a cancelled task returns it unchanged | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-task-009-cancel-task.md` |
| `CAP-TASK-010` | CAP-TASK-010 | Confirm task line (field fact) | write | task.execute | 否 | not idempotent (a confirmed line cannot be re-confirmed) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-task-010-confirm-task-line.md` |
| `CAP-TASK-011` | CAP-TASK-006 | Start movement (in-transit protection) | write | task.execute | 否 | not idempotent (a started movement already has protection) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | HUMAN_ONLY | **NOT_READY** | B2 无'不落库'的提案执行路径，现有 handler 直接写业务表；B1 身份与范围 | `make capabilities`；`docs/help/capabilities/cap-task-011-start-movement.md` |
| `CAP-TASK-012` | CAP-TASK-007 | Diagnose a stalled movement | read | task.read | 否 | natural (read-only) | 无（`CallContext` 无 warehouse/owner 字段；`authorise()` 只比对权限字符串） | READ_ONLY_ELIGIBLE | **NOT_READY** | B1 可信身份与范围：`CallContext` 不带 warehouse/owner，`authorise()` 仅校验权限字符串；个别 handler 忽略入参范围（`CAP-MD-001` 的 `owner_id` 未进查询） | `make capabilities`；`docs/help/capabilities/cap-task-012-diagnose.md` |

## 三、修正后的准入与就绪分布

| AI Eligibility | 数量 | 说明 |
|---|---:|---|
| `READ_ONLY_ELIGIBLE` | 10 | 业务只读；**均 NOT_READY**（缺可信身份与范围） |
| `HUMAN_ONLY`（原 `PROPOSAL_ONLY`） | 23 | 现有 handler 直接写业务表，**不存在只生成提案不落库的路径** |
| `APPROVAL_REQUIRED` | 12 | 写库存或 high_risk；**均 NOT_READY** |
| `NOT_EXPOSED` | 0 | — |

| Readiness | 数量 |
|---|---:|
| READY | **0** |
| PARTIAL | 0 |
| NOT_READY | **45** |

> 与上一版差异：上一版把 10 项只读标 `READY`、把 21 项写操作标 `PROPOSAL_ONLY/PARTIAL`。
> 复审后确认三点：①只读 handler 无作用域校验，不能算可开放；②写 handler 没有"仅提案"执行路径；
> ③就绪度不能由"有测试"推出。**45 项当前全部不可向 AI 开放。**

## 四、B-F02：PROPOSAL_ONLY 语义修正

- 21（复审后按 side effect 归为 23）项非库存写契约**全部直接落库**：
  例如 `CAP-IN-006`（建入库单）、`CAP-OUT-001`（建出库单）、`CAP-TASK-010`（确认任务行）、
  `CAP-CNT-002`（实收记录）都会写业务表。
- **不存在**"只生成提案、不写业务数据"的独立执行路径；因此不得称其为安全的提案工具。
- `CAP-INV-015`（预占重建 dry-run）虽名为 dry-run，**仍写入 `rebuild_run`**，
  其副作用按"写入重建运行记录"如实记录，不按只读处理。
- 若要支持 AI 提案，需新增**无副作用的提案契约**（候选，见 §六），提案与执行之间必须共享
  `对象 id + 参数 digest`，执行时重算并比对；当前无此机制。

## 五、B-F03：写路径的安全依赖（不止审批平台）

| # | 依赖 | 现状 | 影响的契约 |
|---|------|------|-----------|
| B1 | **可信身份与作用域** | ❌ `CallContext` 无 warehouse/owner；`authorise()` 仅字符串 | 全部 45 项 |
| B2 | **生产审批平台**（发行/核销/撤销/跨节点） | ❌ 仅 `InMemoryApprovalRegistry` | 6 项 high_risk + 8 项写库存 |
| B3 | **受控执行入口**（会话绑定、范围注入、审计关联） | ❌ 未实现（直接 `CapabilityClient.invoke`） | 全部写契约 |
| B4 | **普通写操作审批契约补强** | ❌ 8 项写库存契约无 `approval_scope_fields` | 收货确认/上架过账/移库过账/拣货/发运/退货入库/质检转换/取消出库 |
| B5 | **结果核验** | ❌ 依赖只读契约回读，而只读契约本身未就绪 | 全部写契约 |
| B6 | **非幂等操作恢复** | ⚠️ 不能统一说"所有契约都有 `command_ref + digest`"：主数据创建、建单类契约按自然键或单号幂等，任务确认/取消类按状态守卫，**不含通用命令指纹** | `CAP-MD-008`、`CAP-IN-006`、`CAP-OUT-001`、`CAP-MV-003`、`CAP-TASK-008/009/010`、`CAP-CNT-001/003` 等 |

结论修正：**"生产审批平台是唯一硬阻塞"不成立**——至少需要 B1/B3/B5 三项基础设施 + B4 契约补强，
B6 还需逐契约定义恢复语义。

## 六、只读 Copilot 的接口缺口与提案层候选（不新增 CAP）

| 候选 | 内容 | 说明 |
|---|---|---|
| T-01 | 审计事件检索（按对象/时间/操作者） | 只读；须带会话范围 |
| T-02 | 预占/冻结明细查询 | 只读；`CAP-INV-014` 仅汇总 |
| T-03 | 库存流水查询 | 只读 |
| T-04 | 单据全链路追溯 | 只读 |
| T-05 | 作用域感知包装（warehouse/owner 强制注入 + 行级过滤） | 基础设施层，非业务能力 |
| P-01 | 无副作用的提案契约（建议移库/建议补货/建议重排） | 只返回建议对象，不写业务表 |
| P-02 | 提案与执行绑定（对象 id + 参数 digest 比对） | 防止"批 A 执行 B" |

以上均为**候选**，不改变 75 项 STANDARD 分母，不新增正式 CAP 编号。

## 七、AI 安全开放的准入判定（可用于后续复审）

一项契约可标 `READY` 的前提（全部满足）：
1. 会话可解析出**可信主体与代理链**；
2. 调用携带**仓库/货主作用域**并由服务端校验（含行级过滤）；
3. 只读能力**只返回范围内数据**，越权有测试证明被拒；
4. 写能力具备**审批绑定字段**且审批平台可发行/核销；
5. 具备**结果核验**手段（读回真实业务事实）；
6. 幂等或恢复语义**逐契约**明确。

当前 45 项均未同时满足，故 `READY = 0`。
