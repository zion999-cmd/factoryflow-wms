"""Render the product map's permission appendix from the installed server and Web source."""

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend/src"))
from factoryflow.api.capability_api import _registry
from factoryflow.api.tool_policy import mode, allowed_action
from factoryflow.identity.permissions import ROLE_TEMPLATES, known_permissions
from factoryflow.security import ADMITTED_CAPABILITIES
from factoryflow.services import alert_service, integration_gateway, risk_facts

TARGET = ROOT / "docs/product/P0008-permissions.md"
WEB = ROOT / "web/src"


def surface():
    """Track literal call sites and report registrations. Do not infer successful rendering."""
    found = defaultdict(set)
    for path in WEB.rglob("*.ts*"):
        if not path.is_file() or re.search(r"\.(test|spec|d)\.ts", path.name):
            continue
        rel = path.relative_to(WEB)
        if rel.parts[0] not in ("pages", "api", "components", "field", "copilot"):
            continue
        text = path.read_text()
        keys = set(re.findall(r"\bCAP-[A-Z]+-\d{3}\b", text))
        if rel.parts[0] == "copilot":
            # Assistant translations, links and receipt labels are not calls.
            keys = set(re.findall(r"useCapabilityRead(?:<[^>]+>)?\(\s*['\"](CAP-[A-Z]+-\d{3})", text))
        if path.name == "metricBooks.ts":
            keys.update("CAP-RPT-" + i for i in re.findall(r"'(\d{3})'", text))
        for key in keys:
            found[key].add(rel.with_suffix("").as_posix())
    return found


def variants(c):
    schema = c.input_schema
    for shape in schema.get("oneOf", [schema]):
        fields = {**schema.get("properties", {}), **shape.get("properties", {})}
        verb = fields.get("action", {})
        if verb and not ("const" in verb or "enum" in verb):
            raise ValueError(c.capability_id)
        for action in verb.get("enum", [verb.get("const")]):
            yield action, fields


def qualifications(key, action):
    if key.startswith("CAP-SCH-"):
        from factoryflow.services.duty import rights, KINDS
        n=int(key[-1])
        return {("限定服务" if n>2 else "本人")+kind: rights(n,dict(action=action,kind=kind))
                for kind in KINDS if n!=5 or kind=="cycle"}
    if key in {"CAP-KB-002","CAP-KB-003","CAP-AIM-001","CAP-AIM-002","CAP-AIM-003"}:
        return {"本人管理": ("*.global",)}
    if key == "CAP-AIM-004":
        return {"远程发送需另行授权及确认": ("copilot.remote",)}
    if key == "CAP-OPEN-001":
        return {"销售预占": ("outbound.read",)}
    if key == "CAP-OPEN-002":
        from factoryflow.services.opening import rights
        return {k: rights(dict(rows=[dict(order_no=order,freeze_ref=freeze)]))
                for k,order,freeze in (("人工冻结","","F"),("销售预占","O",""))}
    if key == "CAP-IE-001":
        from factoryflow.services.replenishment_guard import rights
        return {"补货": rights(action)}
    if key == "CAP-OUT-014":
        from factoryflow.services.wave_access import required
        return {"波次": required(action)}
    if key.startswith("CAP-IGW-"):
        return {
            k: integration_gateway.required(dict(action=action, kind=k))
            for k in integration_gateway.SOURCE
        }
    if key.startswith("CAP-ALR-"):
        return {
            k: alert_service.required(dict(action=action, kind=k))
            for k in risk_facts.CATALOG
        }
    return {}


