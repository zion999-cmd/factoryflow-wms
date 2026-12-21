# 脱托链：装箱、撤装与单笔拣货证明（0063）

2026-12-21。基线 `ac297912827b169f3100a59d1765f899bd7ca315`（`p0007-codex`，0061 审查整改交付），迁移 head
`0063`，契约 **147**（未增减）。在独立工作树 `/Users/bx/Workspace/factoryflow-wms-p0007` 实施；沿用隔离容器
`ffwms-codex-p0007`（127.0.0.1:55437）与自有库 `factoryflow_pi_dev`、`factoryflow_test_*`、`factoryflow_e2e_pi`，
端口 18091/18092；未触碰 `main`、`p0006.3`、Foundation 功能代码与试用库 `factoryflow_trial`（只读核实仍 0043、5 行）。

## 范围

定点整改 HU 部分拣货衔接（上轮 0062 长度修复与 28 项历史回归保留）：

1. **脱托后的装箱与撤装**：补齐 原托盘身份 → 脱托散件身份 → 装箱容器身份，撤装回到真实来源身份（散件分配回分配身份，
   容器脱托的暂存回脱托散件身份，不是原托），保留原分配/预占组/暂存绑定/装箱事件/过账关联。未放宽 `valid_binding`、
   `valid_slice` 或统一资源校验。
2. **精确的脱托业务证据**：迁移 `0063` 为 `staging_binding` 增加 `pick_command_id`（外键 `posting_command.id`）。
   证明改为“该命令恰好两行守恒 `pick` 流水 + **本分配**已过账拣货任务行”，不再按身份历史流水累计；退拣/取消/
   余量处置共用该规则（`valid_binding`/`valid_slice` 调用同一 `_split_proven`）。
3. **新路径物理守卫**：嵌套容器不得作为拣货来源；退拣回原容器前核对容器类型启用、堆叠可达、冻结范围
   （`StockHold` 与 `scope_gate`），并保留既有封箱/混放/装载限制。
4. **测试纪律**：pytest `timeout_method = thread`（保留 `timeout = 120`）；`AGENTS.md` §8.1 增补自锁禁令、
   §8.2 增补 Bash 超时单位与执行纪律。

## 服务端实测（真实 PostgreSQL）

- 迁移：`factoryflow_pi_dev` 升级到 `0063`；`tests/test_p00051_migration_upgrade.py` 2 通过（空库迁移到 0063；
  0017 历史升级保留库存事实）。
- 新增专项 `tests/test_p0007_depallet_pack_chain.py` **8 通过**（逐项 `-x -vv -s --tb=short` 复现后再整文件跑）：
  1. 整托 100 → 拣 40 脱托 → 装箱 20 → 撤装回脱托散件身份 → 再装箱 → 封箱 → 建发运单 → 关联 → 发运：
     全链守恒（托 60 + 余量退拣回托 20 + 已发 20），余量处置（waive）后订单行 `shipped 20 / waived 20`；
  2. 两单从同一托取货落同一暂存身份：各自的 `pick_command_id` 不同；篡改证明（借用他单命令、置空）在可回滚
     savepoint 内验证必被拒绝、不提交伪造事实；A 单装箱不影响 B 单预占与证明，B 单退拣回托后 A 的箱不动；
  3. 混托（两产品）：拣走一个产品全部数量仍为脱托（托留在原位、只剩另一产品）；再拣走最后一个产品整量时容器随货移动；
  4. 多批次同托：按批次部分拣货只脱托该批次，批次属性保留，托上其余批次与无批次数量不变；
  5. 封箱容器不可作为拣货来源（409，原货位与数量不变）；
  6. 嵌套容器不可拣货（422，嵌套关系与数量不变）；
  7. 退回容器守卫：容器类型停用（422）、托被上层压住 `BLOCKED_BY_ABOVE`（422，仍有空层故非“堆满”）、
     托上库存被冻结（409），三者均无库存/绑定变化；
  8. 封箱后继续向该箱装箱被拒绝（409），原脱托证明与其余量保持有效。
- 相关领域回归（干净库 `factoryflow_test_rework`，按模块分批）：`test_cross_lifecycle` + `test_p0007_packing` +
  `test_p0007_depallet_pack_chain` + `test_p0007_hu_pick_split` 35 通过；`test_p0007_putback` + `test_p0007_disposition` +
  `test_p0007_remaining` + `test_p0007_pick_evidence` 19 通过；`test_p00052_container_flows` + `test_p00052_task_and_ship_gate` +
  `test_p00052_rework` + `test_p00051_http_outbound` + `test_p0007_incident_repack` + `test_p0007_incidents` 45 通过；
  `test_p00051_migration_upgrade` + `test_p0007_review_concurrency` + `test_p00051_capability_matrix` +
  `test_p00051_http_contract` + `test_p0007_review_guards` + `test_p0007_inventory_protection` 478 通过。
- 卡死保护实测：临时探针用例 `time.sleep(600)` 加 `--timeout=10`（配置已是 `thread`）在 10 秒时输出堆栈并以
  `exit=1` 终止；随后核对无残留 pytest 进程、`pg_stat_activity` 0 连接、`pg_locks` 0 行，探针文件已删除。
- 全量 `make ci`：见下节“全量验证”。

## 岗位实测（真实浏览器）

`make web-check`（Vitest）与 `make web-build` 通过。独立浏览器库 `factoryflow_e2e_pi`（`prepare-db.sh` 重置并迁移到 0063）。

- 新增 `e2e/p0007-depallet.spec.ts` **1 通过**：备货入托（10 件，带皮重尺寸的托盘类型，上架到货架）→ 出库单 6 件 →
  任务中心界面：拣货确认实拣 5 件（短拣原因“发现损坏”）→ 拣货过账；界面核对暂存 5 件为散件（`hu_id` 为空）、托上剩 5 件；
  出库页开箱 → 核对并装箱 5 件 → 封箱 → 创建发运单 → 关联包装单元 → 发运。断言：装箱后暂存绑定保留同一
  `pick_command_id`、该命令两条守恒流水（合计 0）；发运后包装单元与发运单均为 `shipped`、订单 `partially_shipped`、
  仓内该物料 `on_hand 5 / reserved 1`、恰一条 `shipment` 流水 −5。
- 截图：`screenshots/packed.png`（封箱后待发运）、`screenshots/shipped.png`（发运后）。
- 关联回归同库执行 `p0007-putback` + `p0007-incidents`（2）+ `console-outbound` **4 通过**。

## 全量验证

`make ci`（lint + docs-check + capabilities + contract + 全量 pytest）结果见 `docs/status.md` 当前阶段与
`docs/handoffs/P0007.md` §2026-12-21 Pi 接续整改。

## 限制（据实登记）

- 多实例（多进程）并发压测未做（Foundation 既有非阻断项）。
- 退拣路径的并发交错沿用既有 `test_p00051_http_concurrency`，未另加新用例。
- 浏览器场景只覆盖单托部分拣货（5/6）脱托→装箱→封箱→发运；装箱数量等于暂存全量时不拆行（同一行转换身份），
  部分装箱拆行由服务端用例覆盖。
- 既有坏数据（容器内容分处两地或无从证明的脱托绑定）不自动改写；`task_invariant_violations` 报告，不静默修正。
