"""受控仓储流程图。编译和试算没有数据库副作用。"""

from decimal import Decimal
import re

from factoryflow.errors import ValidationError

TOPICS = {
    "scrap": ("库存报废", "CAP-RET-004"),
    "adjust": ("盘点差异调整", "CAP-CNT-009"),
    "opening": ("期初建账", "CAP-OPEN-002"),
    "strategy": ("仓储策略发布", "CAP-RES-015"),
    "access": ("敏感授权复核", "IAM-REVIEW"),
    "receipt": ("收货后续", "CAP-IN-008"),
}
BY_CAP = {cap: topic for topic, (_, cap) in TOPICS.items()}
NUMERIC = {"qty", "weight_kg"}
COMMON = {"warehouse", "owner", "qty", "category", "weight_kg"}
FIELDS = {
    "receipt": COMMON | {"inspection", "quality"},
    "adjust": COMMON | {"variance", "state"},
    "opening": {"warehouse", "owner", "risk"},
    "strategy": {"warehouse", "owner", "risk", "policy"},
    "scrap": COMMON | {"risk"},
    "access": {"change"},
}
ENUMS = {
    "variance": ("gain", "loss"),
    "quality": ("AVAILABLE", "QUARANTINE", "BLOCKED"),
    "risk": ("high", "standard"),
    "policy": ("set_route", "set_config"),
    "state": ("open", "reviewed", "approved", "rejected", "closed", "superseded"),
    "change": (
        "grant",
        "edit",
        "scope",
        "enable",
        "reset",
        "activate",
        "rotate",
        "delegate",
    ),
}
# The event names are projections of the bound object, never client-supplied evidence.
RECEIPT = {
    "inspect": "CAP-RET-005",
    "putaway": "CAP-PA-004",
    "exception": "CAP-INC-002",
}
KINDS = {
    "start",
    "end",
    "decision",
    "notify",
    "manual",
    "approval",
    "execute",
    "suggest",
    "wait",
}
IDENT = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,39}")
NUMBER = re.compile(r"[0-9]{1,20}(?:\.[0-9]{1,12})?")


def check(ok, reason):
    if not ok:
        raise ValidationError(reason)


def _text(value, limit=64):
    return isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value


def _id(value):
    return type(value) is int and 0 < value <= 2147483647


def _condition(topic, c):
    check(isinstance(c, dict), "请选择判断条件。")
    key = c.get("field")
    check(isinstance(key, str) and key in FIELDS[topic], "条件不适用于当前业务。")
    check(
        set(c)
        == (
            {"field", "op", "value", "unit"}
            if key == "qty"
            else {"field", "op", "value"}
        ),
        "条件字段不完整或包含未知参数。",
    )
    v = c["value"]
    if key in NUMERIC:
        check(
            c["op"] in ("ge", "gt", "le", "lt", "eq")
            and isinstance(v, str)
            and NUMBER.fullmatch(v),
            "数量或重量须使用非负十进制数。",
        )
        if key == "qty":
            check(_text(c["unit"], 16), "数量比较必须指定单位。")
    else:
        check(c["op"] == "eq", "分类、状态及对象仅支持等于。")
        if key == "inspection":
            check(type(v) is bool, "检验条件须明确是否需要检验。")
        elif key in ENUMS:
            check(v in ENUMS[key], "请选择有效业务状态。")
        else:
            check(_text(v, 120), "请指定完整的业务编码。")


def _node(topic, n, *, draft):
    check(
        isinstance(n, dict)
        and isinstance(n.get("id"), str)
        and IDENT.fullmatch(n["id"]),
        "节点标识无效。",
    )
    kind = n.get("kind")
    check(
        isinstance(kind, str) and kind in KINDS and _text(n.get("title"), 80),
        "请填写合法节点类型和名称。",
    )
    check(
        all(type(n.get(k)) is int and 0 <= n[k] <= 10000 for k in ("x", "y")),
        "节点位置超出画布。",
    )
    keys = {"id", "kind", "title", "x", "y"}
    if kind == "decision":
        keys.add("condition")
        if not draft or "condition" in n:
            _condition(topic, n.get("condition"))
    if kind in ("manual", "approval"):
        keys.update(("seats", "join", "minutes"))
        check(
            not (topic == "receipt" and kind == "approval"),
            "收货作业不能替代正式质量判定。",
        )
        seats = n.get("seats", [])
        check(
            isinstance(seats, list) and (draft or seats) and len(seats) <= 8,
            "请配置一至八个处理岗位。",
        )
        check(
            draft and "join" not in n or n.get("join") in ("all", "any"),
            "请选择全员会签或任一人签核。",
        )
        check(
            draft
            and "minutes" not in n
            or _id(n.get("minutes"))
            and n["minutes"] <= 10080,
            "请配置 1 到 10080 分钟内的提醒。",
        )
        for seat in seats:
            check(
                isinstance(seat, dict)
                and set(seat) <= {"role_id", "person_id", "backup_id"}
                and _id(seat.get("role_id"))
                and ("person_id" not in seat or _id(seat["person_id"]))
                and (
                    "backup_id" not in seat
                    or (
                        _id(seat["backup_id"])
                        and seat.get("person_id")
                        and seat["person_id"] != seat["backup_id"]
                    )
                ),
                "请使用有效岗位和人员。",
            )
        check(
            len({(s["role_id"], s.get("person_id")) for s in seats}) == len(seats),
            "节点含重复处理席位。",
        )
    if kind in ("suggest", "execute", "wait"):
        keys.add("target")
        target = n.get("target")
        if topic == "receipt":
            targets = (
                RECEIPT if kind != "wait" else ("inspected", "stored", "investigated")
            )
        else:
            check(kind != "suggest", "强制审批不允许自动派工。")
            targets = ("consumed",) if kind == "wait" else (TOPICS[topic][1],)
        check(
            (draft and target is None)
            or (isinstance(target, str) and target in targets),
            "请选择本业务允许的能力或等待事件。",
        )
    check(set(n) <= keys, "节点含未授权设置。")


