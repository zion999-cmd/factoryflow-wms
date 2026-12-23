# 盘点与库存调整完整业务闭环（P0007 §5.12 / §12）

2026-12-21。基线 `ce007b2f50dfe129b2a33c95d2b6dbaa92f05fa3`（`p0007-codex`，0061–0064 专项已验收关闭），
迁移 head **`0065_counting_closure`**，契约 **151**（新增 `CAP-CNT-012/013/014/015`，业务能力分母仍 75）。
使用隔离容器 `ffwms-codex-p0007`（127.0.0.1:55437）与自有库（`factoryflow_test_count`、`factoryflow_e2e_pi`）；
未触碰 `main`、`p0006.3`、Foundation 与试用库 `factoryflow_trial`（只读核实仍 0043 / 5 行）。

专项设计见 [盘点与库存调整](../product/P0007-counting.md)，决策 D0024。

## 服务端实测（真实 PostgreSQL + HTTP 网关 + 真实岗位账号）

新增 `backend/tests/test_p0007_counting_closure.py` **11 通过**，覆盖 §12 的 10 类验收场景：

1. **范围、策略、分派与实盘**：全仓计划解析出 3 个库位与 5 个应盘项目（4 个库存身份 + 1 条空库位核实）、
   3 个作用域冻结 4 条 `stock_hold`；指定库区（2 库位/4 项目）、指定物料（p2 的 2 个库位/2 项目）均可解析；
   `cycle` 只选有货库位、`spot` 需 `sample_size` 并按“最久未盘优先”轮换（第二次抽盘轮到下一库位）、
   无货范围的 `cycle` 被拒；分派只接受有效在职且范围覆盖的账号，认领人为本人，他人不能代录（409），
   实盘记录人取自登录主体（`counted_by == 登录账号`）。
2. **多物料、多批次、多 HU 零差异关闭**：同库位两批次同物料 + 一个容器内物料，三项均按账面实盘 → 复核零差异
   直接 `closed` → 正常关闭；作用域与冻结全部释放；多批次身份、容器位置不变；`CAP-CNT-013` 准确率
   `EA：3/3 · 100.00%`、待盘 0；全部不变量（库存/出库/任务/盘点）为空。
3. **盲盘**：盘点员（仅 `count.execute`）调用 `CAP-CNT-012` 与 `CAP-CNT-002`，响应递归检查**不含**
   `book_qty / delta / variance / book / difference` 等字段；工作台只列应盘项目（待盘、本人实盘为空）；
   盘点员访问 `CAP-CNT-008 / 013 / WEB-005` 均 403/404；复核员（`count.read`）才能看到账面 10 与差异 −2。
4. **盘盈盘亏与复盘**：A 盘盈 +2、B 盘亏 −2、C 相符；A 复核并批准（未过账）；仅对 B 复盘（round 2）：
   B 旧实盘/旧差异 `superseded`、新差异 0、A 的复核与调整保持 `approved` 不受影响、C 仍 `open`；
   对 A 复盘：A 旧差异 `superseded`、其已批准未过账调整转 `cancelled`、旧审批重放被拒；三项结清后关单，
   准确率 `EA：3/3 · 100.00%`（复盘不重复计分母，`revised_items=2`）。
5. **复核、独立审批、过账、关单与追溯**：盘点员自审被拒；复核人（独立账号）复核并写原因/证据（`reviewed_by`
   为登录账号）；用复核人名义伪造的审批授权被拒（职责分离）；经真实审批接口由独立审批人批准后生成调整
   （`approved_by == 审批人`），批准不动库存；过账后在手 10→7、恰一条 `count_adjustment` 流水 −3、
   差异 `closed`、重放 `replayed=true` 不重复过账；关单后 `CAP-CNT-008` 完整展示实盘人、轮次、复核人/原因/
   证据、审批授权、审批人、过账时间；准确率 `EA：2/3 · 66.67%`。
6. **空库位与未入账实物**：空库位是显式应盘项目（未核实则拒绝关闭）；空库位记 0 通过、不带身份记正数被拒；
   发现未入账实物（已登记的 QUARANTINE 身份、账面 0）录入 3 → +3 差异经复核/审批/过账后在手 3，质量仍为
   QUARANTINE（盘点不把待检变可用）；批次管理物料缺批次身份被拒；容器在别处的身份被拒。
7. **关闭条件**：待盘项目存在 → 拒绝（提示剩余项数）；未复核差异 → 拒绝；已批准未过账 → 拒绝；拒绝不改计划状态；
   全部核清后关闭成功。
8. **冲突、撤权、回滚与重放**：重叠库位第二张计划被数据库索引拒绝且不新增计划；含未授权货主库位的整段范围被拒
   （403/404，未创建任何作用域/冻结）；同一 `command_ref` 重放返回同一结果、内容不同则 409；已实盘未复盘的重复
   录入被拒且不留差异；停用盘点员角色后其读取与写入立即被拒。
