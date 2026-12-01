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

## 八、实施影响（供 W2 授权评审）

- 预计 1 个迁移（`0018`，仅会话/服务账户表）；**不改**库存、单据、余额、流水表。
- 45 项 handler 需逐个改为从 context 取范围；不可用全局默认值。
- 现有测试需注入可信 context；**不得**保留匿名超级权限以通过旧测试。
