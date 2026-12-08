# P0006.1 产品验收证据

本目录是 P0006.1（Web 产品基础及共享交互架构）**最终收口后**的真实运行证据。
所有材料来自真实 FastAPI 进程 + 真实 PostgreSQL 数据库，没有 Mock HTTP 层。

## 1. 运行方式

```bash
bash web/e2e/prepare-db.sh          # 全新库 + alembic head + bootstrap admin/approver
cd web && npx playwright test       # 10 个场景（A–J），workers: 1
```

- 后端：`FFWMS_DATABASE_URL=...factoryflow_e2e FFWMS_AUTH=database FFWMS_WEB_DIST=../web/dist`。
- 前端：`npm run build` 产物由 FastAPI 在 `/app` 直接提供（无 Node 运行时）。
- 库存与在库事实通过 `web/e2e/seed-stock.sh` → `tools/wms-ops/e2e_seed_stock.py` 走
  真实 Core 服务（建单 → 收货 → 上架 → 过账）生成；不从 SQL 直接造余额。

## 2. 截图（`screenshots/`）

| 文件 | 场景 | 说明 |
|---|---|---|
| `01-dashboard.png` | A | 登录后的运营工作台（真实指标、阶段标注） |
| `02-masterdata.png` | B | 主数据：新建 + **编辑后**的名称、启停状态 |
| `03-dashboard-stock.png` | C | 真实库存驱动的工作台指标与样本抽屉 |
| `04-request.png` | D | 报废申请（绑定真实库存行） |
| `05-approve.png` | D | 独立审批人批准（审批依据可见、可执行标记） |
| `06-executed.png` | D | 执行完成，服务端返回真实过账结果 |
| `07-limited-scope.png` | E | 受限账号：无系统管理/主数据菜单，只见授权仓库 |
| `08-admin.png` | F | 系统管理：角色权限、主体、委托 |
| `09-unknown-outcome.png` | G | 响应丢失后保留未定提交，界面不宣称成功 |
| `10-scope-switch.png` | H | 切换仓库/货主后的指标变化 |
| `11-uom-conversion.png` | J | 单位换算：新建的 `EA → BOX` 关系（列表与详情一致） |

## 3. 报告（`playwright-report/`）

HTML 报告（失败时含 trace、截图与 DOM 快照）。`test-results/` 为运行期临时目录，
仅在失败时保留现场。

## 4. 关键数据库事实断言

场景在断言前/后读取真实数据库或真实 API，证明界面显示的不是浏览器拼装的数据：

| 断言 | 方式 | 对应场景 |
|---|---|---|
| 写响应丢失后货主 `E2E-LOST` 在 `owner` 表中**恰好 1 条** | `POST /v1/capabilities/CAP-MD-012`（`action=list`）计数 | G |
| 重试用的是**原 `command_ref`** | 截获请求体 `command_ref` 并与 `sessionStorage` 中的未定引用比对 | G |
| 主数据编辑写入服务端 | 刷新 + 退出重登后表格仍显示新名称 | B |
| 停用/启用是**服务端状态** | 表格状态列由服务端 `active` 渲染，二次读取仍一致 | B |
| 工作台身份数跨仓/跨货主可分辨 | 同仓两货主分别计数；`E2E-WH2` 为 0 | H |
| 越权参数被拒绝 | 受限账号请求未授权仓库 → 4xx（不是空页面） | H |
| 审批执行产生真实库存变动 | 工作台库存与审批状态在刷新后变化 | C/D |
| 响应丢失但服务端已执行：只有 1 条业务事实，且**没有第二次写入** | 截获请求计数 + `CAP-MD-012` 列表计数 | G |
| 请求未到达：查询返回未找到，重试**复用原 `command_ref`** | 截获重试请求体与原引用比对 | I |
| 单位换算真实持久化且非法换算不落库 | `CAP-MD-010` 列表计数（重复关系仍只有 1 条、无同单位关系） | J |
| 服务凭证轮换后旧凭证失效、新凭证可登录 | `POST /v1/admin/principals/{code}/rotate` → `POST /v1/auth/login` | F |

后端侧的口径证明（不经浏览器）在 `backend/tests/test_p00061_console_correctness.py`（14 项）：
审批可见性/分页/过期一致性 4 项；工作台作用域、任务归属、UoM 分组、`distinct identity_id`、
越权拒绝、空作用域拒绝 6 项；**最终收口新增 4 项**：多货主任务不被单货主账号获得、
无行任务拒绝、跨仓在途需两端授权（且筛选分别验证）、冻结 10 释放 4 后显示 6。

前端侧的命令生命周期证明在 `web/src/api/commands.test.ts`（9 项）与
`web/src/api/submission.test.tsx`（6 项）：只读不登记、按主体隔离、逐字匹配、五态查询、
结算后清理全部关联记录、合法重试复用原引用。

## 5. 复现与限制

- 场景假设数据库为空（`prepare-db.sh` 会重建 `factoryflow_e2e`），重跑前必须重建。
- 场景按文件顺序执行（B→H 有数据依赖）；单独跑 H 需先运行 B/C。
- 未覆盖：入库/出库/库存等业务操作页（P0006.3）、Designer（P0006.2）、PDA（P0006.4）、
  Copilot 运行时（P0006.5）。这些模块在界面中如实标注，不含模拟数据。
