"""Opt-in local MCP driver, separate from operator approval and database verification."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from ffwms.client import Client


def inventory_goal(tools, goal):
    from urllib.request import Request, urlopen

    # Only real, read-only workbench tools. Do not pass any session or user secrets.
    assert "CAP-" not in goal
    offered = []
    for code in ("CAP-WEB-002", "CAP-WEB-003", "CAP-WEB-004", "CAP-PROD-001"):
        if code in tools:
            t = tools[code]
            # Shift comparison is over the whole warehouse and owner, no lot or SKU filter.
            schema = t.inputSchema["properties"]["payload"]
            if (
                "warehouse_id" not in schema["properties"]
                or "owner_id" not in schema["properties"]
            ):
                continue
            scope = {k: schema["properties"][k] for k in ("warehouse_id", "owner_id")}
            offered.append(
                dict(
                    type="function",
                    function=dict(
                        name=code.replace("-", "_"),
                        description={
                            "CAP-WEB-002": "出库单进度",
                            "CAP-WEB-003": "库存台账、在库数量和可用量",
                            "CAP-WEB-004": "仓库任务进度",
                            "CAP-PROD-001": "生产需求",
                        }[code]
                        + " "
                        + t.description,
                        parameters=dict(
                            type="object",
                            properties=scope,
                            required=list(scope),
                            additionalProperties=False,
                        ),
                    ),
                )
            )
    assert len(offered) >= 2
    body = dict(
        model="qwen3.5:0.8b",
        tools=offered,
        stream=False,
        think=False,
        options=dict(temperature=0, num_ctx=8192),
        messages=[
            dict(
                role="system",
                content="用合适的查询工具核实事实。不要补充未指定的筛选项。",
            ),
            dict(role="user", content=goal),
        ],
    )
    req = Request(
        "http://127.0.0.1:11434/api/chat",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=55) as resp:
        result = json.load(resp)
    assert result["eval_count"] > 0
    (tool,) = result["message"]["tool_calls"]
    return tool["function"]["name"].replace("_", "-"), tool["function"]["arguments"]


async def main(data, home):
    url = data["server"]
    assert urlsplit(url).hostname == "127.0.0.1"
    os.environ.update(FFWMS_HOME=home, FFWMS_URL=url)
    actor = Client()
    actor.token = data["manager"]
    env = dict(
        PATH=os.environ["PATH"],
        HOME=home,
        FFWMS_HOME=home,
        FFWMS_URL=url,
        FFWMS_TOKEN=data["agent"],
    )
    cmd = str(Path(sys.executable).parent / "ffwms-mcp")
    async with (
        stdio_client(StdioServerParameters(command=cmd, env=env)) as (r, w),
        ClientSession(r, w) as c,
    ):
        await c.initialize()
        tools = {t.name: t for t in (await c.list_tools()).tools}
        names = set(tools)

        async def invoke(name, **kw):
            assert name in names, name
            answer = await c.call_tool(name, kw)
            if answer.isError or not answer.structuredContent:
                raise ValueError("未取得委托回执 " + name)
            return answer.structuredContent["result"]

        goal = data["goal"]
        if data.get("natural"):
            key, payload = await asyncio.to_thread(inventory_goal, tools, goal)
            assert key == "CAP-WEB-003" and not set(payload) - {
                "warehouse_id",
                "owner_id",
                "offset",
                "limit",
                "include_empty",
            }, (key, sorted(payload))
            assert payload.get("include_empty", False) is False
            assert payload == data["scope"]
            return await invoke(key, payload=payload)
        args = data["arguments"]
        assert "CAP-" not in goal
        key = args["steps"][0]["key"]
        assert key not in names
        job = await invoke(
            "plan_propose_steps",
            client_ref=data["client_ref"],
            goal=goal,
            arguments=args,
        )
        jid = job["id"]
        assert job["state"] == "waiting_confirmation"
        (review,) = [x for x in actor.call("/copilot/reviews") if x["id"] == jid]
        assert [(x["key"], x["payload"]) for x in review["steps"]] == [
            (key, args["steps"][0]["payload"])
        ]
        release = actor.call(
            "/copilot/reviews/" + jid,
            dict(accept=True, digest=review["digest"], revision=review["revision"]),
        )
        await invoke("plan_resume", id=jid, revision=release["revision"])
        async with asyncio.timeout(45):
            while True:
                row = await invoke("plan_status", id=jid)
                if row["state"] != "running":
                    break
                await asyncio.sleep(0.2)
        assert row["state"] == "succeeded", row["state"]
        (event,) = [e for e in row["events"] if e["kind"] == "tool"]
        assert event["key"] == key
        return (await invoke("plan_receipt", id=jid, ref=event["ref"]))["result"]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        print(json.dumps(asyncio.run(main(json.load(sys.stdin), home))))
