# P0006.3 证据与试用指南

本目录保存 A–M 场景的**真实浏览器**运行产物（截图、Playwright 报告、失败追踪），以及
产品试用所需的启动与演示数据说明。

## 1. A–M 验收矩阵

每个场景都是独立的 spec 文件，互不依赖；断言以「界面操作 → 能力契约 → 数据库事实」为链条，
不以页面存在或 API 成功代替业务结果。

| 场景 | spec | 结果 | 浏览器操作 | 断言的真实事实 |
|---|---|---|---|---|
| A 入库→收货→上架→库存 | `console.spec.ts` | PASS | 建单/下发/到货/收货/创建上架任务/确认/过账 | `putaway_demand` 被认领；库存在货架而非月台；总量守恒 |
| B 部分收货→待检→部分放行 | `console.spec.ts` | PASS | 收 6/10 进待检；放行 4 | `AVAILABLE 4 + QUARANTINE 2`；`quality_transition` 1 条 |
| C HU 生命周期 | `console.spec.ts` | PASS | 创建容器（类型来自主数据）→物理属性→装载→声明 `can_hold`→嵌套/解除→拆分→合并 | `hu_relation load=4.0000`；`parent_hu_id` 置位后清空；拆分后 A 3 + C 1 = 4；`CAP-HU-007 items` 合计 4 |
| D 分配/预占/拣货/发运 | `console.spec.ts` | PASS | 分配→预占→拣货确认→拣货过账→开箱→创建发运单→发运 | 暂存绑定生成；`packing_unit open`；`shipment shipped`；在手 10−4=6 |
| E 出库异常 | `console-outbound.spec.ts` | PASS | 部分分配→短拣→部分发运→取消释放 | `allocated 5/short 5`；过账后总量不变 + 暂存 3；取消后 `reserved 0` |
| F 移库/补货/重排 | `console-movements.spec.ts` | PASS | 内部移库→补货规则→评估 | 总量 6、目标 2；规则被真实评估 |
| G 跨仓调拨 | `console-movements.spec.ts` | PASS | 建调拨单→开始位移→部分接收 3 | `to_warehouse_id` 正确；货架 2 + 在途 1 + 目标 3 = 6；`PENDING` 在途 1 |
| H 盘点开启/取消 | `console.spec.ts` | PASS | 开计划→实盘→取消 | `count_plan cancelled`；冻结全部释放 |
| H2 盘点全流程 | `console.spec.ts` | PASS | 实盘 5→3→复核→独立审批→调整过账→关闭 | `count_adjustment posted`；`stock 5→3`；作用域全释放 |
| I 报废审批闭环 | `console.spec.ts` | PASS | 填内容→申请→独立审批→回原单执行→核销 | 库存归零；`reverse_document posted`；审批 `consumed`；负向流水 |
| J 任务异常与恢复 | `console-tasks.spec.ts` | PASS | 分派→开始→暂停→恢复→异常→停滞诊断→人工接管→确认→过账 | 在途保护、总量守恒、目标库位 2 |
| K 策略与优化 | `console-strategy.spec.ts` | PASS | 上架推荐→更新配置→ABC→波次（创建/加入需求单/分区任务/释放）→布局优化（分析/计划/应用） | 推荐返回真实候选与被拒原因；`wave.state` 落库；应用优化后任务数不减、在手仍 8 |
| L 报表与追溯 | `console-reports.spec.ts` | PASS | 余额→流水→业务单据→任务→命令→导出全部筛选结果→对象深链 | `stock_ledger ≥2`；命令页显示本仓 `command_ref`；导出 CSV 行数 ≥ 全范围流水；`?hu_code=`/`?search=` 命中 |
| M 权限与幂等 | `console.spec.ts` | PASS | 畸形写入/匿名/坏令牌；同引用重发；**真实响应丢失后查询恢复** | 4xx/401；只产生一个事实；`GET /v1/commands/{ref}` 返回 `succeeded` |

截图：`screenshots/`；失败追踪与报告：`test-results/`、`playwright-report/`。

## 2. 复现命令

```bash
# 1) 重建 E2E 数据库（factoryflow_e2e）并加载标准种子
bash web/e2e/prepare-db.sh

# 2) 逐场景
cd web
FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console.spec.ts
FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console-outbound.spec.ts
FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console-tasks.spec.ts
FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console-movements.spec.ts
FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console-strategy.spec.ts
FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console-reports.spec.ts
```

> P0006.1（`web-console.spec.ts`）与 P0006.2（`designer.spec.ts`）的回归必须在**各自的干净库**上运行：
> 它们假定全新数据库。与 P0006.3 场景混跑时，Designer 会建 2400 个库位、控制台会建多套仓库，
> 主数据列表首屏被占满，P0006.1 的"新建库位后立刻看到该行"会超时。这是环境假设，不是产品回归
> （单独运行：`10 passed` / `11 passed`）。

## 3. 试用（项目负责人亲自操作）

> 完整操作说明见 **`docs/help/trial-guide.md`**（访问地址、账号、启停、演示数据、典型路径、已知限制）。
> 本节只保留启动方式与环境事实。

**启动**

```bash
# 数据库（如未运行）
docker start postgres           # localhost:5433, factoryflow/factoryflow

# 开发态（后端 + 前端热更新）
cd backend && FFWMS_DATABASE_URL='postgresql+psycopg://factoryflow:factoryflow@localhost:5433/factoryflow' \
  FFWMS_AUTH=database .venv/bin/uvicorn factoryflow.main:app --reload --port 8000
cd web && npm run dev           # http://localhost:5173/app

# 或生产态（静态资源由 FastAPI 提供）
cd web && npm run build
cd ../backend && FFWMS_WEB_DIST=../web/dist FFWMS_AUTH=database \
  .venv/bin/uvicorn factoryflow.main:app --port 8000      # http://localhost:8000/app
```

**账号**（`prepare-db.sh` 播种 / 生产首次启动自动播种，密码仅用于本地试用）

| 账号 | 角色 | 用途 |
|---|---|---|
| `admin` | 全权管理员 | 全部工作台；审批与执行同人时会被独立性规则拒绝 |
| `approver` | 独立审批人 | 报废、盘点调整、超收等独立审批 |

**演示数据**：`bash web/e2e/prepare-db.sh` 会重建 `factoryflow_e2e` 并播种标准主数据；若要在试用库
（`factoryflow`）里准备一套可点通的仓库、货主、物料与库位，运行 `tools/wms-ops/` 下的初始化脚本，
或在「主数据」与「仓库设计器」中手工建立：仓库 → 库区 → 库位（shelf/bulk/pickface）→ 月台/暂存位
（库存管理 → 库位管理，kind=`dock`/`staging`）→ 货主 → 物料（含计量单位）。

**代表性页面截图**：`screenshots/01-inbound-empty.png`、`05b-packing-open.png`、`05-outbound-shipped.png`、`14-hu-lifecycle.png`、
`k1-recommendation.png`、`l1-ledger.png`、`10-scrap-posted.png`、`13-counting-closed.png`。

**试用时的已知边界**（不伪造，据实登记）

1. 装箱封箱：暂存绑定仍被出库单预占，`load` 会拒绝把已预占库存装进容器；封箱因此无法在
   "先拣货后装箱"的路径上完成（Proposal §9.4，待业务决策）。
2. 客户退货收货：页面与契约齐备，但需要一张真实已发运的发运单作为退货依据。
3. 盘点任务与人员安排、波次/优化完整配置编辑器：未交付。
