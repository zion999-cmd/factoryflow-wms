# P0002 — Hikrobot RCS V4.4 协议契约与 Mock 验证

**项目：** FactoryFlow WMS  
**状态：** PROPOSED（待用户授权）  
**执行者：** Pi  
**架构与验收审核：** ChatGPT  
**依赖：** D0004、D0005；独立于 P0003.1 的库存核心修正  
**范围：** 协议研究、隔离 Mock、合同测试；**不构建正式生产 Adapter**

## 1. 目标

基于开发机本地保管的《厂内物流机器人控制系统 RCS-2000 V4.4 国标接口文档》，
建立可重复运行的 RCS 模拟与合同测试环境，使未来的 Hikrobot Adapter 能在没有真实 AGV/RCS 的情况下验证通信协议、状态处理和异常恢复。

同时坚守 FactoryFlow 产品架构：

- **Standard WMS Core** 不依赖海康协议。
- **Business Plugins** 负责仓储规则与任务编排；本任务不开发这些业务插件。
- **Integration Adapters** 负责厂商协议翻译；本任务只定义候选接口契约并验证 Mock，不接入真实业务库存。
- RCS 任务完成不等于仓储交接、库存过账完成。

## 2. 源资料和保密边界

- 本地厂商原文：`docs/vendor/` 下 RCS-2000 V4.4 PDF（~/Workspace/factoryflow-wms/docs/vendor/RCS-2000 V4.4 接口文档.pdf）。
- 已有公开研究记录：`docs/research/rcs-integration-evidence.md`。
- **禁止**向 Public 仓库提交厂商 PDF、完整接口文档、原文截图、大段复制、真实 appkey、签名密钥、现场地址、客户设备编号。
- Public 仓库仅提交独立撰写的实现代码、最小字段映射、合成测试数据、脱敏合同测试和可公开的工程分析。
- 若具体内容无法确认是否可公开，应隔离在被忽略的 `docs/vendor/`，并在 Handoff 标注待授权，不得自行公开。

## 3. 研究与实现范围

### 3.1 协议端点

以 PDF 的请求、响应、错误码及必填字段为准，实现**最小、可验证**的 Mock：

1. 任务下发：`POST /rcs/rtas/api/robot/controller/task/submit`
2. 任务查询：`POST /rcs/rtas/api/robot/controller/task/query`
3. 任务取消：`POST /rcs/rtas/api/robot/controller/task/cancel`
4. 步骤继续：`POST /rcs/rtas/api/robot/controller/task/extend/continue`
5. 载具绑定：`POST /rcs/rtas/api/robot/controller/carrier/bind`
6. 载具解绑：`POST /rcs/rtas/api/robot/controller/carrier/unbind`
7. RCS → WMS 任务反馈的接收端模拟：`/api/robot/reporter/task`（PDF 标示该路径可配置）
8. RCS → WMS 资源申请的接收端模拟：`/api/robot/reporter/resource`（同样按协议配置）

不因端点存在而假设所有真实 RCS 版本都支持完全相同的配置；设备型号、任务类型、站点编码、认证开关须作为联调依赖记录。

### 3.2 标准化任务接口（厂商无关）

仅定义独立 `TransportRequest / TransportStatus / TransportEvent / ResourceRequest / CarrierBinding` 的最小数据契约。

要求：

- 业务任务 ID 与 `robotTaskCode` 分离、持久化关联的契约明确。
- `targetRoute`、厂商状态和错误码在模拟层/协议映射层处理，不进入 Core 模型。
- 可区分“请求已受理”“运输执行中”“RCS 执行结束”“现场交接确认”“库存已过账”。
- Mock 不得依赖真实 FactoryFlow `StockLedger` / `StockBalance` 进行写入。
- 此阶段避免引入尚未批准的完整 WarehouseTask 状态机。

### 3.3 幂等、回调与对账

- 按 PDF 核对 `X-lr-request-id` 的长度和唯一性约束，以及 `Err_RequestDuplicate` 的实际处理语义。
- 记录并测试同一请求重发、同一任务不同请求、提交响应丢失后查询、任务不存在与取消重放。
- 回调的事件唯一性不能仅凭 `robotTaskCode + taskStage` 简单去重；保留接收记录，区分重复上报和合法重复阶段。
- 回调可能重复、乱序或丢失；以可验证的状态转换规则处理，并允许主动查询对账。
- `FINISHED` / `TASK_COMPLETE` 仅对应机器人执行结果，不自动触发库存记账。
- 通信超时仅作故障信号，不能作为物流任务完成、取消或失败的唯一判据。
- Mock 应能受控地注入错误码、响应超时、网络不可达、重复/乱序回调及状态不一致场景。

