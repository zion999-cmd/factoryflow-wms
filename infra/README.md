# 独立安装与交付

适用 V1 候选、PostgreSQL 16、Linux x86_64、0076。先在隔离环境验证。容器固定 Python 3.12 Debian 摘要，linux.lock 根据 backend/pyproject.toml、已测依赖版本约束与 PyPI wheel 校验值生成。升级依赖须重做许可、漏洞、回归与镜像核查。Web 同源提供，运行机不需要 Node。此处只包含本机单站部署和外接数据库的运行约定。生产 TLS、集群、异地灾备与企业密钥托管需按实际环境建设。

## 准备介质

在本次 Git 交付的干净构建目录，用 Node 22 和支持 Dockerfile 专属忽略文件的 Docker BuildKit。不要把凭据放入构建目录。镜像只复制后端源码、知识正文、CLI 源码、入口脚本、迁移及已构建 Web。客户端 MCP 按 cli 目录另装。不要把测试或含环境配置的工作目录打包交付。

```sh
set -eu
(cd web && npm ci && npm run build)
docker build -f infra/Dockerfile -t ffwms:local .
docker pull postgres@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a
docker image inspect --format '{{.Id}}' ffwms:local
```

交接时记录 Git SHA 与镜像 ID。离线场所由构建侧导出验签过的应用与数据库镜像，接收方须核对摘要，确认本机能按给定 digest 引用数据库镜像。不要把口令、历史主数据或卷装入镜像。

## 新装本机独立站

使用普通用户、Python 3.12+、Docker Desktop 与非共享私有目录。以下例子新建一套隔离数据库和专属命名卷，数据库没有对宿主开放端口。仅本机回环 HTTP。首次安装不要在已有站目录上重跑。

```sh
SITE="$HOME/.ffwms-acceptance"
python3 infra/site.py init "$SITE" --image ffwms:local --port 18761
python3 infra/site.py verify "$SITE"
python3 infra/site.py status "$SITE"
```

打开 http://127.0.0.1:18761/app 。口令文件保存在 0700 站点目录，分别是 admin（平台管理员）、reviewer（独立授权复核）、approver（业务审批）。文件名就是初始账号，初始口令应分别私下交接，立即从右上角修改，移走对应口令文件。verify 仅在交接改密前用于本人认可的安装验证，之后使用 status。不要分发整个目录，pg 和 database_url 仅供运维管理，station.json 保存资源标识。业务审批人在分配仓和货主前只能核对账号和改密。平台管理员不会自动获得仓储权限。

先建独立实施人员，由管理员按最小范围设置必要角色。初建全厂共享资料需明确的全局范围、主数据维护、配置管理等权限。授权复核人核实授权对象、范围及权限，再由原管理员重新执行。优先用独立临时实施岗位，开仓后收回。按[开仓指引](../docs/help/foundation-onboarding-guide.md)、[岗位矩阵](../docs/product/P0008-permissions.md)和[产品地图](../docs/product/FactoryFlow-product-map.md)下达岗位、导入资料、核对期初和开仓检查。业务单据与实物操作在实际岗位完成。不要直接改表或使用回归组合角色启动客户环境。

```sh
python3 infra/site.py stop "$SITE"
python3 infra/site.py backup "$SITE"
python3 infra/site.py start "$SITE"
```

stop 保留容器与数据。backup 要求应用停止，启动本数据库并生成私有自定义格式逻辑备份，需另行验证和加密保管。start 核验标签后启动原资源。resume 仅用于网络、数据卷、数据库容器都已创建，且尚未安装应用容器时恢复安装。若迁移已开始但没有 migrated 标记，请核查原库版本和日志，禁止盲重装。站点目录、卷、容器均须保留。Linux 宿主需保证容器相应 UID 能只读取得其密钥，不能用公开权限规避。

## 外部专库与更新

- 应用进程以非 root 身份运行。只读挂载 /run/secrets/database_url，内容为使用百分号转义的 postgresql+psycopg 连接串。设置 FFWMS_SITE_DATABASE 为预先核对的专库名。以最小数据库权限运行，安装和升级用独立所有者身份。先核对主机、实例、连接角色、搜索路径、版本及业务截点。不得指向试用或其他站点。
- 镜像默认 serve，只允许与镜像迁移版本一致的库。install 仅用于空库。新装时 accounts 另挂三个同名初始密钥，传入 --operator 和真实实施人，完成后卸载。preview 只读核对存量账号，输出含授权信息需保护。旧站不自动改权。待业务确认后按 system_init.py 的 --parallel 和 --confirm 以新账号并行切换。
- 升级前停入站、值守与写入，核对积压和未决命令，保存旧镜像及校验后的备份。先在新实例空库按原编码和时区执行 pg_restore --exit-on-error --single-transaction --no-owner --no-acl，核对全部表、序列和未结凭据。仅在已验证的旧版副本执行镜像命令 upgrade 0072（参数改为已核实的实际旧版），记录退出码。核对库存身份、流水、冻结、预占、未结业务、审批、命令与审计，再用原单继续。示例见[演练证据](../docs/evidence/p0008/reliability.md)。演练脚本只接收专用测试库名。
- 不在失败库上猜测补账或自动降级。恢复原封存库和匹配镜像前确认新站无新增事实。若已发生写入，隔离双方，逐单核清外部确认、实际收发及命令，确定切换点后再恢复。密钥轮换须先核对新凭据、受影响进程和独立副本，再切换挂载、滚动重启验证、撤销旧凭据。
- 生产前端须使用可信 TLS 入口。禁用公网直连，保护日志、备份、密钥及私有模型配置。容器内回环不代表宿主 Ollama。模型未配置时不发送业务数据。按模型管理文档配置受信服务。
- 监控 /health/live 与 /health/ready，检查 database 和容器 health。失败时停止转发，按请求相关号、命令回执和审计定位，不推断业务失败。值守用独立服务身份及独立进程执行 duty，按[排程说明](../docs/product/P0008-schedules.md)配置，监测到期未完成、失败次数与消息积压。值守容器不用 Web 健康检查。现场通知渠道需另配，不自动释放预占或执行审批。
