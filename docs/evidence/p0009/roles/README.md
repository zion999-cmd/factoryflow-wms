# 企业权限与角色配置验证

2026-12-29，p0009-enterprise，基于环境提交 91970bc，以下证据对应本目录首次入库提交。沿用 0077，不改变 216 个业务契约或技术验收基线。统一环境见[运行记录](../environments.md)。

## 实际岗位

- Chromium 在统一 TEST 创建两个仓库与两个货主。从审计员模板建立库内稽核岗，查看[库存查询关联动作](role-edit.png)。给真实账号分配一个仓、一个货主。原会话的 ABC 查询通过，另一个仓及另一个货主分别被拒绝。管理员取消库存查询权限后，同一会话仍有效，盘点阅读仍保留，库存查询被拒绝。核对[岗位差异、持有人及版本](role-diff.png)和人员授权来源。
- 首两次浏览器验证分别在跨仓及撤权断言退出 1。核对 ScopeViolation 和 capability_api._contract 后确认两者均须隐藏对象或能力，实际 HTTP 404。新增用例分别精确断言 404，另读 /auth/me 证明撤权没有靠注销会话实现。管理接口无权访问仍按 403 验证。
- 旧 F 场景原本把两行权限编码填入角色名称，无法证明持久化。改用原审批角色的副本，实际去掉、重新勾选库存读取并查询保存结果，保留原凭证及委托验证。
- 浏览器命令 `./wms browser --build e2e/p0009-roles.spec.ts e2e/web-console.spec.ts --grep '复制标准岗位|F\. 系统管理'` 首次合跑 2 过，17.0 秒，退出 0。截图均为本机合成数据。
- `./wms clients` 退出 0。4 项客户端单测，真实 HTTP、CLI 与 stdio MCP。首次委托仅暴露 25 个工具，拒绝未列出的主数据写入。角色 v1→v2 撤销后 CLI 查不到库存能力，已连接 MCP 工具调用报错，v3 恢复可用。同一次运行核对 CLI 与 MCP 库存一致、独立审批、单次消费、重放、撤销委托及库存未改。
- `./wms web-check && make capabilities docs-check` 退出 0。类型、ESLint、35 个文件的 80 项单测、能力及文档均通过。目录生成 54 个岗位模板、70 项权限、216 个契约、467 个顶层动作分支。该数据仅说明目录对应关系。
- 后端初轮 4 项通过，角色及既有身份回归 113 过，追加字段校验及会话回归 21 过，均退出 0。各次有交集，不相加。OpenAPI 检查有既有健康检查 operation ID 重复警告，快照一致。

## 列表优化后复验

`./wms test -vv --tb=short tests/test_p0009_{roles,environment}.py tests/test_p0008_{roles,access,receipt_access,install,copilot_access}.py tests/test_p00051_{identity_api,lifecycle_api,management_api,third_review,http_contract}.py tests/test_p00065_agents.py`

130 过，141.04 秒，退出 0，健康检查 operation ID 警告仍在。上述 web-check、capabilities 和 docs-check 均在列表优化后执行。第一次浏览器复验构建结束时后端仍在使用 TEST，互斥保护在重置前拒绝进入，退出 1。核实后端真实退出码后单独按原命令重跑，2 过，22.0 秒，退出 0。截图取自此次复验。本记录不代表七阶段最终 CI、真实厂区或设备联调。
