# Transport Execution Contract（厂商无关）

> 状态：P0002 定义的最小契约。**不含任何海康字段**；海康协议字段只在
> `tools/rcs-mock/` 的协议映射层与未来的 Adapter 内出现。
> 本文件不是完整 WarehouseTask 状态机。P0004 已给出设计（未实现），见
> `docs/domain/wms-lifecycles.md` §9 与 `docs/domain/wms-domain-model.md` §6。

## 1. 分层与职责

```text
WMS Core（库存/过账）      ← 只认本契约的类型
        ▲
        │  TransportRequest / TransportStatus / TransportEvent
        │
Business Plugin（任务编排）  ← 本任务不实现
        │
Integration Adapter（厂商翻译）  ← P0002 只定义契约与验证 Mock，不接生产
        │
        └── Hikrobot RCS（robotTaskCode、targetRoute、taskStatus…）
```

**硬性边界**

1. Core 不依赖任何厂商协议；本契约中的字段均为中性英文标识。
2. 厂商 `robotTaskCode`、`targetRoute`、`taskStatus`、错误码**不进入** Core 模型。
3. `FINISHED` / `TASK_COMPLETE` **仅表示机器人执行结束**，不等于库存已过账。

## 2. 标识分离

| 标识 | 归属 | 说明 |
|------|------|------|
| `transport_request_id` | WMS | 业务运输需求 id，由调用方生成并持久化 |
| `command_ref` | WMS Core | 幂等业务命令 id（见 D0006） |
| `vendor_task_code` | Adapter | 厂商任务号（海康 `robotTaskCode`） |

Adapter 必须持久化 `transport_request_id ↔ vendor_task_code` 的关联。
业务重试使用 `transport_request_id` 或 `command_ref`；**不要**用 `vendor_task_code` 作幂等依据。

## 3. 数据类型

### 3.1 TransportRequest

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `transport_request_id` | str (≤64) | 是 | WMS 业务运输需求 id |
| `kind` | str | 是 | `transport`（数量无关的搬运） |
| `steps` | list[TransportStep] | 是 | 有序执行步骤，至少 1 个 |
| `priority` | int (1–120) | 否 | 建议优先级，执行侧可修正 |
| `deadline` | ISO-8601 | 否 | 期望完成时间；**不作为完成判据** |
| `vendor_hint` | dict \| None | 否 | 仅 Adapter 读取，不得传入 Core |

### 3.2 TransportStep

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `role` | str | 是 | `collect` / `deliver` |
| `location_ref` | str (≤64) | 是 | 中性库位/站点引用（非厂商编码） |
| `resource_ref` | str (≤64) | 否 | 载具/HU 引用 |
| `auto_start` | bool | 否 | 是否自动开始该步骤 |

### 3.3 TransportStatus（中性状态）

| 值 | 含义 | 是否终态 |
|----|------|----------|
| `accepted` | 请求已被执行侧受理 | 否 |
| `in_progress` | 正在执行 | 否 |
| `execution_completed` | 机器人执行结束（**业务未完成**） | 否 |
| `handover_confirmed` | 现场交接已确认（人工或设备） | 否 |
| `cancelled` | 已取消 | 是 |
| `rejected` | 被执行侧拒绝 | 是 |
| `failed` | 执行失败且不再重试 | 是 |

**库存过账不属于本状态机**。过账由 Core 依据业务单据（上架/拣货/移库单）
经 `factoryflow.domain.posting` 独立完成，其成功与否以 `StockLedger` 为准。

### 3.4 TransportEvent

| 字段 | 类型 | 说明 |
|------|------|------|
| `transport_request_id` | str | 关联需求 |
| `vendor_task_code` | str \| None | 厂商任务号（Adapter 填充） |
| `status` | TransportStatus | 事件后的中性状态 |
| `stage` | str \| None | 厂商阶段原文（仅诊断，不参与状态判定） |
| `occurred_at` | ISO-8601 | 事件发生时间 |
| `source` | str | `adapter` / `poll` / `manual` |
| `evidence` | dict \| None | 脱敏诊断信息 |
| `stock_posted` | bool | **恒为 false**：事件不代表过账 |

### 3.5 ResourceRequest / ResourceDecision

请求（RCS → WMS 语义）：

| 字段 | 类型 | 必填 |
|------|------|------|
| `transport_request_id` | str | 是 |
| `apply_kind` | str | 是（`site` / `bin` / `carrier`） |
| `resource_kind` | str | 是（`carrier` / `site` / `zone`） |
| `resource_ref` | str | 是 |
| `label` | str \| None | 否 |

