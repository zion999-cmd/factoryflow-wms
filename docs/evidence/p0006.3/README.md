# P0006.3 证据

`web/e2e/console.spec.ts` 的真实浏览器运行产物（截图、Playwright 报告、失败追踪）。

| 场景 | 断言要点 |
|---|---|
| A. 入库→收货→上架→库存 | 界面建单/下发/到货/收货/创建上架任务/确认/过账；`putaway_demand` 由 pending 被认领；
库存总量守恒且落在货架而非月台 |
| D. 出库全流程 | 界面分配/预占/创建拣货任务/拣货确认/拣货过账/创建发运单/发运；
`staging_binding` 生成；发运后在手 10−4=6；发运单 `shipped` |
| H. 盘点 | 界面开启盘点（真实 `stock_hold`）、查看范围、取消并释放；计划 `cancelled` |
| M. 权限与幂等 | 畸形写入 4xx（非 500）、匿名 401、同一 `command_ref` 只产生一个事实 |

复现：`bash web/e2e/prepare-db.sh && cd web && FFWMS_EVIDENCE=p0006.3 npx playwright test e2e/console.spec.ts`
