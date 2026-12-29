# 第七阶段 · 控制台和工位

起点 13f9300，0083。本阶段按[交互规范](../../../product/P0009-experience.md)改动全局导航、仓主反馈、权限入口、表格与工作台，Web 与现场各有布局。下列数字仅代表已执行的定向验证。

- ./wms clients 在 13f9300 验证 Web 与 PDA、CLI 与 MCP 对应业务、独立审批、重复执行、撤委托及库存不变，退出 0。后续总验收仍将按最终版复跑。
- ./wms test -v --tb=short tests/test_p00061_console_correctness.py tests/test_p0008_approval_inbox.py，19 项通过，退出 0。来源或目的有一端未授权时在途计数与明细均为空。双端授权后两个视角都核对两件、来源、目的业务编码和原单位。切换仓主后工作台卸载旧范围，移除先前比较同一闭包变量的无效检查。
- make web-check 首次类型检查发现键盘筛选结果可能为空，后续 ESLint 发现浏览器全局变量问题和两处钩子警告。修正后 TypeScript、ESLint、40 个文件 89 项 Vitest 退出 0。
- 首轮浏览器 8 通过 1 失败，退出 1。创建仓库后应用按首仓初始化，历史空环境全产品检查无法命中未选仓库提示。现在由 Playwright 的 empty-site 项目在所有业务项目前运行原脚本，之后同库积累。保留全部原断言。手机重扫、断线、错码、丢响应后核实及真实上架三项通过。首次截图识别到手机版入口遮挡，另有长页在中段截屏时吸顶栏覆盖页面上部。已调整手机助手位置及长页截图起点。

复跑 ./wms browser --build e2e/p0009-shell.spec.ts e2e/p0009-config.spec.ts e2e/p0009-flows.spec.ts e2e/p0009-design.spec.ts e2e/assistant.spec.ts，Chromium 9 项通过，退出 0。包括空环境 18 个业务和账号页面、助手三项、配置、报表、流程两项和响应式界面。长仓名切换核对实际提示，键盘查找业务事件，平板抽屉进入库存管理，手机两次同码扫码分别观察两次 HTTP 正式查询。手机助手与异常上报入口的矩形位置不重叠。以下均为本机合成数据，页面上历史仓库名来自测试资料。

|窗口|实际界面|
|---|---|
|1440 × 900|[登录](signin.png)、[长仓名](scope-list.png)、[当班工作](shift.png)|
|1280 × 720，长页全屏|[配置](center.png)、[企业流程](flows.png)、[报表设计](designer.png)|
|820 × 1024|[岗位抽屉](pad-menu.png)、[库存查询](pad-stock.png)|
|390 × 844|[现场台](field-home.png)、[重复扫码](field-scan.png)|

实际复看了工作台、配置、两个设计器、平板库存与手机工位。工业手套、实体扫码枪及现场网络另验。浏览器的平板、手机窗口不代表实体设备。

## 单据与在办升级

起点 e04ba7c，沿用 0083。原收货查询按收货参考检索，入库单查询遗漏供应商参考。现两处复用原单参考，另保留收货参考。测试含字面 % 与下划线、状态、精确身份、货主隔离和升降序分页。首轮 29 通过 2 失败，新测试将同步命令的契约错误误写为 422。按 api/errors.py 的 ContractError 精确断言 400 和 CONTRACT_VIOLATION 后，31 通过，退出 0。前端首次 Lint 发现 DOM 全局名称问题，修正后构建检查、类型与 Lint、Vitest 90 项通过。能力目录 222 项，507 动作分支。

```sh
./wms test -v --tb=short tests/test_p0009_order_views.py tests/test_p0007_document_review.py tests/test_p00061_console_correctness.py tests/test_p0009_partners.py
./wms test -vs --tb=short tests/p0009_delivery_upgrade.py tests/p0009_event_upgrade.py
./wms browser --build e2e/p0009-orders.spec.ts e2e/p0009-reasons.spec.ts e2e/p0009-partners.spec.ts
```

第二条命令 2 通过，退出 0。以 git archive 取 2f46afad37d0375b50861e020e724ab9e6b4112e 的实际 0077 代码，收货 6 后保留在办上架任务。升级 0083 前后逐行比对 1 主体、1 回执、14 审计、1 原单、收货单及行、实收确认、上架需求、任务及行、身份、余额和流水。0079 新增的两个伙伴列另断言均为空。原回执仍可取，实际确认并过账，库存 6，流水从 1 变 3，事件从 6 变 11，旧回执没有推定来源。另保留 0080 到 0081 原场景。临时库由既有 fixture 回收。最终产品版仍须重跑。

第三条命令 4 通过，退出 0。增加预览期间下达其中一单的交错后，首轮测试错误复用了上次登录凭据，实际收到 401。改用页面当前会话后重跑 `./wms browser --build e2e/p0009-orders.spec.ts`，2 通过，退出 0。按伙伴检索 26 单，恢复已保存的排序和隐藏列，跨页选择第 1、26 单。[核对页](bulk.png)只列选中的两行。下达一单后首次导出被拦截，重新核对后只导出所选两单，改变筛选清空选择。
