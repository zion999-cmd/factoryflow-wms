# RCS 集成证据 — 海康机器人 RCS-2000 V4.4

> 本文件基于已取得的《厂内物流机器人控制系统 RCS-2000 V4.4 接口文档》（112 页）。
> 该文档为海康机器人厂商资料，未提交到仓库（位于被忽略的 `docs/vendor/`）。
> 本阶段仅做接口映射分析，不开发 Adapter（P0002 才实施协议 Mock 与双向合同测试）。

## 1. 文档来源

- 文档标题：《厂内物流机器人控制系统 RCS-2000 V4.4 接口文档》
- 版权：杭州海康机器人股份有限公司（文档标注「仅限海康机器人 hikrobot 使用」）
- 版本沿革：更新说明显示接口自 V4.2 演进至 V4.3.6 及以上（更新至 2026/5/26）
- 协议风格：基于 HTTP/JSON 的国标（GB）风格接口，接口标注 `【国标】` 者为实现优先级

## 2. 协议概述

- 通信方式：HTTP(S) + JSON（UTF-8）。请求消息体只能使用 JSON 对象或空字符串，禁止 JSON 数组。
- 超时语义：连接超时默认 30s、数据返回超时默认 60s，超时返回连接失败。
- 服务前缀：`/rcs/rtas`（完整路径 = 服务前缀 + 接口路径）。

### 2.1 请求首部字段（关键）

| 字段 | 必填 | 说明 |
|------|------|------|
| `Authorization` | 否 | 固定格式 `nonce="…",method="HMAC-SHA256",timestamp="…"`（加密签名） |
| `Content-Type` | 否 | `application/json;charset=UTF-8` |
| `X-lr-appkey` | 否 | 调度系统颁发给业务系统的唯一标识 |
| `X-lr-request-id` | **是** | 业务请求的唯一标识（幂等键） |
| `X-lr-version` | 否 | API 版本 |
| `X-lr-trace-id` | 否 | 全链路追踪标识（需原样返回） |
| `X-lr-source` | 否 | 指令来源 |

### 2.2 响应消息体通用 code

| code | 含义 |
|------|------|
| `SUCCESS` | 成功 |
| `Err_Internal` | 内部未知错误 |
| `Err_DataValidationFailed` | 数据格式验证失败 |
| `Err_RequestDuplicate` | **请求重复**（幂等信号） |
| `Err_InvalidVersion` | 请求版本不合法 |

HTTP 状态码：200 正常；500 服务端异常（可重试，重试次数与间隔按业务设定）；其余按标准 HTTP。

## 3. WMS 任务与 RCS 任务编号映射

- RCS 任务唯一编号字段：`robotTaskCode`（字符串 64，全局唯一）。
- 任务下发时（任务下发接口），`robotTaskCode` 为可选字段：
  - 若 WMS 传入，则作为「外部任务唯一编号」使用；
  - 若为空，RCS 生成任务号并在响应中返回。
- **结论（映射契约）**：WMS 内部任务编号与 RCS `robotTaskCode` 必须分开管理。
  WMS 侧维护 `wmsTaskId → robotTaskCode` 的持久映射表；`robotTaskCode` 一旦取得即作为后续
  查询、取消、继续执行、反馈关联的唯一键。

## 4. 任务下发与响应

- 任务下发接口：`POST /rcs/rtas/api/robot/controller/task/submit`（幂等：是）
- 任务组接口：`POST /rcs/rtas/api/robot/controller/task/group`（幂等：是）

### 4.1 任务下发请求关键字段

