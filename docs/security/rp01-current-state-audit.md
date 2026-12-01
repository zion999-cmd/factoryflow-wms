# RP-01 · W0 当前代码安全边界审计

> 基线 `3e4dfaf`。**本轮仅 W0 + W1（RP-01 §十）**：审计与契约设计，**未改任何业务代码**。

## 一、真实入口核查（逐项实测）

| 入口 | 事实 | 风险 |
|------|------|------|
| `api/routes.py::GET /v1/stock/balances` | `select(StockBalance)` **无任何过滤**，直接返回全部余额行；**无认证、无 Depends 主体** | **R0 匿名全量读取**（跨货主/跨仓库） |
| `api/routes.py::GET /health`、`api/health.py` | 无主体、无数据 | 可接受（健康检查） |
| `db.py::get_session` | 直接产出 `Session`，无会话主体绑定 | 服务层无法知道"谁在调用" |
| `capabilities/client.py::CapabilityClient(granted={...})` | 权限集合由**构造参数**传入；进程内任何调用方都可传全集 | 内部可绕过（RP01-G8 未满足） |
| `capabilities/__init__.py::authorise()` | 仅 `permissions - granted` 字符串比对 | 无仓库/货主作用域、无行级过滤 |
| `capabilities/client.py::CallContext` | 只有 `user_id/service_id/session_id`，且仅在审计中记录 | **无 warehouse/owner**，审计可追溯但不可拒绝 |
| 45 项 handler | 由 `make_handlers(session)` 直接执行；多数信任 payload 中的 `warehouse_id/owner_id` | 客户端可自报范围 |
| `capabilities/approval.py` | `ApprovalGrant` 核验 + `approval_scope_fields` 必填绑定 | 已具备（不属本缺口） |

**结论**：当前不存在可信主体模型；权限是"调用方自报"，作用域是"payload 自报"，
HTTP 层存在**匿名全量读取**路径。这印证 P0005-B 的 `READY = 0` 与 P0005-C 的 G-6。

## 二、45 项契约越权风险矩阵

分级：**R0** 写库存事实或匿名读取全量；**R1** 写业务单据；**R2** 只读但需范围过滤；**R3** 写主数据。

分布（脚本按 `side_effect` 与 `effects` 计算，非手工）：
**R0 = 16 · R1 = 17 · R2 = 10 · R3 = 2**（合计 45）。

| Contract | Side Effect | 风险级 | 越权后果 | 需要的范围校验 |
|---|---|---|---|---|
| `CAP-CNT-001` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-CNT-002` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-CNT-003` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-CNT-008` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-CNT-009` | high_risk | R0 | 写库存事实 + 审批；越权将伪造业务决定 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-CNT-010` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-CNT-011` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-HU-007` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-IN-005` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-IN-006` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-IN-007` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-IN-008` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-IN-009` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-IN-010` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-IN-011` | high_risk | R0 | 写库存事实 + 审批；越权将伪造业务决定 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-INV-014` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-INV-015` | draft | R3 | 写主数据，越权污染配置 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-INV-016` | high_risk | R0 | 写库存事实 + 审批；越权将伪造业务决定 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-MD-001` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-MD-008` | draft | R3 | 写主数据，越权污染配置 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-MV-001` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-MV-002` | high_risk | R0 | 写库存事实 + 审批；越权将伪造业务决定 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-MV-003` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-OUT-001` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-OUT-002` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-OUT-003` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-OUT-004` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-OUT-005` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-OUT-008` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-OUT-009` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-PA-004` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-PA-005` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-PA-006` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-RET-001` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-RET-002` | high_risk | R0 | 写库存事实 + 审批；越权将伪造业务决定 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-RET-003` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-RET-004` | high_risk | R0 | 写库存事实 + 审批；越权将伪造业务决定 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-RET-005` | write | R0 | 直接改库存余额/流水 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-RET-006` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |
| `CAP-TASK-004` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-TASK-008` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-TASK-009` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-TASK-010` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-TASK-011` | write | R1 | 写业务单据，越权产生虚假业务事实 | warehouse+owner 归属校验 + 对象归属 |
| `CAP-TASK-012` | read | R2 | 必须按 warehouse/owner 过滤（当前无过滤） | warehouse+owner 过滤（查询） |

## 三、拟修改文件与迁移影响（分阶段；W2 仅上下文与受控调用）

> 分阶段边界见 `rp01-identity-scope-contract.md` §八（W1-F03）：**W2 不逐个改造 45 个 handler**，
> 业务对象与行级授权属 W3，45 项逐项闭环属 W4。下表为全阶段视图。

| 文件 / 资产 | 变更性质 | 说明 |
|-------------|----------|------|
| `capabilities/client.py` | 扩展 | `CallContext` 增加 `warehouse_ids/owner_ids/service_account/delegation`；`invoke()` 强制作用域参数 |
| `capabilities/__init__.py` | 扩展 | `authorise()` 之后增加 scope/object 授权阶段 |
| `api/routes.py` | 收紧（**W2 先关闭业务读取**） | W2 挂主体依赖后**不返回库存数据**（404/不暴露）；**W3** 完成 warehouse/owner 结果过滤与越权测试后才开放 |
| `api/deps.py`（新增） | 新增 | 凭据校验 → `TrustedPrincipal` → `AuthorizationContext` |
| `security/`（新增模块） | 新增 | principal / context / policy / audit 拒绝事件 |
| 45 项 handler | **W4** 逐个改 | W2 只接 `context`；W3 做结果过滤/归属；W4 逐项闭环 |
| 迁移 | `0018` **仅候选**（会话/服务账户表） | 需 W2 复审单独确认；W2 最小实现可先用签名令牌，**不强制建表** |
| 现有测试 | 不改语义 | 需注入可信 context；**不得**为通过而保留匿名超级权限 |

## 四、关键安全测试计划（W2～W5）

| 编号 | 测试 | 判据 |
|------|------|------|
| S-01 | 无凭据调用 HTTP 库存接口 | 401，**零返回**，审计拒绝事件 |
| S-01b | **已认证**但无行级范围时调用同一接口 | W2 阶段仍**零返回**（404/不暴露）；W3 起按范围过滤 |
| S-02 | 主体 A 读主体 B 货主库存（`CAP-MD-001`） | 只返回范围内行或空，**不泄露** B 的 identity/库位 |
| S-03 | payload 自报更大 `warehouse_id` | 拒绝（`SCOPE_VIOLATION`），不执行 handler |
| S-04 | 跨仓库写（收货/上架/移库） | 副作用前拒绝，余额/流水不变 |
| S-05 | 设备/服务账户越权 | 拒绝；设备身份不等于业务权限 |
| S-06 | 内部直接构造 `CapabilityClient(granted=全集)` | 必须无法绕过（构造需注入可信 context） |
| S-07 | 拒绝事件审计 | 含 principal/action/对象/原因；不含敏感值 |
| S-08 | 回归 | 527 后端 + 83 contract 不退化 |

## 五、本包不做的判定

未授权：Web/PDA 页面、OAuth/OIDC 平台、生产审批平台（RP-06）、AI 特权、其他 RP 功能。
