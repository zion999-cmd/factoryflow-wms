"""Checkpointed planning and execution. A row lock fences every effect against stop/restart."""

import json
from threading import BoundedSemaphore
from time import monotonic

from fastapi import HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.api import capability_api as gateway
from factoryflow.api.tool_policy import mode, authorized_step, is_agent
from .plans import advance, confirmed, install, receipts, matches, steps, limit
from .recipes import TEMPLATES
from factoryflow.db import get_engine
from factoryflow.errors import AppError
from .models import Run, boundary, audit, uid, account, evidence_visible
from . import management, publication, preflight
from .provider import ProviderError, minimize, SECRET
from .tools import catalog, search, validate, prompt, checklist

slots = BoundedSemaphore(limit("CONCURRENCY", 3, 12))


class Superseded(Exception):
    pass


def locked(db, key, version):
    run = db.get(Run, key, with_for_update=True, populate_existing=True)
    if run is None or run.state != "running" or run.revision != version:
        raise Superseded
    return run


def fresh(db, verify, run):
    try:
        ctx = verify()
        account(db, ctx, plans=True)
    except Exception:
        raise ProviderError("登录已失效，请重新认证。") from None
    if boundary(ctx) != run.boundary:
        raise ProviderError("当前授权已发生变化，停止后续动作。")
    if not evidence_visible(db, ctx, run):
        raise ProviderError("原业务凭据已撤回，请重新核实。")
    return ctx


def safe_result(value):
    # This is the authenticated receipt. Only the prompt and compact UI use minimize().
    from fastapi.encoders import jsonable_encoder

    return jsonable_encoder(value)


def prepare(ctx, run, name, payload, offered):
    if name not in offered or not isinstance(payload, dict):
        raise ProviderError("未开放该工具或输入不合法。")
    if name in TEMPLATES:
        install(ctx, run, name, payload)
        return
    if name == "find_capabilities":
        q = payload.get("query")
        if not isinstance(q, str) or not 1 <= len(q) <= 120:
            raise ProviderError("请提供检索关键词。")
        keys = search(catalog(ctx), q)
        run.record("catalog", "已按权限检索工具", keys=keys)
        return
    key = name.replace("_", "-")
    if "command_ref" in payload:
        raise ProviderError("命令号由服务器分配，请勿指定。")
    ref = "ai-" + uid()
    contract = catalog(ctx).get(key)
    if contract and "command_ref" in contract.input_schema.get("required", ()):
        payload = dict(payload, command_ref=ref)
    c = validate(ctx, key, payload)
    if any(
        e.get("key") == key
        and {k: v for k, v in e.get("payload", {}).items() if k != "command_ref"}
        == {k: v for k, v in payload.items() if k != "command_ref"}
        for e in run.events
        if e["kind"] == "tool" and mode(c) != "query"
    ):
        raise ProviderError("已核对相同请求，停止重复执行。请查阅回执。")
    run.pending = dict(
        key=key,
        title=c.name,
        payload=payload,
        ref=ref,
        version=c.contract_version,
        mode=mode(c),
        confirmed=False,
    )
    if mode(c) != "query":
        run.transition("waiting_confirmation")
        run.record("proposal", "请核对本步业务对象和全部参数。确认后才可继续。")
    else:
        run.record("progress", "正在读取授权范围内的业务事实。")


