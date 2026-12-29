"""Version-pinned intake with real open work, not a fixture inserted into a later schema."""

import os
import subprocess
import sys
import tarfile
from sqlalchemy import create_engine, text
from p0009_partner_upgrade import PRELUDE
from test_p00051_migration_upgrade import BACKEND, _migrate, _snapshot

REV = "55267e08631a3e9c2bdc0ea4b0ea735c89df087b"

BEFORE = """
from test_p0007_putaway import claim,queue,start
from test_p0008_receipt_access import accepted
s=scene.__wrapped__(db)
c,h,key,receipt=start(db,s)
accepted(c,h,'CAP-IN-008',dict(receipt_id=receipt,line_no=1,command_ref='physical-old',qty='6'),'historical-receive')
task=claim(c,h,s,queue(db,receipt))
assert db.scalar(text("SELECT count(*) FROM stock_ledger"))==1
assert db.scalar(text("SELECT state FROM warehouse_task WHERE id=:task"),dict(task=task))=="created"
"""
AFTER = """
from factoryflow.domain.models import Warehouse, Location
from test_p0007_putaway import confirm
from test_p0008_receipt_access import read,accepted
who=db.scalar(text("SELECT principal_id FROM api_command WHERE command_ref='historical-receive'"))
h=dict(Authorization='Bearer '+login(db,code=who,password=PASSWORD)['access_token'])
db.commit()
assert read(c,h,'historical-receive').status_code==200
wh,owner=db.execute(text('select warehouse_id,owner_id from receipt')).one()
task=db.scalar(text('select id from warehouse_task'))
bin_id=db.scalar(text('select id from location where warehouse_id=:wh and pick_sequence=1'),dict(wh=wh))
data=dict(action='events',topic='inbound',warehouse_id=wh,owner_id=owner)
def trail():
    return ok(c,h,'CAP-AUD-003',data)['rows']
old=trail()
assert old and all(x['recorded_at'] is None and x['capability_id'] is None for x in old)
confirm(c,h,{'bin':db.get(Location,bin_id)},task,1,6)
accepted(c,h,'CAP-PA-005',dict(task_id=task,command_ref='physical-new'),'gateway-putaway')
new=trail()
assert {x['event_key'] for x in old} <= {x['event_key'] for x in new}
assert all(x['command_ref'] is None for x in new if x['event_key'] in {y['event_key'] for y in old})
ledger=[x for x in new if x['source']=='stock_ledger']
assert len(ledger)==3 and len([x for x in ledger if x['command_ref']=='gateway-putaway'])==2
assert db.scalar(text("select sum(on_hand) from stock_balance where location_id=:b"),dict(b=bin_id))==6
assert db.scalar(text("select sum(on_hand) from stock_balance"))==6
assert db.scalar(text('select count(*) from stock_ledger'))==3
print('facts',len(old),len(new),'stock_ledger',len(ledger),'on_hand',6)
"""


def test_0080_in_flight(temp_databases, tmp_path):
    upgrade_case(temp_databases, tmp_path, REV, "0080", "0081", BEFORE, AFTER)


def upgrade_case(temp_databases, tmp_path, revision, old, new, before, after, extra=()):
    _, url = temp_databases("events")
    _migrate(url, old)
    archive = tmp_path / "src.tar"
    subprocess.run(
        [
            "git",
            "archive",
            "-o",
            str(archive),
            revision,
            "backend/src",
            "backend/tests",
        ],
        cwd=BACKEND.parent,
        check=True,
    )
    with tarfile.open(archive) as source:
        source.extractall(tmp_path, filter="data")

    def run(root, version, script):
        paths = os.pathsep.join(str(root / name) for name in ("src", "tests"))
        subprocess.run(
            [sys.executable, "-c", PRELUDE + script + "\ndb.close();engine.dispose()"],
            cwd=tmp_path,
            env=dict(
                os.environ,
                PYTHONPATH=paths,
                EXPECTED_VERSION=version,
                FFWMS_DATABASE_URL=url,
            ),
            check=True,
            timeout=80,
        )

    run(tmp_path / "backend", old, before)

    def projection(table):
        # 0079 added both optional attributes. Check their nullness explicitly in the new version.
        if old == "0077" and table == "inbound_order":
            return "- 'partner_id' - 'partner_snapshot'"
        return ""

    def facts():
        with engine.connect() as conn:
            return {
                table: conn.scalars(
                    text(f"SELECT to_jsonb(t) {projection(table)} FROM {table} t ORDER BY 1")
                ).all()
                for table in (
                    "app_principal",
                    "api_command",
                    "audit_event",
                    "inbound_order",
                    "receipt_confirmation",
                    "putaway_demand",
                    "task_line",
                    *extra,
                )
            }

    engine = create_engine(url)
    try:
        prior, stock = facts(), _snapshot(url)
        assert all(prior.values()) and stock["stock_balance"] and stock["stock_ledger"]
        _migrate(url, new)
        assert facts() == prior and _snapshot(url) == stock
        print({k: len(v) for k, v in (prior | stock).items()})
        run(BACKEND, new, after)
    finally:
        engine.dispose()
