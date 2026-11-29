# 可观测性基线（Observability）

> 状态：P0003.2 建立。统一 Logging / Correlation / Health 三项能力，供后续 WMS Core、
> Business Plugins 与 Integration Adapters 直接复用，不必各自实现。

## 1. 结构化日志

- 模块：`factoryflow.observability.logging`
- 输出：**JSON Lines 到 stdout**（`FFWMS_LOG_FORMAT=json`，默认）；本机调试可用 `text`。
- **两种格式使用完全相同的脱敏规则**（P0003.2.1 R01）：`text` 格式同样会对
  message、结构化字段与 traceback 应用 `redact_text` / `sanitize`，并截断 `details`。
- 时间：**UTC ISO-8601 带时区**（`...+00:00`）。

### 1.1 记录字段（稳定）

| 字段 | 说明 |
|------|------|
| `timestamp` | UTC ISO-8601，含 `+00:00` |
| `level` | DEBUG / INFO / WARNING / ERROR / CRITICAL |
| `service` | `FFWMS_SERVICE_NAME` |
| `environment` | development / test / production |
| `component` | 组件名（`http`、`app`、`health`、业务组件名…） |
| `event` | 机器可读事件名（如 `http_request`、`app_error`） |
| `message` | 人类可读描述 |
| `trace_id` | 请求追踪 id（来自上下文） |
| `correlation_id` | 跨请求业务流程 id（可能为空） |

可选字段：`request_id`、`task_id`、`transport_request_id`、`command_ref`、`warehouse_id`、
`location_id`、`duration_ms`、`error_code`。
自由字段统一收进 `details` 对象，**不污染记录形状**。

异常附加：`exception_type` + `traceback`（脱敏并截断至 `FFWMS_LOG_MAX_TRACEBACK_CHARS`）。

### 1.1.1 统一脱敏路径（P0003.2.3）

所有序列化点共用**同一条文本路径** `redaction.redact_text()`，因此规则不会分叉：

| 序列化点 | 经过的函数 | SQL 字面量脱敏 |
|----------|-----------|----------------|
| JSON 记录 `message` / 显式字段 / `details` | `sanitize()` → `redact_text()` | ✅ |
| JSON 记录 `traceback`（普通异常，非 AppError） | `safe_traceback()` → `redact_text()` | ✅ |
| text 记录 `message` | `redact_text()` | ✅ |
| text 记录 `details` / 可选字段 | `sanitize()` → `redact_text()` | ✅ |
| text 记录 traceback | `safe_traceback()` → `redact_text()` | ✅ |
| `AppError.log_context()` 的 `internal_*` | `redact_text()` + `redact_sql()`（递归） | ✅ |
| 审计 `sanitized_metadata` | `sanitize()` → `redact_text()` | ✅ |

含义：SQL **形态**保留（便于定位），SQL **字面量**（字符串/数字）替换为 `[REDACTED]`；
普通句子（如 `posted 10 EA with batch B1`、`update the record 3 times`）不会被误判为 SQL。

> **重要：正则脱敏不是安全保证。**
> 上述规则基于模式匹配，属**纵深防御**，只能降低误泄漏概率，不能证明"日志里一定没有密钥"。
> 真正的约束是两条工程纪律：**(1) 不把原始凭证拼进 message/details；
> (2) 不把内部诊断返回给客户端。** 代码通过 `AppError` 的双通道（公开/内部）把第 (2) 条变成
> 结构性保证；第 (1) 条仍需代码评审把关。

### 1.2 使用方式

```python
from factoryflow.observability import get_logger

log = get_logger("posting")
log.info("stock_posted", "posted 10 EA", command_ref="cmd-1", location_id="42")
log.exception("posting_failed", "posting aborted")   # 带安全 traceback
```

规则：

- **只**通过 `get_logger(component)` 取 logger；任何模块**不得**自行配置 root logger。
- 不得把异常对象、请求头、请求体、ORM 对象直接序列化。
- 记录后必须继续抛出或显式处理，**不允许静默吞掉异常**。

## 2. 请求关联（Correlation）

中间件：`factoryflow.observability.middleware.CorrelationMiddleware`（纯 ASGI）。

| 标识 | 来源 | 用途 |
|------|------|------|
| `trace_id` | 入站 `X-Trace-ID`（格式合法则复用，否则生成） | 单次请求追踪 |
| `request_id` | 入站 `X-Request-ID`（同上） | 单个 HTTP 请求 |
| `correlation_id` | 入站 `X-Correlation-ID`（**须来源受信**），或业务代码显式绑定 | 跨请求业务流程 |
| `command_ref` | 仅业务代码 `bind_business(command_ref=…)` | 库存过账幂等命令 |

**四者不可互相替代**（P0003.2 §三.7）。`command_ref` 只能通过 `bind_business` 绑定，
且 `bind_business` 拒绝未知字段，防止把 trace id 塞进业务标识。

### 2.2 信任边界：公网入口 / 反向代理 / 内部服务

三类部署位置的期望配置不同。**默认配置面向公网入口**（最保守）：

| 位置 | `TRUSTED_TRACE_SOURCES` | `TRUSTED_CORRELATION_SOURCES` | 行为 |
|------|-------------------------|-------------------------------|------|
| **公网入口（默认）** | 未设置（None） | 空 | trace 仅格式校验；correlation 一律本地 mint |
| **公网入口（严格）** | = 代理地址 | = 代理地址 | 客户端伪造的 trace/correlation 全部被替换 |
| **反向代理之后** | = 代理地址 | = 代理地址 | 代理注入的可信 id 被透传 |
| **内部服务网格** | 对端地址，或留空 | 对端地址，或共享 token | 端到端链路连续 |

