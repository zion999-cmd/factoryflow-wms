# RP-01 · W1 可信身份与作用域契约（设计，未实施）

> 基线 `3e4dfaf`。本文件是**契约设计**，不含实现。W2～W5 必须另行授权（RP-01 §十）。

## 一、Trusted Principal（可信主体）

```text
TrustedPrincipal
  principal_id      : str           # 用户 ID / 服务账户 ID / 设备 ID
  principal_type    : enum(user | service | device | agent)
  display_name      : str
  credential_ref    : str           # 凭据指纹（不存明文）
  authenticated_at  : datetime
  issuer            : str           # 签发方（本地会话 / 外部 IdP）
```

**不可由客户端伪造**：principal 只能由凭据校验层（`api/deps.py`）产生；
HTTP 头、payload、模型输出中的任何 `user_id`/`principal` 字段**一律忽略**（RP01-G1）。

## 二、Authorization Context（授权上下文）

```text
AuthorizationContext
  principal        : TrustedPrincipal
  delegation       : Delegation | None     # 代理链: agent → user → service
  permissions      : frozenset[str]        # 由服务端签发，非调用方传入
  warehouse_ids    : frozenset[int]        # 允许访问的仓库
  owner_ids        : frozenset[int]        # 允许访问的货主
  session_id       : str
  correlation_id   : str
```

- `delegation.chain` 记录"谁代表谁"，审计必留（RP01-G9）。
- **作用域不可放大**：payload 中的 `warehouse_id`/`owner_id` 只能**收窄**（取交集），
  请求超出上下文即 `SCOPE_VIOLATION`（RP01-G2）。

## 二之二、可信执行边界（W1-F01）

**核心区分**：`TrustedPrincipal` / `AuthorizationContext` 是**可构造的数据对象**；
只有被某条受信任边界验证后产出的实例，才是**执行上下文**。类型存在 ≠ 认证成功。

| 入口 | 如何取得可信上下文 | 允许 | 禁止 |
|------|---------------------|------|------|
| HTTP | `api/deps.py` 校验凭据（会话/设备令牌/服务密钥）→ 产出 context；**请求体/headers 的身份字段一律忽略** | ✅ 通过 verifier 产出的 context | ❌ 直接把 payload 里的 `warehouse_id`/`owner_ids` 当作用域 |
| 进程内 `CapabilityClient` | 构造函数**必须**接收已验证的 context（或由受控工厂注入）；不再接受裸 `granted` 集合 | ✅ `CapabilityClient(context=verified)` | ❌ `CapabilityClient(granted={"*"})` 自授全权 |
| CLI / 后台任务 | 通过服务账户凭据（配置文件/环境变量注入的密钥）换取 context；每次启动记录 principal | ✅ 服务账户 context | ❌ 以 `--skip-auth`、`--granted all` 绕过 |
| 测试 | **测试工厂**（独立模块）构造 context，且仅在测试数据前缀/测试数据库内生效 | ✅ `test_context(permissions=..., owners=..., warehouses=...)` | ❌ 生产代码路径引用测试工厂；❌ 生产默认装配测试 principal |

**生产禁止项（硬约束）**：
1. 生产不得由调用方提供 `granted` 集合作为授权依据（现有构造参数形态在 W2 中废弃/收窄）。
2. 生产不得接受自报 principal；`CallContext.user_id` 只能来自凭据层。
3. 测试工厂与服务账户主体**物理隔离**：测试工厂不进入 `factoryflow.security` 的生产导出；
   服务账户密钥来自运行时注入，不得硬编码；两者在审计中的 `principal_type` 分别为
   `test`（仅测试库）/ `service`。

> RP01-G1（主体不可伪造）与 G8（无匿名绕过）在本节定义；实现落在 W2。

## 二之三、作用域规则详解（W1-F02）

| 规则 | 允许 | 拒绝 |
|------|------|------|
| **空集合**：`warehouse_ids` 或 `owner_ids` 为空 | 调用**无仓库/货主维度**的能力（如 `/health`、纯字典查询） | 任何带仓库/货主维度的能力 → `SCOPE_VIOLATION`（空集合 ≠ 全量，绝不解释为"不限"） |
| **显式全局权限** | 上下文携带 `scope.global=true` 且该主体被授予 `*.global` 权限，且审计记录该次全局访问 | 仅凭角色名/管理员布尔值视为全局；未授予 `*.global` 却请求跨仓 → 拒绝 |
| **Delegation 交集** | Agent 的有效权限 = `agent.permissions ∩ user.permissions`；有效范围 = 两者 `owners/warehouses` **交集** | Delegation 只缩小不放大：任一维度取并集、或 agent 单独持有 user 没有的权限 → 拒绝并审计 |
| **多对象/多仓库/跨货主** | 请求内所有对象逐一通过授权后整体执行（同一事务） | 任一对象越界 → 整批拒绝（**不做部分成功**），并指明越界对象 id |
| **查询参数缺失** | 服务端按上下文**强制注入**过滤条件（无 `warehouse_id` 时用上下文的仓库集合） | 参数缺失时返回全量；或允许客户端传 `warehouse_id=null` 表示"全部" |
| **不存在 vs 无权** | 无权访问的对象按**不存在**返回（`404 NOT_FOUND`），避免泄露存在性 | 对无权对象返回 `403` 并带上对象元数据（泄露存在性/归属）；仅在对象**已在**调用者范围内但操作不允许时返回 `403` |

