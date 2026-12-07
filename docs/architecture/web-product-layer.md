# 产品交互层架构（P0006.1）

> 适用于 Web 管理端；P0006.2 Designer、P0006.4 PDA 与 P0006.5 Copilot 复用同一接口与上下文模型。

## 1. 分层

```
浏览器（React SPA，/app）
  ├── pages/          业务屏幕（工作台、主数据、审批、系统管理）
  ├── api/client.ts   能力调用（唯一业务入口）
  ├── api/commands.ts command_ref 生命周期 + 结果未知处理
  ├── auth/*          会话、权限提示（非安全边界）
  └── copilot/*       上下文契约（P0006.5 复用）
        │  HTTPS 同源
        ▼
FastAPI（既有可信 Capability）
  ├── POST /v1/capabilities/{id}   身份/权限/作用域/审批全部服务端注入
  ├── GET  /v1/commands/{ref}      命令结果事实（幂等重放的权威来源）
  ├── /v1/auth/*、/v1/approvals/*、/v1/admin/*、/v1/auth/me
  └── 静态资源：/app/assets/*、SPA 回退
        ▼
PostgreSQL（业务事实与审计）
```

前端**没有**数据库访问路径，也不缓存业务事实；刷新即重新读取。

## 2. 能力边界

- 一个业务操作 = 一个 capability 调用；Web/PDA/Copilot 共用同一契约。
- 契约来源：`docs/contracts/capability-manifest.json`（机器可读）与
  `docs/contracts/openapi.json`（类型生成）。前端类型由 OpenAPI 生成，不手写业务模型。
- 权限：`/v1/auth/me` 返回服务端验证的权限与作用域；前端只据此决定**可见性**。
- 对象授权发生在 handler 内部（`authorize_object` / `authorize_task`），页面无法绕过。

## 3. 会话与作用域

- 登录返回 bearer token，存 `sessionStorage`；刷新页面重新向服务端校验。
- 作用域（仓库/货主）来自服务端；界面切换只是**过滤**，不会扩大权限。
- 默认货主为"全部授权货主"：默认只显示第一个货主会静默隐藏其余库存，属产品错误。

## 4. 命令引用与结果未知

```
invoke(capability, payload, command_ref)
  ├─ 成功 → 清除 pending，返回结果
  └─ 网络中断 → 保留 pending；调用方先 lookupCommand(ref)
        ├─ 有结果 → 展示真实结果（不重复提交）
        └─ 无结果 → 允许用同一 command_ref 重试（服务端幂等）
```

服务端保证：同一 `command_ref` + 相同 payload = 重放；不同 payload = 冲突。

## 5. 数值精度

数量/金额一律十进制字符串；`formatDec` 只做展示，`addDec` 用 BigInt 精确累加。
禁止 `parseFloat`/`Number` 参与业务计算（0.1+0.2 ≠ 0.3 会造成库存假象）。

## 6. Copilot 上下文契约（P0006.5 预留）

`CopilotContext` = `{ module, subject?, scope, capabilityIds[] }`：
模型只看到**已授权**上下文与能力清单；运行时不可直接读库、不可自行审批、
不可生成库存事实。本阶段 `runtime: not_enabled`，界面如实标注而非模拟回答。

## 7. 部署形态

FastAPI 同进程提供 API 与静态资源：`/app`（SPA）、`/app/assets`（构建产物）、`/v1`（接口）。
反向代理只需把站点根路径转发到该进程；无 Node 运行时、无独立前端服务器。

## 8. 未覆盖（后续阶段）

- P0006.2：仓库可视化建模（Designer）与 CAD 辅助；
- P0006.3：入库/出库/库存/库内/盘点/逆向业务操作页与完整列表；
- P0006.4：PDA 现场作业；
- P0006.5：真实模型运行时、提案-审批-执行链路。