| 字段 | 必填 | 说明 |
|------|------|------|
| `taskType` | 是 | 任务类型，在 RCS 配置（如 `PF-LMR-COMMON` 搬运） |
| `targetRoute` | 是 | 执行步骤集合（关键路径），对象数组 |
| `initPriority` | 否 | 初始优先级 1~120，RCS 会动态修正 |
| `deadline` / `expectedStartTime` | 否 | 截止/预期开始时间（ISO8601） |
| `carrierSpeedScale` | 否 | 载货速度倍率（0~1） |
| `robotType` / `robotCode` | 否 | 限定机器人资源（GROUPS/ROBOTS） |
| `interrupt` | 否 | 能否打断（1/0，默认不可打断） |
| `robotTaskCode` | 否 | 外部任务唯一编号 |
| `groupCode` | 否 | 任务组编号（全局唯一） |
| `extra` | 否 | 自定义扩展字段（可透传上报） |

`targetRoute` 每步关键字段：

- `type`：目标类型，枚举 `ZONE / SITE / STORAGE(仓位) / MAT_LABEL / CARRIER / STACK / STACK_LABEL / CHANNEL / EQPT / PTL_WALL / CARRIER_TYPE / BIN_TYPE / AREA_STATION / PILE_COUNT / MIX_CONDITION / DEGREE / MULTI_BIN_GROUP`
- `code`：与 type 对应的目标编号
- `autoStart`：该步骤是否自动开始（0/1）
- `operation`：`COLLECT`（取货）/ `DELIVERY`（送货）

### 4.2 任务下发响应

- 业务数据：`code` / `message` / `data.robotTaskCode`（任务号，全局唯一）/ `data.extra`。
- 专用消息码：`Err_TaskTypeNotSupport`、`Err_RobotGroupsNotMatch`、`Err_RobotCodeNotMatch`、`Err_TargetRouteError`。

### 4.3 任务组接口

- `groupCode`（全局唯一）、`strategy`（`GROUP_SEQ` 组顺序出库 / `GROUP_ASSIGN` 组分配 / `GROUP_CARRIER_ADJUST` 载具整理）、
  `strategyValue`、`groupSeq`（1~9999999999）、`targetRoute`、`data[{robotTaskCode, sequence}]`。
- 注意：组顺序出库由上层按 `groupSeq` 从小到大下发，RCS 不支持乱序补发。

## 5. 执行状态反馈

### 5.1 查询任务状态（WMS 主动拉取）

- 接口：`POST /rcs/rtas/api/robot/controller/task/query`（幂等：是）
- 请求：`robotTaskCode`（必填）
- 响应关键字段：`taskStatus`、`singleRobotCode`、`currentSeq`、`waring`、`extra`
- `taskStatus` 枚举：
  - `QUEUE`（队列中）
  - `WAIT`（等待步骤执行）
  - `EXECUTING`（步骤运行中）
  - `MANUALED`（人工完成）
  - `FINISHED`（已完成）
  - `CANCELLED`（已取消）
- `waring`（故障告警）：`taskWarnCode`、`startTime`、`errorCode`、`errorMsg`、`singleRobotCode`。
- 专用消息码：`Err_TaskCodeNotFound`（任务不存在）。

### 5.2 任务执行过程回馈（RCS 主动推送 SPI）

- 接口：`POST /api/robot/reporter/task`（路径可配置；幂等：是）
- 请求：`robotTaskCode`、`singleRobotCode`、`extra.async`、`extra.values`
- `values` 关键字段：
  - `method`：上报方法名，默认 `start`（任务开始）/ `outbin`（走出储位）/ `end`（任务完成）
  - `taskStage`：任务执行阶段，枚举 `TASK_START` / `GET_CARRIER` / `LEAVE_START_POS` /
    `TASK_COMPLETE` / `TASK_INTERRUPT` / `APPLY_BEFORE_PUT` / `TASK_CANCEL`
  - `carrierCode/carrierName/carrierType/carrierCategory/carrierDir`：载具信息
  - `slotCode/slotName/slotCategory`：站点/仓位（`slotCategory`: `BIN`=仓位 / `SITE`=站点；走出储位=起点，任务完成=目标点）
  - `amrCode/amrCategory/amrType`、`x/y`、`zoneCode`、`layerNo`（堆叠层号）、`carrierWeight`

