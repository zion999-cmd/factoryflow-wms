# RCS-2000 V4.4 契约映射（公开安全版）

> 来源：开发机本地保管的《厂内物流机器人控制系统 RCS-2000 V4.4 国标接口文档》。
> 厂商原文**不进入** Public 仓库（位于被忽略的 `docs/vendor/`）。
> 本文件只记录**独立撰写**的字段名称、语义与待确认项，不含原文截图、大段复制、真实
> appkey、签名密钥、现场地址或设备编号。

## 0. 证据等级定义

| 等级 | 含义 |
|------|------|
| **DOC** | 厂商文档明确规定（文档中可直接读到） |
| **TEST** | 由 Mock + 合同测试验证本任务实现的行为 |
| **ASSUMPTION** | 文档未明确，本任务自行确定，**不得**称为海康标准行为 |
| **UNVERIFIED** | 需要实物联调才能确认 |

## 1. 传输层（DOC）

| 项 | 内容 |
|----|------|
| 协议 | HTTP(S) + JSON（UTF-8）；请求体只能是 JSON 对象或空字符串，**不允许 JSON 数组** |
| 超时 | 连接超时默认 30s、数据返回超时默认 60s；超时返回连接失败 |
| 服务前缀 | `/rcs/rtas`；完整路径 = 服务前缀 + 接口路径 |

### 1.1 请求首部（DOC）

| 字段 | 最大字节 | 必填 | 说明 |
|------|---------|------|------|
| `Authorization` | — | 否 | 固定形状 `nonce="…",method="HMAC-SHA256",timestamp="…"` |
| `Content-Type` | — | 否 | `application/json;charset=UTF-8` |
| `X-lr-appkey` | 32 | 否 | 调度系统颁发给业务系统的标识 |
| `X-lr-request-id` | **16** | **是** | 业务请求唯一标识 |
| `X-lr-version` | 12 | 否 | 接口版本 |
| `X-lr-trace-id` | 32 | 否 | 全链路追踪标识，需在响应中原样返回 |
| `X-lr-source` | 32 | 否 | 指令来源 |

> Mock 对 `X-lr-request-id` 缺失或 >16 字节返回 `Err_DataValidationFailed`（TEST）。

### 1.2 通用消息码（DOC）

`SUCCESS` / `Err_Internal` / `Err_DataValidationFailed` / `Err_RequestDuplicate` / `Err_InvalidVersion`

响应体形状：`{"code": "...", "message": "...", "data": {...}}`（DOC）。

## 2. 端点映射

| RCS 路径 | 语义 | Mock 实现 | 证据 |
|----------|------|-----------|------|
| `/api/robot/controller/task/submit` | 任务下发（幂等） | 有 | TEST |
| `/api/robot/controller/task/query` | 查询任务状态（幂等） | 有 | TEST |
| `/api/robot/controller/task/cancel` | 任务取消（幂等） | 有 | TEST |
| `/api/robot/controller/task/extend/continue` | 任务继续执行（幂等） | 有 | TEST |
| `/api/robot/controller/carrier/bind` | 载具与站点绑定（幂等） | 有 | TEST |
| `/api/robot/controller/carrier/unbind` | 载具与站点解绑（幂等） | 有 | TEST |
| `/api/robot/reporter/task` | 任务执行过程回馈（RCS→WMS，路径可配置） | 有（接收端模拟） | TEST |
| `/api/robot/reporter/resource` | 请求资源（RCS→WMS） | 有（接收端模拟） | TEST |

未纳入 Mock 的端点（物料绑定/解绑、外设执行通知、交管区申请释放、机器人状态查询、
载具状态查询、区域暂停/归巢/驱离/封锁）：**不做**，标记为范围外，待后续提案。

## 3. 任务下发字段映射（DOC → 中性契约）

| RCS 字段 | 中性契约 | 备注 |
|----------|----------|------|
| `taskType` | `TransportRequest.kind` | RCS 侧为配置化枚举；Mock 仅接受 `PF-LMR-COMMON` |
| `targetRoute[].type` | `TransportStep.role`（经 Adapter 映射） | 厂商枚举含 `ZONE/SITE/STORAGE/MAT_LABEL/CARRIER/STACK/...` |
| `targetRoute[].code` | `TransportStep.location_ref` | 厂商编码不得进入 Core |
| `targetRoute[].operation` | `TransportStep.role` | 厂商值 `COLLECT` / `DELIVERY` |
| `targetRoute[].autoStart` | `TransportStep.auto_start` | 0/1 |
| `initPriority` | `TransportRequest.priority` | 1~120，RCS 会动态修正 |
| `deadline` | `TransportRequest.deadline` | 不作完成判据 |
| `robotTaskCode` | `vendor_task_code` | 可选；为空时 RCS 生成并返回（DOC） |
| `carrierSpeedScale` | — | 仅 Adapter 使用 |
| `robotType` / `robotCode` | — | 仅 Adapter 使用 |
| `interrupt` / `groupCode` / `extra` | — | 仅 Adapter 使用 |

