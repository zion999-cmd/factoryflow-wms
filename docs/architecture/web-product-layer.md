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

所有业务写（主数据新建/编辑/启停、审批执行、报废核销、单位换算……）都走同一个入口：

```
useSubmission().write(capability, payload)   → SubmissionOutcome
  ├─ done       服务端已确认 → 才刷新列表、关闭抽屉、提示成功
  ├─ unknown    响应未到达（网络中断/5xx）→ 保留 pending，保持表单，不刷新、不宣称成功
  ├─ duplicate  同一次提交已在飞行 → 忽略重复点击，不生成第二个业务命令
  └─ refused    服务端明确拒绝（400/409/422）→ 丢弃 pending，展示服务端原因
```

### 4.1 只读与写入是两条路径

| 路径 | 入口 | 是否产生 `command_ref` | 失败语义 |
|---|---|---|---|
| 只读（列表/详情/工作台/查询） | `invokeRead` / `readCapability` | 否，不登记任何待确认记录 | 失败即失败，无业务事实需要恢复 |
| 业务写入 | `invoke`（经 `useSubmission().run`） | 是，发送前先登记 | 网络中断/5xx 保留引用；明确拒绝清除引用 |

只读走 `POST /v1/capabilities/{id}` 但**不带** `command_ref`：服务端不需要幂等引用，前端也不该在
一次失败的查询后留下一条"结果未知的业务提交"。

### 4.2 记录的隔离与匹配

- 待确认记录带 `principal`、`capabilityId` 与**规范化 payload 原文**（`canonicalPayload`），
  存储于 `sessionStorage`；读取、匹配、重试全部按主体过滤。
- 匹配是**逐字相等**，不是摘要：两个 payload 只要有一个字符不同就是两次提交，不存在哈希碰撞把
  两次提交合并的可能。
- 同一主体再次提交相同 payload 时复用其未定引用（`pendingRefFor`），这是"合法重试"的唯一实现方式。

### 4.3 查询结果的五种判定

`GET /v1/commands/{ref}` 的结果被显式区分，操作员看到的文字各不相同：

| 判定 | 含义 | 状态处理 |
|---|---|---|
| `executed` | 服务端已执行，返回原结果 | 清除该提交的全部待确认记录，广播 `ffwms:reload` 让页面重读事实 |
| `not_found` (404) | **这次查询没找到**，可能尚未到达或在途 | 保留引用，提示可用同一引用重试；不推断"未执行" |
| `denied` (401/403) | 查询被拒绝 | 保留引用，提示会话失效或无权查看；不改变提交状态 |
| `failed` | 查询本身失败（网络/5xx） | 保持未知，提示稍后重查 |
| 未查询 | 操作员尚未查询 | 顶部提示条持续显示，直到被查询或主动放弃 |

- 重新登录、页面切换、普通查询失败都**不会**把未知结果改判为完成或失败。
- 已确认完成或成功重试后，`forgetSubmission` 清除该提交的全部关联记录（含此前多次尝试的引用），
  并通知页面刷新；提示条随之消失。
- 401 统一派发 `ffwms:session-expired` 进入重新认证，不清空未定引用。

### 4.4 不具备命令查询契约的 REST 操作

审批决定/撤销、系统管理等 REST 接口没有 `command_ref` 查询契约，因此**不伪装成 Capability 命令**：
失败或结果不明时，按接口语义**重新读取对象事实**（`GET /v1/approvals/{id}`）并展示服务端真实状态；
状态未变则明确提示"决定尚未生效"，而不是显示成功。

### 4.5 作用域切换

`scopeGeneration` 递增；页面丢弃代号已变化的响应，避免旧响应覆盖新作用域数据。主数据列表另用
请求序号（`loadSeq`）守卫：切换实体时只有最新一次请求可以写入表格，否则上一实体的迟到响应会
显示在新实体的列下。主数据、审批、系统管理三类页面均已接入该生命周期（不只在报废执行页）。

## 5. 工作台：授权范围 ≠ 页面筛选

`overview_service` 把两类谓词分开，二者不可互相替代：

| 谓词 | 来源 | 作用 |
|---|---|---|
| 授权（authority） | 主体被授予的仓库/货主 | 决定"能不能看到"，镜像服务层对象授权 |
| 筛选（filter） | 页面选择的仓库/货主 | 只决定"现在显示哪一部分"，永远不能扩大授权 |

