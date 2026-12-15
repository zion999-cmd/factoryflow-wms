# P0007 隔离基线验证

2026-12-15，产品源码、Alembic、前端依赖锁与 38c44168a045b21f6bb97c2c92ac549755c90f5f 一致。授权归档 6615af73778810ec8545a787cd6c15b3f316db86。测试连接与截图路径有下述适配，业务断言未删改。隔离设施提交 c794e027e17065e4d52062fe800dbcbc1fdfb456。用 AST 比对两份迁移测试函数，并逐文件比对浏览器首个 test 起的用例正文，与 38c4416 相同。此处只登记基线，不能用来证明后续业务实现。

## 运行条件与复现

- macOS x86_64，Python 3.12.12，Node 22.22.0（nvm，npm 10.9.4），Playwright 1.65.2，Chromium 159.0.8154.6。默认 Homebrew Node 25 缺 libllhttp.9.3，使用已有独立 Node，未改系统链接。后端和 RCS 工具分别使用工作树内的 .venv。执行 make install、make web-install，依赖与临时产物留在忽略路径。使用工作树 tmp/codex 下的 run、cache 和 logs。
- 本机 PostgreSQL 16.16 容器 ffwms-codex-p0007，标签 project=factoryflow-p0007-codex，仅绑定 127.0.0.1:55437。启动前确认无端口占用，启动后对照 docker inspect 的容器 ID、绑定端口、角色和 pg_database。FFWMS_PGHOST=127.0.0.1，FFWMS_PGPORT=55437，FFWMS_PGUSER=factoryflow，随机密码仅在本地临时目录，禁止提交。所有 URL 基于同一个 postgresql+psycopg 连接前缀 FFWMS_UPGRADE_DSN。
- FFWMS_DATABASE_URL 使用 factoryflow_codex_dev（初始化前 public 表数 0），FFWMS_TEST_DATABASE_URL 使用 factoryflow_test_codex。两个旧迁移测试原先自行连 localhost:5433，现共用 conftest 的合法前缀检查和同服务器临时库，按本轮创建列表清理。
- FFWMS_E2E_CONTAINER=ffwms-codex-p0007，FFWMS_E2E_DB=factoryflow_e2e_codex，FFWMS_E2E_DATABASE_URL 同库，FFWMS_E2E_PORT=18072。两个 SQL 断言入口已统一，避免复用默认容器。prepare-db.sh 在连库之前拒绝非验收库名、非法标识符和不一致的 URL，三个反例均返回 2。每个文件独立清库，服务不复用。
- 运行前核实工作树、容器 ID 与端口仍匹配。原机忽略文件 tmp/codex/env 可用时从仓库根目录 source，迁移到新机须重新建立隔离实例、凭据和全部环境变量。禁止以系统默认连接执行测试。浏览器逐文件使用下列命令，将 suite 换成下表中的文件名（省略 .spec.ts）。

```bash
bash web/e2e/prepare-db.sh
(cd web && FFWMS_EVIDENCE="../../tmp/codex/browser/$suite" npx playwright test "e2e/$suite.spec.ts" --reporter=list)
```

## 已观测的事实

|检查|命令和结果|
|---|---|
|安装|make migrate，factoryflow_codex_dev 到 0045，stock_balance 0 行|
|升级|backend/.venv/bin/python tools/wms-ops/upgrade_reconcile.py --database factoryflow_codex_upgrade_0044 --target head，0043 → 0045，脚本指定业务事实指纹一致。库名后缀为工具保护条件|
|恢复|容器内 pg_dump -Fc 备份升级库，createdb factoryflow_codex_restore，pg_restore --exit-on-error 恢复到新库，复用工具 _fingerprint 核对[摘要](upgrade.json)。验证仅覆盖脚本取样的事实|
|服务|uvicorn factoryflow.main:create_app --factory 使用 18071，Vite --strictPort 使用 15173 和 FFWMS_API=http://127.0.0.1:18071，双方 /health 返回 ok，/app/ 标题 FactoryFlow WMS，随后停止本次临时进程|
|迁移专项|backend 下 .venv/bin/pytest -x -vv tests/test_p00051_migration_upgrade.py tests/test_p00052_migration.py，3 passed|
|前端|make web-check web-build，类型、ESLint、Vitest 26/26、构建通过。保留大包和动态导入警告|
|依赖|npm audit 全部 5 项，生产 --omit=dev 为 react-router 高、react-router-dom 中。开发链中 vitest、tinypool 严重，@vitest/mocker 中。审计建议涉及主版本，尚未升级，需验证兼容性|
|文档与契约|make ci 中 C1–C26 检查通过，STANDARD 75，注册能力 111，manifest 生成无差异，合同 83 passed，TestClient 的 httpx 弃用警告 1 项|
|后端全量|make ci 返回 0，1794 passed，14 warnings，1367.86 秒。警告含测试辅助类收集、依赖弃用、字段别名和 health 操作 ID 重复|
|环境保护|只读事务查询 factoryflow_trial 为 0043、stock_balance 5 行，首次检查 8090 无监听且 /health 连接失败，未启停。原工作树干净且 main、p0006.3 仍在指定 SHA|

## 实际浏览器回归

|suite|结果|
|---|---|
|p0007-acceptance|3 passed，2400 库位、两岗位链路和受限导出|
|p0007-foundation|2 passed，定义、伙伴、向导与分页选择|
|web-console|10 passed，真实登录、库存、审批及数据范围|
|designer|10 passed，包括 2400 库位、Excel、CAD、占用、权限与标签|
|console、console-outbound、console-movements、console-reports、console-strategy、console-tasks、ui-cleanliness|依次 8、1、2、1、1、1、1 passed。11 文件合计 40 passed|

Foundation 多实例压测、角色停用弹窗自动断言仍为原有两项非阻断记录。历史场景 D 只开箱，未证明预占装箱。

逐文件检查服务端日志，ui-cleanliness 在未选仓库打开策略页时产生一次 KeyError（warehouse_id）。该场景此前只检查可见文案，成功不代表后台无错误。实际调用方 SlottingPanel 无条件发送 get_config，CAP-RES-013 契约只要求 action，slotting_admin 直接索引 warehouse_id。归入策略运行缺陷，补必填契约、空范围提示和真实浏览器错误断言。其余文件未见同类服务端异常。

出库 D 的旧通过条件未覆盖装箱。复现与精确数量见[对标与差距](../../../research/P0007-product-benchmark.md) §7。76 张原始截图与浏览器日志在本机忽略目录 tmp/codex/baseline 留存，后续复测独立记录。

## 接管后策略缺陷复测

基于 e6c3dfb 的独立修复提交，产品改动仅在上架推荐输入契约和策略面板。未选仓库不挂载策略操作。接口要求仓库，推荐同时要求物料和货主。首次新增反例预期 422，与现有网关对 JSON Schema 使用 400 不符，已明确锁定 400 和 contract_violation，未修改原断言。backend 下 .venv/bin/pytest -x -vv tests/test_p00054_space_abc_slotting.py 复跑 9 passed。make capabilities、make web-check web-build 通过（26 项单测）。沿用上文隔离条件，ui-cleanliness 增加空范围和全部页面零 5xx 断言，console-strategy 仍执行已选仓库的真实推荐及配置，分别 1 passed。以上均在产品迁移 0045 环境，不覆盖之后的装箱实现。