### 3.1 下发专用错误码（DOC）

`Err_TaskTypeNotSupport` / `Err_RobotGroupsNotMatch` / `Err_RobotCodeNotMatch` / `Err_TargetRouteError`

## 4. 任务状态映射（DOC → 中性状态）

| RCS `taskStatus` | 中性 `TransportStatus` | 说明 |
|------------------|------------------------|------|
| `QUEUE` | `accepted` | 队列中 |
| `WAIT` | `accepted` | 等待步骤执行 |
| `EXECUTING` | `in_progress` | 步骤运行中 |
| `MANUALED` | `handover_confirmed`（人工完成） | **ASSUMPTION**：人工完成是否等同交接确认需业务确认 |
| `FINISHED` | `execution_completed` | 机器人执行结束，**不是**库存过账完成 |
| `CANCELLED` | `cancelled` | 已取消 |

未知状态值：Adapter 必须拒绝映射并保留原文证据，**不得**猜测（TEST：Mock 拒绝未知状态）。

## 5. 回馈字段映射（DOC → 中性契约）

| RCS 字段（`extra.values` 内） | 中性契约 | 备注 |
|------------------------------|----------|------|
| `taskStage` | `TransportEvent.stage`（原文保留） | 枚举见 §5.1 |
| `method` | 诊断信息 | 默认值 `start` / `outbin` / `end`（DOC） |
| `carrierCode` / `carrierType` | `resource_ref` | 载具 |
| `slotCode` / `slotCategory` | `location_ref` | `BIN`=仓位、`SITE`=站点 |
| `x` / `y` / `zoneCode` / `layerNo` | 诊断信息 | 仅 Adapter 使用 |
| `amrCode` / `singleRobotCode` | `evidence.single_robot_code` | 两者冗余（DOC） |

### 5.1 `taskStage` 枚举（DOC）

`TASK_START` / `GET_CARRIER` / `LEAVE_START_POS` / `TASK_COMPLETE` / `TASK_INTERRUPT` /
`APPLY_BEFORE_PUT` / `TASK_CANCEL`

Mock 将 `TASK_START`→`EXECUTING`、`TASK_COMPLETE`→`FINISHED`、`TASK_CANCEL`→`CANCELLED`（TEST）。

### 5.2 合法重复阶段（ASSUMPTION）

文档未给出「哪些阶段可重复」的清单。Mock 按 `GET_CARRIER` 与 `LEAVE_START_POS` 可重复处理
（多段搬运可能多次取货/离开起点），其余阶段重复视为**重复上报**并拒绝，但**保留记录**。
→ **UNVERIFIED**，需实物联调确认。

## 6. 载具绑定映射（DOC）

| 项 | 内容 |
|----|------|
| 绑定语义 | 载具放置在该站点上；与是否禁用无关；前提是载具与站点均未被任务占用 |
| 绑定字段 | `carrierCode`（必填）、`siteCode`（必填）、`carrierDir`（可选）、`extra` |
| 绑定错误 | `Err_TaskFound`（载具或站点已存在任务）、`Err_Bound`（已与其他对象绑定） |
| 解绑语义 | 载具不再放置在该站点；`carrierCode` / `siteCode` 至少传一个 |
| 解绑特殊情况 | 站点未绑定载具 → 按「重复解绑」处理（DOC） |
| 中性映射 | `CarrierBinding{resource_ref, location_ref, orientation, bound}` |

## 7. 幂等与回调语义