- **任务**按 `authorize_task` 的规则授权：任务仓库、**每一行**的库存身份货主、以及行上所有来源/
  建议/实际目标库位所在仓库都必须落在授权内。一个任务同时含两个货主时，只持有其中一个货主的账号
  **整条任务都看不到**（拿到一行不等于拿到整条多货主任务）；没有行的任务视为不可证明，同样拒绝。
- **跨仓在途**同时要求两端都在授权内（与 `transfer_service` 的跨仓契约一致）；页面筛选按既有视图规则
  "从任一端可见"，但不会放宽授权集合。请求未授权仓库仍然被拒绝，而不是返回空页。
- **冻结量**取**当前剩余冻结事实**（`StockHoldAllocation` 明细求和，按 `StockHold.uom` 分组），
  不是最初申请量：冻结 10 件、释放 4 件后工作台显示 6 件。
- 非全局主体授权集合为空时 **fail-closed**（拒绝），不解释为"不受限"。
- 任务样本用 `EXISTS` 谓词而非 join，去重后才 `LIMIT`，不会因多行匹配重复计数。

## 6. 数值精度

数量/金额一律十进制字符串；`formatDec` 只做展示，`addDec` 用 BigInt 精确累加。
禁止 `parseFloat`/`Number` 参与业务计算（0.1+0.2 ≠ 0.3 会造成库存假象）。

## 7. 主数据生命周期与可编辑字段

主数据不由一套通用请求驱动：每类实体在 `pages/masterdata/entities.ts` 声明自己的
`identity`（`code` / `product_id`）、`editFields` 与 `actions`（每项自带真实 payload 与可见性条件）。

| 实体 | 契约 | 生命周期动作 | 可编辑字段 |
| --- | --- | --- | --- |
| 货主 / 站点 / 仓库 / 库区 / 库位类型 / 库位 | `CAP-MD-012` | `create` / `update` / `disable` / `enable` | 名称、时区、类型、混放、容量、拣货顺序等（**code/id 不可改**） |
| 计量单位 | `CAP-MD-012` (`entity=uom`) | `create` / `update` / `disable` / `enable` | 名称、`decimals_allowed`（已被库存使用时冻结） |
| 单位换算 | `CAP-MD-010` | `create` / `list`（契约无 update/delete） | —（关系由 `from_uom`+`to_uom` 标识；已参与过账的关系不得改写） |
| 物料 | `CAP-MD-013` | `create` / `update` / `flags` / `disable` | 名称、分类、待检策略（`uom`/`owner` 属库存身份，拒绝修改） |
| 包装规格 | `CAP-MD-009` | `create` / `retire` / `enable` | —（数量与单位是历史事实） |
| HU 类型 | `CAP-HU-008` | `create` / `update` / `disable` / `enable` | 名称、混装策略、可嵌套类型、载具类型、重量/容积 |
| 载具 | `CAP-HU-009` | `update` / `retire` / `recover` | 型号、皮重、载重/容积（已发运后不可编辑） |

不可变字段在界面上只读展示（“标识不可修改”），服务端亦拒绝：`_EDITABLE` 白名单之外的字段
返回 `VALIDATION_ERROR` 并附 `editable` 列表；已被业务引用的枚举（如 `decimals_allowed`）同样拒绝。

## 8. Copilot 上下文契约（P0006.5 预留）

`CopilotContext` = `{ module, subject?, scope, capabilityIds[] }`：
模型只看到**已授权**上下文与能力清单；运行时不可直接读库、不可自行审批、
不可生成库存事实。本阶段 `runtime: not_enabled`，界面如实标注而非模拟回答。

## 9. 部署形态

FastAPI 同进程提供 API 与静态资源：`/app`（SPA）、`/app/assets`（构建产物）、`/v1`（接口）。
反向代理只需把站点根路径转发到该进程；无 Node 运行时、无独立前端服务器。

## 10. 未覆盖（后续阶段）

- P0006.2：仓库可视化建模（Designer）与 CAD 辅助；
- P0006.3：入库/出库/库存/库内/盘点/逆向业务操作页与完整列表；
- P0006.4：PDA 现场作业；
- P0006.5：真实模型运行时、提案-审批-执行链路。