9. **其他保护不受影响**：质量冻结在其他库位，盘点计划 A 正常关闭/计划 B 取消后仍 `open`；关闭 A 不释放 B 的盘点
   冻结；库位有质量冻结时盘亏调整过账被拒（409，库存不动），该计划可带原因取消且差异/证据保留。
10. **事实一致与取消保留历史**：容器内身份盘盈 +1 过账后流水带容器身份、容器位置不变、预占不变、盘点冻结全部释放
    （`held=0`）；计划带原因取消后已过账调整与流水、全部实盘记录保留。

相关回归（同库，真实 PostgreSQL）：`tests/test_counting.py`（14）、`test_p00051_http_counting.py`、
`test_w4_4_counting_returns.py`、`test_w4_4_1_count_chain.py`、`test_w4_4_1_count_writes.py`、
`test_w4_4_1_counting_e2e.py`、`test_w4_4_1_counting_locking.py`、`test_p00063_query.py`、`test_p00063_authz.py`、
`test_p00051_capability_matrix.py`、`test_p00051_http_contract.py`、`test_p00051_migration_upgrade.py` 全部通过。
其中既有盘点用例按新规则做了最小更新：复核须记录差异原因；复核人/盘点人由登录主体确定（用例改用独立账号，
职责分离）；关闭前必须核清应盘项目（夹具先完成相符实盘与复核）。断言未放宽。

## 岗位实测（真实浏览器，Chromium）

- `make web-check`（tsc + eslint + Vitest **54**）与 `make web-build` 通过。
- 新增 `web/e2e/p0007-counting.spec.ts` **1 通过**（`factoryflow_e2e_pi`，迁移 0065）：
  主管（`count.read/write/execute/approve/post + stock.read`）在盘点管理界面以**指定库区**开启计划（服务端解析
  出全部库位应盘项目：1 个账面身份 + 其余空库位核实项）→ 分派给盘点员账号；盘点员（仅 `count.execute`）侧边栏
  进入「盘点管理」，界面为盲盘执行工作台（断言页面文本不含“账面”“差异”），认领任务、逐项核实空库位（记 0）、
  录入账面身份的实盘 4，进度变为待盘 0；复核员（独立账号）复核并填写差异原因/证据；主管申请调整审批；独立审批
  账号在审批中心批准；主管执行“批准后生成调整”并“过账调整”（在手 6→4，恰一条 `count_adjustment` 流水 −2）；
  「进度与准确率」页签显示 `4 / 4 / 0` 与 `EA：0/1 项相符 · 0.00%`；「关闭并释放冻结」后计划 `closed`、作用域与
  冻结全部释放。无 5xx 响应。
- 既有 `e2e/console.spec.ts` 的盘点用例 H（范围内冻结、实盘录入、取消并释放）与 H2（实盘 → 复核 → 独立审批 →
  调整过账 → 关闭）随之更新为职责分离账号与登录主体口径，同一浏览器库 **2 通过**。
- 截图：`screenshots/worklist-blind.png`（盘点员盲盘工作台）、`screenshots/progress-accuracy.png`（进度与准确率）、
  `screenshots/closed.png`（关单后）。

## 全量验证

`make ci`：lint + docs-check C1–C27 + capabilities（151 契约）+ contract + 全量 pytest，结果见
`docs/status.md` 与 `docs/handoffs/P0007.md` §2026-12-21 盘点闭环。

## 限制（据实）

- 计数策略只实现 `full / cycle / spot`（循环、抽盘入口）；动态盘点未作为独立策略实现（矩阵原文的“动态”仍属后续）。
- 多实例（多进程）并发压测未做（Foundation 既有非阻断项）；盘点并发沿用既有锁与唯一索引用例，另在本轮浏览器/服务端
  验证重叠拒绝与任务分派。
- 浏览器场景覆盖单一产品单据的完整岗位闭环；多物料/多批次/多 HU、盘盈盘亏、复盘失效、未入账实物、空库位与过账
  守卫由服务端真实 PostgreSQL 用例覆盖。
- 未入账实物的界面录入以“库存身份编号”字段完成（不引入条码/PDA 扫描，PDA 仍冻结）。

## 0066 定点整改与升级复现

以上 0065 数据为 Pi 的历史记录。此次从 `e6ee63ff6bf4d4724a4e9616224ddfcc50d5280b`（产品 `2d8d07f`）独立克隆，
使用 Python 3.12.12、pytest 9.2.0、Node 22.22.0、Chromium、PostgreSQL 16.16。
容器 `ff-cc66` 仅绑定 127.0.0.1:55466，开发库 `factoryflow_cc66_dev`，测试库前缀 `factoryflow_test_cc66`，
浏览器库 `factoryflow_e2e_cc66`，Web 服务 127.0.0.1:18166。每次历史演练和全量 CI 分别使用新库。

