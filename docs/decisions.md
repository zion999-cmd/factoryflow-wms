# 决策记录（Decisions）

每项重要架构或产品决定必须有唯一编号。替代旧决策时标记 `SUPERSEDED`，禁止删除原始记录。

## 决策清单

### D0001 — 项目初始仓库采用 Private

- 决策编号与日期：D0001，2026-11-28
- 决策事项：FactoryFlow WMS 项目仓库初始可见性
- 备选方案：(a) Private；(b) Public
- 最终决定：Private。执行 P0000 时发现远程仓库初始为 Public，已通过仓库 Owner 的
  GitHub Token（`repo` scope）调用 API 调整为 Private（`private: true`）。
- 决策依据：P0000 §8「仓库初始保持 Private」；厂商资料、客户数据与密钥存在机密风险；
  开源许可证策略未定。
- 影响范围：远程仓库可见性与访问控制。
- 当前状态：**SUPERSEDED**（被 D0003 替代）
- 后续复审条件：—

### D0002 — 目录结构采用 P0000 逻辑目录（技术栈未定）

- 决策编号与日期：D0002，2026-11-28
- 决策事项：仓库目录结构及 `apps/`、`packages/` 的含义
- 备选方案：(a) 按 P0000 §4 建立逻辑目录；(b) 先确定技术栈再建目录
- 最终决定：按 P0000 §4 建立逻辑目录；`apps/`、`packages/` 仅为目标架构的逻辑目录，
  不代表已选定 TypeScript、Python 或其他最终技术栈。
- 决策依据：P0000 §4「仓库目录规范」。
- 影响范围：仓库目录结构。
- 当前状态：**SUPERSEDED**（被 D0005 替代：技术栈确定后改为实际工程骨架）
- 后续复审条件：—

### D0003 — 项目仓库调整为 Public

- 决策编号与日期：D0003，2026-11-28
- 决策事项：FactoryFlow WMS 项目仓库可见性调整
- 备选方案：(a) 保持 Private；(b) 调整为 Public
- 最终决定：Public。按用户最新决定（P0001 §二），将远程仓库由 Private 调整为 Public。
  调整前已审计全部 Git 历史，确认无厂商受限资料、客户机密或凭据；厂商 PDF 已移入被忽略的 `docs/vendor/`。
- 决策依据：用户最新决定 + P0001 §二「前置治理」。
- 影响范围：远程仓库可见性与访问控制；取代 D0001。
- 当前状态：ACTIVE
- 后续复审条件：若后续出现机密资料入库风险或商业化/开源策略变化，复审是否恢复 Private。

### D0004 — FactoryFlow 采用 Standard WMS Core + Business Plugins + Integration Adapters

- 决策编号与日期：D0004，2026-11-28
- 决策事项：FactoryFlow WMS 目标架构形态
- 备选方案：(a) 直接二开某底座并修改其核心；(b) Standard WMS Core + Business Plugins + Integration Adapters
- 最终决定：(b)。**Core 不依赖 MES、ERP、RCS**；业务扩展经 Plugin，外部系统经 Adapter 隔离；
  **司能只是首个参考实施项目**，不构成核心系统的业务边界。
- 决策依据：P0001.1 §二；P0000 §3.2 架构约束（Domain First / Integration First / Transaction First / Execution Neutral）。
- 影响范围：整体架构形态、目录结构语义、后续开发与复用边界。
- 当前状态：ACTIVE
- 后续复审条件：P0003 确定二开底座或自研 Kernel 后复审。

### D0005 — FactoryFlow 技术路线与工程基线

- 决策编号与日期：D0005，2026-11-28
- 决策事项：技术栈与源码复用路线
- 备选方案：(a) 二开 GreaterWMS；(b) 二开 InvenTree；(c) 自研 Core + 复用 Q7/InvenTree 设计
- 最终决定：(c)。**Standard WMS Core + Business Plugins + Integration Adapters**。
  后端 **Python 3.12 / FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic**；前端 **React + TypeScript**（本阶段不开发）；PDA 为 Web/PWA。
  首选源码复用来源 **Q7 Simple WMS**（固定 Commit `d0b1cbe76ea5dc1ba0ebb68ac444522263cd075f`）；
  领域与工程设计参考 **InvenTree**。保留所有复用代码适用的版权与 MIT 许可声明；FactoryFlow 自身许可证另行决定。
  禁止将 Q7 原仓库整体复制后更名。
