"""ffwms CLI. All operations are authenticated HTTP requests to the same WMS."""
import argparse
import getpass
import json
import os
import sys
from importlib.metadata import version
from pathlib import Path

from .client import EXIT, Client, Failure, origin, save, segment


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("参数不合法，请用 --help 查看用法")


def load(file):
    return json.loads(sys.stdin.read() if file == "-" else Path(file).read_text())


def execute(argv):
    parser = Parser(prog="ffwms", description="FactoryFlow WMS · JSON 输入输出。输入文件 - 表示标准输入。")
    parser.add_argument("--version", action="version", version=version("ffwms"))
    commands = parser.add_subparsers(dest="group", required=True)
    commands.add_parser("connect").add_argument("url")

    def group(name, actions):
        branch = commands.add_parser(name).add_subparsers(dest="action", required=True)
        return [branch.add_parser(key) for key in actions.split()]

    login, _, _ = group("auth", "login whoami logout")
    login.add_argument("--user")
    login.add_argument("--password-stdin", action="store_true")
    ls, desc = group("capabilities", "list describe")
    ls.add_argument("--search", default="")
    ls.add_argument("--offset", type=int, default=0)
    ls.add_argument("--limit", type=int, default=200)
    desc.add_argument("cap")
    call = commands.add_parser("invoke")
    preview = commands.add_parser("preview", help="只运行原生只读预览能力")
    batch = commands.add_parser("batch")
    batch.add_argument("--ref", required=True)
    status, = group("command", "status")
    status.add_argument("key")
    request, review, decisions = group("approval", "request status list")
    review.add_argument("key")
    decisions.add_argument("--offset", type=int, default=0)
    decisions.add_argument("--limit", type=int, default=50)
    for item in (call, preview, request):
        item.add_argument("cap")
    for item in (call, preview, request, batch):
        item.add_argument("--input", required=True)
    call.add_argument("--ref")
    call.add_argument("--recover", action="store_true")
    call.add_argument("--approval")
    inspect, cancel, diagnose = group("task", "status cancel diagnose")
    for item in (inspect, cancel, diagnose):
        item.add_argument("task", type=int)
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--ref", required=True)
    _,offer,_,decide,receipt=group("plan","catalog offer reviews decide receipt")
    offer.add_argument("--input",required=True)
    decide.add_argument("key")
    decide.add_argument("--input",required=True)
    receipt.add_argument("key")
    receipt.add_argument("ref")
    receipt.add_argument("--section",default="")
    receipt.add_argument("--offset",type=int,default=0)
    receipt.add_argument("--limit",type=int,default=40)
    jobs=group("job","status stop resume confirm")
    jobs[-1].add_argument("--revision",type=int,required=True)
    for item in jobs:
        item.add_argument("key")
    admin = commands.add_parser("provision", help="仅人工管理员，经服务端创建测试或业务岗位")
    admin.add_argument("kind", choices=["principal", "role", "grant", "scope", "delegate"])
    admin.add_argument("--input", required=True)
    args = parser.parse_args(argv)
    g, a = args.group, getattr(args, "action", None)
    if g == "connect":
        save(args.url)
        return {"server": origin(args.url)}
    c = Client()
    if g == "auth":
        if a == "login":
            if args.password_stdin and not args.user:
                raise ValueError("标准输入模式必须提供账号")
            user = args.user or input_user()
            password = sys.stdin.readline().rstrip("\r\n") if args.password_stdin else getpass.getpass("密码 ")
            result = c.call("/auth/login", dict(code=user, password=password))
            save(c.server, result)
            return {"principal": result["principal"], "expires_at": result.get("expires_at")}
        if a == "logout":
            result = c.call("/auth/logout", {})
            if not os.getenv("FFWMS_TOKEN"):
                save(c.server)
            return result
        return c.call("/auth/me")
    if g == "capabilities":
        if a == "describe":
            return c.call("/capabilities/" + segment(args.cap))
        if args.offset < 0 or not 1 <= args.limit <= 200:
            raise ValueError("分页范围错误")
        items = [{k: v for k, v in row.items() if k not in ("input_schema", "output_schema")}
                 for row in c.caps() if args.search.casefold() in
                 " ".join([row["capability_id"], row["name"], row["description"]]).casefold()]
        return dict(total=len(items), offset=args.offset, capabilities=items[args.offset:args.offset + args.limit])
    if g == "command":
        return c.status(args.key)
    if g == "plan":
        if a=="offer":
            row=c.call("/copilot/plans",load(args.input))
            return dict(status=row["state"],result=row)
        if a=="decide":
            return c.call("/copilot/reviews/"+segment(args.key),load(args.input))
        if a=="receipt":
            return c.call("/copilot/jobs/"+segment(args.key)+"/receipts/"+segment(args.ref),query=dict(section=args.section,offset=args.offset,limit=args.limit))
        return c.call("/copilot/"+("planning" if a=="catalog" else "reviews"))
    if g == "job":
        route = "/copilot/jobs/" + segment(args.key)
        row = c.call(route)
        if a != "status":
            row = c.call(route + "/" + a, {"revision": args.revision if a=="confirm" else row["revision"]})
        return dict(status=row["state"], result=row)
    if g == "task":
        if a == "status":
            return c.invoke("CAP-PA-006", {"task_id": args.task})
        if a == "diagnose":
            return c.invoke("CAP-TASK-012", {"task_id": args.task})
        return c.invoke("CAP-TASK-009", {"task_id": args.task, "reason": args.reason}, ref=args.ref)
    if g == "approval":
        if a == "request":
            result = c.call("/approvals", {"capability_id": args.cap, "payload": load(args.input)})
            return {"status": "waiting_approval", "approval": result}
        if a == "list":
            return c.call("/approvals", query={"offset": args.offset, "limit": args.limit})
        row = c.call("/approvals/" + segment(args.key))
        return {"status": "waiting_approval" if row["status"] == "requested" else ("succeeded" if row["status"] in {"approved","consumed"} else "rejected"), "approval": row}
    payload = load(args.input)
    if g == "provision":
        if c.call("/auth/me")["principal_type"] != "user":
            raise Failure("HUMAN_REQUIRED", "需人工管理员")
        endpoint = {"role": "roles", "principal": "principals", "delegate": "delegations"}.get(args.kind)
        if not endpoint:
            endpoint = "principals/" + segment(payload.pop("code")) + ("/roles" if args.kind == "grant" else "/scopes")
        if "password" in payload and args.input != "-":
            raise ValueError("口令只能由标准输入提供")
        return c.call("/admin/" + endpoint, payload)
    if g == "batch":
        if not isinstance(payload, list) or not 1 <= len(payload) <= 100:
            raise ValueError("批次须为 1 至 100 项数组")
        if not all(isinstance(row, dict) and isinstance(row.get("capability_id"), str)
                   and isinstance(row.get("payload"), dict) for row in payload):
            raise ValueError("每一项需要 capability_id 和 payload")
        results = []
        for i, row in enumerate(payload):
            try:
                value = c.invoke(row["capability_id"], row["payload"], ref=f"{args.ref}-{i+1}",
                                 approval=row.get("approval_id"))
            except Failure as exc:
                exc.data.update(completed=results, stopped_at=i+1)
                raise
            results.append(value)
            if value["status"] != "succeeded":
                return {"status": value["status"], "results": results, "stopped_at": i+1}
        return {"results": results}
    if g == "preview":
        spec = c.call("/capabilities/" + segment(args.cap))
        if spec["side_effect_level"] != "read":
            raise Failure("READ_ONLY_REQUIRED", "请使用对应只读预览契约，如 CAP-CFG-004、CAP-CFG-008、CAP-DSN-002")
        return c.invoke(args.cap, payload)
    return c.invoke(args.cap, payload, ref=args.ref, approval=args.approval, recover=args.recover)


def input_user():
    print("账号 ", file=sys.stderr, end="", flush=True)
    return sys.stdin.readline().strip()


def main():
    try:
        data = execute(sys.argv[1:])
        if not isinstance(data,dict) or data.get("status") not in EXIT:
            data = {"status": "succeeded", "result": data}
    except Failure as exc:
        data = exc.data
    except (KeyError, ValueError, TypeError, OSError, EOFError, AttributeError):
        data = Failure("BAD_INPUT", "检查连接配置、文件权限和 JSON 参数", "invalid").data
    print(json.dumps(data, ensure_ascii=False, allow_nan=False))
    return EXIT[data["status"]]
