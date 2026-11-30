# AI Capability Eligibility（P0005-B1）

> 来源：`backend/src/factoryflow/capabilities/contracts.py` 实际注册表（脚本导出 45 项），非文档转写。
> 基线 `96dd319`。分类只看**实际副作用与运行时能力**，不看名称。
> `AI Eligibility` 表达业务性质；`Readiness` 表达当前能否安全开放，两者独立（P0005-B §三 3.2）。

## 一、口径

| 分类 | 含义 |
|---|---|
| `READ_ONLY_ELIGIBLE` | 只读、无副作用、可解释，可直接开放给 Copilot |
| `PROPOSAL_ONLY` | 可生成提案，但不得代替人工执行 |
| `APPROVAL_REQUIRED` | 写业务事实，需服务端核验的批准 |
| `HUMAN_ONLY` | 不具备 AI 准入条件（人工专有）|
| `NOT_EXPOSED` | 不对外暴露（如内部重建/授权类）|

| 就绪度 | 含义 |
|---|---|
| `READY` | 当前可安全开放（权限、幂等、证据齐备） |
| `PARTIAL` | 可开放但有明确前置（缺审批/缺范围约束/缺证据） |
| `NOT_READY` | 当前不可开放（缺基础设施） |

## 二、45 项逐项审计

