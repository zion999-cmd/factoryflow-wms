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
