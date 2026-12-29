# 工程状态（Status）

> 本文件是当前工程事实的唯一汇总入口。更新时间以最后一次提交为准。

## P0009 企业级配置、流程编排、报表与用户体验（DOING）

2026-12-29，项目负责人授权从 2f46afa 在 p0009-enterprise 连续实施[七阶段](proposals/P0009.md)。[本机统一环境](../infra/local.md)已安装。DEV 与 TEST 互相隔离，未建 PROD，保留旧库。见[环境验证](evidence/p0009/environments.md)与[当前交接](handoffs/P0009.md)。阶段一[角色配置及实时授权验证](evidence/p0009/roles/README.md)已实施，阶段二[配置中心、三类模板和字典版本](evidence/p0009/configuration/README.md)首批落地，统一 DEV 已备份并升级 0078。已接入八类业务原因和本人使用记录（2ca0a0b），字典工作簿支持预览、提交和完整筛选导出（03a84ad）。0079 增加[伙伴分类与原单](product/P0009-partners.md)，带库升级保留旧单与审批。统一 DEV 已备份升级至 0079，已从伙伴引用版本 dabd51d 更新到含策略、质量及实施档案的构建 index-D2ppdtUK.js。TEST 已验证仓内路由、评分版本及业务引用（41cad1d），并验证质量规则按仓预览发布和实际转换版本。质量规则基线 ac2c820。工厂实施档案增加按仓发布、版本回查、条码兼容性检查，PDA 扫码精确匹配真实库位。3267e6e 已推送。第三阶段已开始，0080 新增[流程版本、实例与事件表](product/P0009-flows.md)，[图检查及迁移测试](evidence/p0009/flows/README.md)通过。第三阶段已在 0080 接通五个主题，原审批、敏感授权复核和收货后续沿用统一网关与原事务。统一 DEV 已备份升级到 0080，18800 提供 index-DqQxMuqW.js。第四阶段[业务事件](product/P0009-events.md)按主题接入追溯、实际来源、权限和整段导出，[专项验证与升级](evidence/p0009/events/README.md)已执行。DEV 备份后从 0080 升至 0081，18800 当前资源 index-CRo70m3L.js。第五阶段[受控报表设计](product/P0009-reports.md)增加目录、分组、下钻与文件导出，[专项验证](evidence/p0009/reports/README.md)已执行。0082 增加个人和共享模板、文件历史、按票值守与重验，TEST 完成在办升级核对，0083 接入对账文件、版本化规则、独立复核及差异导出。DEV 备份升级至 0083，体验站就绪。现有契约 222 项，动作 507 项，权限 75 项，模板 61 个。已扩展标准作业报表及目录，新增跨仓双端、生产交接与退回、原桶、越库、组拆套和盘点核对。第五阶段专项已验证，第六阶段已接入[个人方案确认、回读重验及中文业务分析](evidence/p0009/assistant/README.md)。实际模型与受控异常分开验证。第七阶段已进入[控制台与现场交互](evidence/p0009/experience/README.md)。进出库单据跨页核对、导出重读及 0077 在办上架升级已做专项验证。[三厂交班演练](evidence/p0009/operations.md)已完成，[DEV 体验仓](../infra/local.md#体验仓与日常使用)已启用，同版综合验证及最终交付尚未完成。下文均为历史状态。

## P0008 工程专项 CLOSED（技术验收 PASS）

2026-12-29 · ChatGPT 独立复核通过，批准关闭 P0008 工程专项。验收产品基线 `47e53da5bf1560ea63d14e981924e4069904ab83`，交付基线 `98a4bb5318db0a4c4d6beb54108eddfd8cbe975f`，数据库迁移 0077，216 项能力契约。

项目负责人产品验收尚未完成，V1.0 尚未正式发布。现场联调、设备与生产环境验证边界见[产品主地图](product/FactoryFlow-product-map.md)。原 0076 验收站不能作为 0077 验收环境。当前 STANDBY，等待 P0009 正式任务书。

### 关闭前的定点整改记录

2026-12-29 · 技术复审 REWORK。从 207a7e3 在 p0008-v1 完成 D0053 动态回执授权修复，迁移 0077，216 个契约。调度、期初、知识、模型说明与并发等待后的回执已定向复验。174 项通过，0076 原版七条命令升级及在办接续通过。产品 47e53da 完整 make ci 退出 0，后端 2706 项、契约 83 项通过。另有 3 项 Chromium 业务回归通过。见[整改证据](evidence/p0008/receipt-access.md)与[交接](handoffs/P0008.md)。

## 历史交付（P0008，0076）

2026-12-28 · p0008-v1 的 V1.0 候选已完成七阶段工程验证。产品代码 a5ad208c90cc47438bdcafce2648339a7589f6ab，之后仅登记证据与交接。迁移 0076、216 契约。等待 ChatGPT 独立技术验收及项目负责人产品验收，未正式发布，未合并 main。

- 从[产品主地图及 GAP 处置](product/FactoryFlow-product-map.md)、[安装](../infra/README.md)和[操作指南](help/P0008-operations.md)进入。[交接](handoffs/P0008.md)有本机验收站、复验顺序与限制。
- [完整回归](evidence/p0008/reliability.md)退出 0，契约 83、后端 2,690、前端 80、浏览器 96 个独立场景。456 个契约动作组合均有带身份的成功回执。三厂双入口及两次续班见[按库对账](evidence/p0008/plant-summary-a5ad208.csv)。
- 批准的受控场景未见仍未解决的 P0。真实工业终端、客户系统、商业模型和现场规模仍需外部验证。以下按时间保留中间记录，其中“下一步”和未完项以最新交接为准。

## 实施过程（P0008）

2026-12-28，产品级审查交付通过，项目负责人批准 [§13 连续工程任务](proposals/P0008.md)。从 6f5b974 在独立工作树 p0008-v1 接续，保留原验收分支、数据库与试用环境。按[产品主地图](product/FactoryFlow-product-map.md)及[交接](handoffs/P0008.md)推进。先处理策略副作用及权限治理，未发布。

D0034 读写分离已实施，0072 / 189 项。[专项证据](evidence/p0008/implementation.md)。旧调用不得重试写入只读接口。下一步统一初始化与岗位授权，继续核实跨入口权限、逐动作副作用和 Copilot 撤权。七阶段尚未整体交付。

D0035 首批已完成正式初始化统一、存量权限差异预览与并行切换、凭据变更和委托失效，同上证据。后续继续敏感授权复核接口、界面及角色矩阵。

D0035 第二批已接入敏感授权复核、独立账号 Web 操作及业务待办隔离。身份与审批等 59 项、报表等 28 项、Chromium 7 项通过，详见同上证据。下一步逐岗核对动作、账号、模型与全入口。

D0035 岗位与 Copilot 核查已接入[矩阵](product/P0008-permissions.md)，39 模板、61 权限、189 契约、425 顶层动作分支。修复只有库存查询回执也能误报建仓完成。账号与治理 70 项、模型资格与回执 25 项、本地 0.8B 真实建仓 3 项通过，9B 正例超时未证。[证据](evidence/p0008/implementation.md)。接续逐动作实际副作用与岗位入口，继而按 §13 继续标准业务及后续阶段。全量结果另记。

D0036 基础越库已接入 [0073 设计](product/P0008-crossdock.md)。实收分流、预占、上架、包装发运、部分发运、退拣与取消已做定向验证，升级对账见同上证据。当前 192 契约。0072 cb78d09 的 make ci 退出 0，2474 后端、83 契约通过，探针覆盖 324/414 独立顶层动作，详见证据 effects-cb78d09.csv，零记录动作待补核。后续按主地图继续。

D0037 组拆套已接入，0073 / 194 契约。采购实收、独立审批、成套、缺损拆回、原样撤销、并发与失败回滚等 9 项，浏览器 2 项。详见同上证据。3f74bb9 扩大回归 692 项通过。

D0038 基础增值作业已接入，0074 / 198 契约、43 岗位模板。计划与现场作业分开，贴标和检查不记库存，换装和简单组合逐行同位核实。扩大回归 161 项，长标签与撤权等专项 10 项，触屏浏览器 5 项。0073 旧批准升级后继续实作，九表逐行相等。详见同上证据。

D0039 仓储路由、工位距离、ABC 阈值和资源授权已接入。0074，198 契约，442 个顶层分支。三处跨仓反例已修，138 项定向回归通过。见同上证据。下一步继续 §13 六 6.4 波次接续、取消与任务归属，补查动作副作用与授权。期初切换、模型管理与知识、调度、三厂及发布验证尚未完成。

D0040 波次派工归属、取消后原单接续和岗位权限已接入。0074 / 199 契约 / 443 个顶层分支，142 项定向、74 项前端、2 项浏览器通过，见同上证据。继续核实补货派工与实物过账职责、盘点策略和模板。全阶段尚未交付。

D0041 补货派工与过账分权、能力目录跨页已接入。0074 / 201 契约 / 446 个顶层分支，76 项专项与 666 项契约、岗位等回归通过，76 项前端和 2 项浏览器通过。继续处理初始化向导岗位与可用设施就绪误判及历史物理配置测试夹具。

D0042 新仓就绪按货主、仓库和真实岗位核验，模板选区、锁内复核及审计主体已修正。0074 / 201 契约。89 项后端、76 项前端及 5 项浏览器通过，见 docs/evidence/p0008/implementation.md。继续正式期初建账、存量承接与切换，未完成全动作副作用核验及综合验证。

D0043 老厂建账与未结接续已接入初始化向导、审批、预占、冻结、库存历史和外部时点对账。0074 / 204 契约 / 449 顶层动作，44 模板、63 权限。详见 docs/product/P0008-opening.md 和 docs/evidence/p0008/implementation.md。94efa0a 修复 0064 夹具，新旧版业务证据区分保存。afaf4f9 完整 CI 已知该项失败，待收集全量及副作用结果。继续 §13 第八节模型与知识治理，实施和部署、后台、三厂连续运营及发布总验仍未完成。

D0044 模型发布、诊断、启停与按任务授权已接入系统管理和助手。0075 / 208 契约、453 顶层动作，47 模板、66 权限。见 docs/product/P0008-models.md 和 docs/evidence/p0008/implementation.md。独立库旧版在办升级、92 项回归、真实 Ollama 4 项、浏览器 1+4 项通过，商业服务未联调。继续 §13 第八节产品知识和岗位交互。afaf4f9 历史 CI 仍在收集，不能替代候选版复验。

D0045 公开产品知识、权限过滤、独立发布与本地中文查阅已接入，0075 / 211 契约、456 顶层动作，48 模板、67 权限。见 docs/product/P0008-knowledge.md 和 docs/evidence/p0008/implementation.md。afaf4f9 历史 CI 已收集，唯一失败为后续已修正的 0064 夹具。继续 §13 八的提案前业务核实、确认参数和异常续办，再进入运营调度与三厂验收。

D0046 助手新建前与确认后按授权核实编号，业务确认与技术详情分开。D0047 审批撤销与工作台可见性按业务责任收紧。0075 / 211 契约不变。专项 28+24、真实 Ollama 4、Web 79、浏览器 4 和 6 通过。df5ad8d 归档完整 CI 在运行，已见的两处失败定向复验通过，仍要收集最终失败集。详见 docs/evidence/p0008/implementation.md。继续 §13 九的持久调度、受控派工与故障接续。

D0048 值守排程、补货建议与受控派工、接班以及中断后会话恢复已工程验证，待复审。0076 / 215 契约、466 顶层动作，50 模板、70 权限。0075 升级前后 9 表相同，专项 63 与 23、Web 79、Chromium 3 通过。见 docs/evidence/p0008/implementation.md。继续 §13 九预警与消息积压、ABC 与事件盘点，随后三工厂和生产验证。归档全量 CI 仍在跑。

D0049 预警及四类消息主题接入按期巡检。0076，215 契约、52 模板。78 项定向回归、Web 79 项与 Chromium 3 项通过，详见 docs/evidence/p0008/implementation.md。继续 ABC 周期及短拣触发建议、主管开盘接续。

D0050 盘点值守周期、短拣触发及整位确认已工程验证，待独立复审。0076 / 216 契约、467 顶层动作、54 模板、70 权限。111 项定向回归、Web 79、Chromium 3 通过。详见 docs/evidence/p0008/implementation.md。转 §13 第十节的三类模拟工厂（每类内部及外部各一套），随后 §13 十一候选发布验证。df5ad8d 归档 CI 尚待收集，不能代替现版全量。

D0051 双班真实委托建单与备料缺陷已修复，生产及入口定向 73 过。流程厂从正式期初到第三班原桶余 184 kg，恢复 131 表一致，详见 docs/evidence/p0008/factories.md。df5ad8d 的 CI 为 2627 过 4 失败，旧证据与定向修正分列在 implementation.md。325dc0c 的 CI 独立运行中，最终版须重验。接续真实模型核数、A5/A6 与离散厂、综合厂，随后生产负载与发布验证。P0008 DOING。

交班核数 离散厂期初、双源权威、齐套、备份、两种生产责任、退料及分批包装发运接续已实测。两厂内部与外部本地模型原始回执核数通过，21 项定向通过。详见 factories.md，仍有交叉异常、综合厂及生产验证。下一步综合厂和各厂剩余场景。

综合仓 两入口均完成正式期初、双货主、补货竞争、按区脱托、波次分发、恢复到新库、跨仓返源、双向退货、核损、复盘和预警复查。甲 83 乙 30，三厂分段见 docs/evidence/p0008/factories.md。负载判据见同目录 reliability.md，事前冻结。尚需其余交叉异常、同版复跑、生产负载、清洁部署及最终全量验证。

可靠性 双实例三类竞争各 10 轮、52,000 正余额混合负载、跨实例恢复接续与 71602b8 带数据直升 0076 通过。详见 docs/evidence/p0008/reliability.md。全量回归发现审批收件箱用例遗留全局审批人，单跑开仓 8 过，顺序复现 1 过 1 败。夹具结束停用自建账号后联合 9 过。继续真实值守、部署、逐动作及全版验证。

部署 [隔离镜像与岗位交接](../infra/README.md)已在新卷安装至 0076、停备启与三人登录核对，修正转义连接、无范围人员登录和整页重载丢仓。Handoff 中安装入口从仓库根查看 infra/README.md。详见 docs/evidence/p0008/reliability.md。修正版 Chromium 6 过，全套、动作与长跑继续，非最终验收。

值守 双应用、双值守进程实跑 30 分 54 秒，31 次扫描，错班补跑、撤权接管与新装站 10 人分岗建账对账见 docs/evidence/p0008/reliability.md。325dc0c 全量曾有 1 个失败，已修夹具，410eef8 全量正在重验。继续补动作观测、三厂及最终站。

动作 补验设计器、在途诊断、差异复核、退出与实物操作，13 过。报表和新仓向导 Chromium 分别 2 和 3 过。扩展流程厂发现嵌套后箱位失实、换装后状态仍空，按 A5–A6 整改。原版本全量结果将单独核算。

D0052 流程厂扩展发现并修正嵌套位置丢失和换装空载状态错误。0076，216 契约不变。见 docs/evidence/p0008/factories.md。下一步全部以修正后的产品重验，含六套连续运营、动作、CLI、浏览器、全量 CI 和独立站。

跨入口复验 8d4c0bf 见 docs/evidence/p0008/reliability.md。CLI、MCP、手持浏览器、敏感委托及独立审批通过，临时服务已退出。全量与三厂复验继续，未作发布裁决。

三厂双入口 8d4c0bf 完成六次连续运营、备份恢复与原单接续，真实模型查交班回执。见 docs/evidence/p0008/factories.md 和 plant-summary.csv。全库库存流水差异均零。继续核验容器岗位反馈、部署、完整 CI 及浏览器，未作发布裁决。

综合仓续班越库、组拆套、贴标已通过。D0052 岗位回归修正 Web 容器状态、货位及父码刷新，详见 docs/evidence/p0008/reliability.md。等待同版完整回归结果。

交接演练 0076 / 216。独立容器安装、分岗开仓、断库探活、凭据轮换、停站备份和重启已验。另有 18762 个人合成体验站，保持运行，勿对该站执行演练或重装。三厂两入口与综合仓续班共八份合成库已在本机私有封存。见 docs/help/P0008-operations.md 和 docs/evidence/p0008/reliability.md。完整副作用观测及浏览器总回归仍以最终记录为准。

候选核查 ec87d1f。主地图与实施指南已更新。9 个同名动作契约的 20 个输入分支分开核对，专项 44 + 3 过，见 docs/evidence/p0008/variants-ec87d1f.csv。须等同版后端全量、浏览器总回归与动作合并结果，再登记工程结论。

嵌套兼容 8d4c0bf 全量回归发现跨货主拒绝异常不兼容。恢复设备规则异常并保留网关明确冲突，另库 33 项通过；仍需同版全量、打包和联合复验。

同版复验 a5ad208 · 六次真实模型交接和两次综合仓续班均完成，恢复库按库存键差异 0。双进程争用 20 过，压力 1,200 次无异常，异实例恢复及接班 22 秒。0072 到 0076、Docker 装机和断库、16 岗位、CLI/MCP、前端 80 项通过。见 docs/evidence/p0008/factories.md、reliability.md。完整 make ci 批次 zci 和主浏览器批次 zall 尚在执行，等待取证后合并动作观察。

## 历史审查（P0008，PROPOSED）

2026-12-28，独立审查分支 p0008-product-gap，审查文档 ebbae81。以 p0006-pda-copilot
的 71602b8 为产品截面，0072、187 项不变。[唯一产品主地图](product/FactoryFlow-product-map.md)、
[对标](research/P0008-benchmark.md)、[逐项核查](evidence/p0008/interfaces.md)、
[实测与边界](evidence/p0008/README.md)、[三厂验收设计](evidence/p0008/factories.md)、
[待审方案](proposals/P0008.md)及[交接](handoffs/P0008.md)。

审查已交付。CLI 上架策略预览会写配置，未整改。期初与存量切换、关键动作岗位验证、持续值守和生产可靠性建议在发布前核清。
等待 ChatGPT 技术裁决及项目负责人审定，未授权 P0008 开发。P0007 保留既有验收边界。
P0006.4、P0006.5 本轮定点技术复审已通过，仍待产品验收。

## 产品基线（P0006.4、P0006.5，DOING）

2026-12-28 登记。本轮定点整改已通过 ChatGPT 技术复审，等待项目负责人产品验收。
技术验收基线 `dc0c4d6546965bf349210725062a380ddc92c30f`，分支 `p0006-pda-copilot`。
产品提交 6eaeb12fb41d040d9f73046480713533ba4dcea8。沿用 0072 和 187 项契约。

- [D0033](decisions.md) 与 [逐项资格](product/P0006-runtime-eligibility.md)。77 项授权查询、35 项数字提案、
  2 项独立审批、73 项保留岗位操作。共用网关。内部本人或外部委托人核对整份计划，逐步重验，原键查证。
- [现场和助手](product/P0006-terminal.md) 支持触屏扫码、岗位作业、受托计划审阅、有限摘要与原回执分段核对。
  内外各一条本机模型链，每条 7 份计划、29 份命令回执，现场独立收 10 发 4 余 6。审批和实物使用独立测试岗位。
- [复审证据](evidence/p0006.5/README.md) 记录本轮 make ci 后端 2408 和契约 83 通过，前端 74 项单测、
  构建、触摸 17 和桌面 13、CLI/MCP、双入口核对、不变量和全量对账通过。浏览器仅重跑相关场景。
- [启动与角色](help/P0006-terminal.md) · [现场交接](handoffs/P0006.4.md) · [助手交接](handoffs/P0006.5.md)。
  复审站使用本机 18365 和 ff-pda-rework，18366 与旧环境保留。未验证工业硬件、客户现场、第三方商业客户端或其他云端模型。
  模型验证使用本机 Ollama 和预设测试场景，人工确认、独立审批和现场举证仍由相应岗位负责。

### 以下为 4cedd6d 原交付记录

2026-12-27，负责人已授权现场端、助手、CLI 及外部代理。接续审查版 3cd4e97，
分支 p0006-pda-copilot，产品 63615b1b4d32a89d650f11d2a0edf214e9cebb6f。
工程验证完成，待 ChatGPT 独立技术复审及项目负责人产品验收。未合并 main。

- 0072，187 项契约，新增助手会话和可恢复任务。按账号、资格及当前授权收窄操作。
- 最终 make ci 后端 2398、契约 83，Web 74 单测、类型、ESLint、构建，Chromium 79 项通过。
  另验证本机模型、独立 MCP 客户端、CLI 连续业务、跨入口及升级对账。
  失败和复测、未验证条件见[证据](evidence/p0006.5/README.md)。
- 本机独立验收站 18366，见[启动、岗位和操作指南](help/P0006-terminal.md)。
  其他环境按[CLI 与代理说明](help/ffwms.md)安装，工业设备和特定商业客户端需另验。
- [现场交接](handoffs/P0006.4.md) · [助手与外部接入交接](handoffs/P0006.5.md) · [授权记录](proposals/P0006-terminal.md)。

## 历史阶段（P0007 全产品审查与整改已送审，待技术复审和产品验收）

项目负责人确认 511841c 技术验收通过，产品验收待办。本次在 p0007-astra-final 工程复审及整改。
0071、187 项。已验证大范围盘点、盲盘身份查找和初始化向导 Excel 导入，后续见[交接](handoffs/P0007.md)。
全系统[问题与复验](evidence/p0007/combined/README.md#全产品复审)、[对标矩阵](research/P0007-product-benchmark.md)和[187 项入口](evidence/p0007/combined/capability-paths.md)已登记。
2852c6c 修复守恒、预占、计量、送检与序列消歧、单据选择和物料货主过滤，未修改存量数据。
控制台补齐在库送检、单件追溯、选择器和基础配置翻页，修复未知结果重试。
2026-12-24 产品代码 026ba32，测试及证据 2b5a9ac。完整 make ci 退出 0，后端 2389、契约 83 通过。
前端类型、Lint、69 项单测和构建通过，Chromium 76 项逐项相符。原版 0071 备份恢复 126 表一致，
连续运营对账通过。独立空厂本机端口 18284。参见[各轮结果和限制](evidence/p0007/combined/README.md#本轮送审结果)。
p0007-codex 的验收结论仅适用于 511841c，本轮不替代最终技术复审或产品验收。
以下阶段结论按当时版本保留。

### 0071 送审时记录

分支 `p0007-codex`，从 9b89183 接续，产品 `9de9cc1800158090574a50a74bc52bb0bbaff55d`，
迁移 **0071**，能力契约 **187**。按 [D0029](decisions.md) 落实统一需求号和唯一主报，实测同一需求从两单占 4
改为一单占 2。不同需求保留两单。旧工单和流水不自动改写，多源实施须先核实归属。
完整 make ci 退出 0，后端 2360、契约 83 通过。前端类型、Lint、68 项单测和构建通过，
相关 Chromium 8 项、两类 0070 带数据升级及防误降级验证通过。
见[专项证据](evidence/p0007/integration/README.md)和[实施说明](help/capabilities/integration.md)。
验收空厂保持原版 0070。下列 0070 成果及历史验证保留，本次定点整改等待 ChatGPT 最终技术裁决。

### 0070 阶段工程交付记录

分支 `p0007-codex`，接续基线 `6ba7188`。产品 `3439a0b`，浏览器选仓步骤 `9a624e3`。
迁移 **0070**，能力契约 **187**。最终 make ci 退出 0，后端 2352、契约 83 通过。
前端类型、ESLint、68 项单测、构建通过。[Chromium 72 项](evidence/p0007/combined/browser-final.md)
逐名比对通过，三库只读对账无差异。详见[综合工程交付和 19 项场景索引](evidence/p0007/combined/README.md)、
[独立验收环境及操作](help/P0007-acceptance.md)和[接续记录](handoffs/P0007.md)。

- [逆向](evidence/p0007/reverse/README.md)从原发运退货，隔离检验及处置、退供审批和分步拣发、两种退料责任。
- [库内和生产](evidence/p0007/operations/README.md)覆盖跨仓部分到达、实返、预占保护、任务接管、
  标签、跨仓独立审批及分批找回。双班接续核对备料、补料、实耗、退料、成品和损耗。
- [经营情报](evidence/p0007/intelligence/README.md)包括收发存、模拟库龄、供需测算、物料档案、履约、
  载具流转、十八个指标主题、明细和导出。[岗位工作台与预警](evidence/p0007/alerts/README.md)经显式检查、
  责任分派、原业务处理和复查解除，区分齐套缺口与争用。
- [标准集成](evidence/p0007/integration/README.md)四类在线通道及 22 类离线适配契约。
  通用对端已实测，品牌连接器、现场设备与客户部署仍需外部资料和授权。
- Foundation、0061–0064、0065–0066 维持 CLOSED。0065–0066 产品 `9047231`，交付 `6ba7188`。
  P0006.4 及 P0006.5 继续冻结。P0007 保留 DOING，由 ChatGPT 独立技术验收，项目负责人产品验收。

以下为历史阶段记录。早期失败、待测项及数量只适用于各自版本，最终核验以本节及对应提交证据为准。

### 盘点关闭记录

分支 `p0007-codex`，迁移 head **0066**，能力契约 **151**。项目负责人授权 Codex 接续 Pi，
仅整改 0065 盘点。ChatGPT 负责技术审查与验收裁决，项目负责人负责重大业务决策与产品验收。
0061–0064 保持关闭。详见[交接](handoffs/P0007.md)、[设计](product/P0007-counting.md)与[实测](evidence/p0007/counting/README.md)。

- 存量计划按原始流水、范围、冻结及实盘处置链核对，无法证明的计划报告原因，禁止正常关闭。
- 按物料实盘及发现项不得越界。空位复盘保留历史且仅一轮有效。分派核对有效执行权限和全部数据范围，盲盘仅显示本人有效记录。
- 取消与正常关闭互斥，锁内复判，新处置拒绝，历史审批与过账保留。

本轮 `make ci` exit 0，后端 2115 通过、契约 83 通过。前端检查、54 项单测、构建、4 项盘点浏览器场景通过。
0064 原代码 7 张旧计划中 6 张恢复清单、1 张待核实，11 表逐行一致。0065 重复空位实盘升级后仅最后一轮有效。

### Pi 原交付记录（0065，验证结果仅对应原基线）

- **盘点与库存调整闭环（P0007 §5.12 / §12，D0024，迁移 `0065`）**：见 [盘点设计](product/P0007-counting.md) 与
  [盘点实测](evidence/p0007/counting/README.md)。
  1. 计划范围由服务端解析（全仓/库区/指定库位/指定物料）并保存应盘项目（含显式空库位核实项）；策略
     full/cycle/spot 只决定应盘库位，冻结仍为整库位保护；整体授权不裁剪。
  2. 分派/认领（`CAP-CNT-014/015`，真实在职且范围覆盖的账号，认领人恒为本人）；实盘、复核、审批的操作者取
     已验证登录主体，记录人/复核人/审批人两两分离；非零差异复核须写原因，零差异复核结清。
  3. 服务端盲盘：`CAP-CNT-012` 与 `CAP-CNT-002` 响应不含账面/差异/可推导信息；仅复核/管理视角
     （`CAP-CNT-008/013`）可见账面与差异。
  4. 复盘按项目替代有效结论（旧实盘/旧差异 superseded，旧已批准未过账调整 cancelled；已过账项目不可复盘）。
  5. 过账沿用统一 Posting Core（一行 `count_adjustment`，携带容器身份），拒绝绕开其他冻结/预占、容器不在
     盘点库位、计划已关闭或取消；发现未入账实物须为已登记完整身份，不推断可用库存、不改质量状态。
  6. 正常关闭要求应盘项目全部实盘且有效差异全部结清；取消须原因、保留全部证据与已过账事实、未过账调整转
     cancelled、只释放本计划冻结；`CAP-CNT-013` 提供进度、待复盘/待复核/待审批/待过账与按单位准确率。
  7. 控制台区分管理视角与盘点员盲盘工作台；`CAP-WEB-008` 增加 `zone` 候选项；修正盘点计划可见性谓词
     （整库位作用域 identities 为空导致的非全局账号不可见）。
- - **库存异常换装与 HU 拣货整改专项（0061–0064）：技术验收通过，专项关闭（CLOSED）。**
  验收基线 `ce007b2f50dfe129b2a33c95d2b6dbaa92f05fa3`（`p0007-codex`，迁移 head `0064`，契约 147，后端
  2081 passed / 0 failed）。范围：0061 同位换装、0062 容器关系原因长度、0063 脱托链精确拣货证明与撤装 /
  守卫、0064 存量脱托绑定历史证明回填。**已验收实现只读，不再修改。** P0007 整体仍 DOING。
- **脱托链整改（基线 `ac29791`，D0022）**
  1. **精确脱托证明**：迁移 `0063` 为 `staging_binding` 增加 `pick_command_id`（外键 `posting_command.id`，
     历史行为空）。`valid_binding`/`valid_slice`/退拣/取消/余量处置统一走 `_split_proven`：该命令恰两行守恒
     `pick` 流水 + **本分配**已过账拣货任务行（起始身份/容器/库位、到达暂存位、实过数量）；部分装箱拆行继承
     同一证明；其他单据或同一身份的旧流水不能充当证明。
  2. **装箱与撤装身份链**：撤装回到装入事件记录的来源身份——散件分配回分配身份，从容器脱托的暂存回脱托
     散件身份（不是原托身份）；原分配、预占组、暂存绑定、装箱事件与过账关联保留。未放宽 `valid_binding`、
     `valid_slice` 或统一资源校验。
  3. **新路径物理守卫**：嵌套容器不得作为拣货来源；封箱容器仍只允许发运出账；退拣回原容器前核对容器类型
     启用、堆叠可达（`BLOCKED_BY_ABOVE` 拒绝）、冻结范围（`StockHold` 与 `scope_gate`），保留封箱/混放/装载限制。
  4. **0062 → 0064 存量业务兼容性**：独立库用 0062 基线代码真实造出两单脱托暂存（同托同暂存身份，
     40 件与 30 件）；升到 0063 未回填时确认装箱/发运/退拣/取消全部被拒；迁移 `0064` 依原拣货任务行、
     分配、过账命令回填唯一可证明的 `pick_command_id`（两单各得自己的命令），17 张事实表摘要前后一致；
     升级后 A 单装箱 20→封箱→发运→退拣 20→终止余量 20 关单，B 单取消退回 30 件，不变量为空、托盘
     在手 80 / 预占 0。无法证明或候选不唯一的记录保持为空并逐条报告，业务继续拒绝（新增 6 项测试覆盖）。
  5. **测试纪律**：`backend/pyproject.toml` 设 `timeout_method = "thread"`（保留 `timeout = 120`，实测能终止
     卡死用例并返回非零退出码）；`AGENTS.md` §8.1 增测试自锁禁令与卡死保护，§8.2 新增 Bash 超时单位（秒）
     与执行纪律。
- **0062→0064 升级兼容性验证**：真实 0062 造数（两单脱托暂存）升 0063 后确认装箱/发运/退拣/取消全被拒；
  迁移 `0064` 回填唯一可证明的 `pick_command_id`（同托两单各得自己的命令），17 张事实表摘要前后一致；升级后
  A 单装箱→封箱→发运→退拣→终止余量关单、B 单取消退回，不变量为空；无法证明或不唯一保持为空并逐条报告。
  新增 `test_p0007_binding_proof_backfill` 6 通过，证据 `docs/evidence/p0007/hu-split/upgrade-0062-0063/`。
- **盘点闭环验证**：`test_p0007_counting_closure.py` 11 通过（10 类验收场景）；相关回归（既有盘点 7 个测试文件 +
  查询/授权/矩阵/迁移）全部通过；`make web-check`（Vitest 54）与 `web-build` 通过；浏览器新增 `p0007-counting`
  1 通过、既有盘点 `console.spec` H/H2 2 通过（真实角色账号、盲盘、独立审批、过账、准确率、关单）。
- **全量 `make ci`（盘点闭环交付）**：**2104 passed / 0 failed**（30:50，exit 0）、契约 **151**、docs-check C1–C27、
  capabilities、lint、contract 通过。
- **验证（上一轮 0064 交付，历史）**：全量 `make ci` **2081 passed / 0 failed**（28:02，exit 0）、契约 83、
  `docs-check` C1–C27、`capabilities`、`lint` 通过；新增 `test_p0007_depallet_pack_chain` 8 通过；相关领域回归
  35 + 19 + 45 + 478 通过；`make web-check` Vitest **54** 与 `web-build` 通过；浏览器新增 `p0007-depallet`
  1 通过（脱托→装箱→封箱→发运），关联回归 `p0007-putback` + `p0007-incidents`（2）+ `console-outbound` 4 通过。
  证据 [脱托链](evidence/p0007/hu-split/README.md)。
- **未验证**：多实例（多进程）并发压测（Foundation 既有非阻断项）；退拣并发交错沿用既有并发用例，未另加；
  浏览器只覆盖单托部分拣货脱托→装箱→封箱→发运（部分装箱拆行由服务端用例覆盖）。
- 已验证路径涵盖部分单据审批、原单装箱与履约、到货收货上架、效期与抽检、补货、批次去向、生产物流
  及[库存异常与保护](evidence/p0007/incidents/README.md)。实际差距见
  [能力矩阵 §7](research/P0007-product-benchmark.md)。[接管全量验证](evidence/p0007/baseline/README.md)
  仅适用于当时基线。综合工程验收、最终升级对账和全量回归未完成。P0006.3 待产品验收，PDA 与
  Copilot Runtime 冻结。

### Foundation 验收与原 Pi 授权记录（历史，最终结论以 Handoff §12 为准）

- **P0007 基础配置与实施体系（第一批）：技术验收通过，专项关闭（CLOSED）。**
  技术负责人最终验收通过，验收基线 `8acd33afca323f619419fed24b3a807f4395e83f`（`p0006.3` 分支，
  未合并 `main`）。验收范围：`docs/product/P0007-foundation-implementation.md` 与
  `docs/product/P0007-foundation-rules.md` 定义的统一配置保护、身份与数据范围闭环、配置实施体验
  （向导岗位授权、检查含岗位项、角色停用影响预览、伙伴货主服务端选择）与五项专项验收
  （2400 库位主数据、端到端链路、两岗位协作、0043→0044 升级对账、确定性交错）。
  专项关闭后 **不再修改 Foundation 功能代码**；进入只读状态。
  保留两项**非阻断**事项（不影响关闭结论，见 Handoff §12）：多实例（多进程）并发压测未做；
  角色停用确认的浏览器自动断言未做（后端有专项测试，弹窗为人工验证）。
  证据与未完成项明细见 `docs/handoffs/P0007-foundation.md` §10–§12 与
  `docs/evidence/p0007/foundation/`。

  第四轮：跨页选择改为按数据库主键由服务端回读（`CAP-CFG-003 by_ids`，重新执行原作用域，
  不可读项列入 `missing`；物料按 `sku` 身份、回读按主键）；主数据页允许只读账号浏览与导出；
  受限范围导出用真实受限账号证明（同前缀两仓库，管理员 24 行含两仓、受限账号 12 行仅本仓）；
  交错测试改为以 `pg_locks` 的等待者 + 持有者 PID 为判据（配置先提交 / 入库先提交 / 配置锁），
  超时仅作挂起保护，生产锁协议未改。后端 1794 passed / 0 failed，`make ci` exit 0，
  浏览器 P0007 验收 3 + 基础与控制台 17，P0006.1/P0006.2 各 10。仍**未做**：多实例压测、
  角色停用确认的浏览器自动断言（Handoff §11.6）。
  第三轮：`config_guard` 五类实体写入完整分派并逐字段回读（拒绝"成功但未写入"）；
  `CAP-RES-008` 三个尺寸进入预览/摘要/锁内复核且删除第二写入者；`CAP-CFG-004` 返回真实
  `expected_version` 并与摘要一致。向导新增岗位授权步骤，检查含岗位/权限项；角色停用提供影响
  预览与确认（保留最后管理员保护）；伙伴货主改为服务端作用域选择。专项验收补齐 2400 库位主数据
  （分页/搜索/跨页选择/服务端回读/授权范围导出）、空库到库存可查的端到端链路（两岗位协作，
  收货员 + 仓管员）、0043→0044/head 升级对账（业务事实指纹一致）、配置变更 vs 首次入库的确定性
  交错。后端 1789 passed / 0 failed，契约 83，浏览器 P0007 验收 2 + 基础 2 + 控制台 15，
  P0006.1/P0006.2 各 10。仍**未做**：多实例压测、角色停用预览的浏览器自动断言（Handoff §10.6）。
  第二轮收口：共享配置锁 `acquire_config_lock` + 全部现存仓库按 id 加锁 + 建仓同锁；product/hu_type/
  location_type 受保护变更要求全局授权；迁移 `0045` 为五类配置对象增加真实 `version` 并绑定进摘要；
  分类违反固定库位限制改为阻断；活动任务覆盖来源/实际目的/建议目的；`CAP-MD-012/013`、`CAP-RES-008`、
  `CAP-HU-008`、导入与 Designer 统一评估；导入按数据库实际 owner 授权、共享数据集需 `config.manage`+全局、
  整批锁内重校验；主体禁用/角色授予撤销纳入管理锁与最后管理员检查；伙伴 `owner_count` 只计可见关联；
  CFG-003 的 site/owner/carrier/无主物料按 rules §3 收紧；预览拒绝暴露他货主占用。
  新增并发/交错测试 8 项（A/B/C/D/E + 预览后事实变化、导入后目标变化、建仓与配置锁）。
  **未完成**（Handoff §9.4）：向导岗位授权步骤、角色停用影响预览、2400 库位主数据 E2E、单条端到端串联、
  两种岗位浏览器协作、0043→0044 专项对账报告。
  独立审查五项已修复：①物理与行为配置写入统一经 `config_guard`（摘要+锁+锁内刷新重算+重新授权，
  `CAP-MD-012/013`、`CAP-RES-008`、导入与 Designer 不能绕过）；②库区影响覆盖任务两端；③初始化检查
  受货主范围约束、空 scope 拒绝；④角色替换/停用/最后管理员在 `pg_advisory_xact_lock` + 行锁下串行，
  真实 PostgreSQL 多会话测试 A/B/C 通过；⑤伙伴拒绝对不泄露其他货主 id 或数量。
  新增测试 `test_p0007_review_guards.py`（12）、`test_p0007_review_concurrency.py`（3）；后端全量、
  契约 83、前端 26、浏览器 P0007 2 + 既有控制台 15 + P0006.1 10 + Designer 10 + 痕迹 1 全部通过。
  整改细节与剩余偏差见 `docs/handoffs/P0007-foundation.md` §8。
  本次交付：统一定义目录（`CAP-CFG-001/002`）、主数据分页查询（`CAP-CFG-003`）、配置影响预览
  （`CAP-CFG-004`）、初始化模板与上线检查（`CAP-CFG-005/006`）、业务伙伴（`CAP-CFG-007`）、
  批量导入（`CAP-CFG-008/009`）；权限目录与 13 个岗位模板；角色替换式编辑/停用/最后管理员保护；
  独立审批人待办可见性；库区与库位按稳定身份读写并在 SQL 内过滤作用域；库位类型单一权威校验；
  主数据页面服务端分页；基础配置三个新工作台（标准定义、业务伙伴、初始化向导）；
  实施工具 `tools/wms-ops/system_init.py`、`upgrade_check.py`。
  迁移 **`0044`**；契约 **111**（102 + 9，独立计数，Core 75 不变）。
  验证：后端全量通过（含新增 22 项专项）、契约 83、前端 26 + build、
  浏览器 P0007 2 场景 + 既有控制台 14 / P0006.1 10 / Designer 10 / 界面痕迹 1。
  证据 `docs/evidence/p0007/foundation/`；交接 `docs/handoffs/P0007-foundation.md`（含偏差与未完成项）。
  **未合并 `main`；未迁移、未改动 `factoryflow_trial`。**
- **P0007 产品成熟度建设与标准化集成体系：基础配置与实施体系 APPROVED（已执行）；其他专项未获实施授权。**
  2026-12-12 项目负责人批准基础配置专项及逐领域研究、设计、实施、验收的推进方式。
  总体纲领：`docs/proposals/P0007.md`；本次批准仅覆盖 `docs/product/P0007-foundation-implementation.md`，不自动批准其他批次。
  专项设计：`docs/product/P0007-foundation-design.md`、`docs/product/P0007-foundation-rules.md`；研究记录：`docs/research/P0007-product-benchmark.md`。
  批准记录提交：`4678eca65242056be00401b0236124997f1a0494`；实施尚未验证或交付。
  Pi 收到正式任务后在 `p0006.3` 分支执行，试用库保持原状，不合并 main，不启动 PDA/Copilot 或其他 P0007 专项。协作边界见 AGENTS.md §2.6。
- **P0006.3 Web 完整仓储业务工作台：等待项目负责人完成产品试用及验收（未合并 `main`）。**
  已交付并可试用：`http://127.0.0.1:8090/app`（独立试用库 `factoryflow_trial`，账号与操作见
  `docs/help/trial-guide.md`）。已登记未完成/待核实项见 `docs/proposals/P0007.md` §13.3 与
  `docs/proposals/P0006.3.md` §5/§9.4；**不因 P0007 归档而视为验收通过**。
- **P0006.4（PDA 现场作业）与 P0006.5（AI Copilot 运行时）：继续冻结**，未启动。

### 已归档阶段（历史事实，未因本轮变更）

- **P0006.1 Web 产品基础及共享交互架构：CLOSED / PASS**（批准 SHA `388968f`，已 fast-forward 合并 `main`；
  基线 `7743a39`）。
  交付可运行 Web 管理端：真实身份/会话/作用域、运营工作台（`CAP-RPT-001`）、主数据**完整生命周期**、
  系统管理（主体/角色/权限/授权/凭证/会话/委托）、真实审批闭环（分页与可见性正确）、
  **统一写提交生命周期**（稳定 `command_ref`、未知结果保留并先行查询、按主体隔离）、Copilot 交互架构前置。
  前端 React 18 + TypeScript + Vite + Ant Design 5（D0015）；生产为静态资源 + FastAPI。
  验证：tsc / eslint / Vitest **23** / 生产构建 / Playwright **10 场景 A–J**（真实后端 + PostgreSQL）。
  **验收整改（本轮）**：主数据新建+编辑+启停按实体真实契约（不再统一发 `disable/entity/code`）；
  工作台指标按主体授权 + 选定仓库/货主 + 真实归属统一过滤，任务经 `TaskLine → InventoryIdentity` 归属，
  冻结量按计量单位分组、身份数用 `distinct identity_id`、越权参数改为拒绝而非清零；
  审批列表改为**先过滤后分页**（`total` = 真实可见数，过期状态在列表/详情/执行一致）；
  新增 `GET /v1/admin/roles`；前端写提交统一走 `useSubmission().write()`，未知结果**不得**显示成功。
  **最终收口（本轮）**：工作台把**授权谓词**与**页面筛选**分离，任务按 `authorize_task` 全资源授权
  （多货主任务不会被单货主账号获得）、跨仓在途要求两端授权、冻结量取当前剩余（10 冻 4 释放 = 6）、
  非全局空授权 fail-closed；命令生命周期只读不登记、按主体隔离、逐字匹配、五态区分、结算后清理并刷新；
  恢复 `CAP-MD-010` 单位换算列表/详情/创建。增量验证：后端专项 **14** + 直接相关回归 **71 passed**、
  前端 **23 passed**、E2E **10 passed**（`1fe55b2` 的 1523 backend + 83 contract 全量记录保留）。
  **结案前定点修复**：任务过滤恢复 `OPEN_TASK_STATES`（已完成/已取消任务不计入活动指标）；
  非全局主体**任一**授权维度为空即 fail-closed；`_task_authority` 补齐 `authorize_hu` 语义（HU 货主/
  仓库/与行一致性，只收窄）；`useSubmission.run` 命中已有 pendingRef 时**先查询再决定是否重发**。
  增量验证：后端专项 **17 passed**、直接相关回归 **90 passed**、前端 **25 passed**、E2E **10 passed**。
- **P0006.2 Warehouse Designer：CLOSED / PASS**（批准 SHA `09013dc`，已 fast-forward 合并 `main`；
  基线 `8dc1327`）。
  交付可运行的仓库建模工作台：结构树 + react-konva 二维画布 + 属性面板；参数化批量建模
  （10 巷道 × 20 货架 × 4 层 × 3 位 = **2400 真实库位**）；地堆/双层堆叠（真实
  `StorageStack`/`StackPosition`）；Excel 模板/导出/导入预览与原子应用；DXF 底图解析与比例校准；
  运营占用视图（未知容量显示未知）；Code 128 库位标签（zxing 解码验证）。
  新增 Designer 契约 **9 项**（`CAP-DSN-001..009`，独立分母）、迁移 **`0043`**（仅设计元数据表）。
  **整改后补齐全仓分页/搜索/定位、画布绘制与多选拖动、批量编辑与区域复制、草稿撤销/重做、
  Excel 整本上传与批次摘要绑定、CAD 校准与区域描绘闭环、shapely 空间校验、应用摘要绑定与
  仓库锁、资源占用保护与配置撤回、契约读写拆分（004 只读 / 009 写入）、占用剩余冻结与
  页面/全范围分离、标签按选择批量。**
  **最终定点验收整改**：应用强制绑定预览摘要（缺失拒绝、锁内重算并写 fresh plan、已有库位不复用）；
  Excel 摘要绑定完整计划（仓库+数据+新增+更新前事实），两个入口共用同一实现；草稿应用校验存在/仓库/
  作用域/状态/内容摘要，失败整体回滚；占用区分本页可见/范围聚合/物理可知（受限主体明确未知）、
  冻结按授权切片聚合、堆叠占用不可见即未知；Excel 坐标经 `space_service` 真实应用并回读校验，
  xlsx 增加解压规模上限。
  **结案前占用口径修复**：货主筛选作用于库存/冻结/预占/HU/质量全部明细；可见事实与物理事实分开
  返回，任何货主筛选都使物理口径未知；`stack_layers_occupied` 与 `capacity_usage_pct` 在物理不可知时
  对每行统一 `null`，授权范围内数值以 `visible_*` 独立字段给出，杜绝通过差异推断他人占用。
  **正式结案（本轮）**：独立复审 PASS，fast-forward 合并至 `main`（`8dc1327` → `09013dc`）。
  验证证据按批次分别对应，不混为最终提交的全量 CI（见 §P0006.2 验证证据索引）。
- **P0006.3 Web 完整仓储业务工作台：USER ACCEPTANCE PENDING**（分支 `p0006.3`，基线 `201427d`；
  等待项目负责人完成产品试用及验收，未合并 `main`；工程交付事实见下）。
  交付可日常操作的十个工作台：入库/上架、库存/HU/保护/对账、出库/分配/预占/拣货/发运、
  库内移库/补货/跨仓调拨、盘点、逆向物流、任务中心、策略与优化、报表与追溯。
  **新增控制台契约 17 项**（`CAP-WEB-001..017`，独立分母）：9 项只读查询面（SQL 内按作用域过滤后
  再分页/计数/聚合，数量按单位分组，可分配量取引擎结果）+ 8 项补齐被阻断的写入入口
  （发运单创建、收货关闭、出库关闭、入库下发、拣货任务创建、移库/调拨单创建、HU 生命周期、
  月台/暂存库位）。复核中修复 4 项既有缺陷（拣货目的地规则误用上架规则、任务未完成状态名自造、
  HU 生命周期缺字段 500、前端错误原因不可见）。
  **A–M 全部 15 个浏览器场景 PASS**（A/B/C/D/E/F/G/H/H2/I/J/K/L/M + 权限幂等合成 M）：
  每个场景以「界面操作 → 能力契约 → 数据库事实」为链条，不复用 API 代替 Web 操作。
  验证：后端全量 **1758 passed**、契约 **83 passed**、浏览器 E2E **15 passed**、
  P0006.1/P0006.2 回归各自干净库 **10 / 11 passed**、前端 tsc/eslint/build、
  `make capabilities`（**102** 契约）与 `docs-check` PASS。
  **据实登记的边界**：装箱/封箱与预占归属存在真实规则冲突（Proposal §9.4，待业务决策）；
  客户退货收货路径页面与契约齐备但缺浏览器证据（需真实已发运的发运单）；
  盘点任务与人员安排、波次/优化完整配置编辑器未交付（§5）。
  **试用停顿点**：负责人已决定暂停功能建设进入亲自试用，未获批准前不启动 P0006.4/P0006.5、不合并 `main`。
  **试用环境（本轮已就绪）**：独立库 `factoryflow_trial`（迁移 `0043`，重启保留，与开发/E2E/测试库隔离）、
  数据库身份认证、两账号（`admin` 管理员 / `approver` 独立审批人）、示例仓库 `TR-HZ-01` 全部经真实业务服务建立
  （入库 120+60、发运 12、容器、盘点计划）；服务 `http://127.0.0.1:8090/app`。
  自检：`/health` 200、15 个页面路由 200、两账号登录与 `/v1/auth/me` 均 200、示例库存可读。
  操作说明 `docs/help/trial-guide.md`；工具 `tools/wms-ops/trial.sh` + `trial_seed.py`。
  **界面痕迹清理（试用整改）**：侧边栏阶段标签、页脚阶段文字、Copilot 占位页、`CAP-*` 页面文案、
  自证式测试说明、「服务端/命令引用/trace」等技术措辞、任务与状态枚举英文字面量全部清理；
  业务单号、错误码、日志与内部工程文档保留。审查记录 `docs/evidence/p0006.3/UI-TRACE-CLEANUP.md`，
  自动化审查 `web/e2e/ui-cleanliness.spec.ts`（17 页面 + 登录页，PASS）。
- **Standard WMS Core（P0005.5）仍为 CLOSED / PASS**：75/75 标准能力。
- **可信能力契约 = 102**；`ADMITTED_CAPABILITIES = 102`（76 + Designer 9 + 控制台 17，均独立分母）。
- **Designer 产品契约 = 9 项**（`CAP-DSN-001..009`）、**控制台产品契约 = 17 项**
  （`CAP-WEB-001..017`），均独立分母，不并入 Core 75 项。
- **Alembic head = `0043`**（`0043_designer_metadata.py`，仅设计元数据表）。
- **P0006.4–P0006.5 未启动**：PDA 现场作业、Copilot 运行时；P0006.3 后进入负责人亲自试用阶段，
  在明确批准前不启动后续功能包。

### P0006.2 验证证据索引（按批次对应）

| 证据 | 结果 | 对应提交 |
|---|---|---|
| 全量 `make ci`（backend / contract） | 1597 passed / 83 passed | `d633b0b` |
| 直接相关后端回归 | 98 passed | `1c9c799` |
| 权限与事务回归 | 135 passed | `1c9c799` |
| Designer 最终专项 | 60 passed | `83319ff` |
| HTTP 契约最终专项 | 6 passed | `83319ff` |
| Designer 浏览器 E2E（A–J） | 10 passed | `83319ff` |
| P0006.1 浏览器回归 | 10 passed | `1c9c799` |
| 前端 Vitest | 25 passed | `83319ff` |
| tsc / ESLint / 生产构建 / docs-check / Capability 一致性 | PASS | `09013dc` |

- **RP-01 可信身份、业务范围与授权基础：CLOSED / REVIEWED / PASS**（45/45 契约正式准入）。
  它完成的是**可信执行基础**，不是产品完成。
- **P0005.1 标准产品后端基础：REVIEWED / PASS / CLOSED**（独立复审通过，已 fast-forward 合并至 main）。已完成并验证：生产身份
  （Argon2id / 会话 / 锁定 / 委托交集）、角色权限与数据范围、持久化审批（生命周期 + 事务内核销）、
  统一能力 API（调用/发现/契约/幂等/错误映射）、管理 REST（主体/角色/范围/会话/委托/凭证）、审批 REST、命令结果查询、
  迁移 `0018`+`0019`、迁移升级验证（`0017`→head 库存零变化）、标准 API 文档 `docs/api/p0005.1-api.md`；
  45 项契约覆盖 136 项参数化证据，**17/45 有真实 HTTP 业务证据**。**45/45 项能力已有真实 HTTP 业务证据**（每域一个专项文件，覆盖集合由测试派生并与注册表校验）。
  **已完成**：HTTP 级并发与事务安全、真实 uvicorn 重启恢复、能力/审批/登录审计、请求体与分页边界、
  OpenAPI 快照、迁移升级验证。完成定义逐项表见 `docs/acceptance/p0005.1-completion.md`（9 PASS / 1 PARTIAL）。
  **独立验收整改已完成**：审批授权闭环（服务端解析主体 + `approval.decide` 权限 + 执行主体绑定）、
  命令绑权与重放再授权、自助改密/管理员初始化/并发锁定、审计真实 actor、真实撤销竞争与写并发、
  确定性故障注入、OpenAPI 快照扩展（迁移 `0020`）。**第二次复审整改完成**：审批范围改为**集合**并由服务端解析真实对象（迁移 `0021`）、payload 契约校验、
职责分离含委托、生产路径拒绝未绑定凭证、命令授权快照（集合+委托+权限，缺失即拒绝）、`claim_command`
占位窗口关闭。**第三次复审整改完成**：`claim_command` 竞争窗口关闭（含 IntegrityError→重放）、委托责任链持久化
（`requester_delegator`/`requester_delegation_id`/`delegation_id`，迁移 `0022`）、`consume()` 校验执行主体与
有效期、查询/拒绝/撤销集合授权、`subject_facts` 支持重解析、重启测试改用高风险写、执行竞争与同 `command_ref`
并发写、OpenAPI 完整 schema 快照。**最终定点收口完成**：管理员不再绕过数据范围、重启重放断言严格化（CAP-RET-004 + 200 +
`replayed` + 结果一致）、claim 竞争用 monkeypatch 确定性进入 `already=True`、OpenAPI 快照双向集合比较。
**状态：REVIEWED / PASS / CLOSED**（合并提交 `d6b2880`；迁移 head `0022`）。
- **P0005.2 主数据、HU、载具及包装：REVIEWED / PASS / CLOSED**（已 `ff-only` 合并 main；
  迁移 head `0030`；契约 53）。交付内容：
  1. **检查点 1–2**：迁移 `0023`（HUType 主数据 + `handling_unit.hu_type_code` + `carrier.model/carrier_status`，
     旧值显式映射，`UNVERIFIED` 最严策略）、混装策略（单身份/单物料/混装，跨货主一律拒绝）、
     `CAP-HU-008`/`CAP-HU-009` 契约与 HTTP 证据、嵌套规则单一来源。
  2. **检查点 3**：迁移 `0024` 主数据生命周期、包装规格与精确换算（`CAP-MD-009`）、UoM 换算（`CAP-MD-010`）、
     批次/序列号（`CAP-MD-011`）；库存过账始终使用基本单位。
  3. **检查点 4–5**：迁移 `0025` 包装单元生命周期（装箱/封箱/重开/拆箱/换装/发运关联/取消/追溯）、
     迁移 `0026` 仓库/库位类型生命周期、`CAP-MD-012`/`CAP-MD-013` 主数据维护、
     载具发运释放、非标载具（IBC/桶）端到端、并发与失败回滚专项。
  4. **独立验收整改（三轮）**：HU 类型业务接入与 `can_hold` 语义、混装按身份语义比较、载具范围与
     生命周期统一、发运与包装一致性、封箱约束补漏、停用类型装载限制、整箱发运强制校验、
     换装任务（`WarehouseTask` kind=`repack`，迁移 `0029`/`0030`）、箱级追溯返回实际发运事实、
     载具 `departed`/`recover` 分离。
  **验证**：批准 SHA `4cd8374` 的全量 `make ci` = backend **1288 passed**、contract **83 passed**、
  lint、docs-check C1–C26、capabilities、OpenAPI 快照一致。
  **业务完成度**：75 项标准业务能力 = **53 IMPLEMENTED / 14 PARTIAL / 8 DESIGNED = 70.7%**（分母未变）。
  最终 Handoff：`docs/handoffs/P0005.2-final.md`。
- **P0005.3 仓储资源及物理存储：REVIEWED / PASS / CLOSED**（APPROVED_SHA `10121fc`，已 `ff-only` 合并 main）。
  已完成：迁移 `0031`（巷道/货架/层位/工作站/限制/尺寸重量容积/存储模式）、`0032`（`removal` 任务）、`0033`（类别/承载/位置唯一）、`0034`（历史容量单位）、`0035`（载具限制/实测摘要）、
  `resource_service`（物理判定与合法候选）、`stack_service`（堆叠占用/可达性/重排任务）、
  契约 `CAP-RES-008`~`CAP-RES-011`（契约 53 → 57）、上架确认/推荐/整托移库接入物理校验。
  专项测试 `test_p00053_resources.py`(7) + `test_p00053_stacking.py`(7)。
  75 项分母不变，当时重估 **61 IMPLEMENTED / 8 PARTIAL / 6 DESIGNED = 81.3%**（P0005.4 结案后为 62/8/5）。迁移 head `0035`；
  批准 SHA 全量 `make ci` backend **1343 passed**、contract 83、lint/docs-check/capabilities 全绿。
  **标准业务能力：61 IMPLEMENTED / 8 PARTIAL / 6 DESIGNED = 81.3%（75 分母不变）**；
  最终 Handoff `docs/handoffs/P0005.3.md`；P0005.4 已结案。
- **P0005.4 标准仓储策略与智能优化：REVIEWED / PASS / CLOSED**（APPROVED_SHA `c8f6dac`，已 `ff-only` 合并 main）。
  交付内容：
  1. 空间模型与类型化距离（`0036`，`CAP-RES-012`）、ABC 分类（`CAP-ANA-001`）、
     两阶段上架评分（`CAP-RES-013`）。
  2. 补货与退料（`CAP-IE-001`，`0037`）、波次与分区拣选（`CAP-OUT-014`）、
     布局优化与重排（`CAP-RES-014`）。
  3. 策略进入真实业务：`suggest_placement` 先取评分推荐（异常受控回退）。
  4. 三轮整改：统一执行约束（物理/可达性/整托与拆零真实移动）、来源承诺按事实隔离、
     波次分区任务独立执行且不重置已确认事实、取消按真实预占行判定并保留他单预占、
     优化幂等与计划内目标容量扣减。
  **验证**：批准 SHA 的全量 CI = backend **1404 passed / 0 skipped**、contract **83 passed**、
  lint、docs-check C1–C26、capabilities；迁移 head **`0038`**；契约 **63 / 63**。
  **标准业务能力：75 IMPLEMENTED / 0 PARTIAL / 0 DESIGNED = 100.0%（75 分母未变，检查点 D 验收）**。
  新增智能策略产品能力单独记录（`docs/product/standard-wms-acceptance.md` §P0005.4），
  最终 Handoff `docs/handoffs/P0005.4.md`；**P0005.5 未启动**。

- **P0005.5 多仓、异常恢复及剩余标准业务闭环：CLOSED / PASS**（独立复审 PASS；APPROVED_SHA `595cef5`，已 fast-forward 合并 main）。
  检查点 A 完成 `CAP-IE-002`（冻结/解冻、HU/库位范围冻结）、`CAP-IE-003`（质量转换 + 规则收窄 + 真实审批闭环）、
  `CAP-IN-004`（首次收货即待检、部分放行）；契约 68；迁移 head `0040`；专项 **23 项**。
  检查点 B 完成 `CAP-MD-006`（逐件序列号 + 权威事务串行化唯一性）、`CAP-INV-001`（统一业务追溯）、
  `CAP-AUD-003`（状态/执行历史）、`CAP-AUD-004`（原始/补偿命令双向追溯）；专项 **24 项**。
  检查点 C 完成 `CAP-IE-005`（跨仓接收/短量/关闭）、`CAP-INV-008`（预占随货）、`CAP-INV-011`（在途）、
  `CAP-TASK-002`（生命周期）、`CAP-TASK-005`（证据/接管/丢失处置）；契约 **75**；迁移 head **`0042`**；
  专项 **16 项** + 九套相关回归通过。
  **检查点 D（最终验收）：75/75 = 100.0%**；全量 `make ci`（独立库 `factoryflow_test_ci`）
  backend **1502 passed** / contract **83 passed** / lint / docs-check C1–C26 / capabilities 75 /
  OpenAPI 快照一致；迁移 head `0042`。**复审整改后**：损失核销锁内重判、核销后找回绑定已核销事实、
HU 级异常范围保护、序列号跨仓单链路验收；全量 CI 重跑 backend **1509 passed** / contract 83。
**P0005.5 DONE / PENDING REVIEW**。
  收尾整改（恢复数量严格校验、HU 异常范围保持、测试证据修正）：跨仓专项 23 项 + 相关回归合计 119 项通过。

## 正式基线（P0005.5 结案，CLOSED / PASS）

| 项 | 值 |
|---|---|
| 标准业务能力 | **75/75 = 100.0%**（分母固定 75） |
| 可信契约 / 准入 | **75 / 75** |
| Alembic head | **`0042`** |
| 全量 CI（对应提交 `db2321c`） | backend **1509 passed** / contract **83 passed** / lint / docs-check C1–C26 / capabilities 75 / OpenAPI 快照 |
| 最终增量回归（对应提交 `595cef5`） | **119 passed**（0 failed / 0 skipped） |
| main（合并后） | `595cef5ccc07770c9e28442bd9c6d6b5b1abe4fa` |

> 全量与增量验证对应**不同提交**，不得互相替代或混用；结案时未重跑全量 CI。

**Standard WMS Core 建设阶段结束。下一阶段（未启动）**：WMS 产品交互层 —— Web 管理端、
Warehouse Designer、PDA 现场作业、AI Copilot 产品化。
- **P0005 产品主线：规划收口完成**（基线更新 + 统一接口架构 + 阶段范围 + P0005.1 草案）。
  产品总体蓝图与功能域 F01–F20 不变。
- **标准业务能力完成度：Core 75/75 = 100.0%**；权威来源
  `docs/domain/wms-capability-coverage.md` §0.4（P0005.4 结案确认）。
- **未建设**：Web / PDA 操作界面、Warehouse Designer 交互工具、AI Copilot 运行时、
  RCS/MES 真机联调与调度、SAP 等外部系统正式集成、多仓转运异常与 LOST 账务、发行形态。
  （标准 REST API、生产身份认证与审批平台已于 P0005.1 交付。）
- **结论**：具备可信的仓储核心后端，**不具备正式发行条件**。

## 产物索引（本次收口）

| 文件 | 作用 |
|---|---|
| `docs/product/standard-wms-capability-gap.md` | 75 项能力审计 + RP-01 后准入基线（§二） |
| `docs/domain/wms-capability-coverage.md` | 权威覆盖矩阵（§0.4 分母、§十一 准入状态） |
| `docs/product/standard-wms-roadmap.md` | 阶段划分、Core 完成定义、阻断项（§零） |
| `docs/product/standard-wms-execution-surfaces.md` | 统一业务接口架构（附节） |
| `docs/product/standard-wms-product-blueprint.md` | 产品蓝图 + 当前实现基线（附节） |
| `docs/proposals/P0005.1.md` | 阶段一实施草案（PROPOSED，待批准） |
| `docs/handoffs/P0005.md` | 本次收口 Handoff |
| `docs/decisions.md` D0010 / D0011 | 统一业务接口；能力分母与准入分离 |

## 历史阶段记录

以下为既有事实，按时间倒序保留；**顶部"当前阶段"才代表现状**。

## RP-01 W4-5 · CAP-MV-002 定点收口（本轮交付）

- 基线 `939119c2ff4b260761d7352c7e7d0385700e75ba`。
- **锁内执行集合**：`compensate_transfer_task()` 调整为「定位仓库 → 取既有 scope 锁 → 锁任务行 + `expire_all` 重读 →
  重判 task.kind/state/可补偿条件 → 锁内构建实际补偿集合 → 授权该集合 → 执行同一集合」；可信内部调用同样走锁与重判。
- **实际资源关联**：`authorize_transfer_compensation()` 复用 `authorize_task()` 后逐项校验实际关联——
  TaskLine、CONFIRMED_ARRIVAL `TaskTransit`（身份/起点/终点必须与行一致）、原始过账流水（`task_ref` 或过账
  command_ref 指向本任务）、`InventoryIdentity`、回填的 `ReservationAllocation`、HU（货主/仓库）、
  未过账 PENDING Transit 与待取消 TransferLine；同仓同货主但关联错误一律拒绝。
- **多 Transit / 库存保护**：一条行可有 RESERVED+FREE 多段 transit，确认数量按**段之和**与 `posted_qty` 核对；
  补偿按行一次性反向守恒过账，并把随货移动的预占**回迁**到源库位（`relocate_reserved_with_stock`）并审计；
  跨仓 custody（IN_TRANSIT）无安全补偿语义 → 以 `TRANSIT_RULE_VIOLATION` 明确阻断（不忽略、不放宽）。
- **审批绑定**：Handler 传入已验证 `_approval_grant`；Service 在锁内重算补偿事实摘要并校验
  `task_no/action/digest` + `grant.covers()`；客户端在调用前解析同一摘要（既有审批字段，不改请求 Schema）。
  审批后任务行/数量/transit 变化 → 摘要不匹配即拒绝。
- **测试**：`backend/tests/test_w4_5_high_risk.py` 扩到 **35 passed**（新增合法补偿、transit 身份错误、
  transit 端点错误、等待锁期间 posted 集合变化、仅 task_id 审批、审批后事实变化、多 Transit 合法补偿、
  部分过账保护解除、重复补偿零流水、无 grant、跨仓阻断）；业务快照含 TaskLine/TaskTransit/TaskExecution/
  TransferLine/HU/预占。
- **验证**：backend **899 passed**；contract **83 passed**；`make lint`/`docs-check`/`capabilities` 通过；
  `ADMITTED_CAPABILITIES` 保持 **39**。


## 正式产品基线（P0006.1 结案，CLOSED / PASS）

| 项 | 值 | 对应提交 |
|---|---|---|
| Standard WMS Core | **75/75 = 100.0%** IMPLEMENTED | `595cef5`（P0005.5 结案） |
| 可信契约 | **76/76**（新增只读 `CAP-RPT-001`） | `388968f` |
| Alembic head | **0042**（P0006.1 无迁移） | `0042` |
| 后端全量 CI | **1523 passed** + contract **83 passed** | `1fe55b2` |
| 后端增量回归 | **90 passed** | `388968f` |
| 前端单元/集成 | **25 passed** | `388968f` |
| 浏览器 E2E（真实 FastAPI + PostgreSQL） | **10 passed（A–J）** | `388968f` |
| TypeScript / ESLint / 生产构建 | PASS / PASS（0 warning）/ PASS | `388968f` |
| main | `388968f2bc3e4db1bb6690d82aff5e8b390b495f` | 结案 |

全量与增量验证分别记录其对应提交，不混用。

## 项目概览

- 项目：FactoryFlow WMS
- 仓库：`zion999-cmd/factoryflow-wms`（Public，见 D0003）
- 架构形态：Standard WMS Core + Business Plugins + Integration Adapters（D0004）
- 技术路线：Python 3.12 / FastAPI + PostgreSQL 16 + SQLAlchemy 2 + Alembic；前端 React+TS（D0005）
- 数据库环境：复用既有 PostgreSQL 16（localhost:5433），专用库 `factoryflow_q7_test` / `factoryflow_inventree_test` / `factoryflow_test`
- 当前阶段：**P0004.3 REVIEWED / PASS（技术结案，基线 `f7caa45`）**；P0005-A 产品能力基线进行中；Core 49/75，**不具备正式发行条件**
- 开源许可证：未添加（待决策）

## 任务状态

| 任务 | 标题 | 状态 | 验证 | 说明 |
|------|------|------|------|------|
| P0000 | 项目初始化与工程治理基线 | DONE | PASS | 见 `docs/handoffs/P0000.md` |
| P0001 | 开源 WMS 候选工程验证与证据采集 | REVIEWED | PASS | 见 `docs/handoffs/P0001.md`；InvenTree 运行验证由 P0001.1 补充 |
| P0001.1 | WMS 核心复用验证与架构决策落地 | DONE | PASS | 见 `docs/handoffs/P0001.1.md` |
| P0003 | 技术路线决策与工程基线 | DONE | PASS | 见 `docs/handoffs/P0003.md` |
| P0003.1 | 库存核心基线修正 | DONE | PASS | 见 `docs/handoffs/P0003.1.md`；`make test` 35 passed |
| P0002 | Hikrobot RCS Protocol & Mock | DONE | PASS（RC-12c 例外） | 见 `docs/handoffs/P0002.md`；`make contract` 83 passed。RC-12 拆分：12a trace/request-id **PASS**、12b Authorization 格式 **PASS**、12c HMAC 验签 **NOT_IMPLEMENTED / UNVERIFIED** |
| P0002.1 | P0002 小范围审核整改 | DONE | PASS（RC-12c 仍 NOT_IMPLEMENTED） | 见 `docs/handoffs/P0002.1.md`；`make contract` 83 passed |
| P0003.2 | FactoryFlow 工程基础建设 | DONE | PASS | 见 `docs/handoffs/P0003.2.md`；`make test` 167 passed，`make contract` 83 passed |
| P0003.2.1 | 工程基础小范围加固 | DONE | PASS | 见 `docs/handoffs/P0003.2.1.md`；`make test` 194 passed，`make contract` 83 passed |
| P0003.2.2 | 工程基础二次加固 | DONE | PASS | 见 `docs/handoffs/P0003.2.2.md`；`make test` 222 passed，`make contract` 83 passed |
| P0003.2.3 | 日志脱敏收口与统计口径修正 | REVIEWED | PASS | 见 `docs/handoffs/P0003.2.3.md`；审核通过（日志脱敏统一 + 统计口径修正） |
| P0004 | **Standard WMS Business Lifecycle**（设计阶段） | DONE（整改完成，待复审） | NOT_APPLICABLE | 见 `docs/handoffs/P0004.md`（含 REWORK R01–R07 章节）；能力 94 项 = BASELINE 12/12 已实现 + STANDARD 0/75 + PLUGIN 0/3 + ADAPTER 1/4 |
| P0004-R00 | Mature WMS Reuse & Gap Review | REVIEWED | PASS | 见 `docs/handoffs/P0004-R00.md`；审查通过，复用路线认可 |
| P0004-R00.1 | R00 收口（F01–F04） | DONE | PASS（本次范围） | 见 `docs/handoffs/P0004-R00.md` R00.1 章节 |
| P0004-R00.2 | 最终一致性修正（F05–F09） | DONE | PASS（本次范围） | 见 `docs/handoffs/P0004-R00.md` R00.2 章节；`make docs-check` **C1–C22** 通过；`make test` 237 + `make contract` 83 |
| P0004.1 | 领域模型 / 迁移 / 主数据与库存身份服务 / AI-Ready 契约 | DONE | PARTIAL（见 Handoff §三） | 见 `docs/handoffs/P0004.1.md` |
| P0004.1.1 | 领域基础正确性与能力安全加固 | DONE | PASS（本次范围） | 见 `docs/handoffs/P0004.1.1.md` |
| P0004.1.1-R01 | 库存一致性与授权边界修复 | DONE | PASS（本次范围） | 见 `docs/handoffs/P0004.1.1-R01.md` |
| P0004.1.1-R01.1 | 最终一致性修正（第二轮复审） | DONE | PASS（本次范围） | 见 `docs/handoffs/P0004.1.1-R01.1.md` |
| P0004.1.1-R01.2 | StockHold 精确分配与并发一致性 | DONE | PASS（本次范围） | 见 `docs/handoffs/P0004.1.1-R01.2.md` |
| P0004.1.1-R01.2-patch | 回填正确性与锁顺序补丁（F01/F02） | DONE | PASS（本次范围） | 见 `docs/handoffs/P0004.1.1-R01.2-patch.md`；`make test` **312** passed |
| P0004.2 | Standard WMS Business Implementation | **REVIEWED** | **PASS** | 技术结案（A～F 六包审核通过）；验收 SHA `d7e21f3b98291493d50eb722dbe31fab1b16143e`；见 `docs/handoffs/P0004.2-F.md` |
| P0004.2-A | 收货与入库（CAP-IN-001～004 + 7 契约） | **REVIEWED** | **PASS** | 审核通过；`docs/handoffs/P0004.2-A.md` + `P0004.2-A-review.md` |
| P0004.2-B | 上架 + 通用任务基础（CAP-PA-001~003、CAP-TASK-001~003） | **REVIEWED** | **PASS** | 审核通过；`docs/handoffs/P0004.2-B.md` + `P0004.2-B-fix.md` |
| P0004.2-C | 库内移动 + 在途保护 + 执行恢复（CAP-MV-001~003、CAP-TASK-004~007） | **REVIEWED** | **PASS** | 审核通过；`docs/handoffs/P0004.2-C.md` + `P0004.2-C-fix.md` |
| P0004.2-D | 出库：分配/预占/拣货/暂存/发运（CAP-OUT-001~011） | **REVIEWED** | **PASS** | 审核通过；`docs/handoffs/P0004.2-D.md` + `P0004.2-D-fix.md` |
| P0004.2-E | 盘点 + 差异复核 + 库存调整（CAP-CNT-001~007） | **REVIEWED** | **PASS** | 审核通过；见 `docs/handoffs/P0004.2-E.md` |
| P0004.2-F | 逆向仓储 + 能力收口（CAP-RET-001~006） | **REVIEWED** | **PASS** | 审核通过；`docs/handoffs/P0004.2-F.md` + `P0004.2-F-fix.md` |
| P0004.3 | 跨流程 / 异常恢复 / 整体验收 | **REVIEWED** | **PASS** | 最终基线 `f7caa4506661ef455eb50be87178e60411ad768a` |
| P0004.3-A | （见 Handoff） | **REVIEWED** | **PASS** | `docs/handoffs/P0004.3-A.md`；修 4 处跨流程缺陷（A-F5/A-F6 为 P0） |
| P0004.3-B | （见 Handoff） | **REVIEWED** | **PASS** | 见 `docs/handoffs/P0004.3-B.md`；修 2 处报告缺陷 |
| P0004.3-C | （见 Handoff） | **REVIEWED** | **PASS** | 见 `docs/handoffs/P0004.3-C.md`；修 2 处 P1（C-F1 冻结生命周期、C1 重叠断言收紧） |
| P0004.3-D | （见 Handoff） | **REVIEWED** | **PASS** | 见 `docs/handoffs/P0004.3-D.md`；`CAP-HU-002` 下调为 PARTIAL |

## 工程测试结果 vs 业务功能完成度（必须分开阅读）

**当前（P0004.3 技术结案，最终基线 `f7caa45`）**：

| 维度 | 当前数值 | 含义 |
|------|----------|------|
| 自动化测试 | backend **527** passed、contract **83** passed | 覆盖工程基座 + A～F 六个业务工作包；**测试数量不等于业务完成度** |
| 业务能力 | 94 项能力：BASELINE **12/12**、STANDARD **49/75**（+17 PARTIAL）、PLUGIN 0/3、ADAPTER 1/4 | 标准 WMS 业务实现覆盖 **65.3%**（以 `wms-capability-coverage.md` §0.4 为准） |
| 可执行契约 | **45** 个（与 STANDARD 分母分开统计，见矩阵 §0.5） | 契约是"可调用的操作"，不是能力项 |
| 可重放业务场景 | **目录 15/19 · 业务 15/18** | 目录口径含 S-13；严格业务场景不含 S-13（工程基线）。通过：S-01/02/04/05/06/07/08/09/10/12/15/16/17/18/19；未通过：S-03（PARTIAL）、S-11、S-14（PARTIAL）；S-13 为独立工程基线，不计入业务场景 |

**历史基线（仅供追溯，不代表现状）**：

| 时点 | backend 测试 | STANDARD | 场景 | 说明 |
|------|--------------|----------|------|------|
| P0004.1 交付时 | 237 | 15/75 | 0/19 | 仅领域基础，无业务单据 |
| P0004.1.1-R01.2-patch | 312 | 15/75 | 0/19 | 领域加固收口 |
| P0004.2-A 之后 | 367 | 18/75 | 1/19 | 首个业务包 |
| P0004.2-F 技术结案 | 476 | 50/75 | 14/19 | 历史快照（已被 P0004.3-D 数值取代） |

> **不得**用测试通过数量推导业务完成百分比；业务完成度以
> `docs/domain/wms-capability-coverage.md` §0.4 为准（P0004 §6.2）。
> 领域设计一致性由 `make docs-check` 校验（**C1–C22**）：过账/状态/预占规则跨文档比对、在途双计修正、
> `zone.promisable` 策略、HU 内容推导、复用矩阵完整性、废弃术语与旧公式禁止复现、复用来源与许可证、
> **禁止 clamp 可用量公式（C18）**、**预占两层模型与活跃期唯一性（C19）**、**幂等冲突与同事务（C20）**、
> **重建 dry-run/apply 与中止持久化（C21）**、**禁止 HU 内容权威表（C22）**。

## 状态与验证术语

- 任务状态：`PROPOSED` / `TODO` / `DOING` / `BLOCKED` / `DONE` / `REVIEWED` / `REWORK`
- 验证结果：`PASS` / `FAIL` / `NOT_TESTED` / `NOT_APPLICABLE`
- `DONE` ≠ `PASS`；`DONE` 不代表已通过审核。

## 工程基线（P0003.2 起可复用）

- 结构化日志（JSON Lines / UTC ISO-8601 / 稳定字段）
- 请求关联（trace / request / correlation / command_ref 分离，contextvars 隔离）
- 统一异常分类与稳定错误码
- 不变量校验现覆盖 I1（hold↔allocations）、I2（held↔allocations、孤儿）、I4（UOM 一致），
  以及 INV-A1/A2/A3/A4；迁移 `0007` 在回填前校验 I4/I2、回填后断言 I1/I2，不一致即中止并输出差异。
- 配置校验与凭证脱敏（统一文本路径：traceback / 结构化字段 / 内部诊断均做 SQL 字面量脱敏；
  响应零容忍。**正则脱敏属纵深防御，非安全保证**）
- 健康检查（live / ready / 兼容 /health）
- 业务审计（追加只读，与过账同事务）

详见 `docs/architecture/observability.md`、`docs/architecture/error-handling.md`。

## 成熟实现复用结论（P0004-R00）

| 决策 | 含义 | 数量（矩阵行） |
|------|------|----------------|
| `DIRECT_REUSE` | 直接复用（已落地） | 3 |
| `ADAPT` | 复用成熟内核 + 适配 | 9 |
| `DESIGN_REUSE` | 复用语义，自研实现 | 3 |
| `BUILD` | 确无成熟实现 | 6 |

`STANDARD` 域 75 项中约 60 项有成熟实现可参照，15 项确需新开发
（堆叠/可达性、UOM 换算、Carrier、hu_relation、TaskEvidence/ManualOverride、StockHold）。

P0004.1 模块映射（22 模块）：`ADAPT` 13 · `DESIGN_REUSE` 3 · `DIRECT_REUSE` 2 · **`BUILD` 4（18%）**。
代码来源与许可证：`docs/research/wms-reuse-provenance.md`（COPIED 1 / ADAPTED_CODE 2 / EQUIVALENT_DESIGN 13+）。

依据：Q7 `d0b1cbe`（MIT）、InvenTree `4ec5758`（MIT）。
详见 `docs/research/wms-reuse-gap-matrix.md`、`docs/research/wms-reuse-decisions.md`。

## 领域基础（P0004.1 已落地）

- `InventoryIdentity`（7 属性身份，守恒转换过账）、货主/批次/序列号/UOM 换算/包装规格
- HU：嵌套+环检测、装载/卸载/拆分/合并/换装、整托 family 移动、内容由流水推导、`hu_relation`
- 预占两层模型（`ReservationGroup`/`ReservationAllocation`）+ 幂等释放 + generation 重分配
  + **全路径统一 advisory lock**（`services/locks.py`：create/release/fulfil/**HU 搬运**/rebuild 同一协议；
  仓库从库存解析，多仓库时强制显式指定）
- `StockHold` **精确冻结**：`stock_hold_allocation` 为唯一权威（`Σ allocations == held`），
  四类作用域（identity/location/hu/batch）；范围冻结同时是**分配闸门**（新入库亦不得绕过）；
  冻结随货转移；释放不 clamp；两级锁（shared 行级 / **exclusive 作用域级**）；
  `rebuild_reserved()` dry-run/apply 双模式 + **审批绑定已持久化 run 的检查** +
  **令牌在 commit 之后才消费**（`finalise_approval`）；范围型冻结在 `available()/candidates()` 即阻断分配
- 可用量 F08 规则（门槛先行、负值抛错、禁止 clamp）
- AI-Ready 契约：6 项能力契约 + 校验器 + 确定性客户端 + 帮助文档 + manifest

未交付：入库/上架/出库/盘点/逆向单据与任务、在途保护、堆叠服务、容量校验、对外 REST API。

## 任务治理：Proposal 归档（本轮）

- 正式编号任务统一流程：**对话下达 → Proposal 归档 → 实施 → Handoff → Push → 独立复审**。
- 已归档：`docs/proposals/P0005-A.md`（已 REVIEWED/PASS，事后补归档）、
  `docs/proposals/P0005-B.md`（已交付，补归档）。
- 归档不改授权范围、不重复设计、不需单独批准。

## RP-01 W5：可信能力层最终集成验收（通过）

- **准入 45/45**，注册表与准入名单完全一致（逐项 `require_admission()` 通过）。
- **入口条件**：RESERVED 在途保护不低于重算值；逐条 allocation/group 校验（单条非法不被抵消）；
  历史 Run 跨仓拒绝不泄露实际仓库；`_snapshot_digest` 确定性。
- **逆向遗留**：`create_reverse_document` 锁后重新授权（本轮修复）、`reverse.approved` 记录 `mode`（本轮补齐）；
  approved 重放与 reserved 快照比较已具备；逆向专项无宽泛 `Exception`。
- **集成验收**（`tests/test_w5_trusted_layer.py`）：统一入口六类拒绝、隔离能力不进生产、跨业务保护不被绕过。
- 结果：**backend 974 passed**、contract 83、lint、docs-check C1–C26。
- **证据分级**：W5 Handoff 现按 A（生产 CapabilityClient）/ B（直接 Service）/ C（持久化夹具）/ D（真实业务闭环）
  分类，C 类夹具不被用于宣称完整出库或移动生命周期。
- 结论：**RP-01 可信能力层完成**；WMS 产品整体未完成（Web/PDA/AI Copilot/真机联调等未开发）。

## RP-01 W4-5-ADMIT-3：INV-015 / INV-016 正式准入（43 → 45）

- Apply 锁内校验 `grant` 绑定 `warehouse_id`/`run_id`/`digest`/`mismatch_count` + `covers()`；
  `authorized_by` 取 `grant.approver`。
- Run 必须 `dry_run`/`outcome=="ok"`/同仓库/摘要与数量一致；正数 threshold 不得放宽，负数拒绝。
- 锁内整仓完整性：`expected>=0`、`reserved+held+FREE 在途 <= on_hand`，异常整仓 `aborted`；
  `_snapshot_digest` 确定性序列化。
- 专项 +9 项，快照扩至 Group/Allocation/Hold/余额/流水/Run。
- **准入 45/45**，注册表与准入集合完全一致；闸门以隔离能力 `CAP-TST-999` 证伪。
- 结果：**backend 961 passed**、contract 83、lint、docs-check C1–C26。

## RP-01 W4-5 第三批：INV-015 / INV-016 整仓授权（已实施，待复审）

- **第二批已通过独立复审**，43/45 为准入事实。
- `authorize_reservation_rebuild()` 整仓授权：仓库 + 全部参与余额 + `balance ∪ allocation` 键的身份/货主/库位；
  任一越权整仓拒绝。
- 计算集合 `balance keys ∪ allocation keys`；无余额预占键 → `aborted`（不新建余额）。
- Apply 需可信 `ApprovalGrant`，锁内校验持久化 dry run 的存在/类型/仓库/digest/count 与当前事实。
- 专项 13 项；**backend 955 passed**、contract 83、lint、docs-check C1–C26；准入保持 43。

## RP-01 W4-5-ADMIT-2：CAP-RET-002 / CAP-RET-004 正式准入（41 → 43）

- **累计数量**：来源校验按 identity 汇总整单，重复 identity/location 行拒绝，allocation HU 严格相等（含 NULL）。
- **事务**：create 锁内刷新后校验；approve 删除锁前 approved 返回，锁后先授权再重放；post 保留锁内重授权。
- **持久化审批事实**：不再用当前身份覆盖 `ReverseLine` 的 UOM/HU；审计核对 grant/doc_no/action/digest。
- **保护**：真实计数冻结（`count_freeze`）与 PENDING FREE transit 各自独立拒绝。
- 新增 6 项专项；**backend 943 passed**、contract 83、lint、docs-check C1–C26；准入 **43/45**，
  `CAP-INV-015`、`CAP-INV-016` 仍被生产闸门拒绝。

## RP-01 W4-5 第二批定点收口（已实施，待复审）

- **来源链统一**：`Receipt → ReceiptLine → ReceiptHuAllocation` 校验在创建/批准/过账复用；
  仓库、货主、allocation 的 identity/HU/UOM 一致；累计退货量不超已接受量；无 allocation 明确拒绝。
- **事务**：approve / post 均在仓库锁 + 单据行锁内刷新重读；post 顺序为加锁 → 重授权 → 来源 →
  审批事实 → 整单库存预检；重放结论不在重新授权之前返回。
- **库存保护**：`on_hand − reserved − held − protected_free_of()` + 盘点冻结门，整单预检。
- **审批事实**：保留 `doc_no + action + SHA-256`，新增 `mode`（approve/post）绑定。
- 专项新增 6 项；**backend 937 passed**、contract 83、lint、docs-check C1–C26；准入保持 41。

## RP-01 W4-5 第二批：CAP-RET-002 / CAP-RET-004（已实施，待复审）

- **W4-5-ADMIT-1（IN-011 / MV-002）已通过独立复审**，41/45 为准入事实。
- 供应商退货与库存报废已实施：新增 `authorize_reverse_document()` 整单授权；创建/批准/过账均接入可信
  `DataScope`；供应商退货必须证明真实来源（真实 `receipt_id`，`source_ref` 不足）。
- 审批绑定改为 `doc_no` + `action` + 业务事实 SHA-256；批准摘要写入审计，过账时比对，
  批准后改动即拒绝（`post=false` 路径同样受约束）。
- 过账在锁内 `expire_all` 重读、重授权、重判状态与审批事实；重放先授权。
- 专项 19 项 PG；§6 两项清理完成（准入代表改为 `CAP-RET-002`、取消执行行去重并加数量断言）。
- 结果：**backend 932 passed**、contract 83、lint、docs-check C1–C26 通过；**准入仍为 41**。

## RP-01 W4-5-ADMIT-1：IN-011 / MV-002 正式准入（39 → 41）

- `ADMITTED_CAPABILITIES` **41**；专项用例改用生产 `CapabilityClient`；未准入代表改为真实反向能力
  `CAP-RET-002` / `CAP-RET-004`，四项（含 `CAP-INV-015`、`CAP-INV-016`）仍被 `require_admission()` 拒绝。
- **MV-002 修正**：Transit 实际 HU 字段 `from_hu_id` / `to_hu_id` 已用于授权与摘要校验（已确认 `to_hu_id`
  必须等于行 HU；PENDING 两端一致）；执行集合补齐无 PENDING 的未过账行取消。
- **MV-002 支持边界**：同仓、可追溯、无活动预占冲突的 FREE 移动补偿 + 合法未过账保护解除；
  拒绝 RESERVED/混合、跨仓保管权转移、无法精确关联原始流水的补偿。
- **IN-011 证据**：独立连接行锁互斥（`lock_timeout`）、上架需求断言、两真实不同批次拒绝、
  专项文件宽泛断言全部替换为明确异常类型。
- 结果：**backend 914 passed / 1 skipped**、contract 83、lint、docs-check C1–C26 通过。

## RP-01 W4-5 / MV-002 安全边界收口（上轮，未准入）

- **支持边界**：`CAP-MV-002` 仅对**纯 FREE 迁出、目标无活动预占**的已过账移动自动补偿；
  `RESERVED`/混合移动一律拒绝（模型无预占历史，无法证明原始关联）。
- **解除集合授权**：`PENDING` transit 身份 == 行身份、起止库位与行一致且 ∈ 任务仓库、行 HU、
  `TransferLine` 属于任务真实 `TransferOrder`；授权/摘要/执行同一锁内集合。
- **审批摘要**：`releases` 覆盖 id/状态/身份/数量/来源/起止库位/HU/TransferLine 事实，另含
  `cancelled_lines`；显式绑定 `task_id`+`task_no`+`action`+`digest`，`unresolvable:` 不可执行。
- 新增 6 项反例；修正 `test_w4_5_high_risk.py` 两处同名测试从未被收集的缺陷。
- 全量 **backend 910 passed**、contract 83、docs-check C1–C26；准入保持 **39 项**。
- 测试使用独立库 `factoryflow_test_w45`。

## RP-01 W4-5 / MV-002 最终定点修复（上轮，未准入）

- **精确原始流水**：`_compensation_plan` 以确定性 `command_ref = transfer:<task_no>:<line_no>` 定位，
  删除 LIKE 与 `task_ref` 兜底；校验恰为一对守恒流水、`movement_type`、来源 `-q`/目标 `+q`、
  身份与起止库位一致；历史流水不改。
- **预占补偿范围**：`RESERVED` 迁出量由 transit 求和；**FREE 迁出且目标持有活动预占 → 拒绝**
  （后来新增的预占不得迁回）。`RESERVED` 场景的"新增预占不可区分"作为已知限制登记。
- 新增 3 项真实 PG：他行命令不可作证据、FREE 后新增预占拒绝（另含既有 24 项）。
- 全量 **backend 903 passed**、contract 83、docs-check C1–C26；准入保持 **39 项**。

## RP-01 W4-5 / MV-002 定点收口（上轮，未准入）

- **锁内执行集合**：`compensate_transfer_task` 在 `acquire_scope_lock` + `expire_all()` 重读后
  重新判断状态并**在锁内构建 `posted` 集合**，授权与执行使用同一集合。
- **实际资源关联**：`authorize_transfer_compensation(..., posted=)` 补 `CONFIRMED_ARRIVAL` 存在性、
  transit 身份与行一致、transit 起止库位仓库、行 HU（`authorize_hu`）、未过账行 `PENDING` 保护身份。
- 新增 5 项真实 PG：transit 身份他货主拒绝、等待期间任务状态变化拒绝（快照比较）、重复补偿零流水、
  他人 owner scope 拒绝、多 transit（FREE+RESERVED）合法补偿。
- **测试环境**：先恢复测试库 `public` schema 属主（此前的故障根因），连续两次 `make ci` 通过，
  未改测试基础设施代码。
- 全量 **backend 902 passed**、contract 83、docs-check C1–C26；准入保持 **39 项**。

## RP-01 W4-5 / IN-011 最终局部修复（上轮，未准入）

- **共用事务保护**：`adjudicate_variance` 的仓库锁 + `FOR UPDATE` 行锁 + `expire_all()` 重读
  提升到 `if accept` **之外**，接受与拒绝共用；锁内重判 `state`；接受分支补 `kind == "over_receipt"`；
  使用锁后重读的 `ReceiptLine`；删除 `qty != qty` 无效比较。
- **批次完整一致性**：`authorize_receipt_variance` 通过 `identity.lot_id → Lot.code` 与
  `variance.lot_code` **实际比较**（有/无批次不一致均拒绝）。
- 新增 4 项真实 PG：接受与拒绝竞争（先完成的裁决不被覆盖、无该身份验收流水）、同货主同产品不同批次拒绝、
  非 `over_receipt` 差异不得增库存、正向路径余额**恰好 +3** 且流水/`ReceiptLine`/`PutawayDemand` 一致。
  `_facts()` 补齐 `ReceiptLine`/`PutawayDemand`/审批字段。
- 全量 **backend 884 passed**、contract 83、docs-check C1–C26；准入保持 **39 项**。

## RP-01 W4-5 / IN-011 定点收口（上轮，未准入）

- **审批完整绑定**：客户端为 `CAP-IN-011` 从数据库解析 `receipt_line_id`/`qty`/`action="accept"`；
  `adjudicate_variance` 锁内显式要求四项全部绑定（仅绑 `variance_id` 或数量不符均拒绝），审批体系与
  `covers()` 语义未改，对外 Schema 未变。
- **事务与并发**：仓库锁后加 **`SELECT … FOR UPDATE`** 行锁，`expire_all()` 重读后锁内重判状态与审批范围；
  接受与拒绝共用同一锁与行锁。
- **过账身份一致**：`authorize_receipt_variance` 补齐 UOM/批次/质量状态/HU 与差异记录一致。
- 测试 `test_w4_5_high_risk.py` **16 项**（+7），`test_inbound_receiving.py` 的审批夹具同步为完整绑定。
- 全量 **backend 880 passed**、contract 83、docs-check C1–C26；准入保持 **39 项**（未改 MV-002）。

## RP-01 W4-5 超额收货与移动补偿接线（上轮，未准入）

- `CAP-IN-011`：新增 `authorize_receipt_variance()`（差异→收货行→收货→入库行→入库单全链、
  dock 库位、差异身份与 HU），在 `adjudicate_variance` 的 `acquire_write_lock` **之后**执行，
  锁内重读并重判 `state == "open"`。
- `CAP-MV-002`：新增 `authorize_transfer_compensation()`（整任务 + 每条已过账行的身份/库位/在途记录），
  在 `compensate_transfer_task` 的 `acquire_scope_lock` **之后**执行，锁内重判任务状态。
- 新增 `tests/test_w4_5_high_risk.py` **9 项**真实 PG：合法超额收货（+3 流水）、跨货主拒绝、
  同仓同货主但差异行属他单拒绝、等待期间状态变化拒绝；合法补偿（任务 `abandoned` + 反向流水）、
  他人任务拒绝、已过账行身份属他货主拒绝、等待期间任务状态变化拒绝。
- 全量 **backend 873 passed**、contract 83、docs-check C1–C26；准入保持 **39 项**。
- **W4-4 已通过独立审查**。

## RP-01 W4-4-ADMIT 九项正式准入（上轮）

- `ADMITTED_CAPABILITIES` **30 → 39**：`CAP-CNT-001/002/003/008/009/010/011`、`CAP-RET-003/005`；
  **未准入 6**。
- CNT-001 并发用例重写：盘点范围为 `single` + 收货码头；竞争事务经真实
  `inbound_service.confirm_receipt_line`（先取仓库共享锁）写入第二货主库存并提交；断言竞争前后
  货主集合（1 → 2），原调用独占锁内整范围授权拒绝，并以 `plans/scopes/holds/balances/ledger`
  快照证明零副作用。
- 九项专项测试切换为**普通生产 `CapabilityClient`**；准入闸门代表改为 `CAP-INV-015`/`CAP-MV-002`/
  `CAP-INV-016`（均未准入），无 `skip`。
- F06：七项盘点闭环 + 退货收货入 QUARANTINE + 质量放行/拒绝 + 原始发货关联 + 授权/审批/幂等/
  事务重判/拒绝无副作用，证据已映射入矩阵。
- 全量 **backend 864 passed**、contract 83、docs-check C1–C26。

## RP-01 W4-4.1 最后定点收尾（上轮，未准入）

- **HU 一致性**：`authorize_return_receipt_resources` 改为 `allocation.hu_id != binding.hu_id` 即拒绝
  （链为 Identity→Allocation→TaskLine→Binding→ShipmentLine，无拣货换装）；替换为真实 HU 不一致反例。
- **退货测试**：冻结/数量交错改为明确 `ReturnError` + **竞争提交后整表快照比较**；正向质量转换用返回的
  `to_identity_id` 验证来源 5→0、目标 0→5 与货主/产品/批次/HU/UOM 继承。
- **CNT-001 并发**：新增用例经**真实 `post()` 写入路径**注入他货主库存 → 锁内整范围拒绝，快照证明未建计划/冻结。
- **审批绑定**：`approve_adjustment` 显式要求 `variance_id`+`delta`+`action`，新增缺 `variance_id` 反例。
- 全量 **backend 864 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。

## RP-01 W4-4.1 测试证据定点整改（上轮，仅测试，未准入）

- 仅修改三个测试文件（**未改生产代码**）：
  `test_w4_4_1_returns.py`（`_facts()` 增加余额 held/reserved、流水、退货单行、冻结与冻结分配）、
  `test_w4_4_1_counting_locking.py`（调整交错与竞争提交后快照**整表比较**、取消交错终态严格 `closed`）、
  `test_w4_4_counting_returns.py`（CNT-001 反例改为质量冻结 + 显式 `ScopeViolation` + 断言含 `owner`，
  并先证明该库位无盘点计划）。
- 专项三文件 **43 passed**；全量 **backend 862 passed**、contract 83、docs-check C1–C26。
- 准入保持 **30 项**。

## RP-01 W4-4.1 准入前最终收口（上轮，未准入）

- **CNT-009 审批数量绑定已闭合**：客户端为 `CAP-CNT-009` 从数据库解析 `delta`/`action`
  参与审批比对（未改对外 Schema）；Service 锁内要求显式绑定数量与动作，**仅绑 `variance_id`
  的凭证被拒**（此前可绕过数量绑定）。新增 3 项专项用例。
- **RET-003 HU 判定**：确认 `allocation.hu_id` 为空、`binding.hu_id` 非空属正常生命周期
  （分配取身份、绑定记实际落托），仅当分配携带 HU 时比较；新增 1 项专项用例。
- **九项验收矩阵**：CNT-001/002/003/008/009/010/011、RET-003/005 的正向闭环、对象授权、
  错误关联、事务并发、幂等与拒绝无副作用证据逐项映射入矩阵 §二之二十一。
- 全量 **backend 862 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。

## RP-01 W4-4.1 退货专项证据收口（上轮，未准入）

- **RET-003 关联补齐**：HU 血缘（`ShipmentLine.hu_id` = `StagingBinding.hu_id` =
  `OutboundAllocation.hu_id` = `InventoryIdentity.hu_id`，非空 HU 经 `authorize_hu()` 校验货主与原始仓库）；
  **关联存在但 `shipment_line_id` 缺失不再静默跳过**，直接拒绝。
- **夹具裁决落实**：不再重放出库生命周期，改为**直接持久化**符合真实约束的
  `OutboundOrder/OutboundLine/OutboundAllocation/StagingBinding/Shipment/ShipmentLine`。
- 新增 3 项真实 PG：合法血缘收货成功（断言实际 `ReturnReceipt`、QUARANTINE 身份、库位、`+2` 流水）、
  Binding 属另一订单 → `ScopeViolation: another outbound order`、
  混合合法行 + 错误关联行 → 整批拒绝且无收货记录。
- 全量 **backend 858 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。

## RP-01 W4-4.1 退货定点修复（上轮，未准入）

- **RET-005**：`release_quarantine` 的加锁、`expire_all()`、身份与余额重读、
  `QUARANTINE`/数量/`held`/`reserved` 校验改为**无条件执行**，仅对象授权依赖 `scope`；
  删除锁前冗余余额查询与无效 `ScopeGate` 导入。
- **RET-003**：`authorize_return_receipt_resources` 补齐 `binding → OutboundLine → 订单`、
  `allocation → 同一行`、staging 库位仓库归属（复用现有出库关联规则）。
- 新增 2 项真实 PG：无 scope 内部调用仍拒绝冻结库存、仍拒绝数量不足。
- 全量 **backend 855 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **待补缺口（据实）**：RET-003 "Binding 属另一订单"反例未产出通过用例（测试夹具构造问题），已登记。

## RP-01 W4-4.1 退货最终收口（上轮，未准入）

- **RET-003**：`receive_return` 的加锁/刷新/状态/授权**前移到幂等返回之前**（重放也必须授权）；
  `authorize_return_receipt_resources` 补齐 shipment↔origin 仓库一致、ShipmentLine 身份/货主/产品、
  StagingBinding 归属与 HU。
- **RET-005**：`release_quarantine` 的 `QUARANTINE`/数量/`held`/`reserved` 检查改为**锁内重读**后判断
  （清理锁前死代码），守恒转换规则未变。
- 新增 4 项真实 PG：合法重放、**越权重放拒绝**、等待期间出现冻结拒绝、等待期间数量不足拒绝。
- 全量 **backend 853 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F06 跨能力整体矩阵。

## RP-01 W4-4.1 盘点完整闭环验收（上轮，未准入）

- **§1**：三个写 Service 的**加锁与刷新始终执行**，授权仅在提供 `DataScope` 时执行（内部调用
  同样受事务协调）；未新增锁层级。
- **定点修复生产缺陷**：`CAP-CNT-009` 经 `CapabilityClient` 调用时，客户端按 `CAP-CNT-009`
  校验审批绑定，而 Service 只接受绑定在 `CAP-CNT-005` 的授权 → 该能力**无法经正式路径审批**。
  现接受两者之一（同一 subject/scope），审批范围未放宽。
- 新增 `tests/test_w4_4_1_counting_e2e.py` **7 项**真实 PG，全部经 `CapabilityClient.invoke()`：
  七步闭环（建计划冻结、记录 8、复核、真实审批、过账后余额 **10→8** 且 `-2` 调整流水、
  CNT-008 读回事实、关闭释放本计划冻结且流水恰好 +1）、无关质量冻结保持、合法取消、
  有效审批+对象越权拒绝、缺权限、合法与越权幂等重放。
- 全量 **backend 849 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F06 跨能力整体矩阵（盘点七项已闭环）。

## RP-01 W4-4.1 盘点写服务事务收尾（上轮，未准入）

- `record_count` / `review_variance` / `approve_adjustment` 接受 `DataScope`，改为
  「初步范围检查 → 仓库独占锁 → `expire_all()` 重读 → 既有授权函数 → 状态/幂等判断 → 写入」，
  与 `post_adjustment` 模式一致；Handler 不再在锁外预授权。`DataScope` 参数名 `data_scope`
  避免与既有审批 `scope` 变量命名覆盖。
- 新增 `tests/test_w4_4_1_count_writes.py` **8 项**真实 PG：合法记录与幂等重放、合法账外库存、
  记录等待期间计划关闭拒绝、合法复核、复核等待期间结果变化拒绝、有效审批合法通过、
  **有效审批但对象越权拒绝**、审批等待期间状态变化按最新处理。
- 全量 **backend 842 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F06（九项整体验收矩阵）。

## RP-01 W4-4.1 盘点关联链收尾（上轮，未准入）

- `authorize_count_variance()`：补 `CountResult.scope_id → CountScope` 归属（plan/库位一致）
  与差异↔结果的 UOM、`book_qty`、`counted_qty`、`delta` 一致性。
- `authorize_count_adjustment()`：补 `approval_grant_id` **非空且与差异一致**、UOM 一致。
- `authorize_count_freezes()`：`StockHold.reason_code` 必须为 **`count_freeze`**（质量/手工冻结
  即使挂了 `count_scope_id` 也不得释放）。
- 新增 `tests/test_w4_4_1_count_chain.py` **9 项**真实 PG：全部同仓同货主，拒绝只能源于业务关联错误；
  含合法过账、幂等重放与关闭回归。
- 全量 **backend 834 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F06（九项整体验收矩阵）。

## RP-01 W4-4.1 第四批：三个函数的事务修复（上轮，未准入）

- **`post_adjustment`**：`posted` 幂等返回与 `authorize_count_adjustment()` 的先后已纠正——
  现为「定位 → 初步范围检查 → **仓库独占锁** → `expire_all()` 重读 → 完整授权 → 重判状态/幂等 →
  释放本调整冻结 → 过账」。
- **`close_plan`**：计划状态、未过账调整、未处理差异的判断**全部移入锁内刷新之后**，
  并在此之前完成计划与冻结授权；不再沿用锁前结论释放冻结。
- **`cancel_plan`**：锁内重判计划状态，等待锁期间被关闭的计划按既有规则拒绝。
- 新增 `tests/test_w4_4_1_counting_locking.py` **5 项**真实 PG：合法重放、**未授权重放拒绝**、
  调整等待期间关联变化拒绝、关闭等待期间出现未处理差异拒绝（冻结不变）、取消等待期间被关闭拒绝。
- 全量 **backend 826 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F06（九项整体验收矩阵）。

## RP-01 W4-4.1 第三批：F04 + F05（上轮，未准入）

- **F04 `CAP-RET-003`**：`authorize_return_receipt_resources()` 校验订单仓库/货主、全部请求行、
  原始 `Shipment → OutboundOrder` 归属、收货库位；在既有仓库独占锁内刷新并重判后，才创建
  `ReturnReceipt` 与过账。无原始发货的退货路径保持合法。
- **F05 `CAP-RET-005`**：`authorize_quality_release()` 校验来源身份/货主、库位仓库、HU 归属；
  锁内重判 `QUARANTINE` 状态后才执行既有守恒身份转换（目标继承货主/产品/批次/HU）。
- 新增 `tests/test_w4_4_1_returns.py` **13 项**真实 PG（合法收货入 QUARANTINE、无发货合法、
  跨货主/跨仓/错行拒绝、质量放行与拒绝、他人身份/跨仓/HU 越权拒绝、非 QUARANTINE 拒绝）。
- 全量 **backend 821 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F06（九项整体验收矩阵）。

## RP-01 W4-4.1 第二批：F02 + 收尾（上轮，未准入）

- **收尾**：活动 `CountScope` 追加 `authorize_count_range()`（整库位当前库存）并保留持久化事实授权；
  `StockHold.count_scope_id` 必须属本计划 scope、`StockHoldAllocation.identity_id` 必须等于其 hold 的 identity；
  `close/cancel` 锁内刷新后重判状态与业务条件。
- **F02**：新增 `authorize_count_recording`（活动 scope + 允许账外库存）、`authorize_count_variance`
  （差异↔结果 plan/库位/身份/数量一致）、`authorize_count_adjustment`（调整↔差异↔计划↔冻结），
  `post_adjustment(scope=)` 锁内授权后才释放与过账；`CNT-009` 审批与对象授权叠加。
- 错位冻结用例改为**显式 `ScopeViolation`** 断言。
- 全量 **backend 809 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F04、F05、F06（九项完整验收矩阵）。

## RP-01 W4-4.1 第一批：F01 + F03（上轮，未准入）

- **F01**：`authorize_count_plan()` 改为依据**持久化事实**（计划/范围/结果/差异/调整/冻结与冻结分配）
  判定货主与库位，不再依赖可空的 `CountScope.identity_id`；任一越权整单拒绝。
- **F03**：新增 `authorize_count_freezes()`；`close_plan(scope=)`/`cancel_plan(scope=)` 在既有仓库
  独占锁内「刷新 → 计划授权 → 冻结授权 → 释放/关闭」，已关闭提前返回同样先授权；无关质量冻结不受影响。
- 测试 `test_w4_4_counting_returns.py` 增至 **16 项**（+7）：部分授权下查询/关闭/取消均拒绝、
  全授权正常、历史计划按持久化事实拒绝、无关冻结保持、错位冻结不释放；拒绝后各事实字段不变。
- 全量 **backend 809 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。
- **仍未实施**：F02、F04、F05、F06。

## RP-01 W4-4.1（上轮：仅 §7）

- **完成**：OUT-003 交错测试新增 `after_commit` 回调——竞争事务 B 提交后、调用 A 恢复前采集快照，
  用例断言快照非空并与拒绝后事实逐字段比较。
- **未实施**：F01（盘点计划授权补强含冻结归属）、F02（CNT-002/003/009/010 关联链）、
  F03（CNT-010/011 冻结资源与事务边界）、F04（RET-003）、F05（RET-005）、F06（九项专项验收矩阵）。
  九项保持未准入，准入仍 **30 项**。
- 全量 **backend 802 passed**、contract 83、docs-check C1–C26。

## RP-01 W4-4 盘点与普通逆向接线（上轮，未准入）

- **CAP-CNT-001**（裁决：整库位语义不变）：`create_count_plan(scope=)` 在既有仓库独占锁内、
  创建计划/范围/`stock_hold` 之前完成整范围授权（仓库、每库位、库位内**全部库存货主**）；
  任一越权整项拒绝。
- 其余八项接线：`CAP-CNT-002/003/008/009/010/011` 经 `authorize_count_plan`（差异→计划）、
  `CAP-RET-003` 经 `authorize_return_resources`、`CAP-RET-005` 校验来源身份货主与目标库位仓库。
- 新增 `tests/test_w4_4_counting_returns.py` **9 项**真实 PG（单货主合法、混合货主部分授权拒绝、
  全授权成功、多库位任一越权整项拒绝、已存在他货主冻结仍阻断、空库位边界、跨仓查询拒绝、未准入）。
- **未完成（据实登记）**：其余七项暂无专项 PG 用例（已接线 + 全量回归通过）。
- 全量 **backend 802 passed**、contract 83、docs-check C1–C26；准入保持 **30 项**。

## RP-01 W4-4 前序收尾（上轮）

- **已完成**（W4-4 §2）：统一 `cancel_outbound_order` 幂等返回结构（`_cancelled_response`）；
  OUT-003 交错快照时点改为"B 提交后、A 恢复前"；OUT-004 删除无效 `StockLedger count >= 1` 断言，
  改为前后字段比较；准入闸门恢复 READ/WRITE/HIGH_RISK 三类未准入代表（`CAP-INV-015`/`CAP-CNT-002`/
  `CAP-INV-016`），无 `skip`。
- **未实施**：9 项（`CAP-CNT-001/002/003/008/009/010/011`、`CAP-RET-003/005`）**未接线**，
  准入保持 **30 项**。
- **Design Blocker（`CAP-CNT-001`）**：`count_service.create_count_plan` 在授权前按**整库位**生成
  `StockHold` 冻结；若库位含他货主库存，"不过滤=越权冻结 / 过滤=改变整库位盘点语义"二者不可兼得，
  需裁决后实施。
- 全量 **backend 793 passed**、contract 83、docs-check C1–C26。

## RP-01 W4-3-ADMIT 四项出库/移动正式准入（上轮）

- `ADMITTED_CAPABILITIES` **26 → 30**：新增 `CAP-OUT-003`、`CAP-OUT-004`、`CAP-OUT-008`、
  `CAP-TASK-011`；未准入 **15**。
- **A**：拣货两分支在锁内同时执行 `authorize_task()` + `authorize_task_outbound_resources()`；
  新增「等待期间目标库位被替换为越权库位 → 拒绝且无过账」交错反例。
- **B**：取消在锁内先授权，再按 `shipped_qty > 0` 重判（不以状态替代）；新增「部分发货
  （订单状态非 shipped）→ 拒绝」交错反例；幂等响应结构未变。
- **C**：OUT-003 交错用例的无效 count 断言替换为事务 B 提交后的字段级快照比较；旧无结论 hook 已删除。
- 测试 `test_w4_3_outbound_movement.py` **35 项**，全部切至普通生产 `CapabilityClient`；
  全量 **backend 792 passed**（1 skipped）、contract 83、docs-check C1–C26。

## RP-01 W4-3.3 事务授权与状态一致性收口（上轮，未准入）

- **R01**：`cancel_outbound_order` 所有成功返回（含已取消幂等）**之前**先授权；未授权主体重复取消
  已取消订单 → 拒绝；合法重复取消仍 `cancelled` 且无副作用。
- **R02**：四个 Service 在**锁内**重新读取并重判业务条件——`reserve_order` 重算 pending 与早退、
  `confirm_pick_line` 重验任务/行状态、`post_pick_task` 重建 `actionable`、`cancel_outbound_order`
  重判 `cancelled`/`shipped`；拣货锁内复用 `authorize_task()` + 出库资源授权；补
  `TaskLine.hu_id == allocation.hu_id` 一致性。
- **确定性交错测试**：monkeypatch 拦截 `outbound_service.acquire_scope_lock`，独立 Session B 提交变化后
  继续同一调用，覆盖 OUT-003（关联越权变化）、OUT-004（任务行资源变化）、OUT-008（状态变化）
  与 R01（未授权重复取消）；钩子触发次数有断言。
- 测试 `test_w4_3_outbound_movement.py` 增至 **33 项**；全量 **backend 791 passed**、contract 83、
  docs-check C1–C26；准入保持 **26 项**。

## RP-01 W4-3.2 事务内授权（上轮，未准入）

- **F03**：四个出库 Service 接受可信 `scope`，在**既有锁内**重新读取（`with_for_update` +
  `populate_existing` + `expire_all`）并执行共用授权后才做任何修改；handler 不再自带重复查询。
  加锁/授权位置与对应关系见矩阵 §二之十八。
- **F02**：`authorize_task_outbound_resources()` 校验 `task.source_type/source_id` 指向真实订单、
  仓库一致、每行 allocation 属于该订单；不再以"所有 allocation 同属一单"作为充分条件。
- **F01**：补 allocation/binding 的 `hu_id` 经 `authorize_hu()` 校验，以及
  `binding.outbound_line_id == allocation.order_line_id`。
- 新增 4 项真实 PG 测试（任务来源替换、来源订单不存在、allocation HU 跨货主、binding HU 跨仓）。
- **未完成（如实登记）**：§4 要求的双事务交错测试本轮**未产出通过用例**，Service 侧锁内二次授权
  源码可见但测试未稳定复现 → 作为待补验证缺口提交裁决。
- 全量 **backend 787 passed**、contract 83、docs-check C1–C26；准入保持 **26 项**。

## RP-01 W4-3.1 资源归属与集合一致性整改（上轮，未准入）

- **共用授权函数**：新增 `authorize_outbound_resources()`（order→line→allocation→group→slice + binding），
  由 `CAP-OUT-003/004/008` 共用；`authorize_task_outbound_resources()` 供拣货使用（逐任务行解析
  分配/订单、断言单一订单）。
- **F01 取消**：覆盖已拣货（反向过账+释放）与未拣货（分配释放）两条路径；`ReservationGroup` 以
  `source_type='outbound_allocation'` + `source_id==allocation.id` 证明**确为该分配的认领**，
  而非同仓/同货主/同身份的相似认领。
- **F02 拣货**：任务行 → allocation → outbound line → group → slice 全链校验，确认与过账两分支均前置。
- **F04**：合法位移精确断言 `TaskTransit` 的 identity/来源/目标/数量与 `quantity_source`，
  并验证在途保护使来源 `allocatable < on_hand`。
- 测试 `test_w4_3_outbound_movement.py` 增至 **25 项**；拒绝用例使用**字段级快照**（订单/行/分配/绑定/
  组/切片/按 `location_id+identity_id` 的余额/流水）比较，不只比较行数。
- 全量 **backend 783 passed**、contract 83、docs-check C1–C26；准入保持 **26 项**。

## RP-01 W4-3 出库与移动执行授权接线（上轮，未准入）

- 接线四项（**未准入**，保持 26 项）：
  - `CAP-OUT-003`：订单授权 **+ 逐个分配对象**（身份货主 == 订单货主、库位 == 订单仓库），早于预占写入；
  - `CAP-OUT-004`：`authorize_task()` 先行，早于确认、预占变化与过账；
  - `CAP-OUT-008`：订单授权 + 每个 `StagingBinding` 的身份/库位/分配一致性，早于反向过账与预占释放；
  - `CAP-TASK-011`：`authorize_task()` 先行，早于 `TaskTransit`、执行记录与状态变更。
- 新增 `tests/test_w4_3_outbound_movement.py` **16 项**真实 PG（2 仓 × 2 货主 × 同 SKU）：
  合法调用、缺权限/缺 scope、跨仓、跨货主、**关联对象越权（订单内分配/绑定指向他货主）**、
  混合货主任务整笔拒绝；拒绝后单据/分配/预占/在途/流水/余额均不变。
- **前序测试收尾**：`test_capability_path_reauthorises_after_the_first_check` 删除无效断言，
  改为在独立事务释放后、返回 Handler 前取事实快照并逐项比较，区分合法取消与拒绝副作用。
- 全量 **backend 774 passed**、contract 83、docs-check C1–C26。

## RP-01 W4-2B-ADMIT 四项任务生命周期正式准入（上轮）

- **批准依据**：W4-2B 核心实现通过独立源码审查（基线 `45deaec`）。
- `ADMITTED_CAPABILITIES` **22 → 26**：新增 `CAP-TASK-008`、`CAP-TASK-010`、`CAP-TASK-009`、
  `CAP-TASK-004`；**未准入 23 → 19**。
- **授权规则统一**：`authorize_putaway_demands()` 保留仓库检查与候选查询，逐行授权统一委托
  `authorize_putaway_demand_rows()`；规则、异常语义、候选集合语义不变。
- **真实能力路径交错验证**：新增确定性测试（测试专用钩子，不改生产接口）——handler 初步授权通过后
  以独立事务释放 B 货主 Demand → Service 锁内重新授权 → 整批拒绝；A/B Demand 均 `pending`、
  无新任务/行/执行记录、无库存变动。
- 四项专项测试切换为**普通生产 `CapabilityClient`**；准入断言 26/19；F01/F02 专项（幂等、认领保护、
  重新生成、并发编号、锁内授权）全部保留。
- 全量 **backend 758 passed**、contract 83、docs-check C1–C26。

## RP-01 W4-2B.4 锁内授权与并发验收（上轮，未准入）

- **授权集合 = 认领集合**：新增 `authorize_putaway_demand_rows()`（复用同一授权规则），
  `create_putaway_tasks(..., scope=)` 在**独占锁内、候选集合确定后、任何修改前**对实际候选逐条授权；
  任一越权整批拒绝。handler 的 `_require_scope()` 传入 Service，原校验退为快速失败。
  `None`/`[]` 语义、事务边界、锁机制、编号系统均未变。
- 新增/扩展 `tests/test_w4_2b3_concurrent_claims.py` 至 **6 项**：场景 A（授权快照后 B 的 Demand 退回
  pending → 锁内重新授权拒绝、零任务）、场景 A'（正式能力路径隔离）、场景 B（同一收货单两 Demand、
  两独立连接 + 屏障并发生成 → 编号不同且同收货单可追溯、各 Demand 单认领者、无唯一约束异常、
  无孤立任务、线程正常结束），并保留同一 Demand 竞争与顺序闭环测试。
- 全量 **backend 757 passed**、contract 83、docs-check C1–C26；准入保持 **22 项**。

## RP-01 W4-2B.3 F01.3 与 F02 并发收口（上轮，未准入）

- **F01.3**：`cancel_task` 始终先 `authorize_task()`；任务已 `cancelled` 时授权通过后**直接**走
  既有幂等返回，不再校验历史 Demand 的当前认领（避免新任务认领后误阻断）。越权/缺权限仍被拒。
  认领校验仅在 `release_demand=True` 时执行，`release_demand=false` 不被误阻断。
- **F02 并发**：`create_putaway_tasks` 在**候选查询之前**取 `acquire_scope_lock(warehouse_id)`
  （**EXCLUSIVE** 事务级 advisory lock，既有机制），覆盖「读 pending → 认领 → 分配编号」，
  并对候选行加 `FOR UPDATE`。仅一把锁键，无反向顺序。
- 新增 `tests/test_w4_2b3_concurrent_claims.py` **3 项**：两独立连接 + 屏障并发（同 Demand 单认领者 /
  同仓两收货单编号不冲突且无唯一约束异常与孤立任务）、顺序闭环回归。
- 全量 **backend 754 passed**、contract 83、docs-check C1–C26；准入保持 **22 项**。

## RP-01 W4-2B.2 F01/F02 收口（上轮，未准入）

- **F01.1**：认领状态集合改为**复用领域 `TASK_OPEN`**，`paused`/`exception`/`partially_posted`
  任务不再隐式失去认领；`cancelled`/`closed`/`abandoned`/`posted` 仍视为历史。
- **F01.2**：新增 `_assert_own_demand_claims()`，在取消**任何**状态/行/`TaskExecution`/Demand
  修改之前对全部行校验（释放点仅留廉价复核）——直接调 Service 被拒后无需 rollback 即零副作用。
- **F01.3**：已取消任务重复取消保持幂等，且不释放新任务认领。
- **F02**：新增 `_next_task_no()`，同收货单重复生成时编号递增（`-1`/`-2`/`-3`），保留历史任务编号
  与收货单可追溯性；不删历史、不动唯一约束、不加字段/迁移；生成在既有仓库写锁内完成。
- 新增 **8 项**真实 PG 测试（三种 open 状态认领保持、Service 拒绝零副作用、多行最后一行失败、
  能力路径 generate→cancel→regenerate→cancel、重复取消幂等、编号唯一可追溯）；
  全量 **backend 749 passed**、contract 83、docs-check C1–C26。准入保持 **22 项**。

## RP-01 W4-2B.1 取消任务的 Demand 认领归属整改（上轮，未准入）

- **缺陷复现**：`PutawayDemand` 无认领列，认领由 `TaskLine.putaway_demand_id` 表达；原
  `CAP-TASK-009` 只比 `identity_id`/`warehouse_id`，同仓同货主同 Identity 但被**另一存活任务**
  认领的 Demand 会被错误释放。
- **修复**：新增 `task_service.demand_claiming_tasks()`（存活任务状态
  `created/assigned/in_progress/confirmed` 的引用者）；`cancel_task` handler 在授权阶段核对
  `claimants - {task.id} == ∅`，service 释放点再做一次同判据纵深守卫（`TaskStateError`）。
  不加字段、不加迁移；已取消/关闭任务的旧行不计入认领，重新生成任务不受历史引用阻断。
- **新增 4 项真实 PG 测试**（同仓同货主同 Identity 他人认领不释放 / 合法取消释放自身 /
  取消后重新生成 / 拒绝后任务·行·执行记录·Demand·库存全不变）；全量 **backend 741 passed**、
  contract 83、docs-check C1–C26。
- **另登记既有缺陷 F-02（未修）**：`task_no` 由 `receipt_no` 派生，同一收货单取消后重新生成任务
  会撞 `uq_warehouse_task_no`；与本次整改无关，待裁决。
- 准入保持 **22 项**；未改 Posting Core/状态机/迁移；未实施 `CAP-TASK-011`。

## RP-01 W4-2B 任务生命周期写能力授权接线（上轮，未准入）

- 四项统一复用 `authorize_task()`（不重写弱化版）：`CAP-TASK-008` 分配、`CAP-TASK-009` 取消、
  `CAP-TASK-010` 行确认、`CAP-TASK-004` 恢复。
- 额外校验：`CAP-TASK-010` 的 `to_location_id` 必须存在、在授权仓库**且**在任务自身仓库内；
  `CAP-TASK-009` 释放需求须逐行核对 `PutawayDemand` 的 identity/warehouse 归属，避免释放
  非本任务资源。
- 新增 `tests/test_w4_2b_task_authorization.py` **15 项**真实 PG（2 仓 × 2 货主 × 同 SKU）：
  合法分配/确认/取消/恢复、第二行他货主拒绝、HU 跨货主拒绝、越权目标拒绝（含双仓授权仍拒）、
  挂他人需求的 claim 拒绝、非法状态转换仍由原状态机拒绝；拒绝后任务/行/执行记录/余额/流水不变。
- 全量 **backend 737 passed**、contract 83、docs-check C1–C26；**准入保持 22 项**（四项未准入，
  用 `TestAdmissionClient` 实例隔离）。

## RP-01 W4-2A-ADMIT 三项基础写能力正式准入（上轮）

- **批准依据**：W4-2A.1 获 ChatGPT 独立复审 **PASS**（基线 `c03c4a5`）。
- `ADMITTED_CAPABILITIES` **19 → 22**：新增 `CAP-MD-008`、`CAP-IN-010`、`CAP-RET-001`；
  **未准入 26 → 23**。
- 生产路径验收（普通 `CapabilityClient` + `StaticTokenVerifier`）：三项合法可调用并写入真实事实；
  缺权限/跨仓/跨货主/关联错配均拒绝且事实不变；`CAP-IN-010` 拒绝差异**无需额外审批**；
  退货创建**不产生库存过账**；其余 23 项仍被拒；原 19 项保持可用。
- W4-2A 专项测试切换为普通生产 client（原 25 项正反例全部保留），准入断言更新为 **22/23**。
- 全量 **backend 722 passed**、contract 83、docs-check C1–C26。

## RP-01 W4-2A.1 客户退货关联对象完整性收口（上轮）

- **R01**：`CAP-RET-001` 补 `shipment.warehouse_id == origin.warehouse_id == payload.warehouse_id`
  三方一致校验（原仅比 origin 与 payload）。
- **R02**：逐条 `shipment_line_id` 校验完整身份链——属于指定 Shipment、身份存在、
  身份货主 == 来源订单货主、身份商品 == 退货行商品、`StagingBinding` 属于本单明细、
  `ShipmentLine.identity_id == StagingBinding.identity_id`；全部检查早于
  `create_return_order`；无 Shipment 路径保持原规则。
- 测试 `test_w4_2a_write_authorization.py` 增至 **25 项**，新增 7 项 R01/R02 真实 PG 反例，
  并核对 `ReturnOrder`/`ReturnLine`/`StockLedger`/`StockBalance` 事实不变（不只断言异常）。
- 全量 **backend 713 passed**、contract 83、docs-check C1–C26；准入保持 **19 项**。

## RP-01 W4-2A 三项基础写能力授权接线（上轮，未准入）

- **`CAP-MD-008`**：创建 Zone 前校验 `Warehouse` 真实存在且在授权仓库集合内；Zone 为共享
  主数据，**不虚构 owner 维度**。
- **`CAP-IN-010`**：按 `ReceiptVariance → Receipt → InboundOrder` 解析真实归属，并校验
  `receipt_line_id` 属于该 Receipt；多货主授权仍按对象判定；拒绝差异沿用原业务规则（不新增审批）。
- **`CAP-RET-001`**：校验 `warehouse_id`/`owner_id` 在范围；指定 `shipment_id` 时校验
  `Shipment → OutboundOrder` 的仓库与货主与新单一致；指定 `shipment_line_id` 时必须属于该
  Shipment 且商品与退货行一致；全部校验**早于**创建单据。无 Shipment 路径保持原规则。
- 新增 `tests/test_w4_2a_write_authorization.py` **18 项**真实 PG（2 仓 × 2 货主 × 同 SKU），
  含正常/拒绝/关联错配/零副作用；全量 **backend 706 passed**、contract 83、docs-check C1–C26。
- **准入保持 19 项**（三项未准入，测试用 `TestAdmissionClient` 实例隔离）；未改契约权限/Schema、
  Posting Core、状态机、迁移，未触碰其他 42 项。

## RP-01 W4-1B.1 发货前置校验与过账顺序（上轮）

- **F-01 关闭**：`outbound_service.ship()` 新增 `_prepare_shipment()` 整批前置校验——
  Shipment/Order 仓库一致、binding→line→order 链、身份存在且**货主 == 单据货主**、
  分配存在且属于本单明细、分配身份 == 绑定身份、预留组确为本单该分配的认领、
  非空 HU 货主/仓库与单据一致、`binding.remaining >= qty`、多行共享预留**净额扣减**。
- **执行顺序改为「先验证后过账」**：Phase 1 全批校验并一次性规划预留切片（`with_for_update()`，
  按 id 升序）；Phase 2 才 `post()` + 按已规划切片履行预留。任一行失败 → **零 Posting**，
  不再依赖调用方 `rollback()`。
- 新增 `tests/test_w4_1b1_ship_authorization.py` **11 项**真实 PG 验收（事实级断言
  `StockLedger`/`StockBalance`/`PostingCommand`/`ReservationAllocation`/`StagingBinding`/`Shipment`）。
- 全量 **backend 688 passed**、contract 83、docs-check C1–C26；**准入保持 19 项**；
  未改 Posting Core / 迁移 / 其他 Capability。

## RP-01 W4-1B 已准入 13 项深度安全复核（上轮）

- 新增 `docs/security/rp01-w4-1b-13-capability-review.md`：10 项不变量核对矩阵 +
  13 项逐项链路（Contract→Handler→Service→DB→响应，含代码行号）+ 证据 + 并发据实说明。
- 新增 `tests/test_w4_1b_capability_review.py` **16 项**真实 PG 正反例：`include_nested`
  不放大授权、双维不跨货主汇总、同时持有两货主仍拒绝错配 HU、多行任务第二行越权拒绝、
  拒绝后事实不变、审计不含他人 owner。
- 发现并**提交裁决**（未自行改规则）：**F-01** `CAP-OUT-005` 未显式校验绑定身份货主
  （被预留履行规则兜底，不可达）；**O-01** `Product.owner_id` 无授权规则（观察）。
- 并发：写路径使用 `acquire_scope_lock` / `_lock_target_locations` / `with_for_update()`；
  **单线程测试不证明并发安全**（并发证据仍在 `test_concurrency.py`）。
- 全量 **backend 677 passed**、contract 83、docs-check C1–C26；**准入名单保持 19 项**。

## RP-01 W4-1A-ADMIT 六项只读正式准入（上轮）

- **批准依据**：W4-1A.2 获 ChatGPT 独立审核 **PASS**（基线 `4c73c32`）。
- `ADMITTED_CAPABILITIES` **13 → 19**：新增 `CAP-IN-005`、`CAP-IN-009`、`CAP-OUT-009`、
  `CAP-PA-006`、`CAP-RET-006`、`CAP-TASK-012`；**未准入 32 → 26**。
- 生产路径验收使用**普通 `CapabilityClient` + 真实验证 context**（非测试装配）：六项合法可调用、
  缺权限拒绝、跨货主/跨仓仍拒绝或 SQL 隔离、列表与单对象一致、逆向单据不得混合货主、
  拒绝后事实不变、其余 26 项仍被拒。
- 全量 **backend 661 passed**、contract 83、docs-check C1–C26；未改 Posting / 状态机 / 迁移。

## RP-01 W4-1A.2 授权规则一致性整改（上轮）

- **R01**：任务列表 SQL 的 HU 校验增加 `HU.warehouse_id == WarehouseTask.warehouse_id`
  （不再只校验"属于授权仓库集合"），与 `authorize_task()` 判定一致。整改中发现原 HU 一致性
  子查询因隐式关联失效（SQLAlchemy 把 `task_line` 加入子查询 FROM），已改显式 `.correlate()`。
- **R02**：`CAP-RET-006` 逆向单据强制**单一货主**（`len(owners) != 1` → 拒绝），有收货单时
  还要求行货主集合等于收货单货主；同时持有 X+Y 的主体不再能看到混合货主单据。
- 测试 `test_w4_read_authorization.py` **48 项**；全量 **backend 657 passed**、contract 83、
  docs-check C1–C26。**准入仍为 13 项。**

## RP-01 W4-1A.1 只读安全与兼容性收口（上轮）

- **F01**：删除 `security._TEST_ADMISSION` 全局放行；`require_admission()` 只读正式 allowlist；
  新增实例级 `CapabilityClient.check_admission()`；测试改用 `testing.TestAdmissionClient`
  实例级覆盖（不修改全局，生产环境拒绝创建）；构造函数无绕过参数。
- **F02**：`WarehouseTask` SQL 谓词改为 `EXISTS/NOT EXISTS` 全覆盖（仓库、至少一行、identity 货主、
  来源/建议/实际库位、HU 归属一致性）；与 `authorize_task()` 语义一致。
- **F03**：`CAP-RET-006` ReverseDocument 逐行 identity/库位/HU/原收货单一致性，无收货单亦不跳过，
  空行与缺失对象 fail-closed。
- **F04**：恢复 `CAP-IN-005` 三分支返回契约（`receipt` / `inbound_order` / `pending_putaway`）。
- 测试：`test_w4_read_authorization.py` 增至 **52 项**；全量 **backend 651 passed**、contract 83、
  docs-check C1–C26。**准入仍为 13 项，六项未开放。**

## RP-01 W4-1A 六项只读授权接线（上轮）

- 接线 6 项只读：`CAP-IN-005`、`CAP-IN-009`、`CAP-OUT-009`、`CAP-PA-006`、`CAP-RET-006`、
  `CAP-TASK-012`。列表查询在 **SQL** 过滤（`DataScope` 谓词：`PutawayDemand`、`ReceiptVariance`、
  `WarehouseTask`（混合货主任务对部分授权者不可见））；复合视图用 `assert_related_owner`
  整单拒绝；任务类先 `authorize_task()` 全对象校验。
- 服务新增 `scope=` 参数（`pending_putaway`、`open_variances`、`open_tasks`），内部业务调用
  行为不变，handler 强制传 scope。
- 新增 `tests/test_w4_read_authorization.py` **27 项**（2 仓 × 2 货主 × 同 SKU、混合任务、
  跨货主单据）；全量 **backend 631 passed**、contract 83、docs-check C1–C26。
- **准入未变更**：`ADMITTED_CAPABILITIES` 仍为 13 项；六项通过 `test_admission`
  受控装配验证（仅测试进程，生产禁用），**等待独立复审后再单独批准准入**。

## RP-01 W4-0 授权矩阵归档与安全准入门槛（上轮）

- 新增 `docs/security/rp01-w4-authorization-matrix.md`：五类检查区分（动作权限 / 范围 /
  对象关联 / 查询过滤 / 审批 / 安全准入）、45 项逐项授权关系、W4-0～W4-5 批次与验收边界、
  四项特殊限制、暂不可执行路径、Design Blocker **DB-1～DB-4**（批次归属未逐项指定、
  归属维度未指定、`CAP-CNT-001` 冻结先于授权、整仓重建无货主参数）。
- 实施安全准入门槛：`security.ADMITTED_CAPABILITIES`（frozenset，13 项）+
  `require_admission()`；可信路径上其余 **32 项在 Handler 前拒绝**（`CAPABILITY_NOT_ADMITTED`，
  403 固定文案 + 独立审计）；**准入 ≠ 授权**，已准入能力仍执行对象授权与审批。
- 新增 `tests/test_capability_admission.py` **11 项**；全量 **backend 609 passed**、contract 83、
  docs-check C1–C26。
- **仅 W4-0 授权**：W4-1～W4-5 未开始；未改任何契约权限集合或业务语义；无迁移。

## RP-01 W4 授权接线事实核对（上轮，Inventory Only）

- 新增 `docs/security/rp01-w4-capability-inventory.md`（704 行）：45 项能力逐项记录
  动作权限 / Side Effect / Handler / 调用 Service / 引用对象 / 是否已调用 W3 授权 /
  审批绑定 / 测试位置 / 未授权对象关系 / Design Blocker。
- 客观统计：**已接线 13 / 未接线 32**；HIGH_RISK 6；READ 10 项中仅 3 项接线；
  `backend/tests/` 中 **22 项**能力 ID 无任何引用。
- Service 层 218 个模块级函数仅 4 个带 `scope` 形参（其中 2 个私有）。
- **本轮只做事实核对**：未改业务代码/测试、无迁移、未做任何 45 项接线，
  不定义新授权规则；等待授权矩阵设计。

## RP-01 W3 对象授权与数据作用域（上轮）

- 新增 `security/authorization.py`：`require_action` / `require_warehouse_scope` / `require_owner_scope` /
  `authorize_object(s)` / `scoped_query` / `DataScope`（SQL 谓词下推，空范围即拒绝，**未注册模型默认拒绝**）。
- **重新开放** `/v1/stock/balances`（按 context 范围在 SQL 中过滤）；接入 11 项契约 + 3 条只读路径
  （`CAP-MD-001`/`CAP-INV-014`/`CAP-HU-007`）与 11 条写路径的真实对象授权。
- 错误语义统一：401 / 404（不存在或越权，不可区分）/ 403（范围内动作不允许），公共文案固定，
  详细诊断只进日志（`api/errors.py`）。
- 真实 PG 测试（2 仓 × 2 货主 × 同 SKU）**14 项**；全量 **backend 566 passed**、contract 83、docs-check C1–C26。
- **W3.1 一致性整改（W3-F01～F04）**：库存（余额/流水）**必须双维度**（仓+货主，单维即拒绝）；
  `/v1/stock/balances` 前置 `require_action("stock.read")`；任务授权改为 `authorize_task()`
  覆盖**全部行**的货主/库位/HU（删除 `limit(1)`，空行或缺失 identity 即拒绝）；
  新增 `authorize_transfer_order()` 与 `authorize_putaway_demands()`。
  真实 PG 安全测试 **33 项**，全量 **backend 585 passed**。
- **W3.2 关联对象收口（W3-R01～R03）**：任务 `actual`/`suggested` 目标库位**各自**授权（不再 `or` 短路）；
  新增 `authorize_hu()` 校验 HU 存在性、作用域、与行 identity 货主一致、与业务对象仓库一致
  （调拨按**源**仓判定）；`authorize_putaway_demands()` 候选集与 `create_putaway_tasks()` 逐条对齐
  （`[]` 不再被扩大为全部）。安全测试 **46 项**，全量 **backend 598 passed**。
- **W4 边界**：完成授权接线的为 11 项契约 + 4 条路径（正常与拒绝闭环均有真实 PG 证据）；
  其余（`CAP-OUT-003/004/008`、`CAP-CNT-*`、`CAP-RET-*`、`CAP-INV-015/016`、
  `CAP-TASK-*` 其余、各查询类）**不得视为安全就绪**。

## RP-01 W2 可信上下文与受控调用（上轮）

- 新增 `backend/src/factoryflow/security/`（principal/context/verifier/拒绝审计）与
  `api/deps.py`；`/v1/stock/balances` **W2 一律不返回业务数据**（匿名 401、已认证 404）；
  `CapabilityClient` 新增 `context=` 受控路径，`granted=` 在 **production 拒绝**；新增 `_check_scope` 基础守卫。
- 9 项安全测试（W2-S01～S09）+ 全量回归 **backend 536 passed**；**未加迁移**（`0018` 未授权）。
- **W2.1 边界加固（W2-F01～F03）**：`is_verified_context()` 严格校验（排除子类与
  `object.__new__` 绕过）；`context=` 与 `granted=` 互斥（歧义即拒绝）；审计主体由 context
  派生、`caller` 冲突即拒绝、委托链保留；匿名 401 在独立事务写拒绝审计（无令牌）。
- **W2.2 委托边界（W2-F04）**：`delegated_by` 仅为声明；无**受信任委托记录**则 fail-closed
  拒绝签发；有效权限与仓库/货主范围取**交集**，代理不得超过委托人；审计 `delegation` 仅留痕。
  审计写入故障改为发出 `authentication_denial_audit_failed` 诊断（仍 401、零数据、无令牌）。
  安全测试 **25 项**，全量 **backend 552 passed**。
- W3（行级授权）/W4（45 项闭环）/W5 未开始；45 项契约中仅 `CAP-MD-001` 有受控调用测试。

## RP-01 W0+W1 安全审计与契约（上轮）

- 新增 `docs/security/rp01-current-state-audit.md`（W0：真实入口核查 + 45 项风险矩阵
  R0×16/R1×17/R2×10/R3×2 + 影响评估 + 8 项测试计划）与
  `docs/security/rp01-identity-scope-contract.md`（W1：TrustedPrincipal / AuthorizationContext /
  四层权限模型 / 拒绝语义与审计 / G1–G9 映射）。
- **实测关键缺陷**：`GET /v1/stock/balances` 无认证无过滤（R0 匿名全量读取）；
  无鉴权中间件；`granted` 由调用方构造传入；`CallContext` 无 warehouse/owner。
- 依 RP-01 §十，**仅授权 W0+W1**；W2～W5 未开始，RP01-G1～G10 均未满足。
- **W1 REWORK 修复（W1-F01～F04）**：新增「可信执行边界」（四类入口的允许/拒绝实例、
  数据对象 ≠ 已验证上下文、测试工厂与服务账户隔离）；新增「作用域规则」（空集合拒绝、
  显式 `*.global`、Delegation 交集、逐对象整批拒绝、参数缺失强制过滤、404 vs 403）；
  实施影响改为 **W2 仅上下文与受控调用 / W3 行级授权 / W4 45 项闭环**，`0018` 仅候选不授权。

## P0005-D 产品验收、研发路线与总收口（上轮）

- 归档 `docs/proposals/P0005-D.md`；新增 `docs/product/standard-wms-acceptance.md`
  （PS-01～PS-15 共 15 类产品场景 + 8 个独立验收维度 + AI-S01～AI-S12）、
  `docs/product/standard-wms-roadmap.md`（11 条主线 + RP-01～RP-15 候选包 + 并行/阻断 + 五级发行关口 + 6 项待裁决）。
- 收口 Handoff：`docs/handoffs/P0005-D.md` 与 `docs/handoffs/P0005.md`（Gate 1–6 逐项核验）。
- 结论：8 维度分列（能力 **49/75 = 65.3%**、场景 15/19 与 15/18、产品场景 **6 PASS / 5 PARTIAL / 4 GAP**
  （均限后端层）、交互 0、安全 0、集成 Mock-only、AI `READY = 0`、Copilot 0/12、发行工程未评估）；
  **首要研发投入 RP-01（G-6 可信身份与作用域）**。
- **D-F01～D-F04 定点整改**：场景统计以逐行为准（6/5/4）；新增证据层级表区分后端/端到端/审批/发行；
  `48%` 更正为 65.3%；RP-02 扩展覆盖 PS-05 与换装任务化；C26 增强为计算式校验。
- 未新增业务服务/迁移/UI/AI；未改 75 项口径；未启动任何编码阶段。

## P0005-C 产品操作体系与统一能力架构（上轮）

- 归档 `docs/proposals/P0005-C.md`；新增 `docs/product/standard-wms-execution-surfaces.md`
  （C1 操作矩阵 14 动作 / C2 Web+PDA / C3 统一入口 / C4 人工与 AGV 抽象 / 缺口 G-1～G-6）
  与 `docs/product/standard-wms-product-blueprint.md`（C5 五层蓝图 + 五项独立运行证明 + 路线依赖）。
- 结论：五面共用一套语义（扫码→确认→过账，唯一 `post()`）；`CapabilityClient` **不是**生产 Gateway；
  AI 沿用 `READY = 0`；**可信身份与作用域（G-6）影响全部操作面**。
- 未开发 UI/设备/Adapter；未改能力状态与契约；未改分母。

## P0005-B AI Copilot 架构与 Capability 准入（上轮）

- 新增 `docs/product/ai-capability-eligibility.md`：**45 项契约逐项审计**（脚本从注册表导出）。
  **安全准入复审后修正**：`READ_ONLY_ELIGIBLE` 10（全部 **NOT_READY**）、`APPROVAL_REQUIRED` 16、`HUMAN_ONLY` 19；
  **`READY = 0` / `NOT_READY = 45`**（由规则逐行复算，`docs-check` C25 校验）。
- 新增 `docs/product/ai-copilot-architecture.md`：执行链、10 项安全边界、知识/事实分离、
  Manifest→Tool 映射、12 个产品场景与路线依赖。
- 未接模型/未部署 MCP/未写 UI/未改业务服务与契约；未新增 CAP、未改 75 分母。

## P0005-A 产品能力基线与功能差距（上轮）

- 新增 `docs/product/standard-wms-capability-gap.md`：75 项逐项审计（ID／状态／业务含义／源码／测试／缺口／F 域／证据等级）
  + 12 项新增候选能力登记（区分"已有 CAP 缺口补全"与"Core 新候选"）。
- 未调整 STANDARD 分母（仍 75）；未新增业务代码／迁移／Copilot 原型。

## P0004.3-D 整体技术验收（上轮）

- **D1 复核下调 1 项**：`CAP-HU-002`（混装策略）IMPLEMENTED → **PARTIAL** —— 代码中不存在
  `HUType` 实体与 `mixing_policy` 校验，原 PASS 属过度声明。分母仍 75。
  调整后 `STANDARD` **49 IMPLEMENTED / 17 PARTIAL / 9 DESIGNED（65.3%）**。
- **D2 场景**：S-07 以真值验证转正（冻结 30 → 可用 70 → 分配仅得 70 → 解冻后 100）；
  S-03/S-14 记为 PARTIAL（记账已通过，混装拒绝 / 装箱流程未实现）；S-13 明确为**工程基线**、
  不计入业务场景。业务场景 **15/19**。
- **D3 风险登记 13 项**并按 CORE-CORRECTNESS / CORE-FUNCTIONAL-GAP / PLUGIN / ADAPTER /
  PRODUCTION-READINESS 分类；**无未修复 P0**。
- **D5 执行**：`make ci` 527 passed / contract 83 / capabilities 45 / docs-check C1–C23；
  `make acceptance` exit 0（逐键一致、六族不变量为空）；迁移 `0017 (head)`，未执行 M5。
- 三个判断分离：技术验收（满足）、Core 完整度（49/75）、部署就绪（**不具备**）。

## P0004.3-C 交付摘要（上轮）

- **C0** 两处测试证据加固（差异键用 `(location, identity)`；回滚断言改按唯一单号核验，删除无效 `>=0`）。
- **C1** 8 个真实多会话并发场景：同步屏障 + `pg_stat_activity` 采样证明事务重叠，
  终态以数据库为准（预占总量、逐键流水/余额、冻结+预占 ≤ 现货、HU 位置、唯一栈点/退货额度、命令幂等）。
  **C1-08 实测两仓库并行无锁等待**，登记为仓库分段锁的既有设计。
- **C2** 10 项跨业务一致性校验，每项均先证明干净数据为空、再注入故障证明能报出（逐键，不用总量替代）。
- **C3** `rebuild_balances` / `rebuild_reserved` 的 dry-run、幂等、授权 apply、漂移修复、流水不被改写。
- **修复 1 处 P1**：盘点负向调整过账前按归属释放本计划冻结，消除 `held > on_hand` 的合法序列矛盾。
- **C-F1 定点整改（P1）**：`post_adjustment` 不再释放整个 CountScope，只按身份释放本次调整对应的
  `StockHold`；scope 保持 active 直到计划关闭/取消；释放与过账同事务。并发重叠断言收紧为本测试 PID。
- 测试：backend **525 passed**（+23）、contract 83、capabilities 45、docs-check C1–C23；
  `make acceptance` exit 0。能力矩阵口径未变（`STANDARD` 50/75、契约 45、场景 14/19）。

## P0004.3-B 交付摘要（上轮）

- **B0 修复统一验收报告两处真实缺陷**：①`ledger_sum==balance_sum` 改为**逐键对账**
  （识别有流水无余额、有余额无流水、两键抵消、零余额 vs 缺失），`ok` 由逐键结果决定；
  ②冻结/在途统计改由**库位**关联过滤到同一仓库，六族不变量标注 `invariant_scope=global`。
  双仓与 ±10 抵消两类反例均已实测。
- **B1** 9 类失败/重复场景全部以真实 PG 验证（收货重复、同键异载荷、上架未过账、
  在途中断、接管后重复确认、拣货后发运失败、盘点批准未过账、退货重复收货、已发运撤销）。
- **B2** 提交前失败整事务回滚；提交后响应丢失用同键重试识别既有事实（不重复过账）。
- **B3** 已过账移库走守恒补偿（追加流水、原事实保留）；失败补偿无部分成功。
- 测试：backend **502 passed**（+16）、contract 83、capabilities 45、docs-check C1–C23；
  `make acceptance` exit 0。能力矩阵与场景口径未变（`STANDARD` 50/75、契约 45、场景 14/19）。

## P0004.3-A 交付摘要（上轮）

- 三个真实 PG 跨流程场景：A1 正向全链（200→140）、A2 正逆闭环（退货/质检/报废 →155）、
  A3 三方竞争（预占/冻结/移库/出库）与在途保护不重复扣减。
- **修两处跨流程缺陷**：部分整托移动会导致"同一托盘分处两地"（P0，改为受控拒绝 + 拆托路径）；
  `I-B5` 误将移库/拣货任务报为缺流水（限定 `kind='putaway'`）。
- 测试夹具改为真实过账（消除直接插 `stock_balance` 的 INV-A3 破坏）。
- 新增统一验收入口 `make acceptance`（`tools/wms-ops/acceptance_report.py`）：
  单据/任务/余额/流水/审计 + 六族不变量 + `ok` 结论，退出码即判定。
- **A-F5 定点修复（P0）**：移库保护改为以 **HU 完整内容**为单位，四个入口（建单/建任务/
  开始位移/过账）在写库存前拦截部分整托移动；跨仓 `IN_TRANSIT` 同样在入桶前校验。
- **A-F6**：跨仓过账的整托检查改用**当前实际过账来源**（在途桶），合法跨仓完成不再被误拒；
  双身份整托跨仓正例实测：源 0 / 桶 0 / 目标 80 / HU 在目标 / 流水守恒。
- 测试：backend **486 passed**（+10）、contract 83、capabilities 45、docs-check C1–C23；
  能力矩阵与场景口径未变（`STANDARD` 50/75、场景 14/19）。

## P0004.2-F F02 最终幂等补充（上轮）

- `receive_return()` 在入口**物化一次** `lines`，摘要与过账共用同一规范化输入
  （修复 generator 被消费两次的问题）。
- 摘要使用**有效批次**（逐行批次优先，否则请求级 `lot_code`），与实际 Posting 一致。
- 反例：`LOT-A` → `LOT-B` 同 `receipt_no` 被拒（余额/流水不变）；
  generator 输入正常产生 1 条收货事实与 1 条流水；请求级批次重放保持幂等。
- 测试：backend **476 passed**（+3）、contract 83、capabilities 45、docs-check C1–C23；
  五族不变量为空、`reconcile --check all` exit 0。

## P0004.2-F 最终收口整改（上轮）

- **F01 退货并发上限**：仓库锁 + `ShipmentLine` 行锁内重算有效退货需求；取消的退货单明确释放额度。
  反例：发运 40、两会话各退 30 → 仅一个成功，无孤立单据。
- **F02 收货幂等**：`return_receipt.request_digest`（迁移 `0017`）比对规范化请求；
  同 `receipt_no` 换订单/库位/行/数量 → 拒绝；余额与流水不变。
- **F03 质量转换边界**：`release_quarantine` 仅接受 `QUARANTINE` 来源；
  BLOCKED→AVAILABLE 与 AVAILABLE 库存均被拒，身份/余额/流水不变。
- **F04 归属校验**：退货单与发运的仓库/货主必须一致、退货行必须属于同一发运、
  逆向单据库位必须属于该仓库。
- 测试：backend **473 passed**（+8）、contract 83、capabilities 45、docs-check C1–C23；
  五族不变量为空、`reconcile --check all` exit 0。

## P0004.2-F 交付摘要（上轮）

- **E 三项修复**：正常关闭拒绝未处理差异（取消才是带差异收口路径）；`stock_hold.count_scope_id`
  使冻结只由本计划释放；I-E3 按过账命令核对。
- 6 张表（迁移 `0016`）：`return_order` / `return_line` / `return_receipt` /
  `return_variance` / `reverse_document` / `reverse_line`。
- 逆向语义：退货引用原发运（原单不改）、退货默认入 QUARANTINE、质检为守恒身份转换、
  供应商退货/报废为新的负向出向单据（报废强制审批）。
- 不变量 I-F1..I-F4；`CAP-RET-001~006` 契约 + 6 份帮助文档。
- 矩阵：契约 39 → **45**，`STANDARD` **50/75（66.7%）**，场景 **14/19**（S-09/12/17）。
- 测试：backend **465 passed**（+14）、contract 83、capabilities 45、docs-check C1–C23。

## P0004.2-E 交付摘要（上轮）

- **D 包防御性校验**：`ship()` 校验本单预占覆盖发运量；拣货/回源/发运缺 `reservation_group_id` 一律拒绝。
- 5 张表（迁移 `0015`）：`count_plan` / `count_scope` / `count_result` / `count_variance` /
  `count_adjustment`；task kind 增加 `count`。
- 五事实分离：冻结（StockHold）→ 实盘（不动余额）→ 差异（DB CHECK 保证 delta 派生）
  → 审批（真实 ApprovalGrant）→ 过账（唯一引擎，流水不可变）。
- S-19 并发：**PostgreSQL 部分唯一索引**保证同一库位仅一个有效盘点，无需"先查后建"。
- 不变量 I-E1..I-E5（含"已关闭计划不得残留冻结"）。
- 7 项契约 + 7 份帮助文档；契约 32 → **39**，`STANDARD` 分母仍 75。
- 矩阵：`STANDARD` **46/75（61.3%）**；**场景 11/19**（S-08、S-19 通过）。
- 测试：backend **451 passed**（+11）、contract 83、capabilities 39、docs-check C1–C23。

## P0004.2-D 定点整改（上轮）

- **F01 预占归属**：`_move_reservation_slice` 与 `ship()` 履约均按
  `OutboundAllocation.reservation_group_id` 限定，不再按（库位, 身份）扫全局。
  反例：A 预占 30 / B 预占 20 同键，B 拣发 20 后 A 仍准确保留 30。
- **F02 命令级幂等**：新增 `outbound_allocation_command`（迁移 `0014`），
  `outbound_allocation.command_ref` 去唯一约束。一次命令可产生多条分配；
  同载荷重放不新增、异载荷报 `IDEMPOTENCY_CONFLICT`；历史命令标记 `legacy:` 并拒绝重放。
  反例：需求 60 由两库位 20+40 形成 2 条分配并成功预占。
- **F03 发运归属**：`create_shipment`/`ship` 校验绑定→业务行→单据、身份与仓库。
  反例：A 的发运引用 B 的绑定 → 拒绝，库存与单据不变。
- 测试：backend **440 passed**（+6）、contract 83、capabilities 32、docs-check C1–C23；
  不变量为空、`reconcile --check all` exit 0。

## P0004.2-D 交付摘要（上轮）

- 7 张表（迁移 `0013`）：`outbound_order` / `outbound_line` / `outbound_allocation` /
  `staging_binding` / `shipment` / `shipment_line` / `packing_unit`；task kind 增加 `pick`。
- 五步分离：需求 → **业务分配（不动库存）** → 预占（钉住分配键）→ 拣货（守恒 BIN→STAGE）
  → 暂存绑定（与拣货同事务）→ 发运（仅 −q@STAGE）。
- 预占钉住 `pins`；短拣时预占按量拆片搬迁（`_move_reservation_slice`），未拣量仍留在 BIN。
- 不变量 I-D1..I-D7（含"STAGE 不得有无归属库存"）。
- 7 项契约（`CAP-OUT-001/002/003/004/005/008/009`）+ 7 份帮助文档；契约 25 → 32。
- 矩阵：`STANDARD` **39/75（52.0%）**；**场景 9/19**（S-05/S-06/S-18 通过）。
- 测试：backend **434 passed**（+13）、contract 83、capabilities 32、docs-check C1–C23。

## P0004.2-C 定点修复（上轮）

- **F01 同余额不得重复保护**：新增 `executable_quantity()` 作为唯一计算入口——
  `free_available = on_hand − reserved − held − 其他任务已保护的 FREE`；
  `RESERVED` 改用**未履约剩余**（`qty − fulfilled_qty`）。超出即拒绝启动并整事务回滚。
  新增聚合不变量 **I-C6**（保护总量 ≤ 现货、FREE 保护 ≤ 未预占现货）。
  反例：库存 100、A 保护 80 后 B 请求 80 → 拒绝；B 仍 `created`、0 保护、库存不动。
- **F02 部分已过账禁止直接取消**：`partially_posted` 走普通取消被拒，必须走补偿；
  补偿除反向过账外**显式释放未完成部分的保护**（`TaskTransit → CANCELLED` + `close_reason`
  + 审计 `released_protections`）。反例：行1 过账 20、行2 待确认 → 取消失败且已过账库存不变。
- **F01 补充（RESERVED 维度）**：`available_reserved` 扣除其他任务已建立的 RESERVED 保护；
  I-C6 增加 `RESERVED 保护 ≤ 有效预占剩余` 约束；反例：A 建立 RESERVED 40 后 B 请求同一 40 被拒。
- 测试：backend **421 passed**（+10）、contract 83、capabilities 25、docs-check C1–C23；
  两个不变量函数均为空、`reconcile --check all` exit 0。

## P0004.2-C 交付摘要（上轮）

- **开工定点修复**：混放规则改为对**整托全部身份**判断（两批次托盘不得进 `single_batch`）；
  整托覆盖改为**按身份逐一核对**（总量相等不再算数）。
- **移库单据与任务**：`transfer_order` / `transfer_line` / `task_transit`（迁移 `0012`）；
  任务状态新增 `paused / exception / partially_posted / abandoned`。
- **在途保护三来源**：`FREE` 加保护、`RESERVED` 不重复扣减、`IN_TRANSIT` 过账进真实桶；
  一行可拆两条记录（唯一键含 `quantity_source`，修正 §6.4 的不可表达情形）。
- **执行 ≠ 到达**：开始位移即保护；中断不释放；超时 `concludes_arrival=false`；
  丢失需审批 + `StockHold`；已过账只能 `compensate`（4 条流水净零）。
- **预占随库存迁移**（S-15）：源 `0/0` → 目标 `100/40`，全仓可用 60 不变。
- 6 项契约（`CAP-MV-001/002/003`、`CAP-TASK-004/011/012`）+ 6 份帮助文档；
  契约 19 → **25**，`STANDARD` 分母仍 75。
- 覆盖矩阵：STANDARD **28/75 IMPLEMENTED（37.3%）**；**场景验收 6/19**（S-01/02/04/10/15/16）。
- 测试：backend **411 passed**（+16）、contract 83、capabilities 25、docs-check C1–C23。

## P0004.2-B 定点修复（上轮）

- **F01 混装托盘整体搬运**：整 HU 判定改为以 **HU 完整内容**（所有身份余额之和）为准，
  并要求同一 HU 的全部任务行指向**同一目的地**；不覆盖全量或目的地不一致一律拒绝
  （提示先拆分/换装）。一次 `hu_service.move` 搬完整托，全部行同步 `posted`、需求同步 `done`。
  容量按**整托总量**校验（避免"30 装得下 + 20 装得下 ⇒ 50 装得下"）。
  反例：HU-001 = LOT-A 30 + LOT-B 20 → DOCK 0、BIN 50、两身份正确、HU 在 BIN。
- **F02 并发容量保护**：过账改为 **仓库 scope 锁（exclusive）→ 按 id 升序的库位行锁 →
  重新校验容量/混放 → 过账**。实测发现原实现"shared 仓库锁 + `hu_service.move` 内部
  exclusive"构成 shared→exclusive 升级，**并发下会死锁**，本次一并消除（未改任何 timeout）。
  反例：两会话同时向容量 100 的空位上架 60 → 恰好一笔成功，库位 60、被拒任务仍 `confirmed`。
- 新增不变量 **I-B7 capacity-exceeded**（全库扫描，任何路径放超都会被报告）。
- 测试：backend **395 passed**（+6）、contract 83、capabilities 19、docs-check C1–C23。

## P0004.2-B 交付摘要（上轮）

- **A 包遗留修复**：`receipt_hu_allocation` 唯一键加 `identity_id`（迁移 `0010`），
  同 HU 多批次不再合并；迁移先校验 allocation 与 ledger 一致，不一致即中止。
- **任务基础 4 张表**（迁移 `0011`）：`warehouse_task` / `task_line` /
  `task_execution` / `task_evidence`；执行中立、`confirmed` 与 `posted` 两时间戳、
  建议库位与实到库位两列。
- **上架闭环**：`putaway_demand` → 任务 → 分配 → 开始 → 确认（不写库存）→ 过账（守恒移库）。
  整 HU 移动复用 `hu_service.move`，无第二套库存引擎。
- **放置校验**（确认+过账各一次）：容量 / 混放 / 可分配 / 堆叠可达 / 身份一致 / 来源充足。
- **6 项新契约**（CAP-PA-004/005/006、CAP-TASK-008/009/010）+ 6 份帮助文档；
  契约 13 → 19，STANDARD 分母仍 75。
- 覆盖矩阵：STANDARD **23/75 IMPLEMENTED（30.7%）**；**S-01 PASSED**（场景验收 2/19）。
- 测试：backend **389 passed**（+22）、contract 83、capabilities 19、docs-check C1–C23。

## P0004.2-A 审核整改（上轮）

- **F01/F02**：需求余量唯一权威改为 `inbound_line`（行锁内计算），多收货单共享额度；
  真 PG 双会话并发验证"不会各自吃满"。
- **F03**：`command_ref` 相同但载荷不同 → `IDEMPOTENCY_CONFLICT`；命令级 advisory lock
  序列化并发重放，重放不重复过账/不重复加实到/不重复生成差异。
- **F04**：超收差异保留原始 `hu_id/identity_id/lot/quality`，接受时按真实身份过账并生成
  同身份待上架需求；无身份的差异拒绝接受（DB CHECK 兜底）。
- **高风险绑定**：契约声明 `approval_scope_fields`，grant 未绑定被调对象即拒绝。
- **F05**：能力覆盖率与可执行契约数量分开统计；矩阵分母恢复 75；新增 `docs-check` C23
  防止"操作入口"再次抬高分母。
- 新增五元组证据工具 `tools/wms-ops/inbound_evidence.py`（单据/任务/余额/流水/审计）。
- 迁移 `0009`（差异身份字段 + 请求 digest + CHECK）。**未**触及 B～F。

## P0004.2-A 交付摘要（上轮）

- 新增 8 张表（迁移 `0008`）：`inbound_order` / `inbound_line` / `receipt` / `receipt_line` /
  `receipt_hu_allocation` / `receipt_confirmation` / `receipt_variance` / `putaway_demand`。
- 业务语义：**需求 / 实到 / 入库三个数量分离**；超收只入需求余量、余额转差异；
  短收必须授权关闭；接受超收需服务端核验的 `ApprovalGrant`；收货 ≠ 上架。
- 新增 7 项能力契约（CAP-IN-005…011，其中 CAP-IN-011 为 **high_risk**）+ 7 份帮助文档。
- 标准种子（`make seed`，幂等不覆盖）+ 冻结余额反向核对门槛（`reconcile.py --check all`）。
- 覆盖矩阵：STANDARD **18/75** IMPLEMENTED（24.0%，分母未变）；可执行契约 **13** 个单独统计；**S-02 PASSED**。
- 复用：Q7 `Receipt/ReceiptLine` 与 `_confirm_receive`（ADAPTED_CODE, MIT），逐条差异记录在
  `docs/research/wms-reuse-provenance.md` §1.6。
- 测试（A 包复审时）：backend 367 passed、contract 83、capabilities 13、docs-check C1–C23。

## P0004.2 入库核对结论（上轮）

- Proposal 对基线（§2.1 复用能力、§2.3 遗留边界）的描述**与代码事实一致**（逐项实测）。
- A–F 需要的 24 个业务对象**均不存在**；被引用的 **39 个能力 ID 全部在矩阵内**（0 悬空）。
- 发现 5 项需在工作包内先修正的差异（D-1～D-5）与 3 项口径确认（D-6～D-8），
  已给出拟采用规则与归属，详见 `docs/research/p0004.2-intake-design-fit.md`。
- S-02 收货真值已核对一致，**A 包直接复用，不重新发明**。

## 待决策事项

- FactoryFlow 自身开源许可证与商业化策略。
- MES 接口契约（待接口文档取得后）。
- 前端/PDA 正式启动范围。

## 生产就绪阻断项（来自 P0001.1 验证，P0003/P0003.1 已登记与修正）

详见 `docs/architecture/reliability-backlog.md`：

- RB-001 并发「首次创建库存余额」竞态：**已修复并有回归测试**。
- RB-002 HTTP 出站投递头断言失败：待出站事件层构建时处理（`NOT_TESTED`，不虚报 PASS）。
- RB-003 幂等与流水未分层：**已修复**（PostingCommand，D0006）。
- RB-004 库位缺仓库内唯一约束：**已修复**。
- RB-005 余额重建静默清零 `reserved`：**已修复**。
- RB-006 测试库无保护地 DROP SCHEMA：**已修复**（前缀 + 标识符校验）。

### P0005.5 检查点 A 收口（第三轮整改）

- `CAP-IE-002` / `CAP-IE-003` 契约与 handler 对齐：`owner_id`（多货主查询）、`get_rules` + `transitions`
  （规则维护，按来源状态给出目标状态数组）、范围冻结按 HU/库位对象授权。
- 收货待检真正落地：`CAP-IN-008` 不再默认 `AVAILABLE`；`inspection_required` 物料省略质量即 `QUARANTINE`，
  显式 `AVAILABLE` 被明确拒绝（不再静默降级）。
- 专项 `tests/test_p00055_freeze_quality.py` **19/19**（新增幂等重放、错误用途审批、首检落地、范围冻结核销原子性）。
- 回归：能力矩阵 / 审批 / 身份 / 收货 / 补货 / 盘点 / 退货 / 容器 / 资源 / 出库 全部通过；
  `make capabilities` 与 `make docs-check` 通过；迁移 head 0040。

### 大仓回归（3769133 后）
[综合复测](evidence/p0007/combined/README.md)已覆盖 Designer A–J 分段实测、大仓推荐、工作站距离和库存对账。
空库及持续运营分组已复验，参考本页顶部的最新产品记录。