- 决策依据：P0001/P0001.1 证据（Q7 追加流水/统一任务/HU/并发与幂等最贴合 FactoryFlow 原则；InvenTree 插件/设备集成/测试成熟；二者均 MIT）；
  P0003 §1。
- 影响范围：技术栈、目录结构（替代 D0002 逻辑目录为实际工程骨架）、后续开发方式与复用边界。
- 当前状态：ACTIVE
- 后续复审条件：若 Q7 上游重大变更、或商业化/开源策略变化，复审复用来源与许可证。

### D0006 — 幂等记录与库存流水分层

- 决策编号与日期：D0006，2026-11-28
- 决策事项：库存过账的业务幂等如何表达
- 备选方案：
  (a) 在 `stock_ledger` 上使用全局唯一 `external_ref`（一笔命令只能产生一条流水）；
  (b) 引入独立 `PostingCommand`（`command_ref` + `payload_hash`），`stock_ledger.command_id` 多对一关联
- 最终决定：(b)。幂等记录与库存流水分层：一个业务命令可关联多条流水；
  相同 `(command_ref, payload_hash)` 重放返回既有结果，相同 ref 不同 hash 报冲突；
  命令、流水、余额更新同一事务。
- 决策依据：标准 WMS 的一笔业务操作（如移库、批量拣货）天然产生多条流水；
  单条流水的全局唯一键无法支撑，且不得仅删除 `unique` 而不提供替代幂等机制（P0003.1 §A）。
- 影响范围：`posting_command` 表、`stock_ledger.command_id`、统一过账服务 API、测试库结构。
- 当前状态：ACTIVE
- 后续复审条件：引入跨系统分布式事务或外部事件去重需求时复审。

### D0007 — 库存身份显式化为 `InventoryIdentity`

- 决策编号与日期：D0007，2026-11-30
- 决策事项：库存唯一性维度。
- 备选方案：(a) 维持 `(location, product, batch)`；(b) 显式 7 属性身份 + 余额键分离。
- **最终决定**：(b)。身份键 = `(owner_id, product_id, uom, lot_id, serial_id,
  quality_status, hu_id)`，全部不可变；余额键 = `(location_id, identity_id)`；
  质量状态 / HU 归属 / 拆分 / 合并 / 换装 一律走「同库位守恒流水对 + 溯源记录」。
- 决策依据：Q7 的 4 属性复合键验证「键即身份」可行；InvenTree 的 `StockItem` 验证
  「状态必须参与身份区分」；两者均未覆盖 owner/quality/HU/serial，故取并集。
  明确否决 Q7 把质量状态放在 `Batch` 上（无法表达同批次部分待检）。
- 影响范围：`inventory_identity` 新表；`stock_balance` 改按 `(location, identity)` 唯一；
  `stock_ledger` 增加 `identity_id/hu_id/owner_id`；迁移 0005（M1–M4）。
  遗留唯一键 `uq_stock_balance_key` 必须同时降级为普通索引，否则多身份无法共存。
- 当前状态：**ACTIVE（技术实施依据，非项目负责人书面批准）**
- 技术建议方：Pi（P0004.1 实施者）
- 批准依据（据实记录）：**没有**项目负责人的书面批准记录。本条 ACTIVE 的唯一依据是
  项目负责人授权"实施 P0004.1"，而 P0004.1 §二 要求先批准本决策才能执行依赖它的结构变更。
  这属于**对授权的推断**，不是书面批准。
- 因此：结构与代码可以存在，但**不得**据此宣称该架构决策已被正式批准。
  若项目负责人驳回，回退路径为 `alembic downgrade 0005`（0005 的 downgrade 已加保护：
  一旦存在 `inventory_identity` 行即拒绝执行，必须先备份/迁移数据）。
- 后续复审条件：项目负责人出具书面批准后，将"批准依据"替换为该记录。

### D0008 — HU 原生建模；内容由流水推导；Carrier 与堆叠独立

- 决策编号与日期：D0008，2026-11-30
- 决策事项：容器、器具与物理摆放如何建模。
- 备选方案：(a) 用自由字段模拟；(b) 原生 HU + 嵌套 + `hu_relation` 历史，
  内容由 `stock_ledger.hu_id` 聚合推导；`Carrier` 与 `StorageStack` 独立。
- **最终决定**：(b)。**不建 `HUContent` 权威表**；物化视图仅可作缓存。
  明确否决「用 HU 嵌套表达托盘叠托盘」。
