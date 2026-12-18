# 生产工单、签核与只读测算

2026-12-17，386f3cf1056b6bba2486e088de2345cb77b44976 加本目录同提交。沿用[隔离环境](../baseline/README.md)，0056 新增生产需求单及明细，历史表不回填。详见[责任边界及业务设计](../../../product/P0007-production.md)。

- 工单下达未产生库存流水。多人实测两级岗位、撤回、驳回重提、改为制造系统接管后原审批失效、重审下达。多连接观察实际锁等待，重复工单提交仅保留一张。异主物料混入整单拒绝，修订单据回滚仍为原版两行，复用旧版测算被拒。10 件和 0.1234 千克分别显示缺口。
- 有 10 件库存，销售需求 4。在预占前按争用扣 4，预占后只看剩余可分配 6，工单需 10 时两次缺口均为 4。下达后测算另一张 10 件需求，在无剩余可供时显示缺 10，若插单可能影响原需求 6。未新增库存流水或工单。今日到期的 10 件不能满足两天后的需求。预计供应 6 从预告变为预约，另 4 件到货时间未知，两次均不抵实际缺口。
- 初次注册的写入契约缺少顶层对象类型，收集测试即被拒，已补齐。新增测试曾将超精度和缺少整项契约权限预期为 422、403，核对网关后按契约校验 400 和能力隐藏 404 分别精确断言。原有测试断言保留。首轮文档检查提示 C23、C25 统计仍为 130，已同步实际注册表，无运行时解冻。
- backend 中 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_production.py tests/test_p0007_document_review.py tests/test_p00051_migration_upgrade.py tests/test_p0007_review_concurrency.py tests/test_p0007_arrival.py tests/test_p0007_shelf_life.py tests/test_p0007_fulfilment.py tests/test_p00063_authz.py`，66 通过。另在 factoryflow_test_codex 增加多物料、回滚反例后执行 `pytest -vv --tb=short tests/test_p0007_production.py tests/test_capability_admission.py tests/test_security_context.py tests/test_p00051_http_contract.py tests/test_p00051_identity_api.py tests/test_p00051_management_api.py tests/test_p0007_foundation.py`，87 通过，交叠套件不累加。空库与 0017 到 0056 的验证不替代最终 0043、0045 升级对账。
- 浏览器首轮在“已下达”后按 Esc 未关闭详情。下达按钮消失后显式恢复详情焦点，保留原键盘断言。首次修复使用 DOM 全局类型未通过 ESLint，已按 React 组件类型声明处理。
- 修复后 `make web-check web-build` 通过，48 项 Vitest 和原有包体积提示。使用 factoryflow_e2e_codex 在 web 执行 `npx playwright test e2e/p0007-production.spec.ts --reporter=list`，Chromium 1 通过。先收货上架 10 件，登记工单需求 7 件并下达。按 Esc 关闭详情，突发需求 6 件，缺口 3 件，插单影响量 3 件。仍为一张工单，无新增库存流水。[测算结果](coverage.png)。
- 修复焦点后使用相同隔离环境和命令另跑 p0007-review.spec.ts 与 console.spec.ts，分别 1 和 9 通过。最终 make lint capabilities docs-check contract 通过，契约 83 项。原分支及试用库 0043、5 行只读复核，8090 未见监听。

## 工单预占、补占及撤销

基于 162ac7f 的本提交，0056 未变。沿用基线隔离环境。以下套件有交叠，分别记录。

- 在 backend 使用 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_production_reservation.py tests/test_p0007_production.py tests/test_p0007_fulfilment.py tests/test_p0007_lot_trace.py tests/test_p0007_replenishment.py tests/test_capability_admission.py tests/test_p00051_http_movement.py tests/test_transfer_transit.py tests/test_w4_5_reservation_rebuild.py`，86 通过。收货 6 件，工单需 10，先占 6，补收 7 后再占 4。第二单需 4，只能占 3。释放首单后在手 13、预占 3，不增加流水。另验实际锁等待、事务回滚、重复信封、异主、批次停用后受阻、按工单追溯的权限、搬运中禁止释放及同仓整组到达。
- 复核通用搬运会迁移来源键所有活动切片，补上不足量和跨仓保护后，在 factoryflow_test_codex 上执行 `pytest -vv --tb=short tests/test_p0007_production_reservation.py tests/test_p0007_document_review.py`，13 通过。跨仓起运拒绝，库存及流水未变。
- `make lint capabilities docs-check contract` 通过，契约 83 项。main、p0006.3 核对，试用库只读 0043、5 行，8090 未见监听。
- `make web-check web-build` 通过，Vitest 48 项。补通用搬运保护前在 factoryflow_e2e_codex 隔离重建后于 web 分别运行 `npx playwright test e2e/p0007-production.spec.ts --reporter=list` 和同命令的 p0007-lot-trace.spec.ts，Chromium 各 1 通过。[工单占用](reserve.png)验证上架 10、预占 7、撤销后占用 0，库存流水行数不变。跨仓保护以本节数据库回归为准。

## 生产现场实作与批次去向

2026-12-18，基于 aae0585 的本提交，0057。沿用独立基线，以下有交叠的套件分别计数。

