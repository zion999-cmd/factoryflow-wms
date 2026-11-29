# 可观测性基线（Observability）

> 状态：P0003.2 建立。统一 Logging / Correlation / Health 三项能力，供后续 WMS Core、
> Business Plugins 与 Integration Adapters 直接复用，不必各自实现。

## 1. 结构化日志

- 模块：`factoryflow.observability.logging`
- 输出：**JSON Lines 到 stdout**（`FFWMS_LOG_FORMAT=json`，默认）；本机调试可用 `text`。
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
| `trace_id` | 入站 `X-Trace-ID`（受信则复用，否则生成） | 单次请求追踪 |
| `request_id` | 入站 `X-Request-ID`（同上） | 单个 HTTP 请求 |
| `correlation_id` | 入站 `X-Correlation-ID`，或业务代码显式绑定 | 跨请求业务流程 |
| `command_ref` | 仅业务代码 `bind_business(command_ref=…)` | 库存过账幂等命令 |

**四者不可互相替代**（P0003.2 §三.7）。`command_ref` 只能通过 `bind_business` 绑定，
且 `bind_business` 拒绝未知字段，防止把 trace id 塞进业务标识。

受信校验：仅接受匹配 `^[A-Za-z0-9][A-Za-z0-9._:-]{7,63}$` 且 ≤64 字节的入站 id；
不合法者**重新生成内部 id**，并把被拒值以 `trace_id_rejected` 事件、
`details.rejected_trace_id`（净化、≤64 字符）记录，用于安全关联。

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
| `FFWMS_CORRELATION_HEADER_TRUSTED` | true | 是否信任合法入站 id |
| `FFWMS_READINESS_CHECK_DATABASE` | true | ready 是否检库 |

## 6. 复用约定（验收标准）

后续业务模块**不需要**再次设计：日志格式、关联 id、健康语义。
统一入口：`from factoryflow.observability import get_logger, bind_business, current_context`。
