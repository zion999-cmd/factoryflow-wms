"""运行 0078 的真实代码生成已上架库存、在审入库单、客户单和同号伙伴。"""
import os
import subprocess
import sys
import tarfile

from sqlalchemy import create_engine, text

from test_p00051_migration_upgrade import BACKEND, _migrate, _snapshot

REV = "03a84ad80d487858fcb1350d26b2333ee1b6e959"

PRELUDE = """
import os
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from test_p00051_capability_http_matrix import scene, operator, http, login, PASSWORD
from test_p0007_document_review import decision, submit_payload, configure, rule, approver, inbound, ok
from factoryflow.services import partner_service
assert Path(partner_service.__file__).is_relative_to(Path(os.environ['PYTHONPATH'].split(os.pathsep)[0]))
engine = create_engine(os.environ["FFWMS_DATABASE_URL"])
db = Session(engine,expire_on_commit=False)
assert db.scalar(text("select version_num from alembic_version"))==os.environ['EXPECTED_VERSION']
c = http(db)
"""

BEFORE = """
from test_p00051_http_outbound import _stocked
from test_p0008_action_receipts import access
s = scene.__wrapped__(db)
h = operator(db, s)
assert _stocked(db,c,h,s) is not None
_,role = approver(db,s)
configure(c,h,rule(s,[role]))
send = access(db,s,{'masterdata.write','masterdata.read','*.global'})
send('CFG-007',write=True,action='create',name='旧伙伴',roles=['SUPPLIER','CUSTOMER'],
     code='EXTERNAL',linked_owner_ids=[s['ox'].id])
order = ok(c,h,'CAP-IN-006',dict(inbound(s),supplier_ref='EXTERNAL'))['inbound_order_id']
assert ok(c,h,'CAP-DOC-002',submit_payload(c,h,order))['state']=='pending'
ok(c,h,'CAP-OUT-001',dict(order_no='BEFORE',customer_ref='EXTERNAL',warehouse_id=s['wh'].id,
    owner_id=s['ox'].id,lines=[dict(product_id=s['product'].id,qty='2')]))
"""

AFTER = """
def auth(pattern):
    code=db.scalar(text('select code from app_principal where code like :pattern order by id limit 1'),
                   {'pattern':pattern})
    token=login(db,code=code,password=PASSWORD)['access_token']
    db.commit()
    return dict(Authorization='Bearer '+token)

h,reviewer=auth('op%'),auth('sign%')
pending,=ok(c,reviewer,'CAP-DOC-001',{'view':'pending'})['rows']
assert not pending.get('partner')
assert ok(c,reviewer,'CAP-DOC-004',decision(pending))['state']=='approved'
row,=[r for r in ok(c,h,'CAP-WEB-001',{})['orders']['rows'] if r['supplier_ref']=='EXTERNAL']
assert row['partner'] is None
assert ok(c,h,'CAP-WEB-013',dict(inbound_order_id=row['id']))['state']=='open'
out,=ok(c,h,'CAP-WEB-002',{})['rows']
assert out['partner'] is None and out['customer_ref']=='EXTERNAL'
"""


def test_0078_partner_upgrade(temp_databases, tmp_path):
    _, url = temp_databases('partners')
    _migrate(url, "0078")
    archive = tmp_path / 'src.tar'
    subprocess.run(['git', 'archive', '-o', str(archive), REV, 'backend/src', 'backend/tests'],
                   cwd=BACKEND.parent, check=True)
    with tarfile.open(archive) as source:
        source.extractall(tmp_path, filter='data')

    def run(root, version, script):
        path = os.pathsep.join(str(root / name) for name in ('src', 'tests'))
        subprocess.run([sys.executable, '-c', PRELUDE + script + '\ndb.close();engine.dispose()'],
                       cwd=tmp_path, env=dict(os.environ, PYTHONPATH=path,
                                              EXPECTED_VERSION=version, FFWMS_DATABASE_URL=url),
                       check=True, timeout=80)

    run(tmp_path / 'backend', '0078', BEFORE)
    engine = create_engine(url)

    def facts():
        with engine.connect() as conn:
            result = {}
            for table in ('inbound_order', 'outbound_order', 'partner', 'partner_owner',
                          'partner_role', 'review_rule', 'document_review', 'review_action',
                          'app_principal', 'audit_event'):
                drop = ('classification',) if table == 'partner' else (
                    ('partner_id', 'partner_snapshot') if table.endswith('_order') else ())
                expr = 'to_jsonb(t)' + ''.join(" - '" + col + "'" for col in drop)
                result[table] = conn.scalars(text(f'select {expr} from {table} t order by 1')).all()
            return result

    try:
        original = facts()
        stock = _snapshot(url)
        assert all(original.values()) and stock['stock_ledger'] and stock['stock_balance']
        _migrate(url, '0079')
        assert original == facts() and stock == _snapshot(url)
        run(BACKEND, '0079', AFTER)
        assert stock == _snapshot(url)
        print({table: len(rows) for table, rows in (original | stock).items()})
    finally:
        engine.dispose()