- 在 backend 的 factoryflow_test_codex_remaining 上用 `pytest -vv --tb=short tests/test_p0007_production_execution.py tests/test_p0007_production_reservation.py tests/test_p0007_production.py tests/test_p00051_migration_upgrade.py tests/test_p0007_replenishment.py tests/test_p0007_packing.py tests/test_capability_admission.py` 通过 43 项。在 factoryflow_test_codex 以相同命令运行 `tests/test_p0007_production_execution.py tests/test_p0007_lot_trace.py tests/test_p0007_putaway.py tests/test_p0007_shelf_life.py` 通过 35 项，含真实整托、错扫序列件、退料再供、锁批、容量、回滚与实际锁等待。
- 任务保护初版也拦截直接读取，审查时修复，补回读反例和实际批次去向后在 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_production_execution.py tests/test_p0007_production_reservation.py tests/test_p0007_lot_trace.py tests/test_transfer_transit.py tests/test_p00051_http_movement.py tests/test_p00051_migration_upgrade.py` 通过 43 项。10 件占用分出 6 件交接，仓管线边分 4、2 两次消耗出账，制造接管时一次出账 6 件后两次反馈均不扣。两者都剩 4 件且均仍由原工单持有。两连接竞争消费 5 件，观察到实际锁等待后提交，另一请求旧版拒绝。原始三段实作、对应批次与出账逐笔核对。
- C25 首轮发现库存过账操作被文档误归入 HUMAN_ONLY，已按既有规则改为 APPROVAL_REQUIRED，运行时冻结。最终 `make lint capabilities docs-check contract` 通过，83 项。试用库只读 0043、5 行，8090 未见监听。原分支 SHA 未变。
- `make web-check web-build` 通过，Vitest 49 项。独立 factoryflow_e2e_codex 重建后在 web 分别执行 `npx playwright test e2e/p0007-production.spec.ts --reporter=list` 和相同命令的 p0007-lot-trace.spec.ts，各 1 通过。实收 10、备料 5、消耗 3、退回 2 后核对在手 7、预占 4、增加 5 行流水及现场凭据。[现场记录](feed.png)。
- console.spec.ts 初次回归 1 通过、1 失败、7 未运行。原因是通用任务类型列被整体改为中文，原拣货行定位失败。改为仅对新增生产任务展示中文类型，未改旧断言。重新运行 `make web-check web-build` 及 `npx playwright test e2e/console.spec.ts --reporter=list`，49 项前端与 9 项控制台全部通过。
- 这些是生产作业专项，不含真实 MES 对端、制造接管后的实际退料收货、完工收货、长期连续运营或最终升级对账。

## 生产入库通知与制造退料

2026-12-18，基于 d5bbbc2 的本提交，0058。沿用独立环境。首次收集因 SQLAlchemy case 参数误写 else 失败，修正为 else_ 后重跑。

- 在 backend 的 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_production_notice.py tests/test_p0007_production_execution.py tests/test_p00051_migration_upgrade.py tests/test_p0007_receipt.py tests/test_p0007_arrival.py tests/test_p0007_inspection.py tests/test_inbound_receiving.py tests/test_capability_admission.py` 通过 87 项。完工 5，生成入库草稿时无新增库存，实收 2 后未上架，续收 3 后入位累计 5。制造接管 8，消耗 3，不良退回 2 必须隔离，另退 3，不允许重复消耗、超收或超退。验证异主、不同信封重复凭据、回滚及另一个真实连接等待锁后拒绝旧版本。
- 在 factoryflow_test_codex 追加原序列件退料、入库权限及签核反例后执行 `pytest -vv --tb=short tests/test_p0007_production_notice.py tests/test_p0007_document_review.py tests/test_p0007_putaway.py tests/test_p0007_shelf_life.py`，37 通过。错误序列拒绝，无新增库存流水；原序列件接收一次。原单审批未通过前拒绝下达。
- `make web-check web-build` 通过，Vitest 49 项，保留既有包体积提示。factoryflow_e2e_codex 的 web 中执行 `npx playwright test e2e/p0007-production.spec.ts --reporter=list`，Chromium 1 通过。供料、消耗、退回后登记完工通知，核对仍待下达、无新增流水、可打开入库原单。制造退回未单独执行浏览器自动化。
- `make lint capabilities docs-check contract` 通过，契约 83 项。只读复查试用库 0043、5 行，8090 未见监听。未改 main 或 Pi 分支。未计作真实外部联调。

## 停供、未执行取消、结单与释放未用预占

2026-12-18，基于 b5b26df 的本提交，迁移 0059。沿用独立环境。

- backend 的 factoryflow_test_codex_remaining 上执行 `pytest -vv --tb=short tests/test_p0007_production_settlement.py tests/test_p0007_production_notice.py tests/test_p0007_production_execution.py tests/test_p0007_production_reservation.py tests/test_p0007_production.py tests/test_p00051_migration_upgrade.py tests/test_p0007_disposition.py tests/test_capability_admission.py` 通过 47 项。含取消前撤销备料、独立处置权限、停供后争用、真实锁竞争及回滚、实退前后预览变化和拒绝旧摘要。仓管分出 6 消耗 4 退回 2，结单前在手和预占均 6，结单后仅预占降至 0。制造接管 7、消耗 5、退回 2，必须实收并上架后才可结单。
- `make lint capabilities docs-check contract` 通过，契约 83 项。只读复核试用库 0043、5 行，8090 未见监听。原分支未改变。
- `make web-check web-build` 通过，Vitest 50 项。独立 factoryflow_e2e_codex 在 web 运行 `npx playwright test e2e/p0007-production.spec.ts --reporter=list` 和相同命令的 p0007-review.spec.ts 各 1 通过。浏览器停供时保留 4 件预占，不再显示新备料；登记完工通知后关闭操作被阻止。最终结清数量与流水以数据库场景为证。
