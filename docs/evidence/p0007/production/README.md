# 生产工单、签核与只读测算

2026-12-17，386f3cf1056b6bba2486e088de2345cb77b44976 加本目录同提交。沿用[隔离环境](../baseline/README.md)，0056 新增生产需求单及明细，历史表不回填。详见[责任边界及业务设计](../../../product/P0007-production.md)。

- 工单下达未产生库存流水。多人实测两级岗位、撤回、驳回重提、改为制造系统接管后原审批失效、重审下达。多连接观察实际锁等待，重复工单提交仅保留一张。异主物料混入整单拒绝，修订单据回滚仍为原版两行，复用旧版测算被拒。10 件和 0.1234 千克分别显示缺口。
- 有 10 件库存，销售需求 4。在预占前按争用扣 4，预占后只看剩余可分配 6，工单需 10 时两次缺口均为 4。下达后测算另一张 10 件需求，在无剩余可供时显示缺 10，若插单可能影响原需求 6。未新增库存流水或工单。今日到期的 10 件不能满足两天后的需求。预计供应 6 从预告变为预约，另 4 件到货时间未知，两次均不抵实际缺口。
- 初次注册的写入契约缺少顶层对象类型，收集测试即被拒，已补齐。新增测试曾将超精度和缺少整项契约权限预期为 422、403，核对网关后按契约校验 400 和能力隐藏 404 分别精确断言。原有测试断言保留。首轮文档检查提示 C23、C25 统计仍为 130，已同步实际注册表，无运行时解冻。
- backend 中 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_production.py tests/test_p0007_document_review.py tests/test_p00051_migration_upgrade.py tests/test_p0007_review_concurrency.py tests/test_p0007_arrival.py tests/test_p0007_shelf_life.py tests/test_p0007_fulfilment.py tests/test_p00063_authz.py`，66 通过。另在 factoryflow_test_codex 增加多物料、回滚反例后执行 `pytest -vv --tb=short tests/test_p0007_production.py tests/test_capability_admission.py tests/test_security_context.py tests/test_p00051_http_contract.py tests/test_p00051_identity_api.py tests/test_p00051_management_api.py tests/test_p0007_foundation.py`，87 通过，交叠套件不累加。空库与 0017 到 0056 的验证不替代最终 0043、0045 升级对账。
- 浏览器首轮在“已下达”后按 Esc 未关闭详情。下达按钮消失后显式恢复详情焦点，保留原键盘断言。首次修复使用 DOM 全局类型未通过 ESLint，已按 React 组件类型声明处理。
- 修复后 `make web-check web-build` 通过，48 项 Vitest 和原有包体积提示。使用 factoryflow_e2e_codex 在 web 执行 `npx playwright test e2e/p0007-production.spec.ts --reporter=list`，Chromium 1 通过。先收货上架 10 件，登记工单需求 7 件并下达。按 Esc 关闭详情，突发需求 6 件，缺口 3 件，插单影响量 3 件。仍为一张工单，无新增库存流水。[测算结果](coverage.png)。
- 修复焦点后使用相同隔离环境和命令另跑 p0007-review.spec.ts 与 console.spec.ts，分别 1 和 9 通过。最终 make lint capabilities docs-check contract 通过，契约 83 项。原分支及试用库 0043、5 行只读复核，8090 未见监听。
