# 助手模型发布与使用

CAP-AIM-001、CAP-AIM-002、CAP-AIM-003、CAP-AIM-004，契约版本 1.0.0。

## 部署登记

1. 在服务端代码目录之外创建仅服务账户或 root 拥有、仅属主可读写的普通文件，例如 `/etc/factoryflow/models.toml`（0600）。将所有服务实例的 `FFWMS_AI_CONNECTIONS_FILE` 指向相同内容。每个连接对应完整请求地址，服务端可另设字符串字段 `key` 供 Authorization Bearer 认证。凭据由运维托管，禁止入库、写日志、填入发布理由或提示词。更换密钥后重新检测。所有实例的别名、地址、允许模型与权限上限必须一致。
2. 在本机已安装相应模型时可使用下例。第二个连接仅示范企业服务的协议，应替换为已批准的真实地址、模型和密钥，或删除该段。非本机仅接受 HTTPS，禁止 URL 用户信息、查询串、片段及重定向。若通过本机代理转发，实施方必须按实际目的地治理，禁止用回环地址代指外部服务。

```toml
[connections.workshop]
endpoint = "http://127.0.0.1:11434/api/chat"
protocol = "ollama"
models = ["qwen3.5:0.8b"]
ceiling = "history"

[connections.enterprise]
endpoint = "https://model.example.invalid/v1/chat/completions"
protocol = "openai"
models = ["warehouse"]
ceiling = "goal"
```

3. 上限 goal 仅含固定指令、目标及获准工具定义，取到业务回执后由本人核对，不把查询结果发回模型。current 另允许本任务页面线索、工具参数与回执摘要，可能包含业务标识和数量。history 仅限回环，允许同范围同版本有限历史。未发布时兼容 FFWMS_AI_ENDPOINT、FFWMS_AI_PROTOCOL、FFWMS_AI_MODEL 和 FFWMS_AI_KEY 的 deployment 配置，远程限 goal。只登记文件默认不启用。

## 管理与诊断

全局平台管理员另获 model-manager 后，进入系统管理 → 助手模型。选择连接、模型和发送范围，检测只发送固定测试问题。请分别处理连接失败、断流和不支持工具的情形。通过后由检测人在 15 分钟内填依据并发布。版本、连接变更或改选后须重检。停用无需检测。停用阻断后续推理，已发送的数据无法撤回，已提交业务不回滚。恢复可从历史载入设置，重检后发布新版本。响应丢失先核实原回执。用量仅统计近 24 小时启动任务中已接纳的有效推理响应，未报告、失败、过期或中断请求无法精确计费，费用以供应方账单为准。

## 业务使用

业务用户经正式授权获得 model-user 或 model-remote，并独立取得所需业务权限。远程发送还需每次检查目标和显示的范围，勾选同意。授权改变、新版本或停用后先核对原始指令与回执，必要时重建剩余目标。0074 的显式业务计划按原授权和确认继续办理。缺少旧推理配置证明的历史任务禁止自动续推。不要在新会话重复已执行动作。模型无权检测、发布、授权或替本人同意发送。
