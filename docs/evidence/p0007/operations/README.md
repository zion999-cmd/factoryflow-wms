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