决策（WMS → RCS 语义）：`{"resource_kind": str, "resource_ref": str}`。

### 3.6 CarrierBinding

| 字段 | 类型 | 说明 |
|------|------|------|
| `resource_ref` | str | 载具/HU 引用 |
| `location_ref` | str | 站点/库位引用 |
| `orientation` | int \| None | 方向（0/90/180/-90/360），厂商无关表示 |
| `bound` | bool | 绑定/解绑意图 |

## 4. 状态转换规则（Adapter 必须实现）

```text
accepted ──► in_progress ──► execution_completed ──► handover_confirmed
   │              │                    │
   └──────────────┴────────────────────┴──► cancelled / failed / rejected
```

规则：

1. **不得倒退**：已到 `execution_completed` 后收到 `in_progress` 事件必须忽略并记录证据。
2. **终态不可变**：`cancelled` / `rejected` / `failed` 之后不再接受状态变更。
3. **回调不唯一**：同一事件可能重复、乱序或丢失；状态判定依据本规则 + 主动查询对账，
   不可仅凭单条回调。
4. **超时非判据**：通信超时只触发对账查询，不得直接判定完成或失败。
5. **交接与过账分离**：`handover_confirmed` 之后由 Core 依业务单据过账；
   过账失败不回滚机器人执行结果，而是形成待处理的差异记录。

## 5. 幂等要求

| 场景 | 要求 |
|------|------|
| 同一 `transport_request_id` 重复提交 | Adapter 返回既有关联，不新建厂商任务 |
| 同一回调重复到达 | Adapter 去重并保留接收记录（区分「重复上报」与「合法重复阶段」） |
| 提交成功但响应丢失 | 以 `transport_request_id` 查询恢复，禁止盲目二次创建 |
| 厂商返回「任务不存在」（取消场景） | 视为已达成取消意图，不重复取消 |

## 5.1 与未来 WarehouseTask 状态机、任务交接、库存过账时点的关系（P0004 §8.5）

本契约**保持独立地位**，不得改写为海康专用契约，也不得让运输任务替代仓储任务。

| 概念 | 归属 | 说明 |
|------|------|------|
| `WarehouseTask` | 标准 WMS Core | 仓储作业任务（上架/拣货/移库/盘点…），**执行者中立** |
| `TransportRequest` / `TransportStatus`（本契约） | Integration Adapter 边界 | 一次**运输执行**的厂商无关描述 |
| `robotTaskCode` 等海康字段 | Adapter 内部 | 不得进入 Core 模型，不得进入库存身份/流水键 |

**关系**：

```text
WarehouseTask (Core)
   │  可选：通过 transport_request_id 委托给运输执行
   ▼
TransportRequest ──Adapter──▶ RCS/AGV
   │
   └─ TransportEvent(execution_completed) ──▶ 任务状态推进到「已执行」
                                                    │
                                    现场交接确认（handover_confirmed）
                                                    │
                                    统一过账 posting.post() ──▶ StockLedger
```

**三条硬性规则**：

1. **执行完成 ≠ 库存过账**：`execution_completed` / `TASK_COMPLETE` 只表示机器人动作结束；
   库存事实只由 Core 的统一过账在业务单据依据下写入。
2. **运输任务是执行通道，不是仓储任务**：一个 `WarehouseTask` 可以由人工完成，
   也可以委托给运输执行；`TransportRequest` 无业务单据语义。
3. **ID 隔离**：`transport_request_id` / `vendor_task_code` 只出现在任务与 Adapter 侧，
   **不得**成为 `InventoryIdentity` 的维度、`stock_ledger` 的键或 `command_ref` 的替代。

**过账时点**：`handover_confirmed` 之后才允许任务请求过账；过账失败不回滚机器人执行结果，
而是形成待处理差异（任务停留在 `confirmed` 可重试，见 lifecycles §4/§7）。

## 6. 未决事项（标记 ASSUMPTION）

- 完整 WarehouseTask 状态机（拣货/上架/盘点/补料）尚未批准 → 本契约只覆盖运输执行。
- `handover_confirmed` 的确认方（人工扫码 / 设备 / 系统自动）待业务确认。
- 厂商「合法重复阶段」的具体集合需实物联调确认（Mock 中按 `GET_CARRIER` /
  `LEAVE_START_POS` 可重复处理）。
