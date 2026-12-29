"""0081 report receipts and a pending putaway survive the addition of the library."""

from p0009_event_upgrade import BEFORE, upgrade_case

REV = "bff41959440763d9f6560c25763872c10454b088"
OLD = (
    BEFORE
    + """
from test_p0009_report_design import args
data=args(s,'balance',['on_hand'],'summary')
report=accepted(c,h,'CAP-RPT-023',data,'before-library')
assert float(report['rows'][0]['on_hand'])==6
"""
)
NEW = """
from factoryflow.domain.models import Location
from test_p0007_putaway import confirm
from test_p0008_receipt_access import read,accepted
who=db.scalar(text("SELECT principal_id FROM api_command WHERE command_ref='before-library'"))
h=dict(Authorization='Bearer '+login(db,code=who,password=PASSWORD)['access_token'])
db.commit()
assert read(c,h,'historical-receive').status_code==200
prior=read(c,h,'before-library').json()['result']
wh,owner=db.execute(text('select warehouse_id,owner_id from receipt')).one()
task=db.scalar(text('select id from warehouse_task'))
bin_id=db.scalar(text('select id from location where warehouse_id=:wh and pick_sequence=1'),dict(wh=wh))
scope=dict(warehouse_id=wh,owner_id=owner)
query=dict(**scope,action='query',design=dict(topic='balance',columns=['on_hand'],view='summary'))
assert ok(c,h,'CAP-RPT-023',query)['snapshot']==prior['snapshot']
assert ok(c,h,'CAP-RPT-024',dict(**scope,topic='balance',action='library'))['data']['rows']==[]
assert c.post('/v1/capabilities/CAP-RPT-025',headers=h,json=dict(command_ref='no-implicit-rights',payload=dict(
    **scope,action='save',title='no grant',topic='balance',design=query['design'],days=1,version=0,
    shared=False,archived=False))).status_code==404
assert db.scalar(text('select count(*) from report_revision'))==0
confirm(c,h,{'bin':db.get(Location,bin_id)},task,1,6)
accepted(c,h,'CAP-PA-005',dict(task_id=task,command_ref='physical-new'),'gateway-putaway')
updated=ok(c,h,'CAP-RPT-023',query)
assert float(updated['rows'][0]['on_hand'])==6 and updated['snapshot']!=prior['snapshot']
assert db.scalar(text("select sum(on_hand) from stock_balance where location_id=:b"),dict(b=bin_id))==6
assert db.scalar(text("select count(*) from stock_ledger"))==3
print('old report snapshot verified, putaway resumed, stock 6, ledger 3')
"""


def test_0081_library(temp_databases, tmp_path):
    upgrade_case(
        temp_databases, tmp_path, REV, "0081", "0082", OLD, NEW, ("business_origin",)
    )
