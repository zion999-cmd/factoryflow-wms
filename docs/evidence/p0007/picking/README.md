# 出库拣货实绩与短拣说明

2026-12-16。基于 e323034 的本次增量。环境及保护方式见[隔离基线](../baseline/README.md)。0050 仅增加任务执行短拣原因和约束。历史经办人记录为 system 的显示未知，不回填猜测原因。

## 已验证

- 修改前通过真实 HTTP 复现确认人写为 system、通用任务入口能确认已分配的出库拣货。现用可信身份记录实际经办人，通用确认与上架过账均拒绝绕行。未知短拣原因保留未知，足量时拒绝虚填。序列受控按分配实物校验，不接受夹带其他序列。短拣不会直接核销或释放剩余库存。
- [任务中心实测](multi.png)按第二行先拣 2 件，说明余 1 件外观异常。过账后首行仍可拣 4 件。末次过账后在全部状态可查到两行执行者均为 admin。SQL 核对在库和预占各 7，其中暂存各 6。浏览器 E 校验现场短少说明和补分配。J 验证暂停、接管和诊断。
- 新场景首跑在部分过账后无法从未完成列表找到任务。库位影响检查在相同状态对首行来源库位返回空集合。仅让这两处检查共用现有 TASK_OPEN，不改变配置、审批和变更保护协议。针对失败状态补充后端断言并重跑。
- 关联回归首轮 161 通过，21 个序列用例失败，独立复现缺少 EA。仅在测试夹具缺少计量单位时经主数据服务创建。未调整原断言，序列文件独跑 24 通过。

## 命令和结果

在 backend 分别运行以下命令。第一组 182 通过，含空库安装和跨版本库存快照对账。运行期间补齐状态检查，第二组在修复后用另一专库复测变更相关入口，67 通过。两组部分重叠。

```bash
.venv/bin/pytest -vv --tb=short tests/test_outbound.py tests/test_p00051_http_outbound.py tests/test_p00051_migration_upgrade.py tests/test_p00052_task_and_ship_gate.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_p0007_disposition.py tests/test_p0007_packing.py tests/test_p0007_pick_evidence.py tests/test_p0007_remaining.py tests/test_putaway_tasks.py tests/test_task_capabilities.py tests/test_w4_2b_task_authorization.py tests/test_w4_3_outbound_movement.py
.venv/bin/pytest -vv --tb=short tests/test_p0007_foundation.py tests/test_p0007_config_fields.py tests/test_p00063_query.py tests/test_p0007_pick_evidence.py
```

根目录 make lint capabilities docs-check contract 通过，契约 83。make web-check web-build 通过，Vitest 31。前端另跑 npx tsc -b --noEmit 和 npm run lint 通过。按基线逐文件准备专库并在 web 运行 npx playwright test e2e/文件名.spec.ts，p0007-picking、console-outbound、console-tasks 各 1 项通过。只读核对试用库 0043、5 行，原工作树干净，8090 未见监听。以上不覆盖发运装车与完整产品验收。
