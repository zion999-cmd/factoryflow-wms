# 库存异常、实际核销与处置

2026-12-18。dab0eab 后引入 0060 的本提交。使用[基线](../baseline/README.md)的独立 PostgreSQL 16 容器、Python 3.12、Node 22 和 Chromium。仅使用测试数据。

## 服务端实测

在 backend 分别执行以下命令。

- factoryflow_test_codex_remaining 上 `pytest -vv --tb=short tests/test_p00051_migration_upgrade.py` 2 通过，断言迁移至 0060。未替代最终安装升级和历史对账。
- 同库 `pytest -vv --tb=short tests/test_p0007_incidents.py tests/test_p0007_production_execution.py` 13 通过。登记冻结不改余额及流水，重放不重复冻结，责任转交、独立判定、原案查阅范围、部分及全部普通解冻拒绝、拒绝强制整托搬运、退回重查旧授权失效、篡改数量即使另经审批仍拒绝。两笔 4 件和 3 件的异常仅解除前者，后者 3 件继续受保护。事务回滚无残留。真实多连接通过 pg_blocking_pids 证明锁等待，第二人重复提交旧版被拒绝。
- factoryflow_test_codex 上 `pytest -vv --tb=short tests/test_p00051_capability_http_matrix.py tests/test_p00051_http_counting.py tests/test_p00051_http_returns_inventory.py tests/test_p00052_hu_types_carriers.py tests/test_p00055_freeze_quality.py tests/test_p0007_incidents.py tests/test_p0007_packing.py tests/test_returns.py tests/test_w4_4_1_returns.py tests/test_w4_4_counting_returns.py tests/test_w4_5_reverse_documents.py` 141 通过，含以下整改后的回归。未修改旧断言。
- `make lint capabilities docs-check contract` 通过，契约 83 项。试用库只读核实 0043、5 行，8090 无监听。main 和 p0006.3 未修改。

## 复现与整改

1. 无审批和重复已消费审批由既有 HTTP 错误映射返回 400 approval_invalid。新增反例最初按 403 或内部大写代码断言，核对真实对外契约后校正。核销命令额外存储异常经办权限供查询、重放复核。
2. 已部分冻结的 10 件在库 4 件异常，创建实盘后库位有活动盘点范围，没有新增盘点冻结。修复前核销竟返回 200。修复后在有效盘点范围补充校验，核销拒绝，原案冻结、4 件保护和批准未丢失，无逆向单，取消盘点后同一审批执行一次，在手 6。旧的显式盘点冻结优先，保持原 ReturnError 与 count_freeze 原因。最初回归 134 通过、2 失败，分别是旧错误类型变化和先运行逆向造数后触发装箱全局不变量。恢复错误类型，按仓库文件顺序把装箱放回逆向反例前，完整重跑。
3. 前端初次类型检查发现未识别动作可能无名称，已过滤该动作。导航清单增加已实现的库存异常入口，保留所有旧项。首次浏览器定位“待独立审批”匹配两段文案，调整为精确定位状态标签。

## 岗位实测

`make web-check web-build` 通过，Vitest 52 项。独立 factoryflow_e2e_codex 以 web 为工作目录运行 `npx playwright test e2e/p0007-incidents.spec.ts --reporter=list` 1 通过。三账号实收上架 10 件、报告破损 4 件、调查、独立判定报废、独立审批、离开再打开原案恢复申请、核销、现场交接、关闭。核对核销前在手 10 冻结 4，核销后在手 6 冻结 0，恰好一笔 -4 流水，处置前不允许关闭。原 `e2e/console.spec.ts` 同命令 9 通过。截图在独立工作树 tmp/codex/browser/p0007-incidents/screenshots/posted.png 和 closed.png，可用专项复现。

## 限制

首批仅覆盖有可冻结在库数量、判定恢复与报废。未将生产退回、运输异常、盘盈亏等既有事实自动转为异常单，未完成换装、供应商退货、维修、冲销和损耗经营分析等后续场景。不得以本次结果替代全链路验收。

## 保护查询和人工释放

2026-12-18，基于 be6baf1 的本提交，head 0060。库存保护原页未指定仓库，使用错误的返回字段和释放数量，旧服务在仓主过滤前截断。读取改用 CAP-INV-017，旧入口仍保留多货主显式指定规则。原部分释放在关闭自动刷新时会先丢弃未落库的缓存变化，现在核对唯一实际切片并同事务更新缓存，释放全部走既有服务。