def execute(db, run, ctx):
    p = run.pending
    c = validate(ctx, p["key"], p["payload"])
    if mode(c) != p["mode"] or p["version"] != c.contract_version:
        raise ProviderError("工具契约已变化，请重新提出任务。")
    if mode(c) != "query" and not p["confirmed"]:
        run.transition("waiting_confirmation")
        db.commit()
        return
    if p.get("attempted"):
        try:
            existing = gateway.get_command(p["ref"], ctx, db)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            return existing
    if mode(c) == "approval":
        approval = p.get("approval")
        if not approval:
            row = gateway.prepare_approval(
                gateway.ApprovalRequestIn(
                    capability_id=p["key"], payload=p["payload"], request_id=p["ref"]
                ),
                ctx,
                db,
            )
            run.pending = dict(p, approval=row.approval_id)
            run.transition("waiting_approval")
            run.record(
                "approval", "等待独立审批，审批后请继续。", approval=row.approval_id
            )
            audit(db, run, "approval_requested")
            db.commit()
            return
        result = gateway.get_approval(approval, ctx, db)
        if result["status"] == "requested":
            run.transition("waiting_approval")
            db.commit()
            return
        if not result["executable"]:
            raise ProviderError("审批已失效或被拒绝，未执行该提案。")
    if not p.get("attempted"):
        preflight.check(db,ctx,[p])
        if p["key"] == "CAP-TASK-008":
            # A model may only hand unassigned work to a real, eligible account.
            from factoryflow.services.task_roster import page

            if "CAP-OPS-003" not in catalog(ctx):
                raise ProviderError("请核对任务读取权限。")
            payload = p["payload"]
            candidates = page(
                db,
                gateway.DataScope.from_context(ctx),
                ctx,
                dict(task_id=payload["task_id"], search=payload["assignee"], limit=100),
            )
            person = next(
                (r for r in candidates["rows"] if r["code"] == payload["assignee"]),
                None,
            )
            if (
                not person
                or payload.get("account_id", person["id"]) != person["id"]
                or payload.get("expected_assignee") is not None
            ):
                raise ProviderError(
                    "请选择可覆盖整单的在岗执行人。接管已有任务请走岗位交接。"
                )
            p = dict(
                p,
                payload=dict(payload, account_id=person["id"], expected_assignee=None),
            )
        run.pending = dict(p, attempted=True)
        db.commit()
        return
    request = Request(
        {
            "type": "http",
            "headers": [],
            "state": {"verified_origin": "mcp" if is_agent(ctx) else "copilot"},
        }
    )
    return gateway.invoke_capability(
        p["key"],
        gateway.CapabilityRequest(
            payload=p["payload"],
            command_ref=p["ref"],
            approval_token=p.get("approval"),
            request_id=run.id,
        ),
        request,
        Response(),
        ctx,
        db,
    )