| Contract | 业务能力 | 操作 | 实现入口 | Side Effect | Permissions | Approval | Scope | Idempotency | Completion | Evidence | AI Eligibility | Readiness | Blockers | 依据 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `CAP-CNT-001` | CAP-CNT-001 | Open count plan (freezes the area) | `capabilities/contracts.py` → `client.make_handlers()` | write | count.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by plan_no (duplicate → CONFLICT); scope claim is atomic | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-cnt-001-open-plan.md` |
| `CAP-CNT-002` | CAP-CNT-002 | Record a count result | `capabilities/contracts.py` → `client.make_handlers()` | write | count.execute | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by command_ref (a repeated scan is a replay) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-cnt-002-record-count.md` |
| `CAP-CNT-003` | CAP-CNT-003 | Review a variance | `capabilities/contracts.py` → `client.make_handlers()` | write | count.review | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | state-guarded (a reviewed variance cannot be re-reviewed) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-cnt-003-review.md` |
| `CAP-CNT-008` | CAP-CNT-001 | Query count plan and evidence | `capabilities/contracts.py` → `client.make_handlers()` | read | count.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-cnt-008-query.md` |
| `CAP-CNT-009` | CAP-CNT-005 | Approve an adjustment (authorised) | `capabilities/contracts.py` → `client.make_handlers()` | high_risk | count.approve | 是（variance_id） | warehouse/owner 由调用方显式给出并在权限内校验 | per variance (one adjustment per variance) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 业务性质需审批；当前仅有测试用 InMemoryApprovalRegistry，无生产审批平台/核销/撤销 | `make capabilities`、`docs/help/capabilities/cap-cnt-009-approve.md` |
| `CAP-CNT-010` | CAP-CNT-004 | Post a count adjustment | `capabilities/contracts.py` → `client.make_handlers()` | write | count.post | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by adjustment state and posting command ref | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-cnt-010-post.md` |
| `CAP-CNT-011` | CAP-CNT-007 | Close or cancel a count plan | `capabilities/contracts.py` → `client.make_handlers()` | write | count.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | closing a closed plan returns it unchanged | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-cnt-011-close.md` |
| `CAP-HU-007` | CAP-HU-007 | Query HU contents | `capabilities/contracts.py` → `client.make_handlers()` | read | stock.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-hu-007-query-hu-contents.md` |
| `CAP-IN-005` | CAP-IN-001 | Query inbound documents | `capabilities/contracts.py` → `client.make_handlers()` | read | inbound.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-in-005-query-inbound.md` |
| `CAP-IN-006` | CAP-IN-001 | Create inbound order (demand) | `capabilities/contracts.py` → `client.make_handlers()` | write | inbound.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by order_no (duplicate → CONFLICT) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-in-006-create-inbound-order.md` |
| `CAP-IN-007` | CAP-IN-001 | Register arrival | `capabilities/contracts.py` → `client.make_handlers()` | write | inbound.receive | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by receipt_no (duplicate → CONFLICT) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-in-007-register-arrival.md` |
| `CAP-IN-008` | CAP-IN-001 / CAP-IN-002 | Confirm receipt line | `capabilities/contracts.py` → `client.make_handlers()` | write | inbound.receive | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by command_ref (replay returns the original result) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-in-008-confirm-receipt-line.md` |
| `CAP-IN-009` | CAP-IN-003 | Query receipt variances | `capabilities/contracts.py` → `client.make_handlers()` | read | inbound.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-in-009-query-variances.md` |
| `CAP-IN-010` | CAP-IN-003 | Decide a receipt variance | `capabilities/contracts.py` → `client.make_handlers()` | write | inbound.decide | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | not idempotent (a decided variance cannot be re-decided) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-in-010-decide-variance.md` |
| `CAP-IN-011` | CAP-IN-003 | Accept over-receipt (authorised) | `capabilities/contracts.py` → `client.make_handlers()` | high_risk | inbound.decide.over_receipt | 是（variance_id） | warehouse/owner 由调用方显式给出并在权限内校验 | by variance id (a decided variance cannot be re-decided) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 业务性质需审批；当前仅有测试用 InMemoryApprovalRegistry，无生产审批平台/核销/撤销 | `make capabilities`、`docs/help/capabilities/cap-in-011-accept-over-receipt.md` |
| `CAP-INV-014` | CAP-INV-014 | Query available quantity | `capabilities/contracts.py` → `client.make_handlers()` | read | stock.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-inv-014-query-available.md` |
| `CAP-INV-015` | CAP-INV-015 | Rebuild reserved (dry run) | `capabilities/contracts.py` → `client.make_handlers()` | draft | stock.read, stock.reconcile | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | idempotent (same snapshot → same report) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写入主数据或生成提案对象，不改库存；需先由人工/审批确认的业务含义 | `make capabilities`、`docs/help/capabilities/cap-inv-015-rebuild-reserved-dry-run.md` |
| `CAP-INV-016` | CAP-INV-016 | Rebuild reserved (authorised apply) | `capabilities/contracts.py` → `client.make_handlers()` | high_risk | stock.reconcile, stock.reconcile.apply | 是（run_id,digest,mismatch_count） | warehouse/owner 由调用方显式给出并在权限内校验 | idempotent (per-key absolute assignment) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 业务性质需审批；当前仅有测试用 InMemoryApprovalRegistry，无生产审批平台/核销/撤销 | `make capabilities`、`docs/help/capabilities/cap-inv-016-rebuild-reserved-apply.md` |
| `CAP-MD-001` | CAP-MD-001 | Query product stock | `capabilities/contracts.py` → `client.make_handlers()` | read | stock.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-md-001-query-product-stock.md` |
| `CAP-MD-008` | CAP-MD-008 | Create inventory zone | `capabilities/contracts.py` → `client.make_handlers()` | draft | masterdata.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | rejected on duplicate (code, warehouse) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写入主数据或生成提案对象，不改库存；需先由人工/审批确认的业务含义 | `make capabilities`、`docs/help/capabilities/cap-md-008-create-zone.md` |
| `CAP-MV-001` | CAP-MV-001 | Post transfer (conserving movement) | `capabilities/contracts.py` → `client.make_handlers()` | write | task.post | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | per line via the posting command ref | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-mv-001-post-transfer.md` |
| `CAP-MV-002` | CAP-MV-002 | Compensate a posted movement | `capabilities/contracts.py` → `client.make_handlers()` | high_risk | task.compensate | 是（task_id） | warehouse/owner 由调用方显式给出并在权限内校验 | by line command ref (a second compensation cannot double-reverse) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 业务性质需审批；当前仅有测试用 InMemoryApprovalRegistry，无生产审批平台/核销/撤销 | `make capabilities`、`docs/help/capabilities/cap-mv-002-compensate.md` |
| `CAP-MV-003` | CAP-MV-001 | Create transfer task | `capabilities/contracts.py` → `client.make_handlers()` | write | task.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | not idempotent (creating a task twice creates two tasks) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-mv-003-create-transfer-task.md` |
| `CAP-OUT-001` | CAP-OUT-001 | Create outbound order | `capabilities/contracts.py` → `client.make_handlers()` | write | outbound.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by order_no (duplicate → CONFLICT) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-out-001-create-order.md` |
| `CAP-OUT-002` | CAP-OUT-002 | Allocate outbound demand | `capabilities/contracts.py` → `client.make_handlers()` | write | outbound.allocate | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by command_ref and per line (an allocated line is never re-allocated) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-out-002-allocate.md` |
| `CAP-OUT-003` | CAP-OUT-003 | Reserve allocated stock | `capabilities/contracts.py` → `client.make_handlers()` | write | outbound.reserve | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by command_ref per allocation (a live group is returned, not duplicated) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-out-003-reserve.md` |
| `CAP-OUT-004` | CAP-OUT-004 | Confirm and post a pick | `capabilities/contracts.py` → `client.make_handlers()` | write | task.execute, task.post | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | per line via the posting command ref (a re-scan does not re-pick) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-out-004-pick.md` |
| `CAP-OUT-005` | CAP-OUT-005 | Ship staged stock | `capabilities/contracts.py` → `client.make_handlers()` | write | outbound.ship | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by shipment state and per-line posting command ref | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-out-005-ship.md` |
| `CAP-OUT-008` | CAP-OUT-008 | Cancel outbound order | `capabilities/contracts.py` → `client.make_handlers()` | write | outbound.cancel | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | cancelling a cancelled order returns it unchanged | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-out-008-cancel.md` |
| `CAP-OUT-009` | CAP-OUT-009 | Query outbound order and bindings | `capabilities/contracts.py` → `client.make_handlers()` | read | outbound.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-out-009-query.md` |
| `CAP-PA-004` | CAP-PA-004 | Create putaway task from demand | `capabilities/contracts.py` → `client.make_handlers()` | write | task.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | claiming the demand once (pending → claimed) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-pa-004-create-putaway-task.md` |
| `CAP-PA-005` | CAP-PA-004 | Post putaway task (stock movement) | `capabilities/contracts.py` → `client.make_handlers()` | write | task.post | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | per line via the posting command ref | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-pa-005-post-putaway-task.md` |
| `CAP-PA-006` | CAP-TASK-001 | Query task and placement state | `capabilities/contracts.py` → `client.make_handlers()` | read | task.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-pa-006-query-tasks.md` |
| `CAP-RET-001` | CAP-RET-001 | Create customer return (against a shipment) | `capabilities/contracts.py` → `client.make_handlers()` | write | return.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by order_no (duplicate → CONFLICT) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-ret-001-create-return.md` |
| `CAP-RET-002` | CAP-RET-002 | Create and post a supplier return | `capabilities/contracts.py` → `client.make_handlers()` | high_risk | return.supplier | 是（document_id） | warehouse/owner 由调用方显式给出并在权限内校验 | by doc_no and per-line posting command ref | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 业务性质需审批；当前仅有测试用 InMemoryApprovalRegistry，无生产审批平台/核销/撤销 | `make capabilities`、`docs/help/capabilities/cap-ret-002-supplier-return.md` |
| `CAP-RET-003` | CAP-RET-003 | Receive a customer return into quarantine | `capabilities/contracts.py` → `client.make_handlers()` | write | return.receive | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | by receipt_no (a replay stocks nothing) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-ret-003-receive-return.md` |
| `CAP-RET-004` | CAP-RET-004 | Scrap stock (authorised) | `capabilities/contracts.py` → `client.make_handlers()` | high_risk | return.scrap | 是（document_id） | warehouse/owner 由调用方显式给出并在权限内校验 | by doc_no and per-line posting command ref | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 业务性质需审批；当前仅有测试用 InMemoryApprovalRegistry，无生产审批平台/核销/撤销 | `make capabilities`、`docs/help/capabilities/cap-ret-004-scrap.md` |
| `CAP-RET-005` | CAP-RET-005 | Quality decision (quarantine → available/blocked) | `capabilities/contracts.py` → `client.make_handlers()` | write | return.quality | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | per posting command ref | sync | 结构化返回值 + `audit_event` + 业务对象状态 | APPROVAL_REQUIRED | **NOT_READY** | 会写入库存事实；须生产级审批与授权核销后方可对 AI 开放 | `make capabilities`、`docs/help/capabilities/cap-ret-005-quality-decision.md` |
| `CAP-RET-006` | CAP-RET-003 | Query return and reverse documents | `capabilities/contracts.py` → `client.make_handlers()` | read | return.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-ret-006-query.md` |
| `CAP-TASK-004` | CAP-TASK-004 | Pause / resume / exception / takeover | `capabilities/contracts.py` → `client.make_handlers()` | write | task.execute | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | state-guarded (an already-paused task cannot be paused again) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-task-004-recovery.md` |
| `CAP-TASK-008` | CAP-TASK-008 | Assign a warehouse task | `capabilities/contracts.py` → `client.make_handlers()` | write | task.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | idempotent for the same assignee | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-task-008-assign-task.md` |
| `CAP-TASK-009` | CAP-TASK-009 | Cancel a warehouse task | `capabilities/contracts.py` → `client.make_handlers()` | write | task.write | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | cancelling a cancelled task returns it unchanged | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-task-009-cancel-task.md` |
| `CAP-TASK-010` | CAP-TASK-010 | Confirm task line (field fact) | `capabilities/contracts.py` → `client.make_handlers()` | write | task.execute | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | not idempotent (a confirmed line cannot be re-confirmed) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-task-010-confirm-task-line.md` |
| `CAP-TASK-011` | CAP-TASK-006 | Start movement (in-transit protection) | `capabilities/contracts.py` → `client.make_handlers()` | write | task.execute | 否 | warehouse/owner 由调用方显式给出并在权限内校验 | not idempotent (a started movement already has protection) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | PROPOSAL_ONLY | **PARTIAL** | 写业务单据但不直接写库存；可作为 AI 提案，执行需人工确认 | `make capabilities`、`docs/help/capabilities/cap-task-011-start-movement.md` |
| `CAP-TASK-012` | CAP-TASK-007 | Diagnose a stalled movement | `capabilities/contracts.py` → `client.make_handlers()` | read | task.read | 否 | 由入参对象限定（product/HU/task/单据） | natural (read-only) | sync | 结构化返回值 + `audit_event` + 业务对象状态 | READ_ONLY_ELIGIBLE | **READY** | 只读、可审计、无副作用；handler 已接线且有测试 | `make capabilities`、`docs/help/capabilities/cap-task-012-diagnose.md` |

