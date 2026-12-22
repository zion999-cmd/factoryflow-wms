# 库内作业与生产物流组合验证

原基线 2e2c287，PostgreSQL 16.16，0067，无新增迁移。跨仓实返结果对应本文件首次提交。

## 调拨在途及部分交接

- 复用验证见[逆向证据末节](../reverse/README.md) 97 项组合。新增场景和跨仓回归首次 25 passed。
  增加锁竞争、流水重核及物理约束后，backend 下运行
  `.venv/bin/pytest -vv --tb=short tests/test_p0007_transfer_remainder.py tests/test_p00055_cross_warehouse.py tests/test_transfer_transit.py tests/test_p00051_http_movement.py tests/test_p00063_authz.py`，
  独立 factoryflow_test_ret67_transit2 库，61 passed，exit 0。撤出一个仓库整单拒绝，原位容量不足、实扫不符、
  到达未过账、超量、重复和过账后异常均不增加入账。另一连接确认到货时由 pg_locks 证明等待原仓锁，
  实返提交后重读已终结状态拒绝。发出 10，已到 4 留在目标仓，实返 6，原在途位 0。
- 浏览器使用 ff-ret67 的 factoryflow_e2e_ret67_ops，18168 端口。make web-build，bash web/e2e/prepare-db.sh，
  web 下 node_modules/.bin/playwright test e2e/console-movements.spec.ts --reporter=list。F 和 G 均通过，exit 0。
  旧脚本手输任务主键，入库任务号显示修正后又错误匹配了单据行，改为只在移库任务区选择实际业务号。
  选择目标仓及对应库位，按原单行操作。[原仓 2、在途 1、已交 3](g2-transfer-conserved.png)，
  [退回后原仓 3、目标 3、原单完成](g3-returned.png)。移库守恒断言保留，补货入口按实际策略操作。
- 返源须实物可核对。原有整托整单退回沿用取消前置规则，已核销损失沿用批准恢复流程。部分拆托出库不作为在途调拨改写依据。

- make capabilities docs-check web-check 退出 0，类型、Lint、54 项前端单测通过。

## 标签与打印

基于 5d8f62c，本节及打印实现首次提交，0067。新增 CAP-OPS-001/002，合计 157。
无新增依赖，沿用 Web 已安装的 Ant Design QRCode，原浏览器系统打印。

- 独立库 factoryflow_test_ret67_print2 在 backend 执行 `.venv/bin/pytest -vv --tb=short tests/test_p0007_printing.py tests/test_p00051_http_contract.py tests/test_p00063_authz.py`，
  20 passed，exit 0。首测将网关隐藏未授权能力误期望为 403，依据 _contract 修正为严格 404，并核查登记为零。
  覆盖九类查询、盲盘、货主和仓库边界、撤权重放、过期预览、双连接同摘要在锁前会合后仅一条审计。
- 使用 0067 独立浏览器库 factoryflow_e2e_ret67，18167 端口，保留已有业务。
  make web-build 后，web 下 `node_modules/.bin/playwright test e2e/p0007-printing.spec.ts --reporter=list`，
  Chromium 1 passed，exit 0。实际收货岗位以仓库和货主授权，扫码查库位、预览收货 6 EA、
  [打印与补打](receipt-reprint.png)。初版共用页面连续打印被 Chromium 忽略第二次调用。
  改为每次渲染独立单据文档，实际观察两次 beforeprint、每份只有含二维码和明细的单据、两次审计及库存流水数不变。
  无扫码硬件、打印机或客户现场验证。浏览器事件不证明纸张实际输出。
- make web-check docs-check，类型、Lint、54 项前端单测及文档一致性通过，exit 0。

## 带预占交接与撤回

起点 b691bf5，0067。新增用例在 factoryflow_test_ret67_claim1 首跑 2 failed。实发 6 件含出库预占 3，
撤回后原仓余额 6、预占 0，在途位仍有占用。另一路首次实收到货 2 却返回 200。
在途归属、接收、撤回、过账、损失核销统一复核。审批不能直接消灭占用。

