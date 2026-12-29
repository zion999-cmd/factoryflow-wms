# 第五阶段 · 报表及企业对账验证

## 受控报表设计与查询

起点 027cdc2，复现版本以本节首次提交为准。2026-12-29 在统一 TEST、PostgreSQL 16、迁移 0081，通过现有 HTTP、SQLAlchemy、浏览器和 Web 工具验证。所有重置 TEST 的命令串行运行。此部分不改变数据库结构。

- 用两行采购需求 10 和 6、先收 2 核对入库达成 12.50%，实到与实际接收独立统计。下钻两行并只请求第一页一行，分别核查 CSV 标题、工作簿列序、实际合计与比率。期间内补收使旧汇总失效，下钻和文件均冲突。
- 目录全部主题通过真实账号调用明细和汇总。空主题只验证查询可执行，不代表每种业务均在本次造数。另以 EA 10+6、KG 2 的收货上架验证严格分单位，已核实分组可下钻，单次事务中构造一条无法核准的余额后同单位期末整体未知，回滚恢复摘要。HTTP 调用与写锁探针分离。
- 货主越界拒绝，切至授权空货主无数据，撤销入库读权后新查询、原回执和同命令重放均拒绝，实时库存查询仍可用。拒绝内部行键、非法排序、未授权列、公式列名及错误分组。
- 首轮工具返回 1，历史单位列重复绑定导致内部错误，已消除重复绑定。测试中的收货明细将实到误作应收，改为两主题分别核对。首次文档检查返回 2，补充覆盖表契约行并同步数字。首次浏览器返回 1（三项通过），真实搜索“容器”找不到中文分组，已改用标签过滤。

后端最终 30 项通过，进程退出码 0。命令如下。

```sh
./wms test -vv --tb=short tests/test_p0009_report_design.py tests/test_p0007_metrics.py tests/test_p0009_roles.py tests/test_p0007_stock_history.py tests/test_p0007_profile.py tests/test_p0007_reports.py
```

以上覆盖原指标、岗位目录、历史截止、库存档案、在途待核双仓权限与授权回执。未执行全量 CI，最终统一运行。

前端与文档退出码均为 0，类型、ESLint、88 项 Vitest、构建与 Chromium 4 项通过。合成库存岗位按物料和容器交叉分组，重命名，下载完整 CSV，实读并下钻核实 13 EA。浏览器上架夹具为散件，本次未以此证明带容器业务。[截图](designer.png)中悬浮助手与表头右侧按钮局部重叠，纳入第七阶段统一体验检查。工作簿内容由 HTTP 测试用 openpyxl 重新打开核对。

```sh
backend/.venv/bin/python tools/wms-ops/permission_matrix.py && make capabilities docs-check lint && ./wms web-check
./wms browser --build e2e/p0009-design.spec.ts e2e/p0007-history.spec.ts e2e/p0007-metrics.spec.ts
```