| 项 | 证据 | 说明 |
|----|------|------|
| 所有关键接口「幂等性：是」 | DOC | submit/query/cancel/continue/bind/unbind/reporter 均标注 |
| `Err_RequestDuplicate` 存在 | DOC | 通用消息码 |
| 幂等键 | DOC | `X-lr-request-id` 为「业务请求的唯一标识」 |
| 同 request-id 同内容的响应 | **ASSUMPTION** | 文档未定义重放响应体；Mock 返回首次结果并复用同一 `robotTaskCode`（TEST） |
| 同 request-id 不同内容 | **ASSUMPTION** | Mock 返回 `Err_RequestDuplicate`（TEST） |
| 取消遇 `Err_TaskNotFound` | DOC | 「上层接收这个返回后不要再重复取消，可当成功处理」 |
| 重复取消（已取消） | **ASSUMPTION** | Mock 返回 `SUCCESS` + 当前状态（TEST） |
| 取消 vs 完成竞态 | **ASSUMPTION** | 文档未定义；Mock 返回 `SUCCESS` + `cancelled:false` + 当前终态（TEST） |
| 继续执行重复调用 | DOC | 「正在执行的步骤发生重复调用按幂等处理」 |
| 继续已终态任务 | **ASSUMPTION** | Mock 返回 `Err_DataValidationFailed`（TEST） |
| 状态倒退 | **ASSUMPTION** | 文档未定义；Mock 忽略回退并保留证据（TEST） |

## 8. 鉴权（重要限制）

| 项 | 证据 | 说明 |
|----|------|------|
| `Authorization` 固定形状 | DOC | `nonce="…",method="HMAC-SHA256",timestamp="…"` |
| 签名算法名 | DOC | HMAC-SHA256 |
| 参与签名的首部及顺序 | DOC | `AUTHORIZATION, HOST, X-LR-APPKEY, X-LR-REQUEST-ID, X-LR-SOURCE, X-LR-TRACE-ID, X-LR-VERSION` |
| 规范化拼接细节（分隔符、是否含已签名值） | **AUTH-1 / UNVERIFIED** | 从可得文档中无法确认 |
| HMAC 验签实现 | **NOT_IMPLEMENTED / UNVERIFIED** | 按 P0002 §3.4 不猜测算法；`rcs_mock.auth.verify_signature()` 显式抛 `NotImplementedError`，并有测试断言该行为。**RC-12 不得因此整体记为 PASS**（见 §8.1） |
| 鉴权开关默认 | 关闭 | Mock 默认不校验签名；`/_mock/health` 暴露 `authEnabled` 以便不被误解为安全 |
| 首部形状校验 | **TEST / PASS** | 开启鉴权后校验形状与 `method` 值，不校验密码学正确性 |

### 8.1 RC-12 验收拆分（P0002.1 R02）

| 子项 | 内容 | 状态 |
|------|------|------|
| RC-12a | `X-lr-request-id` / `X-lr-trace-id` 的必填、长度约束与响应回显 | **PASS** |
| RC-12b | `Authorization` 头的文档化**格式**校验（`nonce/method/timestamp`，method 固定 `HMAC-SHA256`） | **PASS** |
| RC-12c | HMAC-SHA256 **密码学验签** | **NOT_IMPLEMENTED / UNVERIFIED**（`AUTH-1` 待确认） |

结论：RC-12 整体**不是**完整 PASS；可追踪性与头格式已验证，验签能力明确未实现。

## 9. 待确认项清单（交付给联调阶段）

| 编号 | 待确认项 | 等级 |
|------|----------|------|
| AUTH-1 | 签名规范化拼接规则（决定能否实现 HMAC 验签） | UNVERIFIED |
| IDEM-1 | 重放同 `X-lr-request-id` 的响应体是否与首次一致 | ASSUMPTION |
| IDEM-2 | `Err_RequestDuplicate` 的触发边界（同内容是否也报重复） | ASSUMPTION |
| STAGE-1 | 哪些 `taskStage` 可合法重复 | UNVERIFIED |
| STATE-1 | 状态倒退/乱序时的官方处理方式 | ASSUMPTION |
| STATE-2 | `MANUALED` 的业务含义（是否等同交接确认） | ASSUMPTION |
| RACE-1 | 取消与完成竞态的官方返回 | ASSUMPTION |
| CFG-1 | 实际 RCS 版本的 `taskType` 配置项与站点编码规则 | UNVERIFIED |
| CFG-2 | 回馈路径 `/api/robot/reporter/task` 在现场的实际配置 | UNVERIFIED |

## 10. 边界声明

**本任务不是海康现场联调项目。** 所有 Mock 通过 ≠ 真实 AGV/RCS 联调通过。
上述 ASSUMPTION / UNVERIFIED 项必须在实物联调阶段逐项确认后才能进入生产 Adapter 开发。
