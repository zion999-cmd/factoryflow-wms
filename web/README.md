# FactoryFlow WMS —— Web 产品（P0006.1）

React + TypeScript + Vite 前端，构建为静态资源，由 FastAPI 在 `/app` 下提供。
生产运行**不需要 Node.js**；Node 仅用于开发、依赖管理与构建。

## 环境要求

- Node.js 20+（本项目在 22.x 上验证）与 npm 10+
- 运行中的 FactoryFlow 后端（默认 `http://127.0.0.1:8000`）

## 安装与开发

```bash
cd web
npm ci                      # 可重复安装（package-lock.json 已提交）
FFWMS_API=http://127.0.0.1:8000 npm run dev   # http://127.0.0.1:5173/app/
```

Vite 会把 `/v1` 与 `/health` 代理到 `FFWMS_API`，因此开发时的同源/Cookie 行为与生产一致。

## 构建与部署

```bash
cd web
npm run build               # 产出 web/dist
```

后端启动时自动挂载 `web/dist`：

```bash
FFWMS_WEB_DIST=/path/to/web/dist uvicorn factoryflow.main:create_app --factory --port 8000
```

- `/app` 与 `/app/*` 返回 `index.html`（SPA 路由），`/app/assets/*` 为静态资源；
- `/v1/*` 与 `/health` 始终优先，不受前端影响；
- 未构建前端时后端仍只提供 API（挂载被跳过）。

## 质量命令

| 命令 | 作用 |
|---|---|
| `npm run typecheck` | TypeScript 严格类型检查 |
| `npm run lint` | ESLint（0 warning 策略） |
| `npm test` | Vitest + Testing Library 单元/组件测试 |
| `npm run e2e` | Playwright 浏览器验收（真实后端 + PostgreSQL） |
| `npm run gen:api` | 由 `docs/contracts/openapi.json` 生成 `src/api/schema.d.ts` |

## Warehouse Designer（P0006.2）

`src/pages/designer/DesignerPage.tsx` 是仓库建模工作台：结构树 + **react-konva** 二维画布 +
属性面板 + 参数化批量建模 + 地堆/堆叠 + Excel + DXF 底图 + 运营占用 + 库位标签。
接口在 `src/api/designer.ts`：只读走 `invokeRead`（不产生待确认命令），应用走
`useSubmission().write()`（稳定 `command_ref`，失败先查命令）。

E2E：`FFWMS_EVIDENCE=p0006.2 npx playwright test e2e/designer.spec.ts`（A–J，真实后端 + PostgreSQL）。

## 浏览器验收（E2E）

```bash
bash web/e2e/prepare-db.sh          # 全新库 + 迁移 + 两个引导账号
cd web && npx playwright test       # 10 个场景 A–J，报告写入 docs/evidence/p0006.1/
```

- `prepare-db.sh` 创建 `factoryflow_e2e`（可用 `FFWMS_E2E_DB` 覆盖），执行 `alembic upgrade head`，
  再运行专用 `web/e2e/accounts.py` 建立历史组合岗位 `admin` 与 `approver`，仅限独立空白 E2E 库
  （密码取自 `FFWMS_E2E_PASSWORD`，默认仅用于本地验收）。
- E2E 自身通过界面创建业务主数据；库存通过 `web/e2e/seed-stock.sh` 调用真实 Core 服务生成
  （入库操作页属 P0006.3）。
- 每次重跑前必须重建库：场景假设初始库为空（重复代码会被真实业务规则拒绝）。
- 场景顺序有意义（`workers: 1`）：B 创建主数据、C/D 产生真实库存与审批、E 建立受限账号、
  F 维护角色/凭证/委托、G 验证响应丢失后的命令恢复、H 复用一个已存在的仓库做跨仓/跨货主隔离。
  单独运行 H 需要先跑 B/C。

| 场景 | 断言的核心事实 |
|---|---|
| A | 登录 → 工作台；未交付模块带阶段标注 |
| B | 主数据 新建 → 编辑 → 刷新 → 重登 → 停用/启用；包装规格走自身 retire/enable；重复代码被拒 |
| C | 真实收货+上架后工作台指标与样本同步（服务端事实驱动） |
| D | 申请 → 独立审批 → 执行 → 核销；审批列表显示可执行标记 |
| E | 受限账号看不到页面、调不动接口、只见授权仓库 |
| F | 角色权限保存生效；服务凭证签发后轮换，新凭证能真实登录；委托建立 |
| G | 响应丢失后服务端只有 1 条业务事实，查询命令可恢复，重试复用原 `command_ref` |
| H | 同仓两货主分别计数、跨仓归零、受限账号越权参数被拒 |
| I | 请求未到达 → 查询未找到（不推断未执行）→ 原引用合法重试 |
| J | 单位换算新建并持久化；同单位/非正系数/重复关系被服务端拒绝 |

## 目录约定

`src/api`（HTTP、命令引用、十进制、类型）、`src/auth`（会话与权限提示）、
`src/app`（路由与会话上下文）、`src/layout`、`src/pages`、`src/components`、`src/i18n`、
`src/copilot`（Copilot 上下文契约，P0006.5 复用）。

## 安全约定

- 前端隐藏按钮不是安全边界：所有调用由服务端重新授权（含对象级授权）。
- 十进制数量/金额以字符串传输与比较，禁止 `Number` 参与业务计算。
- 网络失败代表**结果未知**：`useSubmission().write()` 返回 `unknown` 时保留引用，
  顶部提示条先 `/v1/commands/{ref}` 查询；只有 `done` 才刷新数据并提示成功。
- 服务/设备凭证只在一次性弹窗展示，不写入 `localStorage`/`sessionStorage`。
- 不把凭据写入代码或构建产物；token 只保存在 `sessionStorage`。
