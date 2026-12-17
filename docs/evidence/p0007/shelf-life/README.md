# P0007 批次、效期和分配顺序验证

2026-12-17，b2a809733098dca16459c434e2901d868786cad6 加本目录同提交的专项代码。沿用[专用环境](../baseline/README.md)。设计见[批次与剩余效期](../../../product/P0007-shelf-life.md)。

## 复现及整改

- 初始 4 个反例均失败。另一货主能列出批次，过期收货和过期发运返回成功，停用批次仍有可分配量。另证实跨货主入库原单可创建。沿用批次主表及唯一键，按物料货主限域，拒绝异主需求。物料维护按显式或唯一授权货主确定归属，跨货主用户应选择货主。主数据管理权限不扩大数据范围。
- 过期不改余额、预占和质量。普通收货、超收接收、合格放行、分配、指定预占、拣货、实物复核、装车、发运均按实际批次重验。已拣的 4 件在拒绝发运后仍为在手 4、预占 4，无新增流水。隔离品仍可判为阻断。第一轮修复有 1 个可用量反例未通过，已修正判断位置并回归。
- 并发试验最初只查独占咨询锁，随后只查 FOR SHARE，均未命中真实等待。核对源码发现收货先在 Posting Core 解析身份，可能已在唯一批次上等待。现在直接检查事务持有批次表关系锁、pg_blocking_pids 指向锁批事务且 wait_event_type 为 Lock。确认交错后才提交锁批，收货被拒绝且无新增库存。
- 同身份在本仓两个位置分别 10、2 件，在无授权仓 4 件。每页 1 行，两个分页均只统计本仓 12 件、另有一个位置。批次、质量与冻结可能重叠，不按计数重复扣减。
- 0054 首次为收发需求行持久化最短剩余天数。14 天要求拒绝未知和仅剩 13 天的批次，恰好 14 天可收，当天符合但明日发运不符时保留短缺。审批后改动门槛拒绝下发。既有 0 天明细不改变签核摘要。空库和 0017 升级验证不代表最终 0043、0045 及恢复对账。
- 原 FIFO 次序依赖余额更新时间。现在核对流水，按连续入位事实排序。实测预占不改变先后，移库清空后再入重算，早到期批次优先。仅适用于连续入位顺序，不推断历史单件在库时长。

## 可复跑的验证

从仓库根目录载入隔离运行配置，核实库目标后在 backend 执行以下命令。两套套件有交集，不累加。未保存含鉴权请求的原始失败日志。

- 0054 和效期检查完成后，尚未调整 FIFO 时，在 factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_p0007_shelf_life.py tests/test_p00051_migration_upgrade.py tests/test_p0007_document_review.py tests/test_p0007_receipt.py tests/test_p0007_dispatch.py tests/test_p0007_pick_evidence.py tests/test_p0007_arrival.py`，43 通过。随后增加 3 项边界反例，批次专项 13 通过。
- 同阶段 `make web-check web-build` 及 `bash tmp/codex/browser.sh p0007-shelf-life p0007-review console`，41 项单测、批次、签核各 1 项及控制台 9 项通过。
- 关联套件在 factoryflow_test_codex 执行 `pytest -vv --tb=short tests/test_inbound_capabilities.py tests/test_inbound_receiving.py tests/test_outbound.py tests/test_p00051_http_masterdata.py tests/test_p00051_http_outbound.py tests/test_p00051_http_returns_inventory.py tests/test_p00052_masterdata_packaging.py tests/test_p00055_freeze_quality.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_p0007_arrival.py tests/test_p0007_config_fields.py tests/test_p0007_dispatch.py tests/test_p0007_disposition.py tests/test_p0007_document_review.py tests/test_p0007_fulfilment.py tests/test_p0007_packing.py tests/test_p0007_pick_evidence.py tests/test_p0007_putaway.py tests/test_p0007_putback.py tests/test_p0007_receipt.py tests/test_p0007_remaining.py tests/test_p0007_review_guards.py tests/test_p0007_shelf_life.py tests/test_posting.py tests/test_returns.py tests/test_w4_3_outbound_movement.py tests/test_w4_4_1_returns.py tests/test_w4_5_reservation_rebuild.py`。初跑 393 通过、6 失败。6 项均为 W4-5 预占重建在构造历史同物料不同实际货主时被拒绝。按 D0007 和 resolve_identity 的后备语义拆开默认归属和实际身份，网关校验原单与物料的授权，不为无调用方的历史内部收货强制二者相等。
- FIFO 变更后，factoryflow_test_codex_remaining 执行 `pytest -vv --tb=short tests/test_outbound.py tests/test_p00051_http_outbound.py tests/test_p00052_masterdata_packaging.py tests/test_p00055_serial_trace.py tests/test_p00063_query.py tests/test_p0007_packing.py tests/test_p0007_putaway.py tests/test_p0007_remaining.py tests/test_p0007_shelf_life.py`，102 通过。货主兼容修复后执行 `pytest -vv --tb=short tests/test_inbound_capabilities.py tests/test_inbound_receiving.py tests/test_p00051_http_masterdata.py tests/test_p0007_receipt.py tests/test_p0007_shelf_life.py tests/test_w4_5_reservation_rebuild.py`，101 通过，含先前失败的全部重建测试。原断言未改。
- `make lint capabilities docs-check contract` 通过，契约 83。FIFO 变更后重新执行 `make web-check web-build`，类型、ESLint、41 项单测和构建通过。Chromium `bash tmp/codex/browser.sh p0007-shelf-life console` 批次 1 项、控制台 9 项通过。[库存实测](batch.png)确认一次筛选后的货主、物料、库位、供应商批次、剩余 21 天、在手与可分配各 7 件。
- 货主兼容修复后再跑 `bash tmp/codex/browser.sh p0007-shelf-life p0007-receipt`，批次及分车收货各 1 通过。已启动扩展关联套件完整复跑，记录以复跑结束后的补充为准。

## fb5dc9d 回归补证

同一组扩展回归在修复后重跑完成。原 399 项加连续入位测试 1 项共 400 通过，含此前 6 项失败。后续另在 P0005.4 分区回归发现同一入位日波次任务过度集中，见专项分区兼容说明。