### 先复现，再验证

|问题|原基线实测与原因|修复及证据|
|---|---|---|
|存量漏盘|原 0064 建单后仅升到 0065，清单 0 行。对未盘的 start 调 close_plan 得 closed 并释放一条冻结，复现事务回滚。原检查只统计待盘行|0066 按计划完整恢复，缺证保留原因。关单复查范围、清单、有效实盘、未结差异和调整。见下方升级演练|
|按物料越界|指定第二种物料，录入同库位第一种物料返回 HTTP 200。原发现项只检查身份完整性|CAP-CNT-002 在仓库锁内校验指定物料。原位及异位发现均 422，实盘和差异无新增，合法身份成功。保持整库位冻结|
|空库位复盘|连盘三次全部 counted。原分支漏掉旧轮次失效|先失效再写入，部分唯一索引兜底。三轮只计一个已盘、一个复盘项目，重复命令返回同一记录|
|岗位与盲盘|仅具备复核和读权限的账号获派成功。接班人读到了前人 3.0000 的实盘量。原分派只验身份及数据范围，查询只筛有效状态|校验当前有效执行角色、仓库及全部货主。按登录人过滤清单实盘和发现项。换人后前一轮明细与发现均不可见，主管可读全部三条证据|
|取消终态|旧服务在取消后仍允许复核、批准、转正常关闭。原取消复用正常关闭后再改状态|取消和关闭在同一仓库锁内明确互斥。真实双连接观测锁等待后提交取消，复核重读并拒绝，取消重放不重复记审计。真实网关审批执行失败后授权仍为 approved，未生成调整。历史过账保留|

新用例位于 `backend/tests/test_count_integrity.py`。基线负测 exit 1，首次 7 项失败中两项是测试辅助函数漏前缀，
修正后在原代码复测这两项，分别复现物料越界及取消后仍能批准。整改后首轮 30 通过、2 失败（exit 1），
新测试按契约核准业务拒绝码 422 和管理视图 `result.plan.results` 路径后重测。前端首次检查漏导入 Alert（exit 2），已补。

### 在独立测试库重演

先创建两个**全新空库**，分别以 `COUNT64_URL`、`COUNT65_URL` 提供对应 SQLAlchemy PostgreSQL URL，
库名必须为 `factoryflow_test_` 前缀。使用本分支已安装依赖的 backend/.venv，从仓库根执行以下 Bash 命令。
旧代码只从提交归档提取，不切换任何工作树。升级前停止测试写入。

```bash
set -euo pipefail
base=$(mktemp -d)
py="$PWD/backend/.venv/bin/python"
seed="$PWD/docs/evidence/p0007/counting"
for rev in 0064 0065; do
  if [[ "$rev" == 0064 ]]; then
    sha=ce007b2f50dfe129b2a33c95d2b6dbaa92f05fa3
    url="${COUNT64_URL:?}"
  else
    sha=e6ee63ff6bf4d4724a4e9616224ddfcc50d5280b
    url="${COUNT65_URL:?}"
  fi
  export FFWMS_DATABASE_URL="$url" FFWMS_TEST_DATABASE_URL="$url"
  "$py" - <<'PY'
import os
from sqlalchemy import create_engine, inspect
from factoryflow.testing import assert_safe_test_database
engine = create_engine(os.environ["FFWMS_DATABASE_URL"])
assert_safe_test_database(engine.url.database)
assert not inspect(engine).get_table_names()
PY
  mkdir "$base/$rev"
  git archive "$sha" backend > "$base/$rev.tar"
  tar xf "$base/$rev.tar" -C "$base/$rev"
  (cd "$base/$rev/backend"
   export PYTHONPATH="$PWD/src:$PWD/tests"
   "$py" -m alembic upgrade head
   "$py" "$seed/seed_$rev.py")
  if [[ "$rev" == 0064 ]]; then
    (cd backend && "$py" "$seed/verify_0066.py")
  else
    (cd backend && "$py" -m alembic upgrade 0066)
    "$py" - <<'PY'
import os
from sqlalchemy import create_engine, text
with create_engine(os.environ["FFWMS_DATABASE_URL"]).connect() as conn:
    assert list(conn.scalars(text("select state from count_result order by round"))) == [
        "superseded", "superseded", "counted"]
PY
  fi
done
```

三次 0064 演练均 exit 0（第一次先停在 0065 复现，第二次直接从 0064 升级，第三次按本页 Bash 步骤在两个新库重演 0064 和 0065 升级）。种子使用原版本库存与盘点服务、
原测试授权夹具和真实过账，不以 SQL 拼装盘点记录。独立审批 HTTP 路径另由岗位回归覆盖。