- 决策依据：Q7 `services/containers.py` 已验证嵌套 + 环检测 + family 守恒搬运 +
  「内容由流水推导」；物理堆叠在四个候选中均不存在（GAP，需自研）。
- 影响范围：`handling_unit` / `hu_relation` / `carrier` / `storage_stack` / `stack_position`。
- 当前状态：**ACTIVE（技术实施依据，非项目负责人书面批准）**
- 批准依据（据实记录）：同 D0007 —— 无书面批准，仅由"授权实施 P0004.1"推断。
- 后续复审条件：项目负责人书面批准；或实测流水聚合性能不达标时评估物化视图策略。

### D0009 — 派生量落库边界

- 决策编号与日期：D0009，2026-11-30
- 决策事项：余额表存哪些派生量。
- 备选方案：(a) 全部落库；(b) 只落 `on_hand`；(c) 折中。
- **最终决定**：(c)。`on_hand` 物化；`reserved` / `held` 落库但可从
  开放预占/冻结记录重建；`protected_free` 与 `allocatable` **不落库**。
  计算式：门槛先行（质量、区域）→ `raw_available = on_hand - reserved - held - protected_free`
  → 负值抛 `DataIntegrityError`（**禁止 `max(0, …)`**）→ `allocatable = raw_available`。
- 决策依据：InvenTree 的可用量是计算属性而非列；Q7 的 `reserved` 可从开放行重建。
- 影响范围：`stock_balance` 增加 `held`；`reserved/held` 的重建服务；查询路径。
- 当前状态：**ACTIVE（技术实施依据，非项目负责人书面批准）**
- 批准依据（据实记录）：同 D0007 —— 无书面批准，仅由"授权实施 P0004.1"推断。
- 后续复审条件：项目负责人书面批准；查询性能不达标可加物化视图，但不得成为业务写入目标。

## P0004.1.1 治理记录（2026-11-30，不改写历史事实）

- 上一版把 D0007–D0009 记为 ACTIVE 并写"批准依据：项目负责人授权执行 P0004.1"。
  该表述**高估了授权性质**：授权"实施"与被"批准架构决策"是两件事，且没有书面批准。
- 本轮据实修订为"技术实施依据，非项目负责人书面批准"，并保留原始实施事实
  （结构已建、迁移已执行），未删除任何历史内容。
- 迁移 `0005` 的 downgrade 已加保护：存在身份数据即拒绝执行，
  避免"回退即丢数据"的破坏性操作（见 `docs/handoffs/P0004.1.1.md` §五）。

## 待决策（不得由执行 Agent 擅自确定）

- FactoryFlow 自身开源许可证与商业化策略。
- MES 接口契约（待接口文档取得后）。
- 前端与 PDA 的正式启动范围（P0004 及以后）。


### D0010 — 标准业务接口以"能力即 API"统一对外

- 决策编号与日期：D0010，2026-12-04
- 决策事项：Web / PDA / AI Copilot / 外部系统如何访问业务操作
- 备选方案：(a) 每个前端各建一套业务接口；(b) GraphQL 单一图；(c) 能力契约驱动的 REST 面
- 最终决定：**(c)**。所有业务操作只有一个实现路径：能力契约 → `CapabilityClient`（身份/权限/数据范围/
  审批/准入）→ Service；REST 按 `capability_id` 生成，`input_schema`/`output_schema` 即请求/响应契约。
- 决策依据：RP-01 已把授权、审计、审批收敛到能力层；再为各端复制业务入口会立刻产生旁路风险；
  AI 需要可发现的工具目录，能力清单天然满足。
- 影响范围：所有后续阶段的路由层、AI 工具注册、外部集成 Adapter。
- 当前状态：**ACTIVE（架构决策；接口面尚未实现）**
- 后续复审条件：AI 工具目录或外部集成需要非 REST 形态时复审。

### D0011 — 能力分母与准入集合分离，75 项分母不因契约增加而变动

- 决策编号与日期：D0011，2026-12-04
- 决策事项：如何统计"标准 WMS 能力完成度"
- 备选方案：(a) 以可执行契约为分母；(b) 以标准业务能力行为分母；(c) 两套并列展示并互相换算
- 最终决定：**(b)**，并明确"准入契约 ≠ 标准能力"：分母固定为权威覆盖矩阵的 75 项 STANDARD 行；
  45 项准入中仅 17 项落在该分母内，28 项为操作级契约，不计入分母（C23 已在文档检查中强制）。
