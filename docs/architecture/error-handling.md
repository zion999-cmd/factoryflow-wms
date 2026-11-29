# 错误处理基线（Error Handling）

> 状态：P0003.2 建立。统一异常分类、稳定错误码、HTTP 映射、脱敏规则与审计一致性要求。

## 1. 异常分类

模块：`factoryflow.errors`

```text
AppError                      code=INTERNAL_ERROR    500  retryable=False
├── DomainError               DOMAIN_ERROR           422  False
│   └── InsufficientStock     STOCK_INSUFFICIENT     409  False
├── ValidationError           VALIDATION_ERROR       422  False   （同时是 ValueError）
│   └── UomMismatch           STOCK_UOM_MISMATCH     422  False
├── ConflictError             CONFLICT               409  False
│   ├── IdempotencyConflict   IDEMPOTENCY_CONFLICT   409  False
│   └── PostingConflict       POSTING_CONFLICT       409  **True**
├── IntegrationError          INTEGRATION_ERROR      502  True
└── InfrastructureError       INFRASTRUCTURE_ERROR   503  True
```

要点：

- **稳定错误码**（`code`）供客户端与 Adapter 判定，不解析 `message`。
- `retryable` 明确区分可重试故障与不可重试业务错误。
- `ValidationError` 继承 `ValueError`，保持 P0003.1 中 `except ValueError` 的既有语义兼容。
- `InsufficientStock` 保留 `location_id / product_id / batch / on_hand / wanted` 属性与消息格式。

## 2. HTTP 响应格式

```json
{
  "error": {
    "code": "STOCK_INSUFFICIENT",
    "message": "location 3 product 4 batch 'B1' has 7 on hand, cannot remove 9",
    "retryable": false,
    "details": {"location_id": 3, "product_id": 4, "on_hand": "7", "wanted": "9"}
  }
}
```

- 未分类异常统一返回 `INPUT`→`INTERNAL_ERROR` / 500，且附带 `trace_id` 便于对日志。
- `details` 只放标识与标量（id、数量、批次等），**不得**放 SQL、DSN、请求体、请求头。

## 2.1 安全对外消息 vs 内部诊断（P0003.2.1 R02）

`AppError` 把两个通道分开，**开发者的疏忽无法把内部细节泄露给客户端**：

| 通道 | 属性 | 是否进入响应 |
|------|------|--------------|
| 对外消息 | `message`（curated + 脱敏 + ≤300 字符） | 是 |
| 对外细节 | `details`（`sanitize()` 后） | 视 `expose_details` 而定 |
| 内部诊断 | `internal_message` / `internal_details` | **否**（仅 `log_context()` 进日志） |

类级开关：

| 类 | `expose_message` | `expose_details` | 理由 |
|----|------------------|------------------|------|
| `DomainError` / `ValidationError` / `ConflictError` | 是 | 是 | 消息由本仓库代码撰写 |
| `IntegrationError` | **否** | **否** | 厂商/外部系统文本可能含密钥 |
| `InfrastructureError` | **否** | **否** | 驱动异常可能含 SQL、schema、DSN |

因此 `raise InfrastructureError(str(driver_error))` 在客户端只会看到
`"dependency unavailable"`，原始文本进入 `log_context()` 并被脱敏/截断。
错误码、HTTP 状态与 `retryable` 契约**保持不变**。

## 3. 禁止泄漏

响应与日志均不得出现：

- 数据库连接串 / 账号密码（`postgresql://user:pw@host` 形式会被拦截为 `[REDACTED]`）；
- SQL 语句、表名细节；
- 密钥、Token、AppKey、Cookie、Authorization；
- 内部堆栈（仅在**日志**中，以脱敏 + 截断的 `traceback` 出现）。

实现：`factoryflow.observability.redaction`（`sanitize()` / `redact_text()` / `safe_traceback()`）。
所有日志、审计 `sanitized_metadata`、异常 `details` 都经过该处理。

## 4. 重试策略

| 场景 | 是否自动重试 | 说明 |
|------|--------------|------|
| `PostingConflict`（死锁/序列化失败） | 由**调用方**决定 | 用相同 `command_ref` 重试是安全的（幂等，D0006） |
| `IntegrationError` | 由 Adapter 决定 | 需遵守协议幂等键，不得盲目重发 |
| `ValidationError` / `DomainError` / `IdempotencyConflict` | 否 | 业务结论错误，重试无意义 |
| 库存过账 | **通用中间件绝不自动重试** | 避免重复过账 |
| 通信超时 | 仅作故障信号 | 不作为任务完成/失败判据 |

## 5. 审计一致性

模块：`factoryflow.audit`

- 审计记录与运行日志分离；审计进 `audit_event` 表，追加只读（DB 触发器禁止 UPDATE/DELETE）。
- 与库存过账强一致的审计事件**必须与过账在同一事务提交**：
  先 `posting.post(...)`，再 `record_audit(...)`，最后一次 `commit`。
  审计写入失败 → 整个事务回滚 → **不会出现「库存已提交、必需审计缺失」**。
- 普通技术故障（连接失败、健康检查失败、重试）**不写入**审计表。
- 审计表**不是** `StockLedger` 的替代品：库存事实只来自流水，审计记录业务动作。

```python
# 强一致示例（同一 session / 同一事务）
result = post(session, command_ref=ref, payload_hash=h, lines=lines)
record_audit(
    session,
    action="stock.receipt",
    entity_type="stock_ledger",
    entity_id=result.command_id,
    correlation_id=ctx.correlation_id,
    metadata={"line_count": len(lines)},
)
session.commit()   # 任一失败则整体回滚
```

## 6. 日志与错误的关联

- 每个错误响应都携带（或可通过响应头 `X-Trace-ID` 取得）trace id。
- 内部 ERROR 日志包含同一 `trace_id`、`component`、`error_code`、脱敏 `traceback`。
- `AppError` 会产生 `event=app_error` 记录（含 `error_code`）；未分类异常产生
  `event=unhandled_exception`（含 `exception_type`）。
- **异常不得记录后被静默吞掉**：记录后必须返回错误响应或继续抛出。

## 7. 迁移影响

P0003.1 的库存核心行为未变：`posting.post()` 的异常类型仍是
`InsufficientStock` / `IdempotencyConflict` / `PostingConflict` / `UomMismatch` / `ValueError`，
全部 19 项原有测试保持通过。