### 5.3 请求资源接口（RCS 向 WMS 申请资源 SPI）

- 接口：`POST /api/robot/reporter/resource`（幂等：是）
- `applyType`：`APPLY_SITE`（申请存储位置）/ `APPLY_BIN`（申请仓位）/ `APPLY_PTL_BIN`（申请分播位）/
  `APPLY_CARRIER`（申请载具）/ `APPLY_DERIVE_BIN` / `APPLY_CTU_TRANS_AUTO_BIN`
- WMS 以 `data{type, code}` 返回分配的目标位置。

## 6. 载具与仓位绑定

- 绑定：`POST /rcs/rtas/api/robot/controller/carrier/bind`（幂等：是）
  - 请求：`carrierCode`（载具编号/别名）、`siteCode`（站点编号/别名）、`carrierDir`（货架方向，可选）、`extra`
  - 语义：载具与站点绑定 = 载具放置在该站点上；绑定前提是载具与站点均未被任务占用
  - 专用消息码：`Err_TaskFound`（载具或站点已存在任务）、`Err_Bound`（已与其他对象绑定）
- 解绑：`POST /rcs/rtas/api/robot/controller/carrier/unbind`（幂等：是）
  - `carrierCode`、`siteCode` 至少传一个；站点未绑定载具时按「重复解绑」处理（幂等）

## 7. 异常与幂等处理要求

文档中所有关键接口均标注「幂等性：是」。要点：

1. 幂等键：`X-lr-request-id`（业务请求唯一标识）。
2. 重复请求：响应 `Err_RequestDuplicate`（请求重复），上层应识别并按幂等处理。
3. 取消任务：收到 `Err_TaskNotFound`（任务找不到）后，上层「不要再重复取消，可当成功处理」。
4. 继续执行：对「正在执行的步骤」发生重复调用时，按幂等原则处理。
5. 绑定：`Err_Bound` 表示已绑定；解绑「未绑定」按重复解绑处理。
6. 超时仅用于通信与故障保护，不作为任务完成边界（完成以 SPI 回馈 `TASK_COMPLETE` 或状态查询 `FINISHED` 为准）。

## 8. 与 FactoryFlow 核心原则的映射（P0002 实施要点）

| FactoryFlow 原则 | RCS 侧依据 | Adapter 需实现 |
|------------------|-----------|----------------|
| 任务编号分离 | `robotTaskCode`（RCS） vs WMS 内部任务编号 | 维护 `wmsTaskId ↔ robotTaskCode` 映射表 |
| 同步 ≠ 异步完成 | 下发同步返回 `SUCCESS` 仅表示受理 | 以 `TASK_COMPLETE` 回馈 / `FINISHED` 状态为完成边界 |
| 回调幂等 | `X-lr-request-id`、`Err_RequestDuplicate`、接口「幂等性：是」 | SPI 回调按 `robotTaskCode + taskStage/method` 幂等去重 |
| 状态修复依据 | 状态查询 `taskStatus` + 故障 `waring` | 以对账（查询 vs 回馈）为唯一修复依据 |
| 载具/仓位绑定 | `carrier/bind`、`carrier/unbind`、`Err_Bound` | HU/载具与库位绑定解绑映射到 WMS 领域模型 |
| 协议字段隔离 | `targetRoute.type` 等厂商枚举 | 一律在 Adapter 内映射，不污染核心领域模型 |

## 9. 未解决 / 待 P0002

- RCS 与 WMS 之间的完整状态机（下单→受理→执行→完成/取消/异常）需要依据真实联调补全。
- 「物料绑定/解绑」「外设执行通知」「交管区申请释放」等接口本次未逐字段展开，P0002 建立协议映射时补齐。
- 签名算法（HMAC-SHA256，参与签名字段排序规则）已记录，但真实密钥不进入仓库。
