# CAP-HU-009 — 物理载具生命周期

**契约版本：** 1.0.0
**副作用级别：** write（`write:masterdata` + HU 绑定事实）
**权限：** `carrier.write`；HU 必须落在调用方的仓库/货主范围内

## 用途

管理**物理物流器具**（托盘、笼车、IBC、桶及桶架）。Carrier 不是运输承运商。

## 动作

| `action` | 说明 |
|---|---|
| `register` | 注册载具（`carrier_code` 唯一，可带 `carrier_type` / `model`） |
| `bind` | 绑定 HU（`hu_code`），载具进入 `occupied` |
| `unbind` | 解绑，载具回到 `available`，可再次使用（空载具回收） |
| `retire` | 退役（装载中不可退役），之后拒绝一切绑定 |
| `list` | 列出载具及状态 |

## 约束

- 同一载具同时只承载一个 HU；重复占用 → `EQUIPMENT_RULE_VIOLATION`。
- 绑定/解绑同时更新 `carrier.current_hu_id` 与 `handling_unit.carrier_id`，两侧事实一致。
- 载具型号采用标准产品主数据，不建立客户专用硬编码模型。
- 不涉及折旧、租赁、维修与运输承运商管理。

## 状态机（P0005.2 复审后）

| 状态 | 含义 | 允许离开的路径 |
|---|---|---|
| `available` | 仓内可用空载具 | `bind` |
| `occupied` | 承载某个 HU | `unbind`（卸货回池）、发运时转 `departed` |
| `departed` | **随货离开仓库**，不在仓内 | 只能 `recover`（实物回收后转 `available`） |
| `retired` | 退役（终态） | — |

发运不会把载具变成"仓内可用空载具"：货物离库时载具一并不在仓内，必须经 `recover`
确认实物回收后才能再次绑定。

## 数据范围

- `list` 只返回可见载具：绑定中的载具经其 HU 授权；未绑定的载具仅当 `owner_id` 在调用方
  货主范围内可见；无主载具仅全局主体可管理（绝不"无主=所有人可见"）。
- `bind`/`unbind`/`retire`/`recover` 都必须通过载具或其 HU 的范围校验，越权一律 404。
- `register` 需显式 `owner_id`，或调用方恰好只有一个货主范围。
- HU 类型若配置了 `allowed_carrier_types`，绑定不匹配的载具类型会被拒绝。

## 回收与再次绑定（证据）

发运 → `departed` → `recover` → `available` → 再次 `bind` 到新 HU 是完整闭环；
`departed` 状态下直接绑定会被拒绝（`carrier has departed the warehouse; recover it first`）。