def validate(topic, graph, *, draft=False):
    check(isinstance(topic, str) and topic in TOPICS, "请选择业务流程。")
    check(
        isinstance(graph, dict) and set(graph) == {"nodes", "edges"},
        "仅允许配置节点和连线。",
    )
    items, edges = graph["nodes"], graph["edges"]
    check(
        isinstance(items, list)
        and len(items) <= 64
        and isinstance(edges, list)
        and len(edges) <= 128,
        "单个流程最多 64 个节点、128 条连线。",
    )
    nodes = {}
    for n in items:
        _node(topic, n, draft=draft)
        check(n["id"] not in nodes, "节点标识重复。")
        nodes[n["id"]] = n
    routes = {key: {} for key in nodes}
    for edge in edges:
        check(
            isinstance(edge, dict)
            and set(edge) == {"from", "port", "to"}
            and all(isinstance(v, str) for v in edge.values()),
            "连线格式无效。",
        )
        a, b, p = edge["from"], edge["to"], edge["port"]
        check(
            a in nodes and b in nodes and a != b and nodes[b]["kind"] != "start",
            "请连接有效节点，不能指回开始。",
        )
        kind = nodes[a]["kind"]
        check(
            kind != "end"
            and p in (("yes", "no") if kind == "decision" else ("next",))
            and p not in routes[a]
            and b not in routes[a].values(),
            "节点出口重复或方向不合法。",
        )
        routes[a][p] = b
    if draft:
        return

    def one(kind):
        ids = [key for key, n in nodes.items() if n["kind"] == kind]
        check(len(ids) == 1, "必须有且只有一个开始和一个结束。")
        return ids[0]

    start, end = one("start"), one("end")
    seen = set()
    active = set()

    def visit(key):
        check(key not in active, "流程存在循环。")
        if key in seen:
            return
        active.add(key)
        kind = nodes[key]["kind"]
        check(
            len(routes[key]) == {"end": 0, "decision": 2}.get(kind, 1),
            "节点出口不完整。",
        )
        for dest in routes[key].values():
            visit(dest)
        active.remove(key)
        seen.add(key)

    visit(start)
    check(len(seen) == len(nodes), "存在无法到达的节点。")

    # Propagate a small set of obligations across joins. Do not enumerate exponentially many paths.
    verified = set()

    def prove(key, state, quality=None):
        if (key, state, quality) in verified:
            return
        verified.add((key, state, quality))
        n = nodes[key]
        k = n["kind"]
        if topic != "receipt":
            if state == "signed":
                check(k == "execute", "最后签核后必须直接衔接原业务能力。")
            if k == "approval":
                # Intermediate gates remain on the original pending request.
                check(state == "pending", "原业务执行后不能追加签核。")
                if nodes[routes[key]["next"]]["kind"] == "execute":
                    state = "signed"
            elif k == "execute":
                check(state == "signed", "每条分支必须在独立审批后执行原业务。")
                state = "released"
            elif k == "wait":
                check(state == "released", "须先交回正式审批入口。")
                state = "done"
            elif state in ("released", "done"):
                check(k in ("notify", "end"), "签发后只能通知并等待消费。")
            if key == end:
                check(state == "done", "每条路径必须等待原凭证实际消费。")
        else:
            if k == "manual":
                check(
                    state in ("pending", "inspected"),
                    "人工核实应放在待执行的后续作业之前。",
                )
            if k in ("execute", "suggest"):
                check(state in ("pending", "inspected"), "请先等待上一项真实作业完成。")
                if n["target"] == "putaway":
                    check(
                        state == "inspected" or quality == "AVAILABLE",
                        "收货待检或质量冻结的路径不能直接安排上架。",
                    )
                if n["target"] == "inspect":
                    check(
                        quality == "QUARANTINE" and state == "pending",
                        "只能对本次待检收货安排初检。",
                    )
                state = {
                    "inspect": "inspecting",
                    "putaway": "storing",
                    "exception": "handling",
                }[n["target"]]
            if k == "wait":
                check(
                    state
                    == {
                        "inspected": "inspecting",
                        "stored": "storing",
                        "investigated": "handling",
                    }[n["target"]],
                    "等待的事实与前一作业不匹配。",
                )
                state = "inspected" if n["target"] == "inspected" else "done"
            if key == end:
                check(state == "done", "收货流程必须跟踪上架或异常处理实绩。")
        if (
            quality
            and k == "decision"
            and n["condition"]["field"] in ("quality", "inspection")
        ):
            result = matches(
                n["condition"],
                dict(quality=quality, inspection=quality == "QUARANTINE"),
            )
            prove(routes[key]["yes" if result else "no"], state, quality)
        else:
            for dest in routes[key].values():
                prove(dest, state, quality)

    if topic == "receipt":
        for status in ENUMS["quality"]:
            prove(start, "pending", status)
        check({k for k, _, _ in verified} == seen, "存在质量条件互相矛盾的分支。")
    else:
        prove(start, "pending")
    return nodes, routes, start


