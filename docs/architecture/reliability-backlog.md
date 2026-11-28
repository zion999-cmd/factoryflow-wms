# 可靠性待办（Reliability Backlog）

> 登记 P0001.1 验证中发现的、阻断生产就绪的问题，以及下一阶段可靠性修复的测试场景与验收标准。

## 1. 阻断项清单

| 编号 | 问题 | 来源 | 状态 |
|------|------|------|------|
| RB-001 | 并发「首次创建库存余额」竞态：两并发首建同键时一单 `UniqueViolation`、一笔入库丢失（on_hand 少记） | Q7 `ledger.post()`，P0001.1 §6.3 复现 | **本基线已修复**（见 §2） |
| RB-002 | HTTP 出站投递头大小写断言失败（`X-WMS-Signature` / `X-WMS-Job-Id` KeyError） | Q7 测试 `test_worker.py` / `test_printing.py`，P0001.1 §4 | **待出站事件层构建时处理**（见 §3） |

## 2. RB-001 修复与回归场景

修复位置：`backend/src/factoryflow/domain/posting.py`（统一过账服务）。

修复方式：首次建余额改为 `INSERT ... ON CONFLICT DO NOTHING` 后 `SELECT ... FOR UPDATE` 重锁再累加。

测试场景（`backend/tests/test_posting.py`）：

| 场景 | 期望 |
|------|------|
| 并发首次入库（两线程各 +100，同键） | 余额行数 = 1，on_hand = 200（**不丢单**） |
| 并发扣减（余额 10，两线程各 -6） | 恰一单 InsufficientStock，终值 4，不为负 |
| 并发扣减（余额 100，两线程各 -40） | 均成功，终值 20 |
| 越界扣减 | 抛 InsufficientStock，事务回滚 |
| 追加只读 | UPDATE/DELETE `stock_ledger` 触发 `append-only` 异常 |
| 余额重建 | 污染 `stock_balance` 后 `rebuild_balances` 精确还原 |
| 幂等（`external_ref` 唯一） | 重复 `external_ref` 被拒绝，不重复过账 |

## 3. RB-002 验收标准（待出站事件层构建）

当实现出站事件/投递层（含签名、重试）时，必须满足：

- 出站请求头大小写不敏感地断言（或以规范大小写发送并锁定）。
- 覆盖 `X-WMS-Signature`、`X-WMS-Job-Id`、`X-WMS-Event-Id`、`Content-Type` 的契约测试。
- 至少 1 个「投递成功」+ 1 个「投递失败重试」+ 1 个「幂等去重」测试。
- 验收：`pytest` 全绿（不出现 header KeyError 类失败）。

## 4. 修复验证记录

- RB-001：`backend/tests/test_posting.py::test_concurrent_first_receipt_does_not_lose_qty` 覆盖并通过（P0003 基线验证）。
- RB-002：本阶段不构建出站层，标记 `NOT_TESTED`（不虚报 PASS）。