补充判定顺序：先做**范围存在性**（对象是否存在且属于我的范围），再做**动作权限**；
因此"别人的对象"表现为 404，"我的对象但我无权做此动作"表现为 403。

## 二之四、委托授权与审计主体（W2-F03 / W2-F04）

**委托（fail-closed）**

- `delegated_by` 只是**声明**，不是委托成立的证明；仅凭 `delegator_id` 字符串**不得**签发上下文。
- 只有当存在**受信任委托人授权记录**（服务端委托授权记录，不是审计行）时才可签发，
  且**有效权限 = 代理 ∩ 委托人**，**仓库范围与货主范围分别取交集**。
- 交集为空（无共享权限 / 无共享范围）→ `DELEGATION_REFUSED` 或 `SCOPE_VIOLATION`，**拒绝签发**。
- 代理不得通过配置更大的权限/范围超过委托人；审计 `delegation` 字段**仅作留痕**，
  **不得**以审计记录替代授权校验。
- 普通（非委托）用户/服务账户按已验证账户权限正常运行。

**审计主体**

- 有可信 context 时，审计主体**只能**由其派生（`principal_id` / `principal_type` /
  `session_id` / `delegation`）；自报 `caller` 与 principal 冲突时**拒绝构造**。
- 拒绝、错误、成功走同一 `_audit_subject()` 口径。
- 匿名 401 的审计写入在**独立短事务**内完成，既不提交也不回滚主请求事务；
  写入失败**不得静默**：发出 `authentication_denial_audit_failed`（仅含错误类型，
  不含凭据），HTTP 仍为 401 且返回零库存数据。

## 三、权限模型

| 层 | 内容 | 现状 |
|----|------|------|
| ① 认证 | 凭据 → principal | ❌ 未实现 |
| ② 权限 | `permissions` 字符串（现有契约声明） | 🟡 存在，但由调用方传入 |
| ③ 作用域 | `warehouse_ids` / `owner_ids` 交集校验 | ❌ 未实现 |
| ④ 对象授权 | 目标对象的 `warehouse_id`/`owner_id` 是否在①②③内 | ❌ 未实现 |

**执行顺序（强制）**：认证 → 权限 → 作用域 → 对象授权 → handler。
任一步拒绝，**不得执行 handler**（RP01-G4），且不得产生业务副作用（RP01-G5）。

## 四、认证适配边界

| 调用方 | 凭据形态（建议） | 主体类型 |
|--------|------------------|----------|
| Web 管理端 | 会话 Cookie / Bearer | `user` |
| PDA / RF | 设备绑定令牌 + 用户会话 | `user` + `device` |
| 设备 / AGV | 服务账户密钥（mTLS 或签名） | `service` |
| 外部 Agent / AI | 代理令牌 + 委托链 | `agent`（delegation 指向人类发起者） |

适配层**只做凭据→principal 的转换**，不做业务判断；不同形态可并存，退出码与错误码统一。

## 五、拒绝语义与审计

```text
403 SCOPE_VIOLATION      作用域不满足（跨货主/跨仓库）
403 PERMISSION_DENIED    缺少权限
401 UNAUTHENTICATED      无/无效凭据
```

审计事件（拒绝也必须写，且**不含敏感值**）：
`principal_id`、`principal_type`、`delegation.chain`、`capability_id`、`target_object`(id 级)、
`denial_reason`、`correlation_id`、`at`。

## 六、与 45 项契约的关系

- 只读契约（10，R2）：必须按 `warehouse_ids/owner_ids` **过滤结果**，而非仅校验参数。
- 写契约（R0/R1/R3）：必须在**副作用前**完成对象授权；`ApprovalGrant` 校验位置不变（在其后）。
- 现有 `approval_scope_fields` 已实现"批准绑定具体对象"，本契约补的是"**调用者是否有权碰该对象**"。

