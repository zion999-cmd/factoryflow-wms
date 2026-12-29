"""0083 同库切换程序。旧版本真实制单，启用必选后按原授权回放并接续。"""

import os
import subprocess
import sys
import tarfile

from p0009_flow_upgrade import COMMON
from test_p00051_migration_upgrade import BACKEND, _migrate, _snapshot

REV = "24b8218ce9058e1f793312bb6a6aee4b75285eea"
SHARED = (
    COMMON
    + """
import json
from test_p0007_inventory_protection import setup, CHANGE, freeze, stock
from test_p0008_receipt_access import account, accepted, post
from test_p0008_strategy import target, WRITE
from factoryflow.services import definition_service
from factoryflow.approvals import lookup_command
policy_key = 'CAP-RES-015'
item = dict(group='reason.freeze',code='BEFORE')
file = Path('facts.json')
"""
)
OLD = """
s=scene.__wrapped__(db)
c, _, data = setup(db,s)
actor, _, h = account(db,s,[*WRITE,'count.write','masterdata.read'])
definition_service.create_item(db,**item,name='到货复核',actor=actor)
db.commit()
change=dict(target(s),action='set_config',expected_version=0,enabled=True,weights={'distance':80})
a=accepted(c,h,CHANGE,freeze(data,2),'before-freeze')
b=accepted(c,h,policy_key,change,'before-config')
assert stock(db,data)==(10,2,0,[])
assert 'business_reason' not in a and b['strategy']['version']==1
file.write_text(json.dumps([actor,data,change,a,b]))
"""
NEW = """
from test_p0009_business_reasons import global_editor, policy
actor,data,change,a,b = json.loads(file.read_text())
h=auth(actor)
cfg=global_editor(db)
accepted(c,cfg,'CAP-CFG-002',policy(c,cfg,item['group'],True),'enable-rule')
assert accepted(c,h,CHANGE,freeze(data,2),'before-freeze')==a
assert accepted(c,h,policy_key,change,'before-config')==b
assert post(c,h,CHANGE,freeze(data,2),'new-freeze').status_code==409
assert not lookup_command(db,'new-freeze')
assert stock(db,data)==(10,2,0,[])
change.update(expected_version=1,enabled=False)
assert accepted(c,h,policy_key,change,'next-config')['strategy']['version']==2
"""
CONTINUE = """
actor,data,change,a,b = json.loads(file.read_text())
result=accepted(c,auth(actor),CHANGE,dict(freeze(data,1),business_reason=dict(item,version=1)),'classified')
assert result['business_reason']['name']=='到货复核'
assert stock(db,data)==(10,3,0,[])
"""


def test_same_schema_cutover(temp_databases, tmp_path):
    _, url = temp_databases("rework")
    _migrate(url, "0083")
    archive = tmp_path / "baseline.tar"
    subprocess.run(
        ["git", "archive", "-o", str(archive), REV, "backend/src", "backend/tests"],
        cwd=BACKEND.parent,
        check=True,
    )
    with tarfile.open(archive) as source:
        source.extractall(tmp_path, filter="data")

    def run(root, script):
        path = os.pathsep.join(str(root / name) for name in ("src", "tests"))
        subprocess.run(
            [sys.executable, "-c", SHARED + script + "\ndb.close();engine.dispose()"],
            cwd=tmp_path,
            check=True,
            env=dict(os.environ, PYTHONPATH=path, EXPECTED_VERSION="0083", FFWMS_DATABASE_URL=url),
        )

    run(tmp_path / "backend", OLD)
    facts = _snapshot(url)
    assert facts["stock_balance"] and facts["stock_ledger"]
    run(BACKEND, NEW)
    assert _snapshot(url) == facts
    run(BACKEND, CONTINUE)
    assert _snapshot(url)["stock_ledger"] == facts["stock_ledger"]
    print(
        "0083 → 0083，冻结 2 → 2 → 3，策略 1 → 2，流水不变", {k: len(v) for k, v in facts.items()}
    )
