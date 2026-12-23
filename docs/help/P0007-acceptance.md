# P0007 独立验收环境与操作路径

## 安装或接续

在隔离工作目录使用待审提交，Python 3.12、Node 22、PostgreSQL 16、Chromium。
使用独立数据库和独立回环端口，不能使用试用库。下列命令从仓库根目录开始。
通过本机凭据管理注入 FFWMS_DATABASE_URL（postgresql+psycopg）、FFWMS_AUTH=database。
另给 psql 设置同一目标的 PGHOST、PGPORT、PGUSER、PGDATABASE 和私有凭据。
核实服务实例、端口、库名和所有者。升级前停写、核查活动连接，确认源库迁移版本及备份可读。

```bash
make install
make web-install web-build
psql -X -v ON_ERROR_STOP=1 -c 'select current_database(), current_user, version()'
backend/.venv/bin/python - <<'PY'
from factoryflow.config import settings
from sqlalchemy import create_engine, text
db = create_engine(settings.database_url)
with db.connect() as c:
    print(db.url.host, db.url.port, c.execute(text("select current_database(), current_user")).one())
PY
```

两次连接及批准的数据库身份必须一致。不明确就停止。已有环境先在全新副本演练，
用 pg_dump -Fc 保存源库，pg_restore --exit-on-error 恢复到空白副本。备份、秘密和日志放在非仓库私有目录。
比对余额、身份、流水、预占、冻结、在办任务、审批、审计的行数和按主键排序的原列摘要。
参考[升级及恢复记录](../evidence/p0007/combined/README.md)和[逐表对账](../evidence/p0007/intelligence/reconcile.sql)。
切换副本后须重新核对连接。0070 会锁表验证载具关联。冲突时按业务凭证查清原绑定，禁止强补历史、删记录或跳版本。
上线前失败回到停写备份。若已经恢复业务写入，先封存增量、核清差额，避免覆盖新交易。

```bash
make migrate
(cd backend && .venv/bin/alembic current)
make invariants
backend/.venv/bin/python tools/wms-ops/reconcile.py --check all
```

本次应看到 0071。0071 新增需求权威关联，不合并旧工单。多来源实施须先确认主报与参照。核对后，仅空厂按以下步骤首次建站。
使用私有环境变量 FFWMS_BOOTSTRAP_ADMIN、FFWMS_BOOTSTRAP_APPROVER 提供两个不同的人员账号，
FFWMS_BOOTSTRAP_PASSWORD 提供一次性随机口令，FFWMS_REVIEW_INITIAL 提供不同的独立审批人口令。
平台初始化工具会为两种平台角色补齐权限，已有站点需在系统管理中按岗位最小授权，不要盲目重跑。

```bash
make seed
backend/.venv/bin/python tools/wms-ops/bootstrap_admin.py
backend/.venv/bin/python - <<'PY'
import os
from sqlalchemy.orm import Session
from factoryflow.db import get_engine
from factoryflow.identity import set_password
pwd = os.environ['FFWMS_REVIEW_INITIAL']
assert len(pwd) >= 16 and pwd != os.environ['FFWMS_BOOTSTRAP_PASSWORD']
with Session(get_engine()) as db:
    set_password(db, code=os.environ['FFWMS_BOOTSTRAP_APPROVER'], password=pwd,
                 actor=os.environ['FFWMS_BOOTSTRAP_ADMIN'])
    db.commit()
PY
unset FFWMS_BOOTSTRAP_PASSWORD FFWMS_REVIEW_INITIAL
```

本地只监听空闲端口。Astra 独立验收实例采用 18284。访问 /health 返回成功后，打开 /app/。
用两个独立浏览器会话登录。禁止将测试夹具账号用于现场。首次交接按组织要求分发及修改口令。

```bash
export FFWMS_WEB_DIST="$PWD/web/dist" FFWMS_AUTH=database
(cd backend && .venv/bin/uvicorn factoryflow.main:create_app --factory --host 127.0.0.1 --port 18179)
```

## 操作顺序及核对

1. 按[空厂初始化](foundation-onboarding-guide.md)维护仓库、货主、字典、物料、伙伴、库区和库位。
   按[设计器指南](warehouse-designer-guide.md)核对容量、单位和承重。建立业务账号并分别登录，确认跨仓调拨经办人持有两仓权限。
2. 在入库登记两种物料，分车实收，选待检时用质量岗位记录抽检和判定。按上架需求接单、确认实物、过账。
   在库存页查来源，核对未交量、隔离量、可用量。未过账的任务不能当作已上架。
3. 按[工单执行](capabilities/production.md)分别演练仓库保管和制造接管。把计划、备料占用、送达、
   交接、消耗、余料退回、完工收货逐笔勾对。将线边自由量与工单占用分列。
4. 出库下达、分配、预占，拣货后复核、装箱、封箱、装车，部分发运。少拣、退拣、取消要核对保留的原始实发。
   按[逆向实绩](capabilities/reverse-execution.md)从原发运退回，未判定前不得承诺。退供需审批并实际发运。
5. 跨仓调拨先查在途再部分到货，确认与入账分开，余量据实返源或登记差异。接班人确认本人任务。
   按[打印](capabilities/operations-print.md)检查工作单及补打原因。新建盘点，分派、盲盘、复盘、差异审批及关单。
   登记损毁、核对冻结，独立判定后恢复或批准报废，另录实际处置与结案。
6. 在[经营报表](capabilities/intelligence.md)对同一仓库货主做突发订单和工单测算，再读实物、锁定量和订单，
   核对没有因测算改变。按[岗位与预警](capabilities/alerts.md)扫描、派单、从原业务处理、复查解除。
7. [集成中心](capabilities/integration.md)先校验样本、反例和配置版本，再由独立服务账号与
   [通用测试对端](../../tools/integration-peer/README.md)交互，断线后核对重试、实际执行、回执、对账及处理历史。

结果未知时，先查统一提交记录和原业务凭据。保留原命令号，禁止换号重做未核实的过账。
数据缺失与无权读取都不能解释为库存为零。按[验收证据](../evidence/p0007/combined/README.md)核对已实测条件及限制。