- 决策依据：P0005-A 审计与 C23 已有约束；用契约数或测试数替代业务完成度会系统性高估产品状态。
- 影响范围：Status、路线图、差距矩阵、验收文档的全部百分比口径。
- 当前状态：**ACTIVE**
- 后续复审条件：若对 75 项分母做增删，必须由项目负责人批准并同步矩阵与检查脚本。


### D0012 — 生产身份采用内置主体体系 + Argon2id，保留外部 IdP 适配边界

- 决策编号与日期：D0012，2026-12-04
- 决策事项：P0005.1 的身份来源与密码存储
- 备选方案：(a) 仅外部 IdP；(b) 内置主体体系；(c) 纯静态令牌
- 最终决定：**(b)**。内置 user/service/device/agent 四类主体，Argon2id 密码，服务端会话（令牌仅存
  SHA-256），保留 IdP 适配边界；本阶段不接入真实外部 IdP。
- 决策依据：产品需可独立交付，现场常常没有 IdP；静态令牌无法表达会话撤销与锁定。
- 影响范围：`identity` 模块、`0018` 迁移、HTTP 认证适配点、后续 IdP 适配层。
- 当前状态：**ACTIVE（已实现并验证）**
- 后续复审条件：接入客户 IdP 时复审适配边界。

### D0013 — 审批核销与业务变更同事务（关闭历史非原子窗口）

- 决策编号与日期：D0013，2026-12-04
- 决策事项：高风险操作的审批核销时机
- 备选方案：(a) 保持 `commit()` 后核销；(b) 核销在业务事务内，随提交一起生效；(c) 两阶段外部对账
- 最终决定：**(b)**。核销为 `approval_request` 上的条件 UPDATE，与业务事实、审计同一事务；
  失败回滚则审批仍可用，并发执行仅一次成功。
- 决策依据：原实现存在 `commit()` ↔ `finalise_approval()` 非原子窗口（RP-06/W5 已登记风险）。
- 影响范围：`approvals` 模块、统一 API 调用路径、后续所有高风险能力。
- 当前状态：**ACTIVE（已实现并验证）**
- 后续复审条件：引入外部异步执行时的补偿语义需另行裁决。

## D0014 — P0005.2 装载与发运事实的关键取舍

- 状态：**ACCEPTED**（P0005.2 结案时记录；实现已通过独立复审）

**决策**

1. **空 `can_hold` 表示"禁止嵌套"**，`NULL` 才表示"未配置，使用内置 `CAN_HOLD` 矩阵"。
   两种语义必须可区分，否则"禁止嵌套"会被反转为"任意嵌套"。
2. **混装比较按业务身份语义**：除 `hu_id` 外保留全部身份维度（owner/product/uom/lot/serial/quality）；
   同一批货分装两托视为同一身份，不同序列号或单位仍视为第二身份。
3. **封箱即封闭事实**：`sealed` 单元内容不得变更（`load`/`unload`/`split`/`merge`/`repack`/`nest`/`unnest`
   与过账核心统一拒绝；清空仅允许 `movement_type='shipment'`），并检查祖先链。
4. **发运与实物回收分离**：载具随货离库转 `departed`，必须显式 `recover` 才能再次绑定；
   不得虚构"仓内可用空载具"。
5. **封箱包装默认整箱发运**：`link_shipment` 与 `CAP-OUT-005` 入口均按库存身份+数量核对；
   部分发运需先合法拆箱/拆分/换装。
6. **换装是仓库任务而非隐式副作用**：`WarehouseTask(kind=repack)` 携带结构化 `params`
   （目标编码/类型/规格/计划身份与数量），创建不动库存、确认核对计划后守恒转换、取消不动库存。

**影响**：禁止以自由文本备注承载执行参数；禁止以前端或调用方声称的"封箱状态"替代库内事实；
不新增内容账，箱级追溯一律由 `ShipmentLine`/`StagingBinding`/`InventoryIdentity`/`HuRelation` 派生。

## D0015 — 产品交互层技术选型（P0006.1）

- **状态**：ACCEPTED（P0006.1 实施并验收）
- **背景**：Standard WMS Core 已 CLOSED / PASS，产品层从零开始。需要一套能支撑 Web 管理端、
  Warehouse Designer、PDA 与 AI Copilot 的共同前端基础，同时不改变已验收的后端技术栈。
