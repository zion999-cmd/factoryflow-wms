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

## 4. 写入提交生命周期（唯一实现：`api/submission.ts`）

所有业务写（主数据新建/编辑/启停、审批执行、报废核销……）都走同一个入口：

```
useSubmission().write(capability, payload)   → SubmissionOutcome
  ├─ done       服务端已确认 → 才刷新列表、关闭抽屉、提示成功
  ├─ unknown    响应未到达（网络中断/5xx）→ 保留 pending，保持表单，不刷新、不宣称成功
  ├─ duplicate  同一次提交已在飞行 → 忽略重复点击，不生成第二个业务命令
  └─ refused    服务端明确拒绝（400/409/422）→ 丢弃 pending，展示服务端原因
```

规则（P0006.1 §5）：

- **一个业务提交一个 `command_ref`**。未知结果时引用被保留（`localStorage`，按 principal 隔离），
  同一 payload 的合法重试会复用原引用（`pendingRefFor` + 稳定 payload 摘要），由服务端重放而非重复落账。
- **未知结果先查询**。顶部 `PendingCommandsBar` 持有所有未定提交；操作员点「查询结果」时调
  `GET /v1/commands/{ref}`：有结果则落地并可刷新，无结果则明确告知可安全重试。
- **区分三类失败**：命令不存在（未到达服务端）／查询失败（网络或权限）／权限拒绝（401/403）分别提示；
  401 统一派发 `ffwms:session-expired` 进入重新认证，不清空未定引用。
- **只读不产生引用**：列表/详情/仪表盘走 `readCapability`，失败仅提示，不写 pending。
- **作用域切换**：`scopeGeneration` 递增；页面丢弃代号已变化的响应，避免旧响应覆盖新作用域数据。
- 主数据、审批、系统管理三类页面均已接入该生命周期（不只在报废执行页）。

## 5. 数值精度

数量/金额一律十进制字符串；`formatDec` 只做展示，`addDec` 用 BigInt 精确累加。
禁止 `parseFloat`/`Number` 参与业务计算（0.1+0.2 ≠ 0.3 会造成库存假象）。

## 6. 主数据生命周期与可编辑字段

主数据不由一套通用请求驱动：每类实体在 `pages/masterdata/entities.ts` 声明自己的
`identity`（`code` / `product_id`）、`editFields` 与 `actions`（每项自带真实 payload 与可见性条件）。

| 实体 | 契约 | 生命周期动作 | 可编辑字段 |
| --- | --- | --- | --- |
| 货主 / 站点 / 仓库 / 库区 / 库位类型 / 库位 | `CAP-MD-012` | `create` / `update` / `disable` / `enable` | 名称、时区、类型、混放、容量、拣货顺序等（**code/id 不可改**） |
| 计量单位 | `CAP-MD-012` (`entity=uom`) | `create` / `update` / `disable` / `enable` | 名称、`decimals_allowed`（已被库存使用时冻结） |
| 物料 | `CAP-MD-013` | `create` / `update` / `flags` / `disable` | 名称、分类、待检策略（`uom`/`owner` 属库存身份，拒绝修改） |
| 包装规格 | `CAP-MD-009` | `create` / `retire` / `enable` | —（数量与单位是历史事实） |
| 单位换算 | `CAP-MD-010` | 只读列表 | — |
| HU 类型 | `CAP-HU-008` | `create` / `update` / `disable` / `enable` | 名称、混装策略、可嵌套类型、载具类型、重量/容积 |
| 载具 | `CAP-HU-009` | `update` / `retire` / `recover` | 型号、皮重、载重/容积（已发运后不可编辑） |

不可变字段在界面上只读展示（“标识不可修改”），服务端亦拒绝：`_EDITABLE` 白名单之外的字段
返回 `VALIDATION_ERROR` 并附 `editable` 列表；已被业务引用的枚举（如 `decimals_allowed`）同样拒绝。

## 7. Copilot 上下文契约（P0006.5 预留）

`CopilotContext` = `{ module, subject?, scope, capabilityIds[] }`：
模型只看到**已授权**上下文与能力清单；运行时不可直接读库、不可自行审批、
不可生成库存事实。本阶段 `runtime: not_enabled`，界面如实标注而非模拟回答。

## 8. 部署形态

FastAPI 同进程提供 API 与静态资源：`/app`（SPA）、`/app/assets`（构建产物）、`/v1`（接口）。
反向代理只需把站点根路径转发到该进程；无 Node 运行时、无独立前端服务器。

## 9. 未覆盖（后续阶段）

- P0006.2：仓库可视化建模（Designer）与 CAD 辅助；
- P0006.3：入库/出库/库存/库内/盘点/逆向业务操作页与完整列表；
- P0006.4：PDA 现场作业；
- P0006.5：真实模型运行时、提案-审批-执行链路。