## 七、验收关口映射（RP-01 §八）

| 关口 | 本契约对应 |
|------|-----------|
| G1 主体不可伪造 | §一（principal 仅由凭据层产生） |
| G2 作用域不可放大 | §二（交集/收窄） |
| G3 无跨货主泄露 | §三④ + §六（结果过滤） |
| G4 副作用前授权 | §三执行顺序 |
| G5 拒绝不改事实 | §五 + 测试 S-04 |
| G8 无匿名绕过 | §一 + `api/deps.py` 强制依赖 |
| G9 拒绝可追溯 | §五 审计事件 |

## 八、实施阶段边界（W1-F03，替代旧影响评估）

### 8.1 阶段划分（严格分阶段授权）

| 阶段 | 范围 | 明确不包含 |
|------|------|-----------|
| **W2 身份上下文与受控调用** | 凭据适配边界、`api/deps.py`、`security/`（principal/context/verifier/denial audit）、`CapabilityClient` 接受已验证 context、**受控调用机制**、最小测试（S-01/S-03/S-06 + 拒绝审计） | ❌ 不逐个改造 45 个 handler 的业务逻辑；❌ 不做行级过滤 |
| **W3 对象与行级授权** | 只读契约的结果过滤、写契约的对象归属校验、多对象整批拒绝、404/403 语义 | ❌ 不新增业务能力 |
| **W4 45 项逐项闭环** | 45 项契约逐个验证与改造、HTTP 入口收紧、逐项授权测试矩阵 | ❌ 不改库存/过账语义 |
| W5 | 安全验收、Handoff、回归报告 | — |

### 8.2 W2 实际拟修改文件

| 文件 | 变更 | 兼容层 |
|------|------|--------|
| `src/factoryflow/security/{__init__,principal,context,verifier,denial}.py`（新增） | 主体/上下文/验证/拒绝审计 | — |
| `src/factoryflow/api/deps.py`（新增） | HTTP 凭据 → context 依赖 | 未提供凭据时**不降级为匿名** |
| `src/factoryflow/capabilities/client.py` | 新增 `context=` 构造路径；`granted=` 标记为 **legacy（仅测试）** | legacy 路径在 `settings.environment != 'test'` 时拒绝构造 |
| `src/factoryflow/capabilities/__init__.py` | `authorise()` 增加 context 优先路径 | 旧 `granted` 集合路径保留一个版本，带 deprecation 审计 |
| `src/factoryflow/api/routes.py` | **W2 关闭该接口的业务读取**：挂 context 依赖后返回 `404`（或不暴露路由），**不返回任何库存数据**；W3 完成范围过滤与越权测试后再开放 | 无 |
| `tests/test_security_context.py`（新增） | S-01/S-03/S-06 + 拒绝审计 + 测试工厂隔离 | 测试工厂不放生产导出 |

### 8.3 迁移

`0018`（会话/服务账户表）**仅列为候选**，需 W2 复审时单独确认；W2 的最小实现可先用
运行时配置+签名令牌，不强制建表。**本轮不授权任何迁移。**

### 8.4 W2 验收关口

- 生产环境构造 `CapabilityClient(granted=...)` → 拒绝（可测）；
- **`/v1/stock/balances`：匿名与已认证业务主体均不得取得未授权库存数据**（W2 阶段该接口不返回业务数据）；
- payload 自报 `warehouse_id` 超出 context → `SCOPE_VIOLATION`，handler 未执行；
- 测试工厂仅在测试库生效，生产导出中不存在；
- 现有 527 后端 + 83 contract 测试**仍然通过**（除需显式注入 context 的调用点）。

### 8.5 W2 期间 HTTP 库存接口策略（W1-R01）

W2 **不实施行级授权**，因此**不能**用"已认证"替代"已授权范围"：

| 情形 | W2 行为 | 理由 |
|------|---------|------|
| 匿名调用 `/v1/stock/balances` | `401`，**零数据**，写拒绝审计 | 无主体即无范围 |
| 已认证但未完成数据范围授权（W2 现状） | **不返回库存数据**（`404` 或不暴露路由） | 认证 ≠ 授权；返回数据即越权 |
| 权限字符串具备 `stock.read` 但无行级过滤 | **仍然拒绝** | **禁止以权限字符串检查代替行级授权** |
| W3 完成范围过滤 + 对象授权 + 越权测试后 | 按上下文范围返回（结果过滤生效） | 重新开放的**唯一**条件 |

**红线**：任何"先用权限字符串放行、后续再补过滤"的做法都被禁止；
W2 的该接口默认**不可用于业务读取**，前端/CLI/设备不得依赖它。
