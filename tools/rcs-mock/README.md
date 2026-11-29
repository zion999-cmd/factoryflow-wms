# RCS Mock（Hikrobot RCS-2000 V4.4 协议模拟）

> **这是协议测试工具，不是生产 Adapter。**
> Mock 通过 ≠ 真实 AGV/RCS 联调通过。默认**不校验签名**，不得当作真实 RCS 的安全保证。
> 本服务**没有数据库**，结构上不可能写入 FactoryFlow 库存。

## 它做什么

在无真实 AGV/RCS 的情况下，提供可重复运行的协议端点，用于开发与合同测试未来的
Hikrobot Adapter：任务下发/查询/取消/继续、载具绑定/解绑，以及 RCS→WMS 的任务回馈与
资源申请接收端模拟。

## 快速开始

```bash
cd tools/rcs-mock
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m rcs_mock            # 默认 127.0.0.1:8180
curl -s http://127.0.0.1:8180/_mock/health
```

交互式文档：`http://127.0.0.1:8180/docs`。

## 端点

### RCS 侧（WMS 调用，前缀 `/rcs/rtas`）

| 方法 | 路径 |
|------|------|
| POST | `/api/robot/controller/task/submit` |
| POST | `/api/robot/controller/task/query` |
| POST | `/api/robot/controller/task/cancel` |
| POST | `/api/robot/controller/task/extend/continue` |
| POST | `/api/robot/controller/carrier/bind` |
| POST | `/api/robot/controller/carrier/unbind` |

### WMS 接收端模拟（RCS 调用）

| 方法 | 路径 |
|------|------|
| POST | `/api/robot/reporter/task` |
| POST | `/api/robot/reporter/resource` |

### Mock 控制面（**非厂商协议**，前缀 `/_mock`）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/_mock/health` | 健康 + `authEnabled` + `storesInventory:false` |
| GET | `/_mock/state` | 任务/绑定/回调/故障快照 |
| POST | `/_mock/reset` | 清空全部状态 |
| POST | `/_mock/tasks/{code}/status` | 设置任务厂商状态 |
| POST | `/_mock/faults` | 注入故障 |
| DELETE | `/_mock/faults` | 清除故障 |
| POST | `/_mock/auth` | 开启/关闭 Authorization 头校验 |
| POST | `/_mock/callbacks/task` | 直接记录一条回调 |
| GET | `/_mock/callbacks/{code}` | 查看回调记录与重复情况 |

## 配置（环境变量，前缀 `RCSMOCK_`）

| 变量 | 默认 | 说明 |
|------|------|------|
| `RCSMOCK_HOST` | `127.0.0.1` | 监听地址（默认 loopback；非 loopback 需显式授权） |
| `RCSMOCK_ALLOW_REMOTE` | `false` | 允许非 loopback 监听。**控制面无鉴权，仅供测试** |
| `RCSMOCK_PORT` | `8180` | 端口（避开 5433/6379/8000） |
| `RCSMOCK_SERVICE_PREFIX` | `/rcs/rtas` | 服务前缀 |
| `RCSMOCK_REPORTER_TASK_PATH` | `/api/robot/reporter/task` | 回馈路径（厂商可配置，**实际生效**） |
| `RCSMOCK_REPORTER_RESOURCE_PATH` | `/api/robot/reporter/resource` | 资源申请路径（**实际生效**） |
| `RCSMOCK_AUTH_ENABLED` | `false` | 是否校验 Authorization 头**形状**（不验签） |
| `RCSMOCK_APP_KEY` / `RCSMOCK_APP_SECRET` | 虚构值 | 测试用；真实值只从环境注入 |

## 监听与安全边界

默认只绑定 loopback（`127.0.0.1`）。绑到非 loopback 地址必须显式授权：

```bash
# 默认：仅本机可访问
.venv/bin/python -m rcs_mock

# 显式允许远程监听（会在 stderr 打印安全警告）
RCSMOCK_ALLOW_REMOTE=true RCSMOCK_HOST=0.0.0.0 .venv/bin/python -m rcs_mock

# 未授权时的行为：直接拒绝启动（退出码 2），不会静默监听
RCSMOCK_HOST=0.0.0.0 .venv/bin/python -m rcs_mock   # -> 拒绝
```

**控制面 `/_mock/*` 没有任何鉴权**：可重置状态、注入故障、开关鉴权校验。
它只是测试工具，**不提供任何生产安全能力**。`/_mock/health` 会返回
`controlPlane: "unauthenticated-test-only"` 与 `loopbackOnly`，便于核对。

## 可配置的回调路径

接收端模拟路径遵循厂商文档「路径可配置」的说明，在应用构建时从
`RCSMOCK_REPORTER_TASK_PATH` / `RCSMOCK_REPORTER_RESOURCE_PATH` 读取（或
`create_app(reporter_task_path=..., reporter_resource_path=...)` 显式传入）。
`/_mock/health` 的 `reporterTaskPath` / `reporterResourcePath` 返回实际生效值。

## 故障注入

```bash
# 下一次 query 返回错误码
curl -X POST localhost:8180/_mock/faults \
  -H 'Content-Type: application/json' \
  -d '{"kind":"error_code","code":"Err_Internal","message":"boom"}'

# 下一次 submit 连接被中断（模拟网络不可达）
curl -X POST localhost:8180/_mock/faults -d '{"kind":"unreachable"}' -H 'Content-Type: application/json'

# 下一次 query 与回调记录不一致（练习对账）
curl -X POST localhost:8180/_mock/faults -d '{"kind":"inconsistent"}' -H 'Content-Type: application/json'

# 慢响应
curl -X POST localhost:8180/_mock/faults -d '{"kind":"timeout","seconds":2}' -H 'Content-Type: application/json'
```

## 契约测试

```bash
# 仓库根目录
make contract
```

覆盖 RC-01 ~ RC-12（正常流程、幂等重放、丢失响应恢复、重复/乱序回调、全状态映射、
取消竞态、继续执行、载具绑定、资源申请、**FINISHED 不产生库存流水**、异常与超时、
trace/request-id 与鉴权限制）。

## 已知限制（刻意未实现）

- **HMAC-SHA256 验签未实现**（`NOT_IMPLEMENTED / UNVERIFIED`）：厂商文档未明确签名规范化拼接规则，
  按 P0002 §3.4 不猜测算法。`rcs_mock.auth.verify_signature()` 显式抛 `NotImplementedError`。
  开启鉴权时只校验头**形状**。因此 RC-12 整体不构成完整 PASS（见 `docs/research/rcs-v44-contract-mapping.md` §8.1）。
- 未实现端点：物料绑定/解绑、外设执行通知、交管区申请释放、机器人/载具状态查询、
  区域暂停/归巢/驱离/封锁（范围外，待后续提案）。
- 仅接受 `taskType = PF-LMR-COMMON`（其余返回 `Err_TaskTypeNotSupport`）。

## 溯源

- 字段与语义来源：`docs/research/rcs-v44-contract-mapping.md`（含 DOC/TEST/ASSUMPTION/UNVERIFIED 标注）。
- 中性契约：`docs/contracts/transport-execution.md`。
- 厂商原文不进入 Public 仓库（`docs/vendor/`，被忽略）。
