"""stdio MCP transport. No human login, management or arbitrary HTTP tool."""

import asyncio
import json

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .client import Client, Failure, segment

server = Server("ffwms", version="1.0.0")
META = {
    "type": "object",
    "properties": {"status": {"type": "string"}},
    "required": ["status"],
    "additionalProperties": True,
}


def agent():
    c = Client("mcp")
    me = c.call("/auth/me")
    if me["principal_type"] != "agent" or not me.get("delegated_by"):
        raise Failure("DELEGATION_REQUIRED", "仅供有有效委托的独立代理账号")
    return c


def catalog():
    client = agent()
    items = []
    info = client.call("/copilot/planning")
    schemas = {op["key"]: op["input_schema"] for op in info["operations"]}
    for spec in client.caps():
        policy = spec["model_policy"]
        if policy not in ("query", "approval"):
            continue
        name = spec["capability_id"]
        public = {"payload": schemas[name]}
        required = ["payload"]
        if policy == "approval":
            public.update(
                command_ref={"type": "string"}, approval_id={"type": "string"}
            )
            required.append("command_ref")
        items.append(
            types.Tool(
                name=name,
                description=spec["name"]
                + " · "
                + spec["description"]
                + (
                    " 仅独立审批，post 必须为 false。"
                    if name == "CAP-RET-004"
                    else " 需独立审批。"
                    if policy == "approval"
                    else ""
                ),
                inputSchema={
                    "type": "object",
                    "properties": public,
                    "required": required,
                    "additionalProperties": False,
                },
                outputSchema={
                    **META,
                    "properties": {
                        **META["properties"],
                        "result": spec["output_schema"],
                    },
                },
                annotations=types.ToolAnnotations(readOnlyHint=policy == "query"),
                meta={"contractVersion": spec["contract_version"], "policy": policy},
            )
        )
    for key, label in (
        ("approval_status", "审批状态"),
        ("command_status", "原命令回读"),
    ):
        items.append(
            types.Tool(
                name=key,
                description=label,
                inputSchema={
                    "type": "object",
                    "properties": {"id": {"type": "string"}},
                    "required": ["id"],
                    "additionalProperties": False,
                },
                outputSchema=META,
            )
        )
    for key, template in info["templates"].items():
        nested = dict(template["input_schema"])
        definitions = nested.pop("$defs", {})
        items.append(
            types.Tool(
                name="plan_" + key,
                description=template["description"]
                + " 委托人核对后，使用 plan_resume 继续。",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "client_ref": {"type": "string"},
                        "goal": {"type": "string"},
                        "arguments": nested,
                    },
                    "$defs": definitions,
                    "required": ["client_ref", "goal", "arguments"],
                    "additionalProperties": False,
                },
                outputSchema=META,
                meta={"contractVersion": "1.0", "policy": "plan"},
            )
        )
    for name, label in (
        ("catalog", "查询可规划动作和完整契约"),
        ("status", "查看本代理计划"),
        ("resume", "按版本继续原计划"),
        ("stop", "按版本停止原计划"),
        ("receipt", "查看原业务回执"),
    ):
        fields = {} if name == "catalog" else {"id": {"type": "string"}}
        if name in ("resume", "stop"):
            fields["revision"] = {"type": "integer"}
        if name == "receipt":
            fields["ref"] = {"type": "string"}
        required = list(fields)
        if name == "receipt":
            fields.update(
                section={"type": "string"},
                offset={"type": "integer", "minimum": 0},
                limit={"type": "integer", "minimum": 1, "maximum": 200},
            )
        items.append(
            types.Tool(
                name="plan_" + name,
                description=label,
                inputSchema={
                    "type": "object",
                    "properties": fields,
                    "required": required,
                    "additionalProperties": False,
                },
                outputSchema=META,
            )
        )
    return items


@server.list_tools()
async def tools():
    return await asyncio.to_thread(catalog)


def dispatch(name, args):
    c = agent()
    if name.startswith("plan_"):
        kind = name[5:]
        if kind == "catalog":
            return dict(status="succeeded", result=c.call("/copilot/planning"))
        if kind in ("status", "resume", "stop", "receipt"):
            url = "/copilot/jobs/" + segment(args["id"])
            if kind == "receipt":
                return dict(
                    status="succeeded",
                    result=c.call(
                        url + "/receipts/" + segment(args["ref"]),
                        query={
                            k: args[k]
                            for k in ("section", "offset", "limit")
                            if k in args
                        },
                    ),
                )
            job = (
                c.call(url)
                if kind == "status"
                else c.call(url + "/" + kind, dict(revision=args["revision"]))
            )
        else:
            job = c.call(
                "/copilot/plans",
                dict(
                    template=kind,
                    goal=args["goal"],
                    arguments=args["arguments"],
                    client_ref=args["client_ref"],
                ),
            )
        return dict(status=job["state"], result=job)
    if name == "command_status":
        return c.status(args["id"])
    if name == "approval_status":
        row = c.call("/approvals/" + segment(args["id"]))
        return dict(
            status="waiting_approval"
            if row["status"] == "requested"
            else (
                "succeeded" if row["status"] in {"approved", "consumed"} else "rejected"
            ),
            approval=row,
        )
    spec = c.call("/capabilities/" + segment(name))
    body = args["payload"]
    if spec["model_policy"] == "query":
        return c.invoke(name, body)
    if spec["model_policy"] != "approval" or (
        name == "CAP-RET-004" and body.get("post") is not False
    ):
        raise Failure("HUMAN_REQUIRED", "该操作需要人工办理")
    if not args.get("approval_id"):
        row = c.call(
            "/approvals",
            dict(capability_id=name, payload=body, request_id=args["command_ref"]),
        )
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
        content=[
            types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))
        ],
        structuredContent=data,
        isError=data["status"]
        not in {
            "succeeded",
            "waiting_approval",
            "running",
            "waiting_confirmation",
            "stopped",
        },
    )


async def run():
    async with stdio_server() as (rx, tx):
        await server.run(rx, tx, server.create_initialization_options())


def main():
    asyncio.run(run())