def drive(key, version, verify):
    count = 0
    rounds = 0
    spent = 0
    while True:
        with Session(get_engine(), expire_on_commit=False) as db:
            run = locked(db, key, version)
            ctx = fresh(db, verify, run)
            manual=any(e["kind"]=="reference" for e in run.events)
            if manual and (run.pending or {}).get("key")!="CAP-KB-001":
                raise ProviderError("手册请求不能继续办理其他操作。")
            if not manual and "offer" not in run.page:
                # Old model jobs cannot be rebound silently. Explicit reviewed plans do not infer.
                publication.runtime(db, ctx, run)
                if not run.pending and (query:=management.next_report(ctx,db,run)):
                    name=management.REPORT.replace("-","_")
                    prepare(ctx,run,name,query,{name})
                    db.commit()
                    continue
                if (not run.page.get("template") and not steps(run) and not run.pending
                        and not any(e["kind"] in ("brief","tool","usage") for e in run.events)):
                    request, warehouses = management.begin(ctx,db,run)
                    if request:
                        topic,cap,payload = request
                        name = cap.replace("-","_")
                        prepare(ctx,run,name,payload,{name})
                        run.record("brief","正在核对"+management.SUBJECTS[topic],topic=topic,warehouses=warehouses)
                        db.commit()
                        continue
            if steps(run) and not run.pending:
                if confirmed(run) and not receipts(run):
                    preflight.check(db,ctx,steps(run))
                if (
                    count >= limit("STEPS_PER_RUN", 40, 80)
                    and count
                    and len(receipts(run)) < len(steps(run))
                ):
                    run.transition("stopped")
                    run.record(
                        "pause", "本轮执行额度用完，已保存回执，继续时从下一步办理。"
                    )
                else:
                    advance(run)
                audit(db, run, run.state)
                db.commit()
                if run.state != "running":
                    return
                continue
            if run.pending:
                p = run.pending
                if steps(run) and not confirmed(run):
                    run.transition("waiting_confirmation")
                    db.commit()
                    return
                with authorized_step(ctx, p):
                    result = execute(db, run, ctx)
                if not result:
                    if run.state != "running":
                        return
                    continue
                # invoke commits on its own. A stopped worker cannot advance to another action.
                run = locked(db, key, version)
                ctx = fresh(db, verify, run)
                if result["status"] != "succeeded":
                    raise RuntimeError("not confirmed")
                if p["mode"] != "query":
                    with authorized_step(ctx, p):
                        result = gateway.get_command(p["ref"], ctx, db)
                    if (
                        result["status"] != "succeeded"
                        or result["capability_id"] != p["key"]
                    ):
                        raise RuntimeError("not confirmed")
                data = safe_result(result["result"])
                if not matches(p, data):
                    run.pending = dict(p, attempted=False, ref="check-" + uid())
                    run.transition("stopped")
                    run.record(
                        "field",
                        "等待实际岗位过账。完成后继续，重新查询现场结果。",
                        number=p["number"],
                    )
                    audit(db, run, "waiting_field")
                    db.commit()
                    return
                partial = (
                    len(json.dumps(data, ensure_ascii=False)) > 2400
                    or minimize(data) != data
                    or (
                        isinstance(data, dict)
                        and isinstance(data.get("rows"), list)
                        and (data.get("total") or 0) > len(data["rows"])
                    )
                )
                run.record(
                    "tool",
                    "已核对本次回执"
                    if not partial
                    else "仅展示摘要或当前页，不代表全部记录。",
                    key=p["key"],
                    ref=p["ref"],
                    number=p.get("number"),
                    partial=partial,
                    has_receipt=True,
                    title=p["title"],
                    payload=p["payload"],
                    result=data,
                )
                count += 1
                run.pending = None
                if manual:
                    run.transition("succeeded" if data["total"] else "failed")
                    run.record("end",("找到参考资料" if data["total"] else "未找到资料，请尝试其他业务关键词")+"。没有查询实时数据或执行仓储动作。")
                    audit(db,run,run.state)
                    db.commit()
                    return
                db.commit()
                continue
            if rounds >= limit("ROUNDS", 10, 48) or spent >= limit(
                "TOKENS", 48000, 200000
            ):
                run.transition("stopped")
                run.record("pause", "本轮推理达到限额，已保留实绩，可继续核实。")
                audit(db, run, "budget")
                db.commit()
                return
            rounds += 1
            history = db.scalars(
                select(Run)
                .where(
                    Run.thread_id == run.thread_id,
                    Run.state == "succeeded",
                    Run.boundary == run.boundary,
                    Run.created_at < run.created_at,
                )
                .order_by(Run.created_at.desc())
                .limit(3)
            )
            provider, profile = publication.runtime(db, ctx, run)
            level = profile["sharing"]
            previous = (
                [
                    h
                    for h in history
                    if publication.binding(h) == publication.binding(run) and evidence_visible(db,ctx,h)
                ]
                if level == "history"
                else []
            )
            if level == "goal" and any(
                e["kind"] in {"tool", "catalog"} for e in run.events
            ):
                run.transition("stopped")
                run.record(
                    "pause",
                    "本连接只允许发送当次目标，已保留本次进度，不向模型发送结果。请查证后另起任务。",
                )
                audit(db, run, "limited_context")
                db.commit()
                return
            managed=any(e["kind"]=="brief" for e in run.events)
            if managed:
                messages,shown,facts=management.messages(run)
                tools=[]
                run.record("coverage",f"依据{facts['source']}，共 {facts['total']} 行，提供给模型 {shown} 行。"+
                    ("仅解释口径，请用正式报表核实全量。" if shown!=facts['total'] else "数量以业务回执为准。"),
                    shown=shown,total=facts["total"])
            else:
                messages, tools = prompt(ctx, run, previous)
            if level == "goal":
                messages = [messages[0], dict(role="user", content=run.goal)]

            run.attempts += 1
            run.draft = ""
            run.record("progress", "正在分析目标与可用工具。")
            db.commit()

        last = 0

        def emit(fragment):
            nonlocal last
            if managed or monotonic() - last < 0.18:
                return
            with Session(get_engine()) as db:
                row = locked(db, key, version)
                active_ctx = fresh(db, verify, row)
                publication.runtime(db, active_ctx, row)
                row.draft = SECRET.sub("[已隐藏]", fragment)
                db.commit()
            last = monotonic()

        answer, calls, usage = provider.chat(messages, tools, emit)
        with Session(get_engine()) as db:
            run = locked(db, key, version)
            ctx = fresh(db, verify, run)
            publication.runtime(db, ctx, run)
            run.record(
                "usage",
                "已接收模型响应。",
                reported=usage if provider.metered else None,
            )
            run.tokens += max(int(usage), 1)
            run.draft = SECRET.sub("[已隐藏]", answer.strip())
            spent += max(int(usage), 1)
            if spent > limit("TOKENS", 48000, 200000):
                run.transition("stopped")
                run.record("error", "达到资源上限，未执行后续动作。")
            elif managed:
                if calls or not run.draft:
                    raise ProviderError("本次仅允许解释回执，未得到有效说明。")
                if shown!=facts["total"]:
                    run.draft=""
                    run.transition("stopped")
                    run.record("pause","数据超过模型明细上限。已保留回执，请下钻或导出完整结果，未完成全量分析。")
                else:
                    run.transition("succeeded")
                    run.record("end","已核实本次查询，以下为模型解读。没有执行库存操作或审批。")
            elif not calls:
                if not run.draft:
                    raise ProviderError("模型未提供有效答复。")
                _, missing = checklist(run)
                if not missing and not any(e["kind"] == "tool" for e in run.events):
                    run.transition("failed")
                    run.record(
                        "error", "尚无业务回执。请根据说明补充信息，未确认业务完成。"
                    )
                elif not missing:
                    run.transition("succeeded")
                    run.record("end", "分析已结束，业务实绩以工具回执为准。")
                elif any(
                    e.get("partial") and e.get("key") in missing for e in run.events
                ):
                    run.transition("failed")
                    run.draft = ""
                    run.record(
                        "error",
                        "只有当前页或摘要，无法核实全量分析。请查看完整回执或使用汇总报表。",
                    )
                elif (
                    level == "goal"
                    or not tools
                    or any(e.get("remaining") == missing for e in run.events)
                ):
                    run.transition("failed")
                    run.draft = ""
                    run.record(
                        "error",
                        "部分指定动作没有业务回执。请核对授权或补充信息，勿重复已完成的动作。",
                    )
                else:
                    run.draft = ""
                    run.record(
                        "incomplete",
                        "仍有指定动作缺少回执，正在重新核实。",
                        remaining=missing,
                    )
            else:
                if run.draft:
                    run.record("analysis", run.draft)
                run.draft = ""
                # Perform a single step then re-plan from its actual result, never speculate.
                prepare(ctx, run, *calls[0], {t["function"]["name"] for t in tools})
                preflight.review(db,ctx,run)
                if len(calls) > 1:
                    run.record(
                        "progress", "本轮只采纳第一步，取得实际结果后重新判断余项。"
                    )
            if run.state != "running":
                audit(db, run, run.state)
            db.commit()
            if run.state != "running":
                return


def work(key, version, verify):
    acquired = slots.acquire(blocking=False)
    try:
        if not acquired:
            raise ProviderError("助手并发已满，请稍后继续。")
        drive(key, version, verify)
    except Superseded:
        return
    except Exception as exc:
        with Session(get_engine()) as db:
            try:
                row = locked(db, key, version)
            except Superseded:
                return
            if isinstance(exc, ProviderError):
                message = str(exc)
            elif isinstance(exc, (HTTPException, AppError)):
                message = "业务请求被拒绝，请检查授权、参数、审批与单据状态。"
            else:
                message = "执行中断，请继续以查证原命令，勿重复创建。"
            uncertain = (row.pending or {}).get("attempted") and not isinstance(
                exc, (HTTPException, AppError)
            )
            row.transition("unknown" if uncertain else "failed")
            row.record("error", message)
            audit(db, row, row.state)
            db.commit()
    finally:
        if acquired:
            slots.release()
