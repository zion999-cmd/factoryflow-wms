"""Existing shared report and its private file stay readable across 0082→0083."""

from p0009_event_upgrade import upgrade_case
from p0009_report_upgrade import OLD

REV = "5474c573145e053f361063574c1645c35795b87c"
SETUP = (
    OLD
    + """
from test_p0009_report_library import new,write,request,account
_,_,a=account(db,s,{"stock.read","report.design","report.publish"})
edition=write(c,a,new(s,share=True))
run=write(c,a,request(s,"generate",revision_id=edition["revision_id"],format="csv"))
accepted(c,a,"CAP-RPT-024",request(s,"download",run_id=run["run_id"]),"old-download")
"""
)
VERIFY = """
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
edition,=ok(c,h,'CAP-RPT-024',dict(**scope,topic='balance',action='library'))['data']['rows']
assert edition['shared']
# The 0082 operator already has design rights. Compare stored roles unchanged and assert only the new grant is absent.
assert ok(c,h,'CAP-RPT-024',dict(**scope,topic='balance',action='versions'))['data']['rows']==[]
assert db.scalar(text('select count(*) from report_revision'))==1
confirm(c,h,{'bin':db.get(Location,bin_id)},task,1,6)
accepted(c,h,'CAP-PA-005',dict(task_id=task,command_ref='physical-new'),'gateway-putaway')
updated=ok(c,h,'CAP-RPT-023',query)
assert float(updated['rows'][0]['on_hand'])==6 and updated['snapshot']!=prior['snapshot']
assert db.scalar(text("select sum(on_hand) from stock_balance where location_id=:b"),dict(b=bin_id))==6
assert db.scalar(text("select count(*) from stock_ledger"))==3
print('old report snapshot verified, putaway resumed, stock 6, ledger 3')
from test_p0008_receipt_access import post
assert post(c,h,'CAP-RPT-026',dict(scope,action='partners',side='customer'),'denied').status_code==404
actor=db.scalar(text("SELECT principal_id FROM api_command WHERE command_ref='old-download'"))
a=dict(Authorization='Bearer '+login(db,code=actor,password=PASSWORD)['access_token'])
db.commit()
file=read(c,a,'old-download').json()['result']['data']['file']
run=db.scalar(text("select id from report_run"))
assert file and ok(c,a,"CAP-RPT-024",dict(scope,topic="balance",action="download",run_id=run))['data']['file']==file
assert db.scalar(text("select count(*) from statement_batch"))==0
print("0082 private CSV unchanged after putaway, old grants have no statement access")
"""


def test_statements_upgrade(temp_databases, tmp_path):
    upgrade_case(
        temp_databases,
        tmp_path,
        REV,
        "0082",
        "0083",
        SETUP,
        VERIFY,
        (
            "business_origin",
            "report_revision",
            "report_run",
            "app_role_permission",
            "app_principal_role",
        ),
    )
