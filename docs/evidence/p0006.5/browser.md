# Chromium 全量场景

2026-12-27。63615b1 的 Web 构建 front11。每组独立 PostgreSQL 新库，单 worker，不重试。
按 Playwright --list 的文件、行列和名称比对，39 文件 79 个唯一用例，全部通过，未重复计数。
真实模型、故障复现和查询对账单列在[专项证据](README.md)。

|组别|用例位置|实际场景|耗时|
|---|---|---|---|
| release11 | ui-cleanliness.spec.ts:45:1 | 产品界面不出现开发过程痕迹 | 9.6s |
| release11 | web-console.spec.ts:44:1 | A. 登录、导航与阶段标注 | 1.7s |
| release11 | web-console.spec.ts:64:1 | B. 界面维护主数据（刷新与重新登录后仍在） | 18.4s |
| release11 | web-console.spec.ts:169:1 | C. 真实库存驱动工作台指标 | 3.6s |
| release11 | web-console.spec.ts:182:1 | D. 审批闭环：申请 → 独立审批 → 执行 → 核销 | 4.9s |
| release11 | web-console.spec.ts:224:1 | E. 权限与作用域隔离：受限账号看不到、也调不动 | 2.1s |
| release11 | web-console.spec.ts:291:1 | F. 系统管理：角色、凭证、委托与主体 | 3.8s |
| release11 | web-console.spec.ts:341:1 | G. 已执行但响应丢失 → 查询恢复完成，不再次写入 | 2.5s |
| release11 | web-console.spec.ts:397:1 | I. 请求未到达 → 查询未找到 → 用同一次提交合法重试 | 2.1s |
| release11 | web-console.spec.ts:456:1 | J. 单位换算：新建 → 持久化 → 非法换算被拒 | 5.4s |
| release11 | web-console.spec.ts:530:1 | H. 作用域切换与跨仓/跨货主隔离 | 8.2s |
| release10 | designer.spec.ts:123:1 | A. 2400 库位可从界面搜索、定位、分页并维护最后 400 个 | 45.9s |
| release10 | designer.spec.ts:195:1 | B. 画布绘制地堆 + 通道 + 双层堆叠（真实堆叠资源） | 4.8s |
| release10 | designer.spec.ts:238:1 | C. Excel 完整上传、预览与原子应用（含 >200 条） | 1.2m |
| release10 | designer.spec.ts:308:1 | D. CAD 浏览器校准、区域描绘、生成与应用 | 5.1s |
| release10 | designer.spec.ts:376:1 | E. 多选、批量编辑、区域复制、草稿恢复与撤销/重做 | 57.0s |
| release10 | designer.spec.ts:481:1 | F. 资源历史保护与合法配置撤回 | 4.9s |
| release10 | designer.spec.ts:543:1 | G. Designer 库位进入真实业务与占用刷新 | 7.3s |
| release10 | designer.spec.ts:577:1 | H. 只读/写权限、跨仓草稿拒绝与作用域切换 | 1.3s |
| release10 | designer.spec.ts:638:1 | I. 选定区域的批量标签与解码验证 | 6.5s |
| release10 | designer.spec.ts:671:1 | J. 产品交互整体可用 | 7.3s |
| release58 | assistant.spec.ts:4:1 | 助手会话跨页、最小化、跨设备与换人隔离 | 5.7s |
| release58 | console-movements.spec.ts:27:1 | F. 库内移库、补货规则与需求生成 | 16.8s |
| release58 | console-movements.spec.ts:173:1 | G. 跨仓调拨：在途、部分接收与差异处置 | 35.4s |
| release58 | console-movements.spec.ts:239:1 | H. 跨仓丢失、独立核销、分批找回与申请接续 | 1.0m |
| release58 | console-outbound.spec.ts:17:1 | E. 出库异常：部分分配、短拣、部分发运与取消释放 | 50.0s |
| release58 | console-reports.spec.ts:17:1 | L. 报表、流水追溯、完整筛选导出与对象联动 | 11.3s |
| release58 | console-strategy.spec.ts:18:1 | K. 上架推荐、ABC、波次与布局优化 | 17.3s |
| release58 | console-tasks.spec.ts:19:1 | J. 任务异常、人工接管、暂停恢复与停滞诊断 | 27.8s |
| release58 | console.spec.ts:211:1 | A. 通过界面完成入库、收货、上架并核对库存 | 11.3s |
| release58 | console.spec.ts:305:1 | D. 通过界面完成分配、预占、拣货、发运 | 15.1s |
| release58 | console.spec.ts:309:1 | 发运逐行复核、装车、卸车、重验后再次装车并发运 | 23.6s |
| release58 | console.spec.ts:523:1 | H. 盘点：范围内冻结、实盘录入、取消并释放 | 8.0s |
| release58 | console.spec.ts:587:1 | M. 只读账号、未授权能力与重复提交 | 2.9s |
| release58 | console.spec.ts:719:1 | B. 部分收货、待检队列与部分放行 | 5.6s |
| release58 | console.spec.ts:772:1 | I. 报废：申请 → 独立审批 → 回到单据执行 → 核销 | 11.0s |
| release58 | console.spec.ts:841:1 | H2. 盘点：实盘 → 复核 → 独立审批 → 调整过账 → 关闭 | 20.0s |
| release58 | console.spec.ts:970:1 | C. HU 生命周期：创建、装载、嵌套、拆分、合并、换装 | 19.0s |
| release58 | field.spec.ts:4:1 | 手机键盘扫码、重扫、断线与平板接续盘点 | 6.6s |
| release58 | field.spec.ts:43:1 | 现场拣货拒绝错码，两次扫码只形成一次执行，已提交丢响应后查证 | 7.8s |
| release58 | p0007-acceptance.spec.ts:44:1 | P0007-C1 2400 库位：分页、搜索、跨页选择、回读与授权范围导出 | 38.0s |
| release58 | p0007-acceptance.spec.ts:163:1 | P0007-C2/C3 空库到库存可查的完整链路（两个岗位协作） | 37.0s |
| release58 | p0007-acceptance.spec.ts:334:1 | P0007-C1B 受限账号导出：同前缀下只导出自己仓库的记录 | 5.8s |
| release58 | p0007-alerts.spec.ts:7:1 | 库存主管发布安全量规则，责任人核实补入后复查解除 | 13.5s |
| release58 | p0007-alerts.spec.ts:72:1 | 班组长按当日任务核查人员负荷，不能越权看库存 | 6.4s |
| release58 | p0007-arrival.spec.ts:9:1 | 原单预告后预约月台，实到未入账，分车核收后从预约追溯 | 12.7s |
| release58 | p0007-carriers.spec.ts:5:1 | 库存岗按容器追溯上架与解绑，不可见无仓载具池 | 7.0s |
| release58 | p0007-counting.spec.ts:11:1 | 盘点闭环：库区计划、分派认领、盲盘实盘、复核、独立审批、过账、关单与进度准确率 | 28.5s |
| release58 | p0007-counting.spec.ts:189:1 | 交接空库位后只显示本人的实盘并默认进入复盘 | 6.2s |
| release58 | p0007-depallet.spec.ts:49:1 | 整托部分拣货脱托，散件装箱封箱后绑定发运 | 22.6s |
| release58 | p0007-disposition.spec.ts:8:1 | 已发三件后仅终止未发余量，保留原发运和真实在手 | 15.2s |
| release58 | p0007-foundation.spec.ts:23:1 | P0007-A 标准定义、业务伙伴与初始化向导 | 12.6s |
| release58 | p0007-foundation.spec.ts:106:1 | P0007-B 240 库位的服务端分页、搜索与选择 | 20.3s |
| release58 | p0007-foundation.spec.ts:178:1 | 实施岗下载模板、预览并原子导入物料 | 9.1s |
| release58 | p0007-foundation.spec.ts:220:1 | 实施岗按筛选跨页查分类与伙伴，切换搜索回到第一页 | 7.4s |
| release58 | p0007-history.spec.ts:8:1 | 库存岗从仓级收发存下钻到上架两侧及原收货流水并导出 | 6.4s |
| release58 | p0007-history.spec.ts:63:1 | 受限库容岗只看可见占用，不能据此判定其他库位空闲 | 9.8s |
| release58 | p0007-incidents.spec.ts:10:3 | 异常登记、独立判定、审批恢复、核销、实物处置与结案 | 29.4s |
| release58 | p0007-incidents.spec.ts:10:3 | 损坏包装独立判定、同位换装与守恒 | 33.0s |
| release58 | p0007-inspection.spec.ts:8:1 | 比例抽检放行，余量全检后不合格隔离 | 11.7s |
| release58 | p0007-integration.spec.ts:32:1 | 实施岗发布伙伴映射，生产岗核清异步意图，通用对端离线恢复与结果复查 | 16.3s |
| release58 | p0007-integration.spec.ts:136:1 | 供应更正先到、分批接收、库存快照与现场设备到位独立核实 | 8.9s |
| release58 | p0007-integration.spec.ts:227:1 | 同仓双来源按实施关联办理同一生产需求 | 13.5s |
| release58 | p0007-lot-trace.spec.ts:8:1 | 按供应商批号定位当前实物、库存流转及收货原单 | 9.2s |
| release58 | p0007-metrics.spec.ts:8:1 | 入库专岗只看授权主题，保存、下钻、导出和打印使用同一范围 | 6.3s |
| release58 | p0007-picking.spec.ts:8:1 | 多行拣货先确认第二行，部分过账后继续首行，保留短拣说明 | 15.7s |
| release58 | p0007-printing.spec.ts:7:1 | 收货岗位扫码、打印、补打与审计，库存不动 | 7.2s |
| release58 | p0007-production.spec.ts:8:1 | 登记生产工单、核对缺口、下达后只读测算插单影响 | 28.1s |
| release58 | p0007-profile.spec.ts:8:1 | 物料保障岗同仓核对拣货任务、已占订单、工单缺口和期间实绩 | 12.2s |
| release58 | p0007-protection.spec.ts:8:1 | 库存保护按实物办理，部分与全部释放取实际切片 | 12.4s |
| release58 | p0007-putaway.spec.ts:8:1 | 部分放行后按质量逐行上架，实作不足的余额二次入位 | 16.5s |
| release58 | p0007-putback.spec.ts:8:1 | 已拣五件实发三件后两件退拣回原货位，独立终止余量 | 16.9s |
| release58 | p0007-receipt.spec.ts:8:1 | 首批留单，次批按累计余量收货，独立审批后重新进入原单办理短收 | 25.0s |
| release58 | p0007-replenishment.spec.ts:8:1 | 补货策略计算、下达、确认，退料取消和再移交 | 18.3s |
| release58 | p0007-reverse.spec.ts:9:1 | 客户分批退货与独立质检、供应商批准拣货发运和关闭 | 30.1s |
| release58 | p0007-review.spec.ts:9:1 | 业务审批从规则预览到本人签核与独立下发 | 26.3s |
| release58 | p0007-serial.spec.ts:5:1 | 在库按序列送检并核对单件位置与流水 | 9.3s |
| release58 | p0007-shelf-life.spec.ts:8:1 | 收货前登记批次，核对供应商、有效期和库存 | 18.3s |
| release58 | p0007-supply.spec.ts:7:1 | 物料保障岗比较突发客户和生产需求，不改变原工单或占用 | 7.7s |
