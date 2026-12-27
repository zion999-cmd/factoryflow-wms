# ffwms 操作员与外部 Agent

使用 Python 3.12 在独立环境安装。客户端不需要数据库或项目后端。远程必须用有效证书的 HTTPS，
不要把令牌放入参数、代理、模型或聊天中。初次登录使用受信终端输入，自动化只从安全标准输入传入密码。

```bash
python3.12 -m venv .client
.client/bin/pip install './cli[mcp]'
source .client/bin/activate
ffwms --version
ffwms connect http://127.0.0.1:18366
ffwms auth login
ffwms auth whoami
ffwms capabilities list --search 库存 --offset 0 --limit 20
ffwms capabilities describe CAP-WEB-003
echo '{}' | ffwms invoke CAP-WEB-003 --input -
ffwms invoke CAP-IN-006 --input order.json --ref external-101
ffwms command status external-101
ffwms invoke CAP-IN-006 --input order.json --ref external-101 --recover
ffwms task status 42
ffwms task diagnose 42
ffwms task cancel 42 --reason '未开始，申请方撤回' --ref stop-42
ffwms auth logout
```

- FFWMS_HOME 默认 ~/.config/ffwms，目录 0700，连接与会话文件 0600。每个账号分目录。
  会话文件含敏感凭证，限制本机访问并按规定退出。也可用密钥管理同时注入 FFWMS_URL 和 FFWMS_TOKEN。
  切换服务不会转发原凭证。无人值守可用 auth login --user 账号 --password-stdin。
- 除帮助与版本外输出 JSON。退出码 0 请求成功、2 参数或配置错误、3 拒绝、4 待审批、
  5 已接收仍需跟踪、6 未知、7 读取不可用。业务对象以 result 和原业务查询为准。
  先从 describe 核对 contract_version、输入输出、错误、范围、授权与完成语义。
  每次写入建议事前持久化唯一 --ref。超时先查询，404 保留未知。恢复必须使用原始参数和原引用。
- preview CAP-CFG-008 --input import.json 或 CAP-DSN-002 等专用只读契约。用执行契约预览会拒绝。
  batch --ref 批次号 --input batch.json 输入 1–100 个 {capability_id,payload,approval_id?} 数组项，
  按顺序独立执行，遇拒绝或未确定即停止。原序原参数按批次号和序号重放，已成功项不因后项失败撤回。
- approval request 能力号 --input 原参数文件，approval list、approval status 审批号。
  独立人员经审批中心核实，invoke 时传 --approval 审批号。不能代替领域业务审核或实物证明。
  人工管理员 provision principal/role/grant/scope/delegate --input - 对应既有管理 API 请求体，
  grant、scope 另带 code。必须使用独立岗位和最小权限。
- 外部 MCP 客户端用 stdio 启动虚拟环境内 ffwms-mcp，环境 FFWMS_HOME 指向已登录的专用 agent 目录。
  在系统管理设置用户和 agent 的角色及范围，建立有效委托，登录代理。不要传入管理员环境。
  tools/list 从当前主体的在线资格生成，tools/call 参数在 payload 中，工具描述含版本和 Schema。
  审批型操作必须用 command_ref，报废申请另须 post=false。先取得申请号，由独立人员审查，再带 approval_id。
  approval_status、command_status 用 id 查询。每次重新验证当前会话，协议不授予额外权限。

- 长任务命令为 `ffwms job status 任务号`、`ffwms job stop 任务号` 及
  `ffwms job resume 任务号`。控制时携带刚查到的版本。等待本人确认返回 8，任务失败 9，
  已停止 10。助手生成的提案需在对应账号会话内核实。停止不撤销原业务。
- 网关命令号与业务契约内的命令号含义不同。契约声明必填且缺少内层引用时，客户端会复制外层键。
  条件必填的命令号按具体契约显式提供。审批状态 requested 表示等待；仅 approved、
  consumed 视为已准予或已核销，不能以它们代替业务查询。

[本次站点、操作路径和模型配置](P0006-terminal.md)

## 一次确认有序计划

用 `ffwms plan catalog` 查看当前身份可用的模板、参数和业务动作。模板与原业务能力沿用同一个网关。
`plan offer --input -` 从标准输入读取 goal、client_ref、template 和 arguments。例子只用于空白测试环境。

```json
{
  "goal": "初始化试制工厂的两个仓库",
  "client_ref": "pilot-factory-01",
  "template": "build_factory",
  "arguments": {
    "owner": "PILOT", "uom": "BOX01", "warehouses": ["P01", "P02"],
    "zones": ["RAW", "FIN"], "products": ["PART01", "PART02"]
  }
}
```

- 保留提交时的 client_ref。网络丢响应时带原参数重试，改过参数必须另建计划，先核对已办理部分。
- 本人发起用 `job status 任务号` 查看每步参数、顺序、回执来源和版本。使用 `job confirm 任务号 --revision 已核对版本`。
- 代理发起用委托人本人账号执行 `plan reviews`，核对之后 `plan decide 任务号 --input -` 传入原 revision、digest 和布尔 accept。
  拒绝后不能恢复。确认交还原代理，代理用 `job resume 任务号` 继续。代理没有确认或独立审批工具。
- 看每一步实际状态，等待和停止都不能计作执行完成。按事件里的 ref 调用 `plan receipt 任务号 回执号`。
  加 `--section rows --offset 0 --limit 10` 分页读取那次回执中的记录。原查询只取了一页时，下一页必须发起新的授权查询。
- MCP 对应 plan_catalog、plan_build_factory、plan_create_documents、plan_assign_pick、plan_check_order_stock、
  plan_propose_steps、plan_status、plan_stop、plan_resume 和 plan_receipt。实际可见项取决于当前授权。
  模板工具的参数为 goal、client_ref 和 arguments。状态控制须带 id 和 revision。回执用 id、ref 及可选 section、offset、limit。
  模型不接触委托人口令或批准权。状态为 running 时按原任务查证，不要重新生成计划。
