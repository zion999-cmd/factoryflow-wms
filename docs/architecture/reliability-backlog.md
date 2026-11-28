# 可靠性待办（Reliability Backlog）

> 登记 P0001.1 验证中发现的、阻断生产就绪的问题，以及下一阶段可靠性修复的测试场景与验收标准。
> P0003.1 已就库存核心相关问题完成修正，状态见下表。

## 1. 阻断项清单

| 编号 | 问题 | 来源 | 状态 |
|------|------|------|------|
| RB-001 | 并发「首次创建库存余额」竞态：两并发首建同键时一单 `UniqueViolation`、一笔入库丢失 | Q7 `ledger.post()`，P0001.1 §6.3 复现 | **已修复并有回归测试**（P0003，P0003.1 保持） |
| RB-002 | HTTP 出站投递头大小写断言失败（`X-WMS-Signature` / `X-WMS-Job-Id` KeyError） | Q7 `test_worker.py` / `test_printing.py`，P0001.1 §4 | **待出站事件层构建时处理**（验收标准见 §3） |
| RB-003 | 单一 `stock_ledger.external_ref` 全局唯一，无法支撑「一笔业务命令多条流水」 | P0003 审核，P0003.1 §A | **已修复**（PostingCommand 幂等记录，迁移 0002） |
| RB-004 | 库位缺仓库内唯一约束 | P0003 审核，P0003.1 §C | **已修复**（迁移 0003） |
| RB-005 | `reserved` 在余额重建中被静默清零 | P0003 审核，P0003.1 §C | **已修复**（重建保留 reserved；`rebuild_reserved` 显式未实现） |
| RB-006 | `tests/conftest.py` 无保护地 `DROP SCHEMA` | P0003 审核，P0003.1 §D | **已修复**（`assert_safe_test_database` 前缀 + 标识符校验 + 测试） |

## 2. 修复与回归场景（全部在 `backend/tests/` 中可执行）

| 验收项 | 测试 |
|--------|------|
| 1. 多行移库库存守恒 | `test_multi_line_move_conserves` |
| 2. 跨库位事务失败完整回滚 | `test_cross_location_failure_rolls_back` |
| 3. 并发首次创建余额 | `test_concurrent_first_receipt_does_not_lose_qty` |
| 4. 并发扣减不超卖 | `test_concurrent_deduction_no_oversell`、`test_concurrent_deduction_both_succeed` |
| 5. 幂等重放与请求内容冲突 | `test_idempotent_replay_returns_existing_result`、`test_idempotent_conflict_on_different_content` |
| 6. 计量单位不一致拒绝 | `test_uom_mismatch_rejected`、`test_balance_uom_agrees_with_ledger_after_rebuild` |
| 7. 数据库余额与流水重建一致 | `test_balances_rebuild_exactly_from_ledger`、`test_rebuild_preserves_reserved` |
| 8. 错误数据库配置拒绝破坏性操作 | `tests/test_testing_guard.py`（16 项参数化用例） |
| 9. 原有 9 项测试继续通过 | 原用例保留并按新 `post()` 签名更新（未放宽断言、未跳过场景） |
| 附加：确定性锁序避免死锁 | `test_concurrent_opposing_moves_do_not_deadlock` |
| 附加：守恒与非守恒区分 | `test_conserving_posting_must_net_zero` |
| 附加：数量精度边界 | `test_quantity_scale_beyond_supported_precision_rejected` |
| 附加：预占不得静默清零 | `test_rebuild_reserved_refuses_while_source_missing` |

## 3. RB-002 验收标准（待出站事件层构建）

- 出站请求头大小写不敏感地断言（或以规范大小写发送并锁定）。
- 覆盖 `X-WMS-Signature`、`X-WMS-Job-Id`、`X-WMS-Event-Id`、`Content-Type` 的契约测试。
- 至少 1 个「投递成功」+ 1 个「投递失败重试」+ 1 个「幂等去重」测试。
- 验收：`make test` 全绿（不出现 header KeyError 类失败）。

本阶段不构建出站层，标记 `NOT_TESTED`（不虚报 PASS）。

## 4. 尚未建立的能力（显式登记，不做静默兜底）

- 库存预占来源（pick/allocate 任务模型）未建立 → `rebuild_reserved()` 抛 `NotImplementedError`。
- 任务模型、HU/容器、生产发料、出站事件层 → P0004 及以后。