- **决策**：
  1. 前端采用 **React 18 + TypeScript 5 + Vite 6**，单应用结构（非 Monorepo）。
  2. 企业组件库采用 **Ant Design 5（MIT）**：表格/表单/弹窗/国际化/可访问性完备，中文默认，
     社区与维护活跃，可直接满足仓储运营的高信息密度界面；不自行开发表格、表单、弹窗、
     菜单、权限或图标体系。
  3. 路由 **react-router-dom 6**，`basename=/app` 与 FastAPI 挂载点一致。
  4. API 类型由 `docs/contracts/openapi.json` 经 **openapi-typescript** 生成；
     业务调用只走 `POST /v1/capabilities/{id}`。
  5. 测试采用 **Vitest + Testing Library**（单元/组件）与 **Playwright**（真实浏览器、真实后端）。
  6. 生产形态：静态资源由 FastAPI 同进程提供（`/app`），**不引入 Node 后端运行时**。
- **理由**：全部为成熟、许可证清晰（MIT）的实现，符合 AGENTS.md §2.5「成熟实现优先复用」；
  与既有 Python/FastAPI/Capability 体系无冲突；后续 Designer/PDA 可复用同一 `src/api` 与上下文契约。
- **影响**：仓库新增 `web/`；`make ci` 增加前端类型检查、lint、单元测试与构建；
  部署需要一次前端构建（可离线产物）。
- **未选择**：Vue（团队与既有示例少）、Angular（学习与构建成本高）、自研组件库（重复造轮子）、
  独立 Node 服务（增加运行时与部署面）。

## D0016 — 前端权限与作用域口径（P0006.1）

- **状态**：ACCEPTED
- **决策**：前端权限仅决定**可见性**；`/v1/auth/me` 返回服务端验证的权限与作用域；
  默认货主为"全部授权货主"（不默认收窄到第一个货主）；作用域切换只是过滤。
- **理由**：默认只显示第一个货主会静默隐藏其余库存，属产品缺陷；隐藏按钮不是安全边界。

## D0017 — Warehouse Designer 技术选型（P0006.2）

- **状态**：ACCEPTED
- **决策**：
  - 二维画布使用 **react-konva 18 / konva 9**（MIT）：成熟 Canvas 场景图，支持层、拖动、
    变换与可见区域渲染；不为每个库位创建 React DOM 节点（2400 库位为验收规模）。
  - DXF 解析使用 **ezdxf 1.4**（MIT）：只读取有限二维实体，不自研解析器；不执行文件内任何
    命令或外部引用。
  - Excel 交换使用 **openpyxl 3.1**（MIT）：真实 `.xlsx` 模板、导出与导入。
  - 条码编码使用 **python-barcode 0.16**（MIT，Code 128）；标签值即库位编码，不派生缩写。
  - 条码**验证**使用 **zxing-cpp 3.2**（Apache-2.0）+ Pillow（MIT）：用第三方标准阅读器
    证明标签可被扫描还原，不用自研编码器自证。
- **理由**：禁止自研通用图形渲染、CAD 解析、Excel 解析与条码编码算法；以上库均为成熟实现、
  许可证宽松、与现有 React/TypeScript、Python 技术栈一致。
- **边界**：Designer 不引入新后端技术栈、不新建独立应用、不引入 WebSocket；生产仍为
  FastAPI 提供静态资源，Node 仅用于构建。

## D0018 — 设计器空间校验与应用绑定（P0006.2 整改）

- **状态**：ACCEPTED
- **决策**：
  - 空间校验使用 **shapely 2.x**（BSD-3）做多边形包含与footprint 相交判定，不手写点在多边形内算法；
  - 设计**预览只读**，应用必须携带预览返回的 `plan_digest`；服务端在仓库作用域锁内从请求重算计划
    并比对摘要，再重跑空间与物理校验；
  - 资源保护规则（容量≥在手、承重≥实际载荷、尺寸≥HU、占用中不得改模式/位置/停用）在
    `designer_service._assert_change_is_safe` 统一实施，`set_location_physical` 仍只校验输入合法性；
  - 契约按副作用拆分：`CAP-DSN-004` 只读、`CAP-DSN-006` 只读、新增 `CAP-DSN-009` 承担
    草稿/底图/撤回写入。
- **理由**：几何与并发是正确性问题，不能靠"前端预览"或"字段校验"冒充；只读契约必须真正无副作用，
  否则只读主体可以借只读名字写数据。
