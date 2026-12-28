"""Independent protocol client for a prepared, isolated warehouse after upgrade."""
import asyncio
import os
import secrets
from tempfile import TemporaryDirectory
from uuid import uuid4

from ffwms.client import Client, Failure
from live import BIN, env, host, cli, ClientSession, StdioServerParameters, stdio_client


async def exercise(warehouse, owner):
    assert host in ("http://127.0.0.1:18365","http://127.0.0.1:18605")
    os.environ.update(env)
    admin, reviewer, security = Client(), Client(), Client()
    for account, c in [("admin",admin),("approver",reviewer),("e2e-reviewer",security)]:
        c.token=c.call("/auth/login",dict(code=account,password=os.environ["FFWMS_CLI_TEST_PASSWORD"]))["access_token"]
    scope=dict(warehouse_id=warehouse,owner_id=owner)
    def stock():
        return admin.invoke("CAP-WEB-003",scope)["result"]["rows"]
    initial=stock()
    row=initial[0]
    suffix=uuid4().hex[:6]
    user, agent, role = "owner"+suffix, "delegate"+suffix, "scrap"+suffix
    pwd=secrets.token_urlsafe(18)
    admin.call("/admin/roles",dict(code=role,name=role,permissions=["stock.read","return.scrap"]))
    def authorize(target,action,path,payload):
        try:
            admin.call(path,payload)
        except Failure as exc:
            assert exc.data.get("http")==409
        else:
            raise AssertionError("未独立复核敏感授权")
        (request,)=[row for row in security.call("/admin/access-reviews",method="GET")["items"]
                    if row["status"]=="requested" and row["change"]["target"]==target]
        change=request["change"]
        assert change["action"]==action
        if action=="grant":
            assert change["role"]==role
        else:
            assert change["delegator"]==user and change["target"]==agent
        security.call("/admin/access-reviews/"+request["id"]+"/decide",
                      dict(approve=True,note="核对专用报废申请人与委托范围"))
        admin.call(path,payload)
    for name in (user,agent):
        extra=dict(kind="agent",delegator_code=user) if name==agent else {}
        admin.call("/admin/principals",dict(code=name,password=pwd if extra else secrets.token_urlsafe(22),**extra))
        admin.call("/admin/principals/"+name+"/scopes",dict(warehouse_ids=[warehouse],owner_ids=[owner]))
        authorize(name,"grant","/admin/principals/"+name+"/roles",dict(role_code=role))
    link=dict(agent_code=agent,delegator_code=user)
    authorize(agent,"delegate","/admin/delegations",dict(**link,purpose="授权申请验证"))
    cli("connect",host)
    cli("auth","login","--user",agent,"--password-stdin",data=pwd)
    cap="CAP-RET-004"
    payload=dict(doc_no="SCR"+suffix,warehouse_id=warehouse,reason="broken",post=False,
                 lines=[dict(identity_id=row["identity_id"], location_id=row["location_id"],qty="1")])
    args={"command_ref":"D"+suffix,"payload":payload}
    async with stdio_client(StdioServerParameters(command=str(BIN/"ffwms-mcp"),env=env)) as (r,w):
        async with ClientSession(r,w) as session:
            await session.initialize()
            assert cap in {t.name for t in (await session.list_tools()).tools}
            assert (await session.call_tool(cap,dict(args,payload=dict(payload,post=True)))).isError
            requested=await session.call_tool(cap,args)
            assert not requested.isError,requested.content[0].text[:200]
            ref=requested.structuredContent["approval"]["approval_id"]
            assert cli("approval","status",ref,code=4)["status"]=="waiting_approval"
            waiting=await session.call_tool("approval_status",{"id":ref})
            assert waiting.structuredContent["status"]=="waiting_approval"
            reviewer.call("/approvals/"+ref+"/decide",dict(approve=True))
            assert cli("approval","status",ref)["approval"]["status"]=="approved"
            args["approval_id"]=ref
            accepted=await session.call_tool(cap,args)
            assert not accepted.isError,accepted.content[0].text[:200]
            assert (await session.call_tool(cap,args)).structuredContent["replayed"]
            assert stock()==initial
            assert reviewer.call("/approvals/"+ref)["status"]=="consumed"
            assert admin.call("/admin/delegations",method="DELETE",query=link)["revoked"]
            assert (await session.call_tool(cap,args)).isError
            print("requested, approved independently, consumed once, replayed, revoked, stock unchanged")
    for c in admin,reviewer,security:
        c.call("/auth/logout",{})


if __name__=="__main__":
    with TemporaryDirectory() as home:
        env["FFWMS_HOME"]=home
        asyncio.run(exercise(int(os.environ["TEST_WAREHOUSE"]),int(os.environ["TEST_OWNER"])))
