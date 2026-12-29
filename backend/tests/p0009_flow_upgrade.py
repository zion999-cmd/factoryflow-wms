"""使用 0079 原代码签发审批，升级后与 0080 在办会签分别跨进程接续。"""

import os
import subprocess
import sys
import tarfile

from sqlalchemy import create_engine, text

from p0009_partner_upgrade import PRELUDE
from test_p00051_migration_upgrade import BACKEND, _migrate, _snapshot

REV = "3267e6e89358a240a4137289d18bcceeb3164af0"

COMMON = (
    PRELUDE
    + """
from test_p0008_opening import setup, prepare, execute, KEY, PREVIEW
from test_p00051_capability_http_matrix import call
from factoryflow.approvals import ApprovalRequest
from sqlalchemy import select
def auth(code):
    token=login(db,code=code,password=PASSWORD)['access_token']
    db.commit()
    return dict(Authorization='Bearer '+token)
"""
)

BEFORE = """
from test_p00051_http_outbound import _stocked
s=scene.__wrapped__(db)
assert _stocked(db,c,operator(db,s),s) is not None
s=scene.__wrapped__(db)
c,h,data=setup(db,s)
plan,key=prepare(db,s,c,h,data)
assert db.scalar(select(ApprovalRequest.status).filter_by(approval_id=key))=='approved'
"""

AFTER = """
from test_p0009_flow_runtime import reviewer,request,vote,detail,plan_for
from test_p0009_flow_rules import Designer
legacy,=db.scalars(select(ApprovalRequest).filter_by(capability_id=KEY))
assert not db.scalar(text('select count(*) from flow_run'))
s=scene.__wrapped__(db)
c,h,data=setup(db,s)
a,b=reviewer(db,s),reviewer(db,s)
designer=Designer(db,s,'opening')
designer.publish(plan_for('opening',a[3],b[3]))
assert not detail(c,auth(legacy.requested_by),legacy.approval_id).get('flow')
assert execute(c,auth(legacy.requested_by),legacy.subject_facts,legacy.approval_id).status_code==200
plan=dict(data,digest=call(c,h,PREVIEW,data).json()['result']['digest'])
key=request(c,h,KEY,plan)
version=detail(c,h,key)['flow']['version']
assert vote(c,a[2],key,version).json()['status']=='requested'
designer.retire()
"""

RESTART = """
from test_p0009_flow_runtime import vote, detail
from factoryflow.domain.flows import FlowRun, FlowRevision
from factoryflow.identity import AppPrincipal
run,=db.scalars(select(FlowRun))
rev=db.get(FlowRevision,run.revision_id)
person=rev.graph['nodes'][1]['seats'][1]['person_id']
row=db.get(ApprovalRequest,run.approval_id)
h=auth(row.requested_by)
current=detail(c,h,row.approval_id)['flow']
assert current['revision']==rev.version and len(current['pending'])==1
assert vote(c,auth(db.get(AppPrincipal,person).code),row.approval_id,current['version']).json()['status']=='approved'
assert execute(c,h,row.subject_facts,row.approval_id).status_code==200
assert detail(c,h,row.approval_id)['flow']['state']=='done'
assert list(db.scalars(select(ApprovalRequest.status).filter_by(capability_id=KEY)))==['consumed']*2
assert db.scalar(text('select count(*) from stock_balance where on_hand=12 and held=2'))==2
"""


def test_0079_flow_upgrade(temp_databases, tmp_path):
    _, url = temp_databases("flows")
    _migrate(url, "0079")
    archive = tmp_path / "src.tar"
    subprocess.run(
        ["git", "archive", "-o", str(archive), REV, "backend/src", "backend/tests"],
        cwd=BACKEND.parent,
        check=True,
    )
    with tarfile.open(archive) as source:
        source.extractall(tmp_path, filter="data")

    def run(root, version, script):
        path = os.pathsep.join(str(root / name) for name in ("src", "tests"))
        subprocess.run(
            [sys.executable, "-c", COMMON + script + "\ndb.close();engine.dispose()"],
            cwd=tmp_path,
            env=dict(
                os.environ,
                PYTHONPATH=path,
                EXPECTED_VERSION=version,
                FFWMS_DATABASE_URL=url,
            ),
            check=True,
            timeout=80,
        )

    run(tmp_path / "backend", "0079", BEFORE)
    engine = create_engine(url)

    def facts():
        with engine.connect() as conn:
            return {
                t: conn.scalars(text(f"select to_jsonb(r) from {t} r order by 1")).all()
                for t in (
                    "approval_request",
                    "app_principal",
                    "audit_event",
                    "inbound_order",
                )
            }

    try:
        original, stock = facts(), _snapshot(url)
        assert (
            all(original.values()) and stock["stock_balance"] and stock["stock_ledger"]
        )
        _migrate(url, "0080")
        assert facts() == original and _snapshot(url) == stock
        print({k: len(v) for k, v in (original | stock).items()})
        # 固定两端代码，后续迁移不应在旧库运行新网关。
        target = tmp_path / "target"
        target.mkdir()
        subprocess.run(
            ["git", "archive", "-o", str(archive), "55267e08631a3e9c2bdc0ea4b0ea735c89df087b",
             "backend/src", "backend/tests"], cwd=BACKEND.parent, check=True,
        )
        with tarfile.open(archive) as source:
            source.extractall(target, filter="data")
        run(target / "backend", "0080", AFTER)
        run(target / "backend", "0080", RESTART)
    finally:
        engine.dispose()