|0064 计划|0066 应盘结果|接续|
|---|---|---|
|start 未开始|1 待盘|拒绝直接关闭，补盘、复核、关闭|
|partial 部分实盘|1 已盘，1 待盘|拒绝直接关闭，驳回原差异、复盘、补盘、复核、关闭|
|posted 部分已过账|1 已盘，1 待盘|拒绝直接关闭，仅处理剩余项目，关闭无重复过账|
|closed 与 cancel|分别为 1 已盘、1 待盘|保持已关闭、已取消原终态，不重开|
|empty 空位|1 待核实|不能自动视为已盘，核实 0 后关闭|
|ambiguous 同身份两条有效实盘|0 回填，报告“同项目存在多条有效实盘”|拒绝正常关闭，原凭据保留|

逐行比较升级前后 11 表完全一致。范围 9、实盘 5、差异 5、调整 2、余额 14、身份 6、流水 26、冻结 8、冻结分配 5、
过账命令 18、审计 102。接续后仍为 26 条流水、2 条已过账调整。尝试退回 0064 被拒，版本仍为 0066，
原失效差异保留。单独从真实 0065 空位三轮有效升级为 superseded / superseded / counted（exit 0）。
若空位最高轮次无法唯一确定则整次升级回滚并报告计划，禁止猜测。生产存量未接触。

### 本轮回归（批次存在重叠，不累加）

- `make migrate` 空开发库升至 0066，exit 0。以下 pytest 均从 backend 目录执行，超时保护 120 秒，thread。
- `.venv/bin/pytest -vv tests/test_count*.py tests/test_p00051_http_counting.py tests/test_p00051_migration_upgrade.py tests/test_p00055_freeze_quality.py tests/test_p0007_counting_closure.py tests/test_p0007_inventory_protection.py tests/test_w4_4*count*.py` 114 通过，exit 0（首轮定向回归）。
- 加强关单凭证检查后，`.venv/bin/pytest -vv --tb=short tests/test_object_authorization.py tests/test_p00051_approval_authorization.py tests/test_p00063_authz.py tests/test_count_integrity.py tests/test_p0007_counting_closure.py tests/test_p00051_migration_upgrade.py` 84 通过，exit 0。补充角色、作用域及空位重放两测通过，exit 0。
- `make web-check web-build` 通过，含 TypeScript、ESLint、Vitest 21 文件 54 测试、生产构建，exit 0。保留已有构建大包提示。
- `bash web/e2e/prepare-db.sh` 后从 web 运行 `node_modules/.bin/playwright test e2e/p0007-counting.spec.ts --reporter=list` 2 通过，exit 0。
- 最终版本在重建的浏览器库中连续执行 `node_modules/.bin/playwright test e2e/p0007-counting.spec.ts e2e/console.spec.ts --grep 'H2?\. 盘点|盘点闭环|交接空库位' --reporter=list`，4 通过，exit 0。包含取消解冻、调整关闭、独立岗位与换人空位复盘，数据库断言旧轮失效。
- 收口后在全新 `factoryflow_test_cc66_ci` 库仅运行一次 `PYTEST_ADDOPTS=-vv make ci`（详细日志，不改变测试选择）。编译、跨文档检查、151 项能力校验通过。契约 83 通过、1 警告，后端 2115 通过、0 失败、21 警告（1889.97 秒），整体 exit 0。警告涉及测试类收集、框架 API 和退拣服务空主键查询，保留原提示。
- 未使用生产或试用数据，未做多实例压力测试或全部非盘点浏览器回归。验证涵盖本页列明的历史形态，不能推断客户存量都能唯一还原。

本节最终 CI 与 4 项浏览器回归对应产品提交 `90472312da882c169984ac0499a7560c4f7a6406` 的执行代码。测试结束后仅补充文档、证据和提交编号。

## 511841c 后全产品复审

red1 在 204 个库位全仓计划中实测仅 200 个库位可见。原明细对范围、实盘、差异截到 200，
应盘截到 500。切换到按计划读取并分页，列表仅汇总。盘点员可通过原执行授权按物料和库位查身份，
不读数量，管理端显示完整业务身份。首次回归因处理器参数顺序错误 18 失败、15 通过，修正后 33 通过。
最终 count3 在 backend 执行 `.venv/bin/pytest -x -vv --tb=short tests/test_p0007_count_evidence.py tests/test_p0007_counting_closure.py tests/test_p00063_authz.py tests/test_p00063_query.py`
（新增两项当时在 test_p0007_astra.py，后按领域拆文件），34 passed，50.35 秒，退出 0。
make web-check web-build 通过，68 项单测，退出 0。独立 countui 库 Chromium 实跑 p0007-counting.spec.ts，
2 passed，49.2 秒，退出 0。含现场编码查找、盲盘、审核、调整与再分派。
