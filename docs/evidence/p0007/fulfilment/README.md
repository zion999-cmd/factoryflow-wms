# 出库履约与积压验证

2026-12-16。在 fb107da 上应用与本记录同提交的增量。使用[隔离环境](../baseline/README.md)的 PostgreSQL 16.16、真实用户与可信 HTTP、Chromium。部署 0048 新增承诺、优先级和订单跟进历史。既有未约定交期保持未知，普通优先级不改变原签核摘要。已使用承诺或跟进时拒绝有损降级。

## 验证

- 在 backend 执行下列回归，230 通过，1 条既有测试类收集警告。此前在 factoryflow_test_codex_remaining 单独跑 7 项履约场景通过。自审将多次读改为一个 SQL 快照，分页、预占、暂存、装箱和需求均在同一时点读取。授权在计算和分页前执行。并发验证用独立连接在 pg_locks 核实等待者，两个跟进仅一人成功，等待期间撤权拒绝落库。更换货主后旧命令重放拒绝。无权物料或错误单位的第二行使整张单据拒绝。
- 安装与升级测试核实空库至 0048，并将含库存的历史基线分别升至 0045、0046、0047 和 0048，逐表对账。入出库签核和波次回归在同次执行。非默认交期及优先级进入签核快照，优先级改变后原签核被拒绝。
- `make lint capabilities docs-check contract` 通过。121 个注册能力，既有标准目录不变。文档 C1–26 和 83 项契约通过。`make web-check web-build` 通过，Vitest 30 项。新增日期范围曾因未明确起止双值类型导致 TypeScript 拒绝，已修正并复跑。浏览器证据调整后另跑 `npm run lint` 通过。
- `bash tmp/codex/browser.sh console-outbound p0007-review` 分别执行 `npx playwright test e2e/console-outbound.spec.ts` 和 `npx playwright test e2e/p0007-review.spec.ts`，共 2 项通过。每个文件仅初始化经核实的 factoryflow_e2e_codex，18072 服务使用独立构建。隔离设置见基线记录。

```bash
.venv/bin/pytest -vv --tb=short tests/test_cross_lifecycle.py tests/test_outbound.py tests/test_p00051_http_outbound.py tests/test_p00051_migration_upgrade.py tests/test_p00052*.py tests/test_p00054*.py tests/test_p00063_query.py tests/test_p0007_document_review.py tests/test_p0007_fulfilment.py tests/test_p0007_packing.py tests/test_p0007_remaining.py tests/test_w4_1b1_ship_authorization.py tests/test_w4_3_outbound_movement.py
```

## 实际事实

[履约处理截图](e3-fulfilment.png)。急单承诺已过，需求 10 件、已发 3 件、待发 7 件。未分配 5 件和实际预占 2 件合计 7 件，已拣未发 2 件已计入预占。登记运输延误后可见本人及核实依据，解除后当前原因消失，数据库两次记录顺序正确。按稳定身份打开原单后仍有补分配入口。实际预占仍为 2 件。另在真实装箱场景，拣 4、装 2，预占和已拣各为 4，发 2 后各为 2，箱内待发归零。

同域待分配只计算同仓、同货主、同物料、同单位的其他订单。重叠上限是只读提示，不能把它当作可释放数量或将各行上限累加。尚未完成企业供应承诺、生产齐套和预警处置，尚无真实客户系统联调。详见[操作指南](../../../help/capabilities/outbound-fulfilment.md)。
