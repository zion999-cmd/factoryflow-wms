# 运营值守

CAP-SCH-001、CAP-SCH-002、CAP-SCH-003、CAP-SCH-004，契约版本 1.0.0。

进入「策略与优化 → 运营值守」，选仓库、货主。补货主管先在「库内作业 → 补货与退料」维护水位策略，再选择该策略、值守服务、周期和下达方式。确认页面中的物料、来源、目标和水位，输入操作依据。首次发布、替换和补跑立即到期。默认仅评估。有在办任务时会重算剩余缺口。展开排程查每次执行人、建议量和任务号。现场使用原移交入口，必须重新核实实物。暂停仅阻止继续派单。

平台管理员创建专用服务主体，保存一次性密钥到服务账号独占文件（0600），指定仓库和货主，按授权复核流程赋予补货值守服务角色。请勿与外部对端共用。个人主管使用补货值守主管角色。生产使用 HTTPS。每个范围单独运行一个进程，允许同范围多个副本。运行目录需具备仓库内 cli/src 和 tools/wms-ops，Python 3.12。用进程管理器管理退出重启，SIGTERM 等待本次提交。

```bash
export FFWMS_URL=https://wms.example.org
export FFWMS_HOME=/var/lib/ff-duty
export FFWMS_DUTY_USER=night-service
export FFWMS_DUTY_SECRET_FILE=/run/secrets/duty
python3 tools/wms-ops/duty_worker.py --warehouse 1 --owner 1 --kind replenish --once
python3 tools/wms-ops/duty_worker.py --warehouse 1 --owner 1 --kind replenish --limit 20 --idle 15
```

示例范围请替换为实施时的仓库和货主标识。目录 0700，不存个人 CLI 配置。单轮返回 0 表示无到期票或本轮已正常办理，9 表示业务重试或人工接管，6 表示结果待查，7 表示请求异常。持续运行需收集标准输出及错误，关注逾期、连续失败和进程退出。超时先在历史核对命令与任务，不能另建同一补货。重启会重新领取未提交的票。首次、第二次业务失败分别延迟 1、2 分钟，第三次转人工。授权、来源变化时核实后重新发布。不要以重启替代业务处理。

主管调用 CAP-SCH-001 查询、预览，CAP-SCH-002 按版本及发布摘要执行。服务仅用 CAP-SCH-003 查询最早到期项及 CAP-SCH-004 执行。服务不能确认移交。