要点：

1. **公网客户端不可信**：`trusted_trace_sources` 一旦设置，未列入来源的请求所带
   `X-Trace-ID` 会被替换（事件 `trace_id_rejected`），避免客户端伪造链路。
   若完全不做链路追踪，可设 `FFWMS_TRUST_INBOUND_TRACE_ID=false` 全部丢弃。
2. **反向代理是唯一边界**：代理必须**先剥离**客户端自带的
   `X-Trace-ID` / `X-Request-ID` / `X-Correlation-ID`，再注入自己的值，否则客户端可绕过。
   `trusted_*_sources` 只应填**代理/网关地址**，不要填客户端网段。
3. **内部服务之间**：优先用共享 token（`FFWMS_TRUSTED_CORRELATION_TOKEN`，头名由
   `FFWMS_TRUSTED_CORRELATION_HEADER` 指定）而不是地址白名单，避免 NAT/扩缩容后失配。
4. **correlation 默认不受信**（空集合）：即使格式合法也会被替换，防止任意客户端污染日志关联。
5. **`request_id`** 始终由本服务生成或按格式采纳，不参与跨服务语义，仅用于单请求排查。

地址取自连接对端（`scope["client"]`）。多层代理下对端是**最近一跳代理**，因此白名单
应填最后一跳代理，而不是原始客户端。

### 2.1 格式有效性 vs 来源可信性（P0003.2.1 R03）

correlation id 有**两道独立检查**，任一不满足都不会被采用：

| 检查 | 判定 | 不通过时 |
|------|------|----------|
| **格式有效性** | 匹配 `^[A-Za-z0-9][A-Za-z0-9._:-]{7,63}$` 且 ≤64 字节 | 生成本地 id，记 `rejected_malformed` |
| **来源可信性** | peer 地址在 `FFWMS_TRUSTED_CORRELATION_SOURCES` 内，或携带正确的共享 token 头 | 生成本地 id，记 `rejected_untrusted_source` |

默认 **没有任何来源受信**，因此客户端无法通过伪造 `X-Correlation-ID` 干扰日志关联；
内部会生成本地 id 并回填响应头。受信任上游（如本公司网关/编排器）可通过地址白名单或
共享 token 获得透传能力。

`trace_id` 采用**仅格式校验**（分布式追踪语义），可通过 `FFWMS_TRUST_INBOUND_TRACE_ID=false` 关闭。

不合法/不受信的入站值不会进入响应，只以事件 `trace_id_rejected` /
`correlation_id_rejected` 与 `details.rejected_trace_id` / `details.rejected_correlation_id`
（净化、≤64 字符）记录，供安全关联。

并发隔离：上下文存放于 `contextvars.ContextVar`；请求结束在 `finally` 中 `reset`，
**不跨请求泄漏**。响应头回填 `X-Trace-ID`、`X-Request-ID`，有 correlation 时回填 `X-Correlation-ID`。

未来可映射到 OpenTelemetry：`trace_id` 可直接作为 trace id；本阶段不引入 Collector。

## 3. 健康检查

| 端点 | 语义 | 依赖 |
|------|------|------|
| `/health/live` | 进程存活 | 无（**不触库**） |
| `/health/ready` | 可接收业务流量 | 数据库 `SELECT 1` |
| `/health` | 兼容旧行为，等价存活 | 无 |

`/health/ready` 在数据库不可用时返回 **503**，`status: "not_ready"`、
`checks.database: "unavailable"`、`taskOutcome: "unknown"`。

**语义边界**：健康探测失败只表示本进程当前无法服务，**不代表任何物流任务失败或完成**。
任务结论只能来自任务自身状态与库存过账结果。

## 4. 与审计的关系

运行日志与业务审计**分离**：

- 日志：技术诊断，进 stdout，不落库，可被采样/丢弃。
- 审计：业务动作，落 `audit_event` 表，追加只读，不可改写。
- 普通技术故障（如健康检查失败、连接重试）**不写入**审计表。
- 审计表**不是** `StockLedger` 的替代品（见 `docs/architecture/error-handling.md` §5）。

## 5. 环境与配置

| 变量 | 默认 | 说明 |
|------|------|------|
| `FFWMS_ENVIRONMENT` | development | development / test / production |
| `FFWMS_LOG_LEVEL` | INFO | 非法值启动即失败 |
| `FFWMS_LOG_FORMAT` | json | json / text；生产必须 json |
| `FFWMS_LOG_MAX_TRACEBACK_CHARS` | 4000 | traceback 截断长度 |
| `FFWMS_TRUST_INBOUND_TRACE_ID` | true | trace id 是否可透传（false = 全部丢弃重生成） |
| `FFWMS_TRUSTED_TRACE_SOURCES` | 未设置 | 允许透传 trace id 的来源（逗号分隔/JSON 数组）；未设置=仅格式校验 |
| `FFWMS_TRUSTED_CORRELATION_SOURCES` | 空 | 允许透传 correlation id 的来源（逗号分隔/JSON 数组）；空=全部不受信 |
| `FFWMS_TRUSTED_CORRELATION_HEADER` | `x-ffwms-trusted-source` | 上游共享 token 头名 |
| `FFWMS_TRUSTED_CORRELATION_TOKEN` | 空 | 共享 token；配置后匹配即视为受信来源 |
| `FFWMS_READINESS_CHECK_DATABASE` | true | ready 是否检库 |

## 6. 复用约定（验收标准）

后续业务模块**不需要**再次设计：日志格式、关联 id、健康语义。
统一入口：`from factoryflow.observability import get_logger, bind_business, current_context`。