def render():
    roles = sorted(ROLE_TEMPLATES, key=lambda t: t.code)
    perms = {
        p: {t.code for t in roles if p in t.permissions}
        for p in sorted(known_permissions())
    }
    if gaps := [p for p in perms if not perms[p]]:
        raise ValueError(gaps)
    ui = surface()
    result = [
        """# 岗位与动作授权对照

[产品主地图](FactoryFlow-product-map.md)附表。用 backend/.venv/bin/python tools/wms-ops/permission_matrix.py 更新，make capabilities 核对。依据当前模板生成，存量同名角色以实际授权为准。

## 岗位与职责

普通岗位可组合。操作权限取有效角色并集，仓库与货主范围在账号上指定。组合会扩大同一账号的有效权能，尤其不得把平台岗的全局范围误带给业务岗位。非只读授权及敏感账号变更按 D0035 复核，授权复核人独岗、本人及受益方不得自签。业务审批另走审批待办，身份复核不能替代。账实差异、异常独立判定、业务单据审批仍检查实际人员及业务状态。盲盘须用独立实盘身份，避免另授库存查询。集成通信岗位由限定范围的服务主体使用。

|岗位|职责|账号范围|权限|
|---|---|---|---|"""
    ]
    for t in roles:
        scope = (
            "全局"
            if t.global_scope
            else "无业务范围"
            if t.code == "access-reviewer"
            else "指定仓及货主"
        )
        result.append(
            f"|{t.code} {t.name}|{t.description}|{scope}|{' '.join(sorted(t.permissions))}|"
        )

    result.append("""
## 网关与入口

每一行需同时具备所列权限。列出可单岗发现的模板，组合时按上表核对所缺权限。发现只代表入口准入，仍须核对参数、作用域、版本、生命周期、审计与实际岗位资格。W、O 表示直接仓、货主字段，关联对象由服务端解析，部分共享配置另有管理约束。高风险凭证按列出的字段绑定，领域判定仍须单独满足。

Web 列为源码引用路径，PDA 列为现场模块复用线索，均不能当作该动作已在界面验收。CLI 以本人走同一网关，预览仅限 read。模型列为 Copilot 与受托 MCP 的上限，查询需授权，提案需人确认，强审需独立批准，岗位动作不委托。受托写入必须匹配获准的步骤或强审令牌。RET-004 仅允许提案报废申请（post=false）并强审。TASK-008 模型另需 task.read 核实候选人。IGW-001 仅外部服务。

|能力|动作|权限|可发现岗位|范围字段|风险与审批绑定|Web|PDA|CLI|模型|
|---|---|---|---|---|---|---|---|---|---|""")
    stations = (WEB / "field/FieldApp.tsx").read_text()
    pages = set(re.findall(r"from '../(pages/[^']+)'", stations))
    extra = []
    count = 0
    contracts = _registry().all()
    for c in contracts:
        key = c.capability_id
        assert key in ADMITTED_CAPABILITIES, key
        matched = set.intersection(*(perms[p] for p in c.permissions))
        roles_cell = " ".join(sorted(matched)) or "需组合"
        binding = " ".join(c.approval_scope_fields)
        paths = ui[key]
        pda = sorted({p.split("/")[-1] for p in paths & pages})
        if any(p.startswith("field/") for p in paths):
            pda.append("现场")
        for action, fields in variants(c):
            count += 1
            policy = (
                mode(c)
                if allowed_action(key, dict(action=action, post=False))
                else "human"
            )
            model = dict(query="查询", proposal="提案", approval="强审", human="岗位")[
                policy
            ]
            dims = (
                "".join(
                    mark
                    for name, mark in (("warehouse", "W"), ("owner", "O"))
                    if any(name + "_id" in f for f in fields)
                )
                or "对象/账号"
            )
            qualifiers = qualifications(key, action)
            if qualifiers:
                groups = defaultdict(list)
                for kind, rights in qualifiers.items():
                    groups[" ".join(sorted(set(rights) - set(c.permissions)))].append(
                        kind
                    )
                for rights, kinds in groups.items():
                    if rights:
                        extra.append(f"|{key} {action or '直接'}|{', '.join(kinds)}|{rights}|")
            cells = [
                key + " " + c.name,
                action or "直接",
                " ".join(c.permissions),
                roles_cell,
                dims,
                f"{c.side_effect_level} {binding}".strip(),
                "—（值守进程）" if key in {"CAP-SCH-003","CAP-SCH-004"} else " ".join(sorted(paths)) or "待核",
                " ".join(pda) or "—",
                "服务" if key in {"CAP-IGW-001","CAP-SCH-003","CAP-SCH-004"} else "本人",
                "不开放" if key in {"CAP-SCH-003","CAP-SCH-004"} else model,
            ]
            result.append("|" + "|".join(s.replace("|", "／") for s in cells) + "|")
    result.append("""
## 来源条件

同一入口还须满足下列来源权限。预警多主题按并集核实，不能只授权预警岗位。集成须同时核实对端身份和路由。

|动作|来源|追加权限|
|---|---|---|""")
    result.extend(extra)
    result.append(
        f"\n共 {len(roles)} 个模板，{len(perms)} 项权限，{len(contracts)} 个契约，{count} 个顶层动作分支。子类型、布尔开关及领域状态条件见对应契约和处理器。"
    )
    return "\n".join(result) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = render()
    if args.check:
        if body != TARGET.read_text():
            sys.exit("岗位及动作对照已变化，请重新生成并核对。")
    else:
        TARGET.write_text(body)
    print(body.splitlines()[-1])
