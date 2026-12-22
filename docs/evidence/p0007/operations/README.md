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