## 三、分类分布（脚本统计，非手工累加）

| AI Eligibility | 数量 | 说明 |
|---|---:|---|
| READ_ONLY_ELIGIBLE | 10 | 全部 `READY`，可直接作为 Copilot 只读工具 |
| PROPOSAL_ONLY | 21 | 不写库存的写操作/主数据草案，只能生成提案 |
| APPROVAL_REQUIRED | 14 | 含 6 项 `high_risk` 与 8 项写库存操作，全部 `NOT_READY` |
| HUMAN_ONLY / NOT_EXPOSED | 0 | 当前 45 项均至少可作为提案或只读使用 |

| Readiness | 数量 |
|---|---:|
| READY | 10 |
| PARTIAL | 21 |
| NOT_READY | 14 |

## 四、关键结论

1. **只读 Copilot 现在就可用**：10 项 `READ_ONLY_ELIGIBLE` 契约均已接线、有 schema 与帮助文档。
2. **写操作一律 `NOT_READY`**：14 项需要服务端核验的批准，而当前只有
   `InMemoryApprovalRegistry`（测试替身，单节点、无发行/核销/撤销/跨节点一致性），
   **不得视为生产审批平台**（P0005-B §4.2）。
3. **`high_risk` 的 6 项**（`CAP-INV-016`、`CAP-CNT-009`、`CAP-MV-002`、`CAP-RET-002`、
   `CAP-RET-004`、`CAP-IN-011`）在运行时已强制 `ApprovalGrant` 必填绑定，架构上可支撑 AI 提案，
   但基础设施未就绪 → `APPROVAL_REQUIRED` + `NOT_READY`。
