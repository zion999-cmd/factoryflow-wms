"""Continuous CLI acceptance against the isolated station only. No DB connections."""
import asyncio
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from live import (BIN, ClientSession, StdioServerParameters, cli, env, host, invoke, stdio_client)


def code(prefix):
    return prefix + uuid4().hex[:7].upper()


async def external(scope):
    async with stdio_client(StdioServerParameters(command=str(BIN / "ffwms-mcp"), env=env)) as (r,w):
        async with ClientSession(r,w) as client:
            await client.initialize()
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            assert "CAP-WEB-003" in names
            assert names.isdisjoint({"CAP-RES-015", "CAP-CFG-002", "CAP-PROD-005"})
            response = await client.call_tool("CAP-WEB-003", {"payload": scope})
            assert not response.isError
            return response.structuredContent["result"]["rows"]


def run():
    assert host in ("http://127.0.0.1:18365", "http://127.0.0.1:18366", "http://127.0.0.1:18605")
    cli("connect", host)
    cli("auth", "login", "--user", "admin", "--password-stdin", data=os.environ["FFWMS_CLI_TEST_PASSWORD"])
    md = "CAP-MD-012"

    def add(entity, **fields):
        return invoke(md, action="create", entity=entity, name="联验"+entity, **fields)["id"]

    wh_code=code("W")
    wh=add("warehouse",code=wh_code)
    owner=add("owner",code=code("O"))
    scope=dict(warehouse_id=wh,owner_id=owner)
    zone=add("zone",code=code("Z"),warehouse_id=wh)
    def loc(name):
        return add("location",code=name,warehouse_id=wh,zone_id=zone,kind="bulk",allocatable=True)
    shelf, line=code("B"),code("L")
    rack,target=loc(shelf),loc(line)
    def special(kind):
        return invoke("CAP-WEB-017",warehouse_id=wh,kind=kind,code=code("ST"),name=kind)["location_id"]
    dock,stage=special("dock"),special("staging")
    uom=code("U")
    invoke(md,action="create",entity="uom",code=uom,name="联验件")
    sku,lot,pallet,box=code("LOT"),code("BATCH"),code("PLT"),code("BOX")
    def product(ref,batch):
        return invoke("CAP-MD-013",action="create",sku=ref,name="联验件",uom=uom,
                      owner_id=owner,batch_tracked=batch,unit_net_weight_kg="0.5")["product"]["id"]
    prod=product(sku,True)
    raw=product(code("RAW"),False)
    invoke("CAP-MD-011",action="create_lot",product_id=prod,code=lot,supplier_lot=code("SL"))
    typ=code("HUT")
    invoke("CAP-HU-008",action="create",code=typ,name=typ,mixing_policy="SINGLE_PRODUCT",
           max_weight_kg="200",tare_weight_kg="10",length_cm="50",width_cm="40",height_cm="15",
           max_bearing_weight_kg="500")
    hu=invoke("CAP-WEB-016",action="create",code=pallet,hu_type=typ,**scope)["hu_id"]
    invoke("CAP-HU-009",action="register",carrier_code=code("PAL"),carrier_type="pallet",
           owner_id=owner,tare_weight_kg="10")
    role,person,agent=code("READ"),code("STAFF"),code("AGENT")
    cli("provision","role",data=dict(code=role,name="联验查询",permissions=["stock.read"]))
    pwd=uuid4().hex
    for who in (person,agent):
        extra=dict(kind="agent",delegator_code=person) if who==agent else {}
        cli("provision","principal",data=dict(code=who,password=pwd if extra else uuid4().hex,**extra))
        cli("provision","grant",data=dict(code=who,role_code=role))
        cli("provision","scope",data=dict(code=who,warehouse_ids=[wh],owner_ids=[owner]))
    cli("provision","delegate",data=dict(agent_code=agent,delegator_code=person,purpose="联验"))
    print("A",wh_code,wh,owner,sku,lot,uom,flush=True)
    def stock(product_id):
        return invoke("CAP-WEB-003",product_id=product_id,**scope)["rows"]
    def total(product_id):
        return sum(D(s["on_hand"]) for s in stock(product_id))
    def receive(product_id,**fields):
        order=invoke("CAP-IN-006",order_no=code("IN"),dispatch=True,**scope,
                     lines=[dict(product_id=product_id,expected_qty="10",uom=uom)])
        receipt=invoke("CAP-IN-007",inbound_order_id=order["inbound_order_id"],
                       receipt_no=code("R"),dock_location_id=dock)
        invoke("CAP-IN-008",receipt_id=receipt["receipt_id"],line_no=1,qty="10",**fields)
        task=invoke("CAP-PA-004",warehouse_id=wh)["tasks"][0]["task_id"]
        invoke("CAP-TASK-010",task_id=task,line_no=1,qty="10",to_location_id=rack)
        invoke("CAP-PA-005",task_id=task)
        assert total(product_id)==10
    receive(prod,lot_code=lot,hu_allocations=[dict(qty="10",hu_id=hu)])
    order_no=code("OUT")
    order_id=invoke("CAP-OUT-001",order_no=order_no,staging_location_id=stage,
                    dispatch_mode="checked",lines=[dict(product_id=prod,qty="4")],**scope)["order_id"]
    invoke("CAP-OUT-002",order_id=order_id)
    invoke("CAP-OUT-003",order_id=order_id)
    pick=invoke("CAP-WEB-014",order_id=order_id,staging_location_id=stage)
    invoke("CAP-TASK-008",task_id=pick["task_id"],assignee="admin")
    subprocess.run(["node","e2e/terminal-flow.mjs",wh_code,order_no,pick["task_no"],sku],
                   cwd=Path(__file__).resolve().parents[2]/"web",check=True,timeout=150)
    detail = cli("task", "status", str(pick["task_id"]))["result"]["document"]
    assert detail["state"] == "posted" and detail["task_no"] == pick["task_no"]
    def read_order():
        return invoke("CAP-WEB-002",order_id=order_id,**scope)["rows"][0]
    binding=read_order()["lines"][0]["staged"][0]["id"]
    pack=code("PACK")
    pack_id=invoke("CAP-WEB-016",action="create",code=box,**scope)["hu_id"]
    invoke("CAP-OUT-012",action="open",code=pack,hu_id=pack_id)
    inside=invoke("CAP-OUT-012",action="pack_staged",code=pack,order_id=order_id,
                  binding_id=binding,qty="4",command_ref=code("LOAD"))
    invoke("CAP-OUT-012",action="seal",code=pack)
    sid=invoke("CAP-WEB-010",order_id=order_id,shipment_no=code("SHIP"),
               lines=[dict(binding_id=inside["binding_id"],qty="4")])["shipment_id"]
    invoke("CAP-OUT-012",action="link_shipment",code=pack,shipment_id=sid)
    invoke("CAP-OUT-019",shipment_id=sid,action="verify",revision=0,observed=[
        dict(line_no=1,sku=sku,lot_code=lot,qty="4",packing_code=pack,hu_code=box)])
    invoke("CAP-OUT-019",shipment_id=sid,action="load",revision=1,transport_ref=code("TR"))
    assert total(prod)==10
    invoke("CAP-OUT-005",shipment_id=sid,check_revision=2)
    assert total(prod)==6 and read_order()["state"]=="shipped"
    assert any(s["lot_code"]==lot and s["hu_code"]==pallet and D(s["on_hand"])==6 for s in stock(prod))
    print("B",order_no,order_id,pick["task_no"],sid,total(prod),flush=True)
    receive(raw)
    work=invoke("CAP-PROD-002",action="create",order_no=code("WORK"),location_id=target,**scope,
                priority="normal",custody="wms",required_at=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
                lines=[dict(product_id=raw,qty="6",uom=uom)])
    key=dict(order_id=work["id"],version=1)
    def step(cap,**body):
        result=invoke("CAP-PROD-"+cap,**key,**body)
        key["version"]=result.get("version",key["version"])
        return result
    step("002",action="release")
    step("004",action="reserve")
    piece=step("006")["positions"][0]["piece_id"]
    task=step("005",action="prepare",piece_id=piece,qty="6",event_no=code("PRE"))["task_id"]
    group = "reason.production"
    reason = dict(group=group, code=code("RET"))
    invoke("CAP-CFG-002", action="create", name="生产余料", **reason)

    def requirement(required):
        state = invoke("CAP-CFG-001", action="list_items", group=group, limit=1)["requirement"]
        result = invoke("CAP-CFG-002", action="set_requirement", group=group,
                        expected_version=state["version"], impact_digest=state["digest"],
                        required=required, change_reason="验证退料标准及在办接续")
        assert result["item"]["required"] == required

    requirement(True)
    for action,qty,options in [("deliver","6",dict(destination=line)),("handover","6",{}),
                              ("consume","4",{}),("return","2",dict(destination=shelf,note="余料"))]:
        body = dict(action=action, qty=qty, task_id=task, event_no=code("EV"), **options)
        if action == "return":
            bad = cli("invoke", "CAP-PROD-005", data=dict(key, **body), code=3)
            assert bad["http"] == 409 and total(raw) == 6
            assert len(step("006")["feeds"][0]["events"]) == 4
            body["business_reason"] = dict(reason, version=1)
        result = step("005", **body)
        if action == "return":
            assert result["business_reason"] == dict(reason, name="生产余料", version=1)
            requirement(False)
        assert total(raw)==(6 if action in ("consume","return") else 10)
    assert len(step("006")["feeds"][0]["events"])==5
    print("C",key["order_id"],task,total(raw),flush=True)
    verified=invoke("CAP-WEB-003",**scope)["rows"]
    cli("auth","logout")
    cli("auth","login","--user",agent,"--password-stdin",data=pwd)
    assert asyncio.run(external(scope))==verified
    cli("auth","logout")
    print("E",json.dumps(scope),len(verified),"MCP and CLI agree")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        env["FFWMS_HOME"]=d
        run()
