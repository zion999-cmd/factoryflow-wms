"""安装正式岗位，或为存量站点预览、并行建立隔离管理岗位。"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend" / "src"))

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from factoryflow.audit.service import record_audit
from factoryflow.identity import (
    AppPrincipal, AppPrincipalRole, AppRole, create_principal, create_role, grant_role,
    role_permissions, principal_scopes,
)
from factoryflow.identity.permissions import TEMPLATE_BY_CODE, seed_role_templates
from factoryflow.services.locks import acquire_admin_lock
from factoryflow.services.standard_seed import seed_all

INSTALL = {"admin": "platform-admin", "approver": "independent-approver",
           "reviewer": "access-reviewer"}


def credentials():
    result = {}
    for key in INSTALL:
        variable = "FFWMS_BOOTSTRAP_" + ("" if key == "admin" else key.upper() + "_") + "PASSWORD"
        password = os.getenv(variable)
        if not password and sys.stdin.isatty():
            password = getpass.getpass(key + " 初始口令：")
            if password != getpass.getpass("再次输入："):
                raise SystemExit("两次输入不一致")
        if not password or len(password) < 8 or password in result.values():
            raise SystemExit(f"{variable} 需单独设置，至少 8 字符，三人不能共用")
        result[key] = password
    return result


def preview(db, accounts, parallel):
    """只输出身份影响范围。摘要覆盖角色权限、状态、版本、持有人及其作用域。"""
    roles = {}
    for role in db.scalars(select(AppRole).order_by(AppRole.code)):
        held = set(role_permissions(db, role))
        target = TEMPLATE_BY_CODE.get("independent-approver" if role.code == "platform-approver"
                                      else role.code)
        desired = set(target.permissions) if target else None
        roles[role.code] = dict(id=role.id, version=role.version, active=role.active,
                                grants=sorted(held),
                                extra=sorted(held - desired) if target else None,
                                missing=sorted(desired - held) if target else None)
    users = {}
    for user in db.scalars(select(AppPrincipal).order_by(AppPrincipal.code)):
        assigned = db.scalars(select(AppRole.code).join(AppPrincipalRole)
                              .where(AppPrincipalRole.principal_id == user.id)
                              .order_by(AppRole.code)).all()
        warehouses, owners = principal_scopes(db, user)
        users[user.code] = dict(id=user.id, status=user.status, kind=user.kind, roles=assigned,
                                warehouses=sorted(warehouses), owners=sorted(owners))
    targets = {accounts[k]: ("v1-" if parallel else "") + role for k, role in INSTALL.items()}
    return dict(database=db.scalar(text("select current_database()")), roles=roles, users=users,
                targets=targets, templates={k: sorted(t.permissions) for k, t in TEMPLATE_BY_CODE.items()},
                parallel=parallel)


def digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def install(db, accounts, *, operator, parallel=False, expected=None, skip_seed=False):
    acquire_admin_lock(db)
    db.expire_all()
    if (len(set(accounts.values())) != len(INSTALL)
            or any(not code or code.strip() != code or len(code) > 64 for code in accounts.values())):
        raise SystemExit("须指定三个独立的人员账号")
    plan = preview(db, accounts, parallel)
    users, roles = plan["users"], plan["roles"]
    targets = plan["targets"]
    if parallel:
        if not users or not expected or digest(plan) != expected:
            raise SystemExit("仅允许已预览且未变化的存量身份方案，请重新预览")
        if set(targets).intersection(users) or set(targets.values()).intersection(roles):
            raise SystemExit("并行岗位或账号已存在，禁止覆盖")
    else:
        if expected:
            raise SystemExit("存量切换须指定 --parallel")
        for code, role in targets.items():
            entry = roles.get(role)
            if entry and (not entry["active"] or entry["extra"] or entry["missing"]):
                raise SystemExit("原有角色与标准定义不符，请先执行 --preview")
            if users:
                person = users.get(code, {})
                if person.get("kind") != "user" or person.get("roles") != [role]:
                    raise SystemExit("检测到存量账号，请先执行 --preview，禁止自动授权")
        if users:
            return "已安装，未修改任何账号、口令或角色"
    passwords = credentials()
    if parallel:
        for key, role in INSTALL.items():
            template = TEMPLATE_BY_CODE[role]
            create_role(db, code=targets[accounts[key]], name=template.name,
                        permissions=set(template.permissions))
    elif skip_seed:
        seed_role_templates(db)
    else:
        seed_all(db)
    for key, code in accounts.items():
        create_principal(db, code=code, password=passwords[key], actor=operator)
        grant_role(db, code=code, role_code=targets[code], actor=operator)
    record_audit(db, action="identity.install", entity_type="deployment", entity_id=plan["database"],
                 actor_id=operator, metadata={"targets": targets, "parallel": parallel,
                                            "plan": digest(plan)})
    return targets


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in INSTALL:
        parser.add_argument("--" + key, default=os.getenv("FFWMS_BOOTSTRAP_" + key.upper(), key))
    parser.add_argument("--operator")
    parser.add_argument("--skip-seed", action="store_true", help="仅安装标准角色与初始人员")
    parser.add_argument("--preview", action="store_true", help="只读输出差异与摘要，含授权信息，请妥善保管")
    parser.add_argument("--parallel", action="store_true", help="在存量库中并行建立三名新人员及新角色")
    parser.add_argument("--confirm", help="并行建立岗位时提供预览摘要")
    args = parser.parse_args(argv)
    if args.operator is None:
        try:
            args.operator = getpass.getuser()
        except (KeyError, OSError):
            parser.error("运行环境没有人员标识，请指定 --operator")
    if not args.operator.strip() or len(args.operator) > 64:
        parser.error("请提供实施人员标识")
    if not os.getenv("FFWMS_DATABASE_URL"):
        parser.error("缺少 FFWMS_DATABASE_URL")
    engine = create_engine(os.environ["FFWMS_DATABASE_URL"])
    accounts = {key: getattr(args, key) for key in INSTALL}
    try:
        with Session(engine) as db, db.begin():
            if args.preview:
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                plan = preview(db, accounts, args.parallel)
                result = json.dumps({"plan": plan, "digest": digest(plan)}, ensure_ascii=False)
            else:
                result = install(db, accounts, operator=args.operator, parallel=args.parallel,
                                 expected=args.confirm, skip_seed=args.skip_seed)
        print(result)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
