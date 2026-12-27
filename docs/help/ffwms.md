# ffwms 操作员与外部 Agent

使用 Python 3.12 在独立环境安装。客户端不需要数据库或项目后端。远程必须用有效证书的 HTTPS，
不要把令牌放入参数、代理、模型或聊天中。初次登录使用受信终端输入，自动化只从安全标准输入传入密码。

```bash
python3.12 -m venv .client
.client/bin/pip install './cli[mcp]'
source .client/bin/activate
ffwms --version
ffwms connect http://127.0.0.1:18365
ffwms auth login
ffwms auth whoami
ffwms capabilities list --search 库存 --offset 0 --limit 20
ffwms capabilities describe CAP-WEB-003
echo '{}' | ffwms invoke CAP-WEB-003 --input -
ffwms invoke CAP-IN-006 --input order.json --ref external-101
ffwms command status external-101
ffwms invoke CAP-IN-006 --input order.json --ref external-101 --recover
ffwms task status 42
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
  审批型操作必须用 command_ref 和 post=false，先取得申请号，由独立人员审查，再带 approval_id。
  approval_status、command_status 用 id 查询。每次重新验证当前会话，协议不授予额外权限。