4. **写库存但没有审批字段的 8 项**（收货确认、上架过账、移库过账、拣货、发运、退货入库、
   质检转换、取消出库）业务上可归 `APPROVAL_REQUIRED`，但**当前契约没有审批要求**，
   属于"AI 开放前的契约补强点"（Blockers 已逐项注明）。
5. **只读能力缺口**：现有 10 项只读契约覆盖库存/可用量/HU 内容/任务/单据/差异/盘点/退货，
   **缺**：审计事件检索、预占/冻结明细查询、业务流水查询 → 登记为 Tool 候选（见 §五），
   **不虚构现有接口**。

## 五、只读 Copilot 的接口缺口（候选 Tool，不新增 CAP）

| 候选 | 需要的查询 | 现有替代 | 结论 |
|---|---|---|---|
| T-01 | 审计事件检索（按对象/时间/操作者） | 无契约；仅 `audit_event` 表 | 需新增只读契约（候选） |
| T-02 | 预占/冻结明细（按余额键/单据） | `CAP-INV-014` 只给汇总可用量 | 需新增只读契约（候选） |
| T-03 | 库存流水查询（按身份/库位/命令） | 无契约 | 需新增只读契约（候选） |
| T-04 | 任务执行与证据链查询 | `CAP-PA-006` 覆盖任务视图 | 部分可用 |
| T-05 | 单据全链路追溯 | 无统一契约 | 需新增只读契约（候选） |

以上候选**不改变** 75 项 STANDARD 分母，也不新增正式 CAP 编号（遵循 P0005 §五 E2）。