- 在 backend 的 factoryflow_test_codex 上执行 `pytest -vv --tb=short tests/test_p00055_freeze_quality.py tests/test_p00061_console_correctness.py tests/test_p00062_designer.py tests/test_p0007_incidents.py tests/test_p0007_inventory_protection.py`，109 通过。初次回归旧公斤保护 2.5 被新整数校验拒绝，校验已放回人工录入入口。没有放宽原物料约束。含冻结、质量、Designer、仓库与货主隔离、整范围拒绝、库存异常。
- 新增撤权反例后，factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_inventory_protection.py`，4 通过。先创建 1 条仍有效和 201 条后续已释放的真实记录，历史列表共 202 条，第 201 条后仍能查到首笔，旧接口也返回该有效记录。双连接通过 pg_blocking_pids 确认等待，原余量 7，第一人释放 2 后第二人按旧余量重提被拒绝，保护及余额均为 5。撤权后原命令重放 404。
- `make lint capabilities docs-check contract` 通过，83 项契约。保护环境只读确认同前。Web 类型、Lint、Vitest 53 项及构建通过。web 中使用独立浏览器库执行 `npx playwright test e2e/p0007-protection.spec.ts --reporter=list` 和相同命令的 p0007-incidents.spec.ts 各 1 通过。在手 10 先人工冻结 6，释放 2 后余 4，释放剩余查看已解冻历史，最终在手 10 冻结 0。异常行没有解冻按钮，可下钻实际原案。截图见 tmp/codex/browser/p0007-protection/screenshots/manual.png。

## 同位换装（0061，Pi 接续交付）

2026-12-19。基线 `a60922f00faa63fc453b84d8ed1155c2e4d4c82c`（Codex 0060 收口交接），迁移 head
`0061`，契约 147。交付提交 `af5bfeb6666820db950446041fa4deed176d4ec3`（`p0007-codex`）。Pi 在独立工作树 `/Users/bx/Workspace/factoryflow-wms-p0007` 的 `p0007-codex`
分支实施；沿用原隔离容器 `ffwms-codex-p0007`（127.0.0.1:55437），本轮使用自有库
`factoryflow_pi_dev`、`factoryflow_test_pi`、`factoryflow_e2e_pi` 与端口 18091/18092，未使用试用库。

### 未交付草稿的处理

- `tmp/codex/handoff-0061.patch`（原工作树）：`git apply --check` 通过，在基线上应用后逐文件核对
  `handoff-0061.sha256` 的 17 个文件摘要，全部 **OK**；迁移编号 0061 未被占用、`down_revision=0060`。
- Git stash `8b667d810db8197b3f4d93831cb1946cb24816c2`：包含 14 个已跟踪文件，逐文件比对与补丁内容
  **完全一致**（补丁另含 3 个原未跟踪文件）。**只应用了补丁，未同时应用 stash**；补丁作为唯一来源。
- 原 Codex 工作树仅将 HEAD 切为 detached（同一提交 a60922f），文件未改动，其草稿与证据保持原状。

### 两项已知失败的根因与处理

| 失败 | 根因 | 处理 |
|---|---|---|
| `docs-check` C25：`CAP-INC-004` 资格声明 `HUMAN_ONLY` ≠ 规则推导 `APPROVAL_REQUIRED` | 草稿把契约 effects 声明为 `("write:incident","write:hold","write:stock")`（换装确实过账、产生 `hu_load_*`/`hu_repack_*` 流水），而资格表按人工判断填了 `HUMAN_ONLY`。规则第 3 条：`write` 且 effects 含 `write:stock` ⇒ `APPROVAL_REQUIRED`；同类 `CAP-WEB-016` 亦是该类别。**effects 如实、检查正确，错在资格行** | 资格行改为 `APPROVAL_REQUIRED`（备注写明原因与 B4 无 `approval_scope_fields`），汇总 `APPROVAL_REQUIRED 24→25`、`HUMAN_ONLY 67→66`。未改规则、未改检查、未动强制审批机制（换装不设第二套审批，仍由 `CAP-INC-003` 独立判定授权） |
| 浏览器换装用例在重新进入异常列表后找不到单据按钮 | 现象：列表只显示上一用例的单据。根因：`/app/incidents` 列表按页头仓库作用域筛选，而页头作用域是前端会话状态，`page.goto` 整页重载后按 `/v1/auth/me` 回落为**第一个授权仓库**；隔离库里已有前一用例的仓库，于是新库的单据不在列表中。首个（报废）用例通过只因当时库里仅一个仓库 | 测试在打开台账前按本单仓库 `selectWarehouse`（产品行为正确：按仓检索是设计规则，并未放宽）。另：换装目标容器须由 `CAP-HU-008` 先建带皮重/尺寸/承重的容器类型——既有 `check_loaded_hu` 拒绝"物理属性未知的容器进入声明了尺寸与承重的库位"，此前直接用默认 pallet 类型（无尺寸皮重）会被正确拒绝 |

### 服务端实测

`make migrate`（`factoryflow_pi_dev` 到 0061）；`make capabilities`、`docs-check`、`make lint` 通过；
`make contract` 83 passed。

| 命令（backend，`FFWMS_TEST_DATABASE_URL=.../factoryflow_test_pi`） | 结果 |
|---|---|
| `pytest tests/test_p0007_incidents.py tests/test_p0007_incident_repack.py tests/test_p0007_inventory_protection.py tests/test_p0007_packing.py tests/test_p00052_container_flows.py` | 29 passed |
| `pytest tests/test_p00051_migration_upgrade.py tests/test_p0007_production_execution.py` | 10 passed（空库→head 断言 0061；0017→head 对账） |
| `pytest tests/test_p00055_freeze_quality.py tests/test_returns.py tests/test_w4_4_1_returns.py tests/test_w4_5_reverse_documents.py tests/test_p00052_hu_types_carriers.py` | 103 passed |
| `make ci`（全量） | **2027 passed / 28 failed** — 28 项在基线 `a60922f` 同样失败（见下） |

同位换装专项 `tests/test_p0007_incident_repack.py` 共 10 项（2 项沿用草稿并保留断言，8 项新增）：

1. 散件装入 → 结案 → 新案在旧容器内换入另一容器；拒绝对外主容器（404）、错误位置（409）、扫错目标（409）、
   仅有判定权者（403）；命令重放同一结果且不重复换装；重复提交被拒（409）；守恒与结案。
2. 容器容量不足（`capacity_l=1`）→ 422 `EQUIPMENT_RULE_VIOLATION`，冻结、流水、版本、容器与原案全部回滚，
   之后仍可正常换装。
3. 批次与质量守恒：批次跟踪的库存换装后新身份 `lot_id`/`quality_status`/货主/物料/单位与原身份一致，
   只改容器；原身份仍保留自身事实；全量 10 件不变（6 散件 + 4 入箱）。
4. 序列件守恒：序列控制物料 1 件，换装后仍是同一 `serial_id` 与质量状态，装入目标容器。
5. 活动盘点拒绝（409，盘点仍 active，原案与容器未变）；取消盘点后同一身份上另有占用（另一案 2 件）仍拒绝
   （409，两笔冻结保持 4+2），原案保持 `repack` 待处理。
6. 目标被嵌套 → 409；同一责任人缺少 `hu.write` → 能力网关按"未准入"回答 404，未发生任何写入。
7. 责任人有 `hu.write` 时可办理成功：`incident_repack` 记录目标容器与新身份，4 件在箱、6 件散件。
8. 承重超限（容器类型 `max_weight_kg=5`，4×2kg=8kg）→ 422 且整笔回滚，版本不变。
9. 两个并发操作者（真实两连接）同时执行换装：**恰好一次成功**，`incident_repack` 1 行、
   `hu_load_*` 流水恰为 2 条、在手 6 冻结 0。
10. 审计与追溯：`incident.package` 审计行含目标容器、新身份与过账命令；`PostingCommand.command_ref`
    以 `:load` 结尾；历史为 report→investigate→repack→package→close，换装后可由责任人结案。

### 岗位与浏览器实测

`make web-check`（tsc + eslint + Vitest **54**）与 `make web-build` 通过。隔离库 `factoryflow_e2e_pi`
（端口 18092）逐文件运行：

| 命令（web） | 结果 |
|---|---|
| `npx playwright test e2e/p0007-incidents.spec.ts --reporter=list` | **2 passed**（报废闭环 + 损坏包装换装守恒；截图 `screenshots/posted.png`、`closed.png`、`repacked.png`） |
| `npx playwright test e2e/p0007-incidents.spec.ts e2e/p0007-protection.spec.ts --reporter=list` | 3 passed |
| `npx playwright test e2e/console.spec.ts --reporter=list` | 9 passed（含 HU 生命周期、报废审批、盘点） |

浏览器换装场景：三账号（admin 经办 / 独立判定岗 `judge*` / 审批人）实收上架 10 件 → 报告四件包装受损
（冻结 4，库存保护页显示异常隔离且无解冻按钮）→ 调查 → 独立判定“判定换装” → 责任人扫描原库位、
选扫描目标空容器 → 提交“确认实际换装” → 详情显示“实际换入容器”，在手 10 冻结 0，目标箱内 4 件 →
“核实结案”。无 5xx。

### 契约与文档

- 新增 `CAP-INC-004`（147 项契约），`CAP-INC-003` 判定枚举增加 `repack`；`CAP-INC-004` effects
  `("write:incident","write:hold","write:stock")`，权限 `incident.read, stock.read, incident.write,
  count.write, hu.write`，错误码增加 `EQUIPMENT_RULE_VIOLATION`；`ADMITTED_CAPABILITIES` 与
  `HANDLER_EFFECTS` 同步；manifest、覆盖表、AI 资格表、`docs/help/capabilities/incidents.md` 更新。
- 文档职责口径按用户要求修正：**技术验收阻断项由 ChatGPT 判定，重大业务决策与产品验收由用户负责**
  （`AGENTS.md` §2.6.2、`docs/status.md`、`docs/handoffs/P0007.md`、`docs/proposals/P0007.md` §17.3、
  `docs/proposals/P0007-codex.md`）。

### 预存失败（非本轮引入）

`make ci` 全量 28 项失败，已在基线 `a60922f`（暂存本轮改动后同库同命令复现）确认**完全相同的失败集合**：
`test_cross_lifecycle` 10、`test_putaway_tasks` 6、`test_p00051_capability_matrix` 7、
`test_domain_foundation::test_s11_manifest_matches_help_docs` 1、`test_p00052_final` 1、
`test_p00052_task_and_ship_gate` 1、`test_task_capabilities` 1、`test_transfer_transit` 1。
代表事由：旧跨生命周期用例的分拣/装箱绑定余量断言（`binding 1 has 20.0000 left; cannot ship 60`）、
HU 与内容位置不变量、`input_schema` 改为 `oneOf` 后能力矩阵断言仍要求顶层 `properties`、帮助文档未含
`contract_version`。它们不属于 0061 触碰的业务，本轮未修改其断言或代码，留待审查判定处理。

### 未验证范围

- “已与发运包装关联的容器”“载具超限/载具货主不符”“在途任务”的拒绝路径共用 `incident_repack._container`
  与既有 `check_loaded_hu`，只有代码核对，未各写独立用例。
- 多实例（多进程）并发压测仍未做（Foundation 既有非阻断项）；本轮并发证据为同一实例两连接且真实锁等待。
- 未使用试用库；未合并 main；未改动 P0006.3 与 Foundation 代码。

## 0061 独立审查整改（2026-12-20）

2026-12-19 基线与审查对象 `7f4d4ea`（产品 `af5bfeb`，迁移 0061，契约 147）；整改后迁移 head **0062**，
契约仍 147。使用同一隔离容器 `ffwms-codex-p0007`（127.0.0.1:55437），自有库 `factoryflow_pi_dev`、
`factoryflow_test_pi`、`factoryflow_test_rework`（回归）、`factoryflow_e2e_pi`（浏览器），未触碰试用库。

### 1. 换装说明长度（旧箱换新箱 65/240 字触发 HTTP 500）

| 项 | 结论 |
|---|---|
| 根因 | 契约与界面允许说明最多 240 字；`hu_service.repack` 把说明写入 `hu_relation.reason`，该列 `String(64)`，超过 64 字时数据库报 `StringDataRightTruncation` → 500。散件路径（`load`）不写该列，故 240 字成功 |
| 语义核实 | `hu_relation.reason` 一直是“发生该容器关系的原因”本身（补货写 `replenishment <任务号>`，容器能力允许 255 字），并非只存短码；契约允许的长度应完整落入该列 |
| 修复 | 迁移 **`0062_hu_relation_reason_length.py`** 把 `hu_relation.reason` 扩到 `String(255)`（向前兼容，旧值不变）；ORM 同步；`hu_service.relation_reason()` 在写入前校验 ≤255，超长给出明确 `VALIDATION_ERROR` 而非数据库异常；`incident_repack` 散件路径把说明一并写入过账备注；审计元数据增加 `note`，处置记录、审计、过账备注、容器关系均保留完整说明。契约长度未降低，无截断 |
| 降级保护 | `alembic downgrade` 在存在 >64 字原因时拒绝缩窄（实测报错并保持 255）；无长值时缩回 64 |
| 测试 | `tests/test_p0007_incident_repack.py`：`test_repack_accepts_the_full_contract_note_length_on_both_paths[64|65|240]`（先散件装入、再旧箱换新，说明在处置记录、审计、过账备注、容器关系中逐字相等）；`test_repack_refuses_a_note_over_the_contract_limit`（241 字在过账前被拒，冻结/容器/版本不变，随后仍可完成） |

### 2. 容器位置不变量（I-B6，部分拣货）

| 项 | 结论 |
|---|---|
| 复现 | 100 件在托，拣 40：旧过账在同一身份与同一容器上记原位 −40、暂存 +40，托盘同时在两个库位，`I-B6-hu-position-mismatch` 随后使 19 项全库不变量用例失败 |
| 修复 | `outbound_service.post_pick_task`：整托拣货（拣量等于该容器单库位全部内容）容器随实物移动并保留容器身份；部分拣货按脱托事实过账——原位扣减容器身份、暂存增加同货主同物料同单位同批次序列质量的散件身份（`resolve_identity`，不虚构目标容器），预占切片随之移到散件身份，暂存绑定指向散件身份；散件拣货不变。过账后容器位置由 `sync_position` 推导，若仍分布多处则拒绝整笔 |
| 配套路径 | `staging_pack_service.valid_binding` 增加脱托证明（守恒拣货过账两行、数量与容器身份匹配），授权/发运/装箱沿同一证明而不放宽其他检查；`putback_service` 与 `cancel_outbound_order` 用共享 `return_split_to_container` 把脱托散件退回原容器（守恒过账散件→容器身份、预占切片回到容器身份、复核封箱/混放/装载限制），容器不在原位时拒绝；`disposition_service._facts` 认可暂存切片位于脱托身份（由暂存绑定证明） |
| 测试夹具 | `test_cross_lifecycle.ship_quantity` 由“只取首条绑定”改为按绑定顺序组行（一个行可对应整托 20 与散件 40 两条绑定）；`test_p00052_task_and_ship_gate` 的封箱部分发运场景改为“整托 6 件入箱、发运行只发 4”，保持原业务断言（封箱只能整箱发运） |
| 测试 | 新增 `tests/test_p0007_hu_pick_split.py` 10 项：100 拣 40（原位 60 仍在托、暂存 40 散件、一对流水、预占随货、不变量空）；整托 30 移动容器；散件部分拣不变；同一托续拣 20（两单各自切片）；部分发运 20 后退拣 20 回到托上（托 80、预占回到容器身份）；托已移走时退拣拒绝；取消订单把脱托件退回托；已过账任务不能二次过账；过账中途失败整笔回滚（无散件身份、无绑定、预占未动，随后仍可完成）；既有多处内容数据被报告而不改写（`sync_position` 不动位置） |
| 其他 | 过账后若容器内容仍分布在多个库位，`post_pick_task` 以 `OutboundError` 拒绝整笔，不留下只靠事后检查发现的坏状态 |

### 3. 历史回归 28 项（四组根因）

| 组 | 数量 | 根因 | 处理 |
|---|---|---|---|
| A 发运场景 | 1 | 部分拣货破坏 HU 唯一位置；夹具只读首条绑定却申请 60 | 修业务过账（上）并修夹具按绑定组行；单绑定超量校验保留 |
| B 全库检查 | 19 | 同一 I-B6 被全库不变量遍历命中（上架 6、跨生命周期 9、换装任务 2、任务能力 1、在途 1） | 修 I-B6 根因后全部通过，未逐项改断言 |
| C 能力描述 | 7 | 断言要求顶层 `properties`，而 `CAP-IN-014`、`CAP-INC-002`、`CAP-PROD-002/003/004/005/007` 是 `oneOf` 组合契约 | `test_p00051_capability_matrix` 改为验证每个被接受形状：对象类型、非空 `properties`、`required ⊆ properties`；组合契约各分支关闭（`additionalProperties=false`）、动作或必填组合互不重复；扁平对象的 `oneOf` 只允许收窄必填且互不相同。保留原断言，未只加空 `properties` |
| D 帮助契约 | 1 | 9 份帮助页（到货通知、单据审批、库存异常、出库交接、余量处置、履约、退拣、生产、短收）未写契约版本 | 9 份帮助页在标题下补“契约版本（与 manifest 同源）”并列出各自契约与版本；`tools/docs-check/xdoc_consistency.py` 新增 **C27**，逐契约检查帮助页是否写明版本并一次列出全部缺项（负向自检：改错版本号时列出 4 个契约并失败） |

### 4. 审查建议的非阻断补强

- **并发证据**：`test_concurrent_repack_admits_exactly_one_and_refuses_the_stale_version` 改为：连接 A 写入整笔业务事实但不提交，线程 B 用同版本提交；第三连接查询 `pg_locks`，确认 B 在管理锁或仓库锁上排队（`granted=false` 且持有者是 A 的连接）；A 提交后 B 返回 `ConflictError` 且消息含“原案已更新”，两线程都结束，只有一条换装关联与两条守恒流水。超时只作挂起保护。
- **浏览器**：`web/e2e/p0007-incidents.spec.ts` 换装场景新增“旧箱换新箱”：以仅含 `stock.read/incident.read/incident.write/count.write/hu.write` 五权限的经办账号登记 2 件、调查、由独立判定岗判定换装，再扫描原库位/原箱/目标空箱并填写 **>64 字（125 字）** 说明；断言换入新箱、原箱剩 2、新箱 2、在手 10 冻结 0、`hu_relation.reason` 长度等于说明全文，随后结案。截图 `screenshots/repacked-box.png`。
- **操作说明校准**：`docs/help/capabilities/incidents.md` 改为“只核对已配置的限制；配置了限制时对应物理属性必须已知且不超限；未设置限制的项不做判定”，不再写成所有皮重尺寸都必须声明。

### 5. 实测结果

| 命令 | 结果 |
|---|---|
| `pytest tests/test_p0007_incident_repack.py tests/test_p0007_incidents.py` | 17 passed（换装 14 + 异常 3 组既有） |
| `pytest tests/test_p0007_hu_pick_split.py` | 10 passed |
| 审查所列 8 个文件（`cross_lifecycle`、`domain_foundation`、`p00051_capability_matrix`、`p00052_final`、`p00052_task_and_ship_gate`、`putaway_tasks`、`task_capabilities`、`transfer_transit`）在干净隔离库 | **535 passed**（整改前 507 passed / 28 failed） |
| 相关领域回归（`outbound`、`p0007_putback/disposition/packing/fulfilment/dispatch/remaining/pick_evidence`、`p00052_container_flows`、`hu_pick_split`、`incident_repack`、`incidents`）在干净库 | 92 passed |
| `pytest tests/test_p00051_migration_upgrade.py` | 2 passed（head 0062） |
| `make lint capabilities docs-check contract` | 通过，契约 83，C27 新增 |
| `make web-check` / `make web-build` | 通过（Vitest 54）/ 构建通过 |
| 浏览器 `e2e/p0007-incidents.spec.ts` | 2 passed（报废闭环 + 换装含旧箱换新与 125 字说明） |
| 全量 `make ci` | 见下节 |

### 6. 全量 CI 与已知限制

`make ci`（backend 全量 + lint + docs-check + capabilities + contract）在干净测试库执行：
**2067 passed / 0 failed**、契约 **83 passed**、`docs-check` C1–C27 通过、`capabilities` 通过，`exit=0`。
（同一个库整改前为 2059 passed / 8 failed，其余 20 项已在更早的 8 文件专项中确认通过。）

未验证：多实例并发压测（Foundation 既有非阻断项）；发运包装关联、载具超限与在途任务拒绝只在 0061
阶段用审查探针覆盖，本轮未新增自动化用例；拣货过账的并发竞争在既有并发用例
（`test_p00051_http_concurrency`）中覆盖，本轮未另加拣货交错用例。
