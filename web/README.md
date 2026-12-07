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

## 浏览器验收（E2E）

```bash
bash web/e2e/prepare-db.sh          # 全新库 + 迁移 + 两个引导账号
cd web && npx playwright test       # 5 个场景，报告写入 docs/evidence/p0006.1/
```

- `prepare-db.sh` 创建 `factoryflow_e2e`（可用 `FFWMS_E2E_DB` 覆盖），执行 `alembic upgrade head`，
  再运行 `tools/wms-ops/bootstrap_admin.py` 建立 `admin` 与独立 `approver`
  （密码取自 `FFWMS_E2E_PASSWORD`，默认仅用于本地验收）。
- E2E 自身通过界面创建业务主数据；库存通过 `web/e2e/seed-stock.sh` 调用真实 Core 服务生成
  （入库操作页属 P0006.3）。
- 每次重跑前必须重建库：场景假设初始库为空（重复代码会被真实业务规则拒绝）。

## 目录约定

`src/api`（HTTP、命令引用、十进制、类型）、`src/auth`（会话与权限提示）、
`src/app`（路由与会话上下文）、`src/layout`、`src/pages`、`src/components`、`src/i18n`、
`src/copilot`（Copilot 上下文契约，P0006.5 复用）。

## 安全约定

- 前端隐藏按钮不是安全边界：所有调用由服务端重新授权（含对象级授权）。
- 十进制数量/金额以字符串传输与比较，禁止 `Number` 参与业务计算。
- 网络失败代表**结果未知**：先 `/v1/commands/{ref}` 查询，不盲目重发。
- 不把凭据写入代码或构建产物；token 只保存在 `sessionStorage`。
