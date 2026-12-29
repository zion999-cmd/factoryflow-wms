"""Explicitly opt in against a fresh isolated HTTP site. No DB or backend imports."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BIN = Path(sys.executable).parent
host = os.environ["FFWMS_CLI_TEST_URL"]
assert host in ("http://127.0.0.1:18365", "http://127.0.0.1:18366", "http://127.0.0.1:18605")
env = {k: os.environ[k] for k in ("HOME", "PATH")}
env["FFWMS_URL"] = host


def cli(*args, data=None, code=0):
    if isinstance(data, (dict, list)):
        args = [*args, "--input", "-"]
        data = json.dumps(data)
    res = subprocess.run([BIN / "ffwms", *args], input=data, text=True, env=env,
                         capture_output=True, timeout=60)
    assert res.returncode == code, (args, res.returncode, res.stdout[:350], res.stderr[:220])
    obj = json.loads(res.stdout)
    assert "access_token" not in res.stdout
    return obj


def invoke(cap, **kwargs):
    return cli("invoke", cap, data=kwargs)["result"]


async def run():
    tag = uuid4().hex[:8]
    admin = os.environ["FFWMS_CLI_TEST_PASSWORD"]
    cli("connect", host)
    cli("auth", "login", "--user", "admin", "--password-stdin", data=admin)
    assert cli("auth", "whoami")["result"]["global_scope"]
    assert "build_factory" in cli("plan","catalog")["result"]["templates"]
    assert isinstance(cli("plan","reviews")["result"],list)
    plan=dict(goal="建立两个备件仓",client_ref="batch"+tag,template="propose_steps",
              arguments=dict(steps=[dict(key="CAP-MD-012",payload=dict(entity="warehouse",
                  action="create",name="备件仓"+n,code="BK"+n+tag)) for n in ("A","B")]))
    offer=cli("plan","offer",data=plan,code=8)["result"]
    assert offer["state"]=="waiting_confirmation"
    key=offer["id"]
    cli("job","confirm",key,"--revision",str(offer["revision"]),code=5)
    from time import monotonic
    until=monotonic()+30
    while monotonic()<until:
        probe=subprocess.run([BIN/"ffwms","job","status",key],env=env,capture_output=True,text=True,timeout=30)
        if probe.returncode!=5:
            assert probe.returncode==0
            break
    else:
        raise TimeoutError("未取得终态")
    job=json.loads(probe.stdout)["result"]
    assert [step["status"] for step in job["steps"]]==["succeeded","succeeded"]
    assert cli("plan","offer",data=plan)["result"]["id"]==key
    assert cli("plan","receipt",key,job["steps"][1]["ref"])["result"]["result"]["id"]>0
    md = "CAP-MD-012"
    assert cli("capabilities", "list", "--search", md)["result"]["total"] == 1
    assert cli("capabilities", "describe", md)["result"]["contract_version"]
    payload = dict(entity="warehouse", action="create", code="W"+tag, name="跨入口仓")
    ref = "first-" + tag
    wh = cli("invoke", md, "--ref", ref, data=payload)["result"]["id"]
    assert cli("command", "status", ref)["result"]["id"] == wh
    assert cli("invoke", md, "--recover", "--ref", ref, data=payload)["replayed"]
    assert cli("invoke", md, "--ref", ref, data=dict(payload, name="变更"), code=3)["http"] == 409
    assert cli("command", "status", "missing-"+tag, code=6)["status"] == "unknown"
    assert cli("preview", md, data=payload, code=3)["error"]["code"] == "READ_ONLY_REQUIRED"
    owner = invoke(md, entity="owner", action="create", code="O"+tag, name="跨入口货主")["id"]
    zone = invoke(md, entity="zone", action="create", code="Z"+tag, warehouse_id=wh, name="拣货区")["id"]
    rows = [dict(capability_id=md, payload=dict(entity="location", action="create", kind="bulk",
                 code=f"B{i}{tag}", name="库位", warehouse_id=wh, zone_id=zone)) for i in (1, 2)]
    assert len(cli("batch", "--ref", tag, data=rows)["result"]["results"]) == 2
    parent, agent, role = "human"+tag, "agent"+tag, "read"+tag
    pwd = secrets.token_urlsafe(24)
    cli("provision", "role", data=dict(code=role, name="库存查询", permissions=["stock.read"]))
    for user in [parent, agent]:
        principal = dict(code=user, password=pwd if user == agent else secrets.token_urlsafe(24))
        if user == agent:
            principal.update(kind="agent", delegator_code=parent)
        cli("provision", "principal", data=principal)
        cli("provision", "grant", data=dict(code=user, role_code=role))
        cli("provision", "scope", data=dict(code=user, warehouse_ids=[wh], owner_ids=[owner]))
    cli("provision", "delegate", data=dict(agent_code=agent, delegator_code=parent, purpose="库存核验"))
    cli("auth", "logout")
    cli("auth", "login", "--user", agent, "--password-stdin", data=pwd)
    me = cli("auth", "whoami")["result"]
    assert me["delegated_by"] == parent and me["warehouse_ids"] == [wh]
    async with stdio_client(StdioServerParameters(command=str(BIN / "ffwms-mcp"), env=env)) as (r, w):
        async with ClientSession(r, w) as client:
            result = await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert md not in tools and tools["CAP-WEB-003"].outputSchema
            args = {"payload": {"warehouse_id": wh, "owner_id": owner}}
            read = "CAP-RES-013"
            assert read in tools and "CAP-RES-015" not in tools
            cfg = dict(args["payload"], action="get_config")
            before = cli("preview", read, data=cfg)["result"]
            illegal = dict(cfg, action="set_config", weights={"distance":80})
            assert cli("preview", read, data=illegal, code=3)["status"]=="rejected"
            assert (await client.call_tool(read, {"payload":illegal})).isError
            assert cli("preview", read, data=cfg)["result"]==before
            query = await client.call_tool("CAP-WEB-003", args)
            assert not query.isError, query.content[0].text[:200]
            assert query.structuredContent["result"] == invoke("CAP-WEB-003", **args["payload"])
            denied = await client.call_tool(md, {"payload": payload})
            assert denied.isError
            print(result.protocolVersion, len(tools), "tools, stock verified, write refused")
            # Exercise the same open CLI and stdio agent sessions across a role revision.
            from ffwms.client import Client
            os.environ.update(env)
            operator = Client()
            operator.token = operator.call("/auth/login", dict(code="admin", password=admin))["access_token"]
            try:
                path = "/admin/roles/" + role
                def replace(version, permissions):
                    update = operator.call(path, dict(expected_version=version, permissions=permissions),
                                           method="PUT")
                    assert update["version"] == version + 1 and update["permissions"] == permissions

                replace(1, [])
                assert cli("invoke", "CAP-WEB-003", data=args["payload"], code=3)["http"] == 404
                assert (await client.call_tool("CAP-WEB-003", args)).isError
                assert "stock.read" not in cli("auth", "whoami")["result"]["permissions"]
                replace(2, ["stock.read"])
                assert not (await client.call_tool("CAP-WEB-003", args)).isError
                assert invoke("CAP-WEB-003", **args["payload"]) == query.structuredContent["result"]
                print("CLI and MCP: live role revocation and restoration verified")
            finally:
                operator.call("/auth/logout", {})
            cli("auth", "logout")
            assert (await client.call_tool("CAP-WEB-003", args)).isError


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        env["FFWMS_HOME"] = d
        asyncio.run(run())
