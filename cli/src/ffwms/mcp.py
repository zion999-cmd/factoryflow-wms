"""stdio MCP transport. No human login, management or arbitrary HTTP tool."""
import asyncio
import json

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .client import Client, Failure, segment

server = Server("ffwms", version="1.0.0")
META = {"type": "object", "properties": {"status": {"type": "string"}},
        "required": ["status"], "additionalProperties": True}


def agent():
    c = Client("mcp")
    me = c.call("/auth/me")
    if me["principal_type"] != "agent" or not me.get("delegated_by"):
        raise Failure("DELEGATION_REQUIRED", "仅供有有效委托的独立代理账号")
    return c


def catalog():
    client = agent()
    items = []
    for spec in client.caps():
        policy = spec["model_policy"]
        if policy not in ("query", "approval"):
            continue
        name = spec["capability_id"]
        public = {"payload": spec["input_schema"]}
        required = ["payload"]
        if policy == "approval":
            public.update(command_ref={"type": "string"}, approval_id={"type": "string"})
            required.append("command_ref")
        items.append(types.Tool(name=name, description=spec["name"] + " · " + spec["description"]
                                + (" 仅独立审批，post 必须为 false。" if policy == "approval" else ""),
                                inputSchema={"type": "object", "properties": public, "required": required,
                                             "additionalProperties": False},
                                outputSchema={**META, "properties": {**META["properties"],
                                                                     "result": spec["output_schema"]}},
                                annotations=types.ToolAnnotations(readOnlyHint=policy == "query"),
                                meta={"contractVersion": spec["contract_version"], "policy": policy}))
    for key, label in (("approval_status", "审批状态"), ("command_status", "原命令回读")):
        items.append(types.Tool(name=key, description=label,
                                inputSchema={"type": "object", "properties": {"id": {"type": "string"}},
                                             "required": ["id"], "additionalProperties": False},
                                outputSchema=META))
    return items


@server.list_tools()
async def tools():
    return await asyncio.to_thread(catalog)


def dispatch(name, args):
    c = agent()
    if name == "command_status":
        return c.status(args["id"])
    if name == "approval_status":
        row = c.call("/approvals/" + segment(args["id"]))
        return dict(status="waiting_approval" if row["status"] == "requested" else ("succeeded" if row["status"] in {"approved","consumed"} else "rejected"),
                    approval=row)
    spec = c.call("/capabilities/" + segment(name))
    body = args["payload"]
    if spec["model_policy"] == "query":
        return c.invoke(name, body)
    if spec["model_policy"] != "approval" or body.get("post") is not False:
        raise Failure("HUMAN_REQUIRED", "该操作需要人工办理")
    if not args.get("approval_id"):
        row = c.call("/approvals", dict(capability_id=name, payload=body, request_id=args["command_ref"]))
        return dict(status="waiting_approval", approval=row)
    return c.invoke(name, body, ref=args["command_ref"], approval=args["approval_id"])


@server.call_tool()
async def invoke(name, arguments):
    try:
        data = await asyncio.to_thread(dispatch, name, arguments)
    except Failure as exc:
        data = exc.data
    except (ValueError, KeyError, TypeError, OSError):
        data = Failure("BAD_INPUT", "输入或会话无效", "invalid").data
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structuredContent=data, isError=data["status"] not in {"succeeded", "waiting_approval", "running"})


async def run():
    async with stdio_server() as (rx, tx):
        await server.run(rx, tx, server.create_initialization_options())


def main():
    asyncio.run(run())
