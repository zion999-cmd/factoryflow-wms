# CAP-OUT-012 — 包装单元生命周期（装箱/封箱/拆箱/换装）

**契约版本：** 1.0.0
**副作用级别：** write（`write:outbound`）
**权限：** `outbound.write`
**数据范围：** 仓库 + 货主（经 `PackingUnit` 所属 HU 授权；范围外一律 404）

## 职责划分

- **HU**：物理容器与库存事实（身份、数量、嵌套关系）。
- **PackingUnit**：发运实例与商务/追溯链（`open → sealed → shipped`，另有
  `unpacked` / `repacked` / `cancelled`）。
- 两者 1:1（同一 HU 同时只能属于一个 open/sealed 单元，数据库部分唯一索引保证）。
- 包装单元**不保存库存内容**，内容永远从 HU 派生，因此不存在第二本内容账。

## 动作

| `action` | 说明 |
|---|---|
| `open` | 在既有 HU 上开箱；可选绑定包装规格 |
| `pack_staged` | 核实出库单、暂存行、包装编码和实装数量，只迁移本单对应的散件预占 |
| `unpack_staged` | 重开后按完整未发暂存行撤装，退回本单原散件身份，保留预占 |
| `seal` | 封箱：必须非空；绑定规格时按精确换算核对实际装载量，不一致即拒绝（不做钳制） |
| `reopen` | 已封箱可重新开启（未发运前）；发运后必须走退货 |
| `unpack` | 经既有 HU 合并把内容移到目标 HU，单元转 `unpacked`，数量守恒 |
| `repack` | 换装：新建 HU + 新单元，经既有 HU 合并移动内容，`repack_of_id` 与 `hu_relation` 双向记录 |
| `link_shipment` | 封箱后关联 draft 发运单（同仓库） |
| `cancel` | 发运前取消；库存不动，HU 保持原状 |
| `create_repack_task` | 把换装登记为仓库任务（`kind=repack`）：**不动库存**，计划内容写入结构化 `params` |
| `confirm_repack_task` | 执行换装：核对**已记录的计划身份与数量**，内容已变化则拒绝（可取消后重排），守恒转换经既有 HU 合并 |
| `cancel_repack_task` | 取消任务：库存、包装单元状态均不变 |
| `describe` | 箱级追溯：单元 → HU → 内容 → 关系链 → 发运单 → `shipped_contents`（实际发运物料/批次/序列号/数量） |

## 规则

- 库存变动一律走既有 Posting Core（HU 载入/合并/拆分），本能力不直接写库存。
- HU 存在未结预占分配时拒绝拆箱/换装（会撕裂预占键）。
- 发运单实际发运时，关联单元随之转 `shipped`（`outbound_service.ship` 内调用）。

## 复审后补充约束

- **封箱即封闭事实**：`sealed` 单元的内容不经 `reopen` 不得变化；`load`/`split`/`merge`/
  `repack`/`nest` 在触碰该 HU 时拒绝（`ConflictError`）。`unpack`/`repack` 会先显式开启单元。
- **关联发运单必须匹配实际货物**：按暂存绑定（`staging_binding.hu_id`）核对——发运单中必须
  存在从该容器拣出的行，且容器内容数量不超过该单从它发运的数量，否则拒绝关联。
- **未被真正发运的包装不得标记 `shipped`**：`mark_shipped` 只接受 `state='shipped'` 的发运单。
- **部分发运不释放载具**：容器仍有内容时保持 `sealed`，载具保持 `occupied`。
- **载具随货离库**：发运时载具转 `departed`（不是 `available`），需 `CAP-HU-009 recover` 回收。
- 箱级追溯 `describe` 返回单元 → HU → 当前内容 → `hu_relation` 关系链 → 发运单，可回答
  "该包装发运过哪些物料及数量"（依据流水与发运明细，不新增内容账）。

## 最终收口（本轮）

- **封箱守卫覆盖全部内容变更路径**：`load` / `unload` / `split` / `merge` / `repack` /
  `nest` / `unnest`，以及过账核心本身（向封箱 HU 增加库存一律拒绝；清空只允许
  `movement_type='shipment'`）；同时检查**祖先 HU** 的封箱状态。
- **停用或未确认 HUType 不得继续装载**：新装载在 `load`/`merge`/`split`/`repack`/`nest`
  统一拒绝。
- **封箱包装默认整箱发运**：关联发运单时按**库存身份 + 数量**逐条核对；发运单未覆盖全部
  身份或数量不足即拒绝，需先合法拆箱/拆分/换装再做部分发运。
- **换装任务**：`create_repack_task`（只建任务、不动库存）→ `confirm_repack_task`
  （执行时经既有 HU 合并做守恒转换）→ `cancel_repack_task`（取消不动库存）。
- **箱级追溯**：`describe` 返回 `shipped_contents`，直接给出实际发运的物料、批次、序列号、
  数量与单位（来源 `ShipmentLine`/`StagingBinding`/`InventoryIdentity`），不新增内容账。

## 出库岗位操作

1. 在出库单完成拣货过账后，核对暂存位、物料、批次及数量。选择开箱并选本仓本货主容器。散件实装要求容器无嵌套，所在位置为空或本暂存位。
2. 选择“核对并装箱”，选实际暂存行并输入正数，最多四位小数。按实物逐份装入。部分数量留在原位，其他订单的占用不变。箱内有非本单货物、冻结、超载或质量不符时先处理原因。
3. 复核箱内物料与数量后封箱。在创建发运单界面，暂不发的份数填 0，箱内各行须整箱同发。按箱选择“绑定发运单”，逐箱确认后核对发运行，再发运。仅发运减少在库总量。
4. 改配车辆或换箱时先撤销对应发运草稿，再重开、按份撤装。可重新分装或取消出库单。发运后只可按真实发运行退货。
5. 两种暂存动作均传 code、order_id、binding_id、qty 与 command_ref。使用同一命令号提交信封与业务载荷。响应丢失后查询原命令，不要换号重复装箱。通用容器装载不得操作已预占的来源。