def matches(test, facts):
    key = test["field"]
    actual = facts.get(key)
    check(actual is not None, "缺少分支所需的业务依据，请核实。")
    if key in NUMERIC:
        check(
            isinstance(actual, str) and NUMBER.fullmatch(actual), "业务数量依据无效。"
        )
        if key == "qty":
            check(facts.get("unit") == test["unit"], "数量单位不一致，不能自动比较。")
        left, right = Decimal(actual), Decimal(test["value"])
        return {
            "ge": left >= right,
            "gt": left > right,
            "le": left <= right,
            "lt": left < right,
            "eq": left == right,
        }[test["op"]]
    check(type(actual) is type(test["value"]), "业务条件类型不匹配。")
    return actual == test["value"]


def route(topic, graph, facts):
    nodes, edges, key = validate(topic, graph)
    facts = dict(facts)
    if topic == "receipt":
        check(facts.get("quality") in ENUMS["quality"], "请提供实际收货质量状态。")
        facts["inspection"] = facts["quality"] == "QUARANTINE"
    path = []
    while True:
        n = nodes[key]
        path.append(key)
        if n["kind"] == "end":
            return path
        port = "next"
        if n["kind"] == "decision":
            port = "yes" if matches(n["condition"], facts) else "no"
        key = edges[key][port]


def template(topic):
    """新草稿使用的节点目录，不推定审批角色或合格人员。"""
    check(topic in TOPICS, "请选择业务流程。")
    nodes, edges = [], []

    def add(key, kind, title, col, row=1, **fields):
        nodes.append(
            dict(
                id=key,
                kind=kind,
                title=title,
                x=32 + col * 206,
                y=34 + row * 130,
                **fields,
            )
        )

    def edge(start, end, port="next"):
        edges.append({"from": start, "to": end, "port": port})

    add("start", "start", TOPICS[topic][0], 0)
    if topic != "receipt":
        add("sign", "approval", "独立签核", 1, seats=[], join="all", minutes=60)
        add("execute", "execute", "转原业务执行", 2, target=TOPICS[topic][1])
        add("wait", "wait", "等待正式凭证消费", 3, target="consumed")
        add("end", "end", "结束", 4)
        for a, b in zip(nodes, nodes[1:]):
            edge(a["id"], b["id"])
    else:
        add(
            "frozen",
            "decision",
            "质量冻结？",
            1,
            condition=dict(field="quality", op="eq", value="BLOCKED"),
        )
        add(
            "quality",
            "decision",
            "需要检验？",
            2,
            condition=dict(field="inspection", op="eq", value=True),
        )
        add("inspect", "execute", "由质检岗处置", 3, 2, target="inspect")
        add("inspected", "wait", "等待实检与放行", 4, 2, target="inspected")
        add("put", "suggest", "建议创建上架任务", 5, target="putaway")
        add("stored", "wait", "等待上架实绩", 6, target="stored")
        add("exception", "execute", "登记库存异常", 3, 0, target="exception")
        add("investigation", "wait", "等待实物处置结案", 5, 0, target="investigated")
        add("end", "end", "结束", 7)
        edge("start", "frozen")
        edge("frozen", "exception", "yes")
        edge("frozen", "quality", "no")
        edge("exception", "investigation")
        edge("investigation", "end")
        edge("quality", "inspect", "yes")
        edge("quality", "put", "no")
        edge("inspect", "inspected")
        edge("inspected", "put")
        edge("put", "stored")
        edge("stored", "end")
    return dict(nodes=nodes, edges=edges)