### 3.4 鉴权与配置

- 按 PDF 核对 `Authorization`、`X-lr-appkey`、`X-lr-request-id`、`X-lr-trace-id` 等字段。
- 若实现 HMAC-SHA256，必须依据 PDF 原始签名规则设计确定性测试向量，不可凭猜测补算法。
- 密钥从环境变量注入；测试使用虚构值。
- 不得将缺省关闭鉴权的 Mock 行为当作真实 RCS 安全保证。
- Mock 服务端口、基础路径和回调目标可配置；不得默认占用现有 PostgreSQL/Redis 或其他服务端口。

## 4. 工程组织

- 优先沿用已选定的 Python 3.12 / FastAPI / pytest 工具栈。
- Mock 和合同测试位于独立工具及测试模块，不改写 `backend/src/factoryflow/domain/posting.py`。
- 不创建第二套库存数据库；本任务原则上无需 PostgreSQL。
- 单体、最小依赖优先，不引入无必要的消息队列、前端、分布式平台。
- 如发现 P0003.1 正在修改共享路径，应避免冲突；本任务使用独立分支或等待对方合并，禁止覆盖。

## 5. 必须完成的验证场景

| 编号 | 场景 | 验收重点 |
|---|---|---|
| RC-01 | 正常提交 → 查询 → 模拟执行完成 | 任务映射、状态连续、响应内容 |
| RC-02 | 相同请求 ID 重发 | 不重复创建机器人任务；符合协议的重复请求处理 |
| RC-03 | 提交成功但响应丢失 | 通过查询/关联恢复，不盲目二次创建 |
| RC-04 | 重复、乱序的任务反馈 | 不倒退状态、不重复触发业务完成 |
| RC-05 | 查询返回 QUEUE/WAIT/EXECUTING/FINISHED/CANCELLED/MANUALED | 正确映射、未知值安全处理 |
| RC-06 | 取消、重复取消、取消与完成竞态 | 有明确终态及冲突处理 |
| RC-07 | 继续任务、非法继续 | 错误码与状态保护 |
| RC-08 | 载具绑定、重复绑定、解绑 | 占用冲突和重复请求语义 |
| RC-09 | 资源申请与回执 | 正确输入校验；资源决策由模拟业务层提供 |
| RC-10 | Mock 报告执行 FINISHED | **不产生任何库存流水** |
| RC-11 | 异常 HTTP、错误码、超时 | 保留诊断证据、允许恢复 |
| RC-12 | Trace/request ID 与签名验证 | 可追踪、虚构密钥、不泄露敏感数据 |

对协议无明确定义的场景明确标记 `ASSUMPTION / UNVERIFIED`，不能自创“海康标准行为”。

## 6. 必要交付

- `docs/proposals/P0002.md`
- `docs/contracts/transport-execution.md`：**厂商无关**契约
- `docs/research/rcs-v44-contract-mapping.md`：公开安全的字段映射与待确认项
- `tools/rcs-mock/`：可运行 Mock，配置及 README
- `tests/contract/` 或等效独立目录：合同测试
- `docs/handoffs/P0002.md`
- 更新 `docs/status.md`
- 仅出现新架构决策时才更新 `docs/decisions.md`

交付文档中注明每一关键行为属于 PDF 明确规定、测试验证、还是尚待实物联调。

## 7. 完成条件

- 上述范围内的 Mock 可在本地启动与关闭。
- 合同测试可单命令重复运行，真实输出记录在 Handoff。
- 至少覆盖 RC-01 至 RC-12，未实现或不适用项目不得虚报 PASS。
- 确认没有改动 WMS Core 库存账和现有业务模型。
- 确认 Public 仓库不包含厂商原始文档和真实凭据。
- 提交 Proposal / Handoff / Status / 必要代码与测试。
- 正常 Commit、Push，核对本地及远程 SHA，工作树干净。
- 完成后**不自动开发生产级 RCS Adapter，不自动进入 P0004**。

## 8. 任务边界

**P0002 是协议研究和 Mock 工具建设，不是海康现场联调项目。**

不要求真实 AGV、真实 PLC、MES、SAP 或完整 WarehouseTask。
正式业务任务编排与实际 Adapter 接入应在 Core 及标准 WMS 最小闭环稳定后另行立项。
