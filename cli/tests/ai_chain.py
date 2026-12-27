"""Opt-in real local model + MCP acceptance. Physical fixtures never run in the application."""

import asyncio
import json
import os
import secrets
import sys
import time
from decimal import Decimal
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from ffwms.client import Client, Failure
from live import BIN, env, host, cli, ClientSession, StdioServerParameters, stdio_client

ROOT = "/copilot/"


def login(code, pwd):
    user = Client()
    user.token = user.call("/auth/login", dict(code=code, password=pwd))["access_token"]
    return user


def infer(tools, goal, expected):
    # Tool schemas only. Never send login sessions or database settings to the model.
    functions = [
        dict(
            name=tool.name,
            description=tool.description,
            parameters=tool.inputSchema["properties"]["arguments"],
        )
        for k, tool in tools.items()
        if k.startswith("plan_")
        and k != "plan_propose_steps"
        and "arguments" in tool.inputSchema["properties"]
    ]
    assert len(functions) == 4
    messages = [
        dict(
            role="system",
            content="仅用给定函数提出有序计划。按用户给出的编码和数量原样提取，缺项请询问，禁止猜测。",
        ),
        dict(role="user", content=goal),
    ]
    payload = dict(
        model="qwen3.5:9b",
        messages=messages,
        tools=[dict(type="function", function=func) for func in functions],
        think=False,
        stream=False,
        options=dict(temperature=0, num_ctx=16384),
    )
    req = Request(
        "http://127.0.0.1:11434/api/chat",
        json.dumps(payload).encode(),
        {"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=120) as r:
        (call,) = json.load(r)["message"]["tool_calls"]
    assert call["function"]["name"] == "plan_" + expected
    return call["function"]["arguments"]


async def chain(session, manager, field, reviewer, tag, staff):
    tools = {t.name: t for t in (await session.list_tools()).tools} if session else {}

    async def mcp(name, **args):
        out = await session.call_tool("plan_" + name, args)
        assert out.structuredContent and out.structuredContent.get("result"), (
            out.content[0].text[:240]
        )
        return out.structuredContent["result"]

    def human(key, **payload):
        return field.invoke("CAP-" + key, payload)["result"]

    async def plan(template, goal, expect, gate=None):
        assert "CAP" not in goal
        ref = secrets.token_hex(12)
        print(tag, template, goal, flush=True)
        if session:
            args = (
                expect if template == "propose_steps" else infer(tools, goal, template)
            )
            assert args == expect, (args, expect)
            job = await mcp(template, client_ref=ref, goal=goal, arguments=args)
        elif template == "propose_steps":
            job = manager.call(
                ROOT + "plans",
                dict(template=template, goal=goal, arguments=expect, client_ref=ref),
            )
        else:
            thread = manager.call(ROOT + "threads", dict(title=goal[:40]))
            job = manager.call(
                ROOT + "threads/" + thread["id"] + "/jobs",
                dict(goal=goal, client_ref=ref),
            )
        jid = job["id"]
        url = ROOT + "jobs/" + jid

        async def state():
            until = time.monotonic() + 160
            while time.monotonic() < until:
                row = await mcp("status", id=jid) if session else manager.call(url)
                if row["state"] != "running":
                    print(
                        jid,
                        row["state"],
                        len(row["steps"]),
                        row["events"][-1]["message"],
                        flush=True,
                    )
                    assert row["state"] != "failed", row.get("pending")
                    return row
                await asyncio.sleep(0.4)
            raise TimeoutError(jid)

        async def resume(row):
            if session:
                await mcp("resume", id=jid, revision=row["revision"])
            else:
                manager.call(url + "/resume", dict(revision=row["revision"]))
            return await state()

        row = await state()
        steps = row["steps"]
        bodies = [s["payload"] for s in steps]
        if template == "build_factory":
            assert (
                len(steps) == 18
                and bodies[0]["code"] == expect["owner"]
                and bodies[1]["code"] == expect["uom"]
            )
            assert [bodies[n]["code"] for n in (2, 9)] == expect["warehouses"]
            for n in (3, 10):
                assert [bodies[n]["code"], bodies[n + 2]["code"]] == expect["zones"]
            assert [p["sku"] for p in bodies[-2:]] == expect["products"]
        elif template == "create_documents":
            a, b = bodies
            assert (
                a["order_no"] == expect["purchase"] and b["order_no"] == expect["sales"]
            )
            assert a["lines"] == [dict(product_id=prod, expected_qty="10", uom=uom)]
            assert (
                b["lines"] == [dict(product_id=prod, qty="4")]
                and b["staging_location_id"] == stage
            )
            assert all(p[k] == v for p in bodies for k, v in scope.items())
        elif template == "assign_pick":
            assert (
                bodies[0]["order_id"] == oid
                and bodies[0]["staging_location_id"] == stage
            )
            assert bodies[1]["assignee"] == staff
        if row["state"] == "waiting_confirmation":
            if session:
                (review,) = [
                    r for r in manager.call(ROOT + "reviews") if r["id"] == jid
                ]
                assert [s["payload"] for s in review["steps"]] == bodies
                release = manager.call(
                    ROOT + "reviews/" + jid,
                    dict(
                        accept=True,
                        revision=review["revision"],
                        digest=review["digest"],
                    ),
                )
                row = await resume(release)
            else:
                manager.call(url + "/confirm", dict(revision=row["revision"]))
                row = await state()

        async def results(row):
            values = []
            for event in row["events"]:
                if event["kind"] == "tool":
                    assert event["number"] == len(values) + 1
                    data = (
                        await mcp("receipt", id=jid, ref=event["ref"])
                        if session
                        else manager.call(url + "/receipts/" + event["ref"])
                    )
                    values.append(data["result"])
            return values

        if gate == "field":
            assert row["state"] == "stopped" and row["events"][-1]["kind"] == "field"
            task = (await results(row))[0]["task_id"]
            row = await resume(row)
            assert row["state"] == "stopped" and len(await results(row)) == 2
            human("OUT-004", task_id=task, line_no=1, qty="4")
            human("OUT-004", task_id=task)
            row = await resume(row)
        if gate == "approval":
            assert row["state"] == "waiting_approval"
            assert not await results(row)
            aid = row["pending"]["approval"]
            reviewer.call("/approvals/" + aid + "/decide", dict(approve=True))
            row = await resume(row)
            assert reviewer.call("/approvals/" + aid)["status"] == "consumed"
        assert row["state"] == "succeeded" and all(
            s["status"] == "succeeded" for s in row["steps"]
        )
        values = await results(row)
        assert len(values) == len(steps) > 0
        if gate == "approval":
            assert values[-1]["rows"] == stock["rows"]
        return values

    uom, sku = "U" + tag, "P" + tag
    factory = dict(
        owner="O" + tag,
        uom=uom,
        warehouses=["W" + tag, "V" + tag],
        zones=["ZA" + tag, "ZB" + tag],
        products=[sku, "R" + tag],
    )
    data = await plan(
        "build_factory",
        f"初始化制造工厂，货主 O{tag}，计量单位 {uom}，仓库 W{tag}、V{tag}，每仓库区 ZA{tag}、ZB{tag}，物料 {sku}、R{tag}。",
        factory,
    )
    wh, owner, prod = data[2]["id"], data[0]["id"], data[-2]["product"]["id"]
    shelf, dock, stage = data[4]["id"], data[7]["location_id"], data[8]["location_id"]
    scope = dict(warehouse_id=wh, owner_id=owner)
    pre = f"仓库编号 {wh}，货主编号 {owner}，"
    docs = dict(
        **scope,
        product_id=prod,
        uom=uom,
        purchase="PO" + tag,
        sales="SO" + tag,
        incoming=10,
        outgoing=4,
        staging_location_id=stage,
    )
    po, so = await plan(
        "create_documents",
        pre
        + f"物料编号 {prod}，单位 {uom}，创建采购入库单 PO{tag} 数量10、销售出库单 SO{tag} 数量4，暂存位编号 {stage}。",
        docs,
    )
    oid = so["order_id"]
    receipt = human(
        "IN-007",
        inbound_order_id=po["inbound_order_id"],
        receipt_no="RC" + tag,
        dock_location_id=dock,
    )
    human("IN-008", receipt_id=receipt["receipt_id"], line_no=1, qty="10")

    async def digital(goal, key, gate=None, **payload):
        return (
            await plan(
                "propose_steps",
                goal,
                dict(
                    steps=[dict(key="CAP-" + key, payload=payload)]
                    + (
                        [dict(key="CAP-WEB-003", payload=scope)]
                        if gate == "approval"
                        else []
                    )
                ),
                gate,
            )
        )[0]

    task = (await digital("生成上架任务", "PA-004", warehouse_id=wh))["tasks"][0][
        "task_id"
    ]
    human("TASK-010", task_id=task, line_no=1, qty="10", to_location_id=shelf)
    human("PA-005", task_id=task)
    await digital("进行出库分配", "OUT-002", order_id=oid)
    human("OUT-003", order_id=oid)
    pick = await plan(
        "assign_pick",
        f"已预占出库单编号 {oid}，暂存位编号 {stage}，生成拣货任务并分派给 {staff}，等待实物过账。",
        dict(order_id=oid, staging_location_id=stage, assignee=staff),
        "field",
    )
    assert pick[2]["document"]["state"] == "posted"
    binding = human("WEB-002", order_id=oid, **scope)["rows"][0]["lines"][0]["staged"][
        0
    ]["id"]
    box, pack = "HU" + tag, "PK" + tag
    hu = human("WEB-016", action="create", code=box, **scope)["hu_id"]
    human("OUT-012", action="open", code=pack, hu_id=hu)
    inside = human(
        "OUT-012",
        action="pack_staged",
        code=pack,
        order_id=oid,
        binding_id=binding,
        qty="4",
        command_ref="LOAD" + tag,
    )
    human("OUT-012", action="seal", code=pack)
    sid = human(
        "WEB-010",
        order_id=oid,
        shipment_no="SH" + tag,
        lines=[dict(binding_id=inside["binding_id"], qty="4")],
    )["shipment_id"]
    human("OUT-012", action="link_shipment", code=pack, shipment_id=sid)
    human(
        "OUT-019",
        shipment_id=sid,
        action="verify",
        revision=0,
        observed=[dict(line_no=1, sku=sku, qty="4", packing_code=pack, hu_code=box)],
    )
    human(
        "OUT-019", shipment_id=sid, action="load", revision=1, transport_ref="TR" + tag
    )
    human("OUT-005", shipment_id=sid, check_revision=2)
    order, stock = await plan(
        "check_order_stock",
        pre + f"核实出库单编号 {oid}，再查询库存。",
        dict(**scope, order_id=oid),
    )
    assert order["rows"][0]["id"] == oid and order["rows"][0]["state"] == "shipped"
    (row,) = [r for r in stock["rows"] if Decimal(r["on_hand"]) > 0]
    assert Decimal(row["on_hand"]) == 6 and row["location_id"] == shelf
    await digital(
        "报废申请，独立审批，不执行报废过账，再查询库存",
        "RET-004",
        "approval",
        doc_no="SCR" + tag,
        warehouse_id=wh,
        reason="broken",
        post=False,
        lines=[dict(identity_id=row["identity_id"], location_id=shelf, qty="1")],
    )
    assert human("WEB-003", **scope)["rows"] == stock["rows"]
    print("verified", tag, wh, owner, prod, oid, sid, flush=True)


async def main():
    assert (
        host == "http://127.0.0.1:18365"
        and os.environ["FFWMS_AI_ACCEPTANCE"] == "isolated"
    )
    os.environ.update(env)
    pwd = os.environ["FFWMS_CLI_TEST_PASSWORD"]
    admin, reviewer = login("admin", pwd), login("approver", pwd)
    tag = sys.argv[1]
    assert tag.isalnum() and len(tag) <= 7
    manager, staff, proxy = "M" + tag, "F" + tag, "A" + tag
    role, fieldrole = "PLAN" + tag, "SITE" + tag
    keys = "IN-007 IN-008 TASK-010 PA-005 OUT-003 OUT-004 WEB-002 WEB-016 OUT-012 WEB-010 OUT-019 OUT-005 WEB-003".split()
    permissions = {
        p
        for c in admin.caps()
        if c["capability_id"][4:] in keys
        for p in c["permissions"]
    }
    digital = "masterdata.write inbound.write outbound.write task.read task.write outbound.allocate stock.read outbound.read return.scrap".split()
    for code, actions in (
        (role, digital),
        (fieldrole, sorted(permissions | {"task.read"})),
    ):
        admin.call(
            "/admin/roles",
            dict(code=code, name=code, permissions=["*.global", *actions]),
        )
    creds = {}
    for name in (manager, staff, proxy):
        extra = dict(kind="agent", delegator_code=manager) if name == proxy else {}
        creds[name] = secrets.token_urlsafe(24)
        admin.call("/admin/principals", dict(code=name, password=creds[name], **extra))
        admin.call(
            "/admin/principals/" + name + "/roles",
            dict(role_code=fieldrole if name == staff else role),
        )
    operator = login(manager, creds[manager])
    field = login(staff, creds[staff])
    if sys.argv[2] == "internal":
        return await chain(None, operator, field, reviewer, tag, staff)
    assert sys.argv[2] == "external"
    admin.call(
        "/admin/delegations",
        dict(agent_code=proxy, delegator_code=manager, purpose="隔离联验"),
    )
    cli("connect", host)
    cli("auth", "login", "--user", proxy, "--password-stdin", data=creds[proxy])
    async with stdio_client(
        StdioServerParameters(command=str(BIN / "ffwms-mcp"), env=env)
    ) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            await chain(session, operator, field, reviewer, tag, staff)


if __name__ == "__main__":
    with TemporaryDirectory() as home:
        env["FFWMS_HOME"] = home
        try:
            asyncio.run(main())
        except Failure as exc:
            print(exc.data["error"])
            raise
