"""独立测试对端。只访问本机 HTTP，SQLite 只存对端命令及收件，不访问 WMS 数据库。"""
import json
import os
import sqlite3
import sys
import uuid
from contextlib import suppress
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def main(state, spec):
    os.umask(0o077)
    db = sqlite3.connect(state)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS identity (id integer primary key, binding text not null);
        CREATE TABLE IF NOT EXISTS queue (id text primary key, body text not null, result text);
        CREATE TABLE IF NOT EXISTS events (id text primary key, payload text not null, confirmed integer default 0);
    """)
    source, port, key = spec["source"], int(spec["port"]), spec["route"]
    assert set(key) == {"warehouse_id", "owner_id", "kind"}
    if not 1024 <= port <= 65535 or port == 8090:
        raise ValueError("需要独立测试端口。")
    binding = json.dumps([source, port, key], sort_keys=True)
    with db:
        db.execute("insert or ignore into identity values(1,?)", (binding,))
        if db.execute("select binding from identity where id=1").fetchone()[0] != binding:
            raise ValueError("对端状态文件不属于此连接。")
    action = spec["operation"]
    if action == "queue":
        ref = "peer-" + uuid.uuid4().hex
        with db:
            db.execute("insert into queue(id,body) values(?,?)", (ref, json.dumps(spec["message"])))
        return {"ref": ref}
    if action == "events":
        return [{"event": json.loads(row[0]), "confirmed": bool(row[1])}
                for row in db.execute("select payload,confirmed from events order by rowid")]
    client = build_opener(ProxyHandler({}), LocalOnly())
    headers = {"Content-Type": "application/json"}

    def http(path, body=None, lose=False):
        request = Request("http://127.0.0.1:" + str(port) + "/v1/" + path,
                          data=json.dumps(body).encode() if body is not None else None, headers=headers)
        with client.open(request, timeout=20) as response:
            if lose:
                # 故障注入。服务端已返回响应头，客户端刻意不读取业务响应，重启后须用原命令恢复。
                return None
            return json.load(response)

    cap = "capabilities/CAP-IGW-001"
    def command(op, ref=None, **fields):
        return http(cap, dict(payload=dict(key, action=op, **fields),
                              command_ref=ref or "peer-"+uuid.uuid4().hex), spec.get("lose", False))

    login = http("auth/login", dict(code=source, password=spec["secret"]))
    headers["Authorization"] = "Bearer " + login["access_token"]
    try:
        if action == "describe":
            return dict(catalog=http("capabilities"), contract=http(cap))
        if action == "flush":
            result = []
            for ref, raw in db.execute("select id,body from queue where result is null order by rowid").fetchall():
                answer = command("accept", ref, message=json.loads(raw))
                if answer is None:
                    return {"state": "unknown", "ref": ref}
                with db:
                    db.execute("update queue set result=? where id=?", (json.dumps(answer), ref))
                result.append(answer)
            return result
        if action == "status":
            return http("commands/peer-" + uuid.UUID(spec["ref"].removeprefix("peer-")).hex)
        if action == "pull":
            result = command("poll")
            if not result:
                return {"state": "unknown"}
            total = 0
            with db:
                for event in result["result"]["events"]:
                    eid, value = event["message_id"], json.dumps(event, sort_keys=True)
                    total += db.execute("insert or ignore into events(id,payload) values(?,?)", (eid, value)).rowcount
                    if db.execute("select payload from events where id=?", (eid,)).fetchone()[0] != value:
                        raise ValueError("事件号与历史内容冲突。")
            return {"new": total, "received": len(result["result"]["events"])}
        if action == "ack":
            for event, in db.execute("select id from events where confirmed=0 order by rowid").fetchall():
                result = command("ack", "confirm-"+event, event=event)
                if result is None:
                    return {"state": "unknown"}
                if result["result"]["confirmed"] and result["result"]["event"] == event:
                    with db:
                        db.execute("update events set confirmed=1 where id=?", (event,))
            return {"state": "done"}
        if action == "compare":
            return command("compare", event=spec["event"], check_version=spec["version"], observed=spec["observed"])
        raise ValueError("未知操作。")
    finally:
        with suppress(URLError, TimeoutError):
            http("auth/logout", {})


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1], json.load(sys.stdin)), ensure_ascii=False))
    except HTTPError as error:
        sys.exit(f"服务器拒绝本次调用，HTTP {error.code}，请核实账号、范围及消息状态。")
    except (URLError, TimeoutError, ConnectionError):
        sys.exit("连接中断，提交结果待核实。请用同一状态文件重试。")
