# 本机开发、产品体验与自动化验收

自 P0009 起，所有工作树使用同一个本机实例 factoryflow-local 和同名 Docker 数据卷。凭据与实例标识在本人私有目录 `~/.local/share/factoryflow-wms/`，不得复制进仓库、日志或工单。仅本机开发使用，不能把 Docker 管理权限授予普通用户。未发布期间不创建 PROD。

|环境|数据库和连接|使用约束|
|---|---|---|
|DEV|127.0.0.1:55680 / factoryflow_dev / ff_dev|日常开发和产品体验。保留数据，沿统一 Alembic 链升级|
|TEST|同实例 / factoryflow_test / ff_test|自动化回归、浏览器及合成业务验收。每轮可重置，不能作为长期资料库|
|PROD|未来独立部署 factoryflow_prod|未启用|

## 启动与登录

从当前实施工作树根目录运行。需 Docker、PostgreSQL 16 镜像、Python 3.12、Node 22 和 npm。初次安装依赖用 `make install` 和 `(cd web && npm ci && npx playwright install chromium)`。本机使用 nvm 时先执行 `nvm use 22`。无需复制 .env。

```bash
./wms init
./wms build
./wms dev
```

在同一目录另一终端执行 `./wms status` 查看实例与连接，`curl -fsS http://127.0.0.1:18800/health/ready` 检查服务。访问 [DEV 入口](http://127.0.0.1:18800/app/)。`./wms credentials` 只在交互终端显示首次安装时生成的独立口令，换密后以新口令为准。admin 负责平台和权限配置，reviewer 负责独立授权复核，approver 负责业务审批。业务操作另行按岗位授权。请勿在正式站使用本机账号。需要热更新时另开终端 `./wms vite`，访问 15173 端口的 /app/。

在各前台服务窗口按 Ctrl+C 停止该服务。Docker 停止后重开 Docker 并执行 `./wms init`，已安装实例仅启动与核验，不覆盖口令和数据。切换工作树须先核对版本，不能用旧应用启动已升级的库。停写并停止 DEV 服务后执行 `./wms migrate`，先做备份，成功后升级至当前 head。启动前确认应用与迁移匹配。遇到登记或端口不符先排查 Docker 上下文、卷、设备和原配置文件，禁止删卷重建。

## 回归

```bash
./wms test -vv --tb=short tests/test_p0009_environment.py
./wms web-check
./wms build
./wms browser e2e/p0008-duty.spec.ts
./wms ci
```

pytest 的文件名相对 backend，浏览器用例相对 web。浏览器在 18801 回环端口前台运行真实应用。先生成 web/dist，脚本在 TEST 持有互斥锁时重置 public、迁移、生成随机岗位凭据，再执行 Playwright。测试历史组合岗不进入 DEV。独立空库前提不同的套件分次串行运行。需累积业务的用例必须在同一轮内接续，不能在中途重新调用重置入口。报告留在本机 docs/evidence/p0009/run，提交前仅提取脱敏证据。纯前端检查不连接数据库。

无显式连接时 make test、make ci 的后端测试及 make web-e2e 接入本机入口。外部 CI 须明确指定自己的隔离测试库和属主。原有 5433、旧版 prepare-db.sh 及历史部署说明不得用作统一 TEST 初始化。仅在确需版本对照、压力或恢复演练时用短期库，按 [AGENTS §8.3](../AGENTS.md) 清理。执行 `backend/.venv/bin/python tools/wms-ops/local_profile.py 2f46afa` 可复测验收基线性能，保存 stdout、stderr 和退出码。测试前核定提交可信，过程生成唯一测试库，退出后核查库、进程与锁。

## 备份和故障恢复

`./wms backup` 生成自定义格式 DEV 备份，先写私有目录的 .partial，经 pg_restore -l 读取目录成功后改为 .dump。目录可读不能证明已恢复。停写截点另记当前 SHA、迁移、在办业务、外部回执和未决命令。不得把备份交给普通用户。对照[部署恢复说明](README.md)，先在全新短期库执行 pg_restore --exit-on-error --no-owner --no-acl，核查版本、原字段、序列、账实、命令、审计与在办接续后再确定回切方案。绝不能还原到在用 DEV、受保护试用库或验收站。异常退出后先核实目标和进程，检查 pg_stat_activity、pg_locks、残留短期库和临时服务，只处置本次创建且可证明归属的对象。旧环境见[盘点记录](../docs/evidence/p0009/environments.md)。

### 浏览器与正在运行的 DEV

开发验证建议执行 `./wms browser --build e2e/p0009-roles.spec.ts`。本次 Web 构建使用临时目录，测试结束即移除，DEV 继续提供上次正式构建。省略 --build 会直接使用现有 web/dist。变更体验站版本时，先正常停止本工作树 18800 的 DEV，确认迁移和构建结果后再执行 `./wms dev`。

### CLI 与受托 MCP

首次执行 `python3.12 -m venv cli/.venv` 和 `cli/.venv/bin/python -m pip install -e 'cli[mcp]'`。之后运行 `./wms clients`，与浏览器套件使用相同的 TEST 身份检查和互斥重置。专用 API 绑定本机 18605，客户端使用临时配置和测试岗位，退出后释放进程。不连接体验站或历史联调服务。

### 显式使用本机模型

本机已安装并启动 Ollama，且有本地权重 qwen3.5:0.8b 时，可在启动前选择 `./wms dev --local-model`，仅使用 127.0.0.1:11434/api/chat。本选项设定默认本地提供方，不覆盖已发布配置。仍需模型使用权、业务授权和有效的数据范围。不会自动下载模型或继承工作区密钥。只需手册和传统操作时沿用 `./wms dev`。不要同时启动两个 DEV。

实际模型浏览器验收运行 `./wms browser --local-model --build e2e/p0009-design.spec.ts e2e/p0009-statements.spec.ts`。仍只操作统一 TEST，并按原流程独占、初始化及退出。前端包独立生成，不能替换在线 DEV 静态目录。

## 体验仓与日常使用

本机已配置时直接登录 [仓储控制台](http://127.0.0.1:18800/app/)。凭据只在本人电脑的终端查看。已有 0083 的同版体验仓重启方法如下，勿重复初始化。

```sh
./wms status
./wms credentials
# 仅在 DEV 未启动时运行
./wms dev --local-model
```

停止时在启动窗口按 Ctrl+C，或在同一工作树运行 `./wms stop` 后用 `./wms status` 核实 18800 已停。stop 需要 lsof 和 ps，检查启动登记、端口、工作目录、命令行，拒绝停止其他进程。不停止 PostgreSQL、旧站或 Ollama。

|登录名|体验路径|
|---|---|
|demo-lead|仓储主管，选择体验·制造一仓和体验·精工材料。进入[报表设计](http://127.0.0.1:18800/app/reports?view=designer)，展开「个人与共享模板 · 运行历史」，载入「制造一仓库存」并运行。向助手发送“按物料和库位汇总库存”。|
|demo-setup|企业配置，查看[三种模板](http://127.0.0.1:18800/app/config)与[期初审批图](http://127.0.0.1:18800/app/config/flows)。拥有跨仓实施权限，只用于配置。|
|demo-open、demo-sign|分别查看期初经办与独立审批记录。签核完成的期初不能重复消费。|
|demo-floor|收货与现场任务。可操作范围限于 DEMO 仓与 SAMPLE 货主。|
|admin、reviewer|分别管理身份、复核敏感授权。初装 approver 默认未给业务范围。|

仅空白本机 0083 安装且确实需要样例时，在初次启动 DEV 之前执行一次 `./wms showcase`。先备份，使用安装账号与独立模拟岗位经应用接口发布流程、模拟授权复核和签核，按正式期初路径生成 24 件添加剂样品、48 件包装件和个人报表。只有流程制造模板应用到示例仓，另两类供预览，完整三厂业务在临时恢复演练中验证。模拟岗位签核只说明软件流程可运行。不要在有业务的环境安装。脚本失败保留本机凭据文件及备份并拒绝自动重做，核查失败点和原回执后再处理。