- 同上调拨命令，初步修复后 63 passed，追加原仓容量不足及已批准核销仍受占用保护的反例。
- 原 J 场景按宽泛 MV- 查找导致未打开实际任务；改为在移库任务区定位对应任务号，补齐交接原因，
  注册两名实际岗位人员，断言分派设备与接管人。已有业务的 factoryflow_e2e_ret67 库上执行
  `node_modules/.bin/playwright test e2e/console-tasks.spec.ts e2e/console-movements.spec.ts --reporter=list`。
  F、G、J 均通过，exit 0。此轮由主管操作，下一步验证接班人实际登录执行。
- 最终 factoryflow_test_ret67_claim4，64 passed，exit 0。容量不足拒绝返原位。正常撤回恢复原仓 6、预占 3，在途两项均为 0。首收到 3 后到货过账，返余 3，目标仓 3 含原占用 3，原仓 3 可用。整行先声明短少、带实际独立批准核销也不能留下无实物的预占。

## 执行人和作业组合

基于 e861160，0067。任务分派、接管沿用 TASK-008/004，本地人员选择经 OPS-003，合计 158 项。
在 backend 用 `.venv/bin/pytest -vv --tb=short tests/test_p0007_task_roster.py tests/test_p00051_http_movement.py tests/test_p00051_http_outbound.py tests/test_p0007_packing.py tests/test_p0007_transfer_remainder.py`，
独立 factoryflow_test_ret67_roster1，18 passed，exit 0。整单授权后分页，单边仓库、异主及无权人员排除，
撤掉目标仓后复核拒绝，账号标识错配和过时交接拒绝，接班人按双仓数据权限自行接收及过账。
make capabilities docs-check、make web-build web-check 退出 0，54 项前端单测通过。

浏览器复用已累积的独立 0067 库，web 下执行 node_modules/.bin/playwright test 加以下文件及 --reporter=list。

- e861160 作业实现上，18168 端口 factoryflow_e2e_ret67_ops。console-strategy、p0007-arrival、
  p0007-production 通过，覆盖上架推荐、ABC、波次、优化、预约月台分车核收和插单测算。
  同组 p0007-replenishment 选目标时误命中收起中的来源列表，3 passed / 1 failed，exit 1。
  按输入框实际关联的下拉列表定位并核对选中值，单跑补货 1 passed，exit 0。
- 本节实现，18167 端口 factoryflow_e2e_ret67，`e2e/console-tasks.spec.ts e2e/p0007-replenishment.spec.ts`，
  2 passed，exit 0。按账号检索分派和接管，实际切换至受限接班人登录，
  [接班人确认及过账](j1-task-recovered.png)并校验执行明细 actor。原 6 件仍合计 6、目标 2。
  [补货与退料](replenishment.png)在 20 件中补入 10，退料取消不动账，再交接 3 后分别 13、7。
- 线上识别按岗位账号，外部设备按 D0004 保留现场标识。没有现场设备联调。

### 授权、恢复与生产组合回归

在 backend 执行 `.venv/bin/pytest -vv --tb=short tests/test_w4_2b_task_authorization.py tests/test_w4_3_outbound_movement.py tests/test_recovery.py tests/test_p0007_replenishment.py tests/test_p0007_production*.py tests/test_p0007_dispatch.py tests/test_p0007_arrival.py tests/test_p0007_printing.py`。
首次 factoryflow_test_ret67_roster2 上 132 passed、1 failed。发运成功后的全库不变量发现另一单
已分配 5、已拣 0、已发 1，以及 5 件暂存失去身份绑定。独立库只跑 test_p0007_dispatch.py 6 passed。
追至 test_w4_3_outbound_movement.py 两项负向夹具，其中篡改暂存绑定只需当前会话 flush，
另一项保留第二连接真实提交和原拒绝断言，终结时校验并仅恢复注入的已发量。未调整产品发运规则及不变量。
按上述顺序原命令新库 factoryflow_test_ret67_roster3 复跑 133 passed、3 warnings，exit 0。

另以同样参数运行 tests/test_p0007_putaway.py tests/test_p00055_serial_trace.py
tests/test_p0007_task_roster.py tests/test_p00051_http_contract.py。factoryflow_test_ret67_roster4，
41 passed、1 warning，exit 0。各组重叠不求和。覆盖双责任工单领用、消耗、余料及停供，
独立检验、原承诺保护、装卸证据和交接，真实设备现场与连续整厂验收另记。
