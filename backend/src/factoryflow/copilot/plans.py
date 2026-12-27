"""A plan is part of an existing assistant run. No business facts live in a second ledger."""

from hashlib import sha256
import json
import os
import re

from fastapi import HTTPException

from factoryflow.api.tool_policy import mode, allowed_action
from .models import uid
from .provider import ProviderError, SECRET
from .recipes import expand
from .tools import catalog, validate

MAX_STEPS = 80


def limit(name, default, ceiling):
    try:
        return min(ceiling, max(1, int(os.getenv("FFWMS_AI_" + name, str(default)))))
    except ValueError:
        raise ProviderError("助手资源配置无效。") from None


def steps(run):
    return run.page.get("plan", [])


def digest(plan):
    return sha256(
        json.dumps(
            plan, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def receipts(run):
    return {
        e["number"]: e for e in run.events if e["kind"] == "tool" and e.get("number")
    }


def resolve(value, earlier, results=None):
    if isinstance(value, list):
        return [resolve(v, earlier, results) for v in value]
    if not isinstance(value, dict):
        return value
    if "from_step" not in value:
        return {k: resolve(v, earlier, results) for k, v in value.items()}
    n, path = value.get("from_step"), value.get("path")
    if (
        set(value) != {"from_step", "path"}
        or type(n) is not int
        or not 1 <= n <= len(earlier)
        or earlier[n - 1]["mode"] == "query"
        or not isinstance(path, str)
        or not re.fullmatch(r"(?:product\.)?(?:[a-z_]+_)?id", path)
    ):
        raise ProviderError("仅能引用已列在前面的写步骤返回的业务身份。")
    if results is None:
        return 1  # shape check only, never persisted or passed to the gateway
    result = results[n]["result"]
    for part in path.split("."):
        result = result.get(part) if isinstance(result, dict) else None
    if type(result) is not int or result <= 0:
        raise ProviderError("前序回执缺少所需身份，已停止，不能猜测。")
    return result


def install(ctx, run, name, args):
    raw = expand(name, args)
    if not 1 <= len(raw) <= limit("PLAN_STEPS", 80, MAX_STEPS):
        raise ProviderError("计划过长，请拆分后再确认。")
    if steps(run) or run.pending or any(e["kind"] == "tool" for e in run.events):
        raise ProviderError("已有计划不可改写。")
    index = catalog(ctx)
    plan = []
    seen = set()
    for number, item in enumerate(raw, 1):
        key, payload = item["key"], item["payload"]
        c = index.get(key)
        if not c or "command_ref" in payload or not allowed_action(key, payload):
            raise ProviderError(
                "步骤不在当前可提议范围内，不能代办现场、审批或安全管理。"
            )
        wait = item.get("wait_for")
        if (
            wait
            and {"posted_task": "CAP-PA-006", "shipped_order": "CAP-WEB-002"}.get(wait)
            != key
        ):
            raise ProviderError("等待条件必须使用指定的实际单据查询。")
        if wait == "shipped_order" and not payload.get("order_id"):
            raise ProviderError("等待发运需要明确订单。")
        ref = "plan-" + uid()
        if "command_ref" in c.input_schema.get("required", ()):
            payload = dict(payload, command_ref=ref)
        if SECRET.search(json.dumps(payload, ensure_ascii=False)):
            raise ProviderError("请勿在计划中提供凭据。")
        validate(ctx, key, resolve(payload, plan))
        fingerprint = digest([key, item["payload"]])
        if mode(c) != "query" and fingerprint in seen:
            raise ProviderError("计划内出现相同写入，请检查重复项。")
        seen.add(fingerprint)
        plan.append(
            dict(
                number=number,
                key=key,
                mode=mode(c),
                version=c.contract_version,
                payload=payload,
                title=c.name,
                ref=ref,
                wait_for=wait,
            )
        )
    run.page = {**run.page, "plan": plan, "plan_digest": digest(plan)}
    required = any(s["mode"] != "query" for s in plan)
    run.record(
        "plan", "已编制有序计划，后续步骤依赖前一步实际成功。", digest=digest(plan)
    )
    if required:
        run.transition("waiting_confirmation")
    else:
        confirm(run, run.boundary["actor"])


def confirm(run, actor):
    fingerprint = digest(steps(run))
    if fingerprint != run.page["plan_digest"]:
        raise HTTPException(409, "计划已变化，不能沿用原确认。")
    run.record("plan_confirmed", "已绑定计划版本及参数。", digest=fingerprint, by=actor)


def confirmed(run):
    entry = next(
        (e for e in reversed(run.events) if e["kind"] in {"plan_confirmed", "stop"}), {}
    )
    return (
        entry.get("digest") == run.page["plan_digest"]
        and digest(steps(run)) == run.page["plan_digest"]
    )


def advance(run):
    complete = receipts(run)
    plan = steps(run)
    if len(complete) == len(plan):
        from .tools import checklist

        _, missing = checklist(run)
        if missing:
            run.transition("failed")
            run.record(
                "error", "计划步骤已办理，但原目标仍有未核实事项。请核对后另提缺项。"
            )
        else:
            run.transition("succeeded")
            run.record("end", "所有计划步骤已取得回执，请按各单据状态核实业务进度。")
    elif not confirmed(run):
        run.transition("waiting_confirmation")
    else:
        current = plan[len(complete)]
        payload = resolve(current["payload"], plan[: len(complete)], complete)
        run.pending = dict(current, payload=payload, confirmed=True)
        run.record("progress", f"正在处理第 {current['number']} 步。")


def matches(p, result):
    if p.get("wait_for") == "posted_task":
        return result.get("document", {}).get("state") == "posted"
    if p.get("wait_for") == "shipped_order":
        return any(
            r.get("id") == p["payload"]["order_id"] and r.get("state") == "shipped"
            for r in result.get("rows", [])
        )
    return True
