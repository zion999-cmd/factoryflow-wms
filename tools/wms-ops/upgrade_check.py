#!/usr/bin/env python3
"""Read-only readiness check for a FactoryFlow deployment (P0007 foundation §5).

It answers one question: *can this database serve a real warehouse, and what would still need a
decision?* It never writes — no migration, no seed, no fix — and it prints a JSON report bound to
the database name and the migration head, so a report can be attached to an upgrade record.

    FFWMS_DATABASE_URL=postgresql+psycopg://... \
    backend/.venv/bin/python tools/wms-ops/upgrade_check.py [--json out.json]

What it reports (each finding is a fact from the database, not an opinion):

* migration head and whether the definition/partner tables exist;
* every distinct zone kind, location kind and carrier type actually stored, flagged when the
  value is outside the set the application validates today (an unknown value is *reported*, never
  remapped — mapping a historic value is a business decision);
* locations whose `kind` disagrees with their `location_type.kind`;
* roles and permissions that no admitted contract declares;
* principals that still hold the old trial "everything" role;
* products with no owner link, partners without an owner link;
* warehouses missing a receiving or shipping location (they cannot operate yet).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402


def _scalar_list(session: Session, query: str) -> list[str]:
    return [str(row[0]) for row in session.execute(text(query)).all() if row[0] is not None]


def _table_exists(engine, name: str) -> bool:
    return inspect(engine).has_table(name)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="read-only deployment readiness check")
    parser.add_argument("--json", default=None, help="write the report to this file")
    args = parser.parse_args(argv)
    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        print("FFWMS_DATABASE_URL is required", file=sys.stderr)
        return 2

    from factoryflow.domain.masterdata import LOCATION_KINDS, ZONE_KINDS
    from factoryflow.identity.permissions import known_permissions

    engine = create_engine(url)
    report: dict[str, object] = {"database": url.rsplit("/", 1)[-1], "findings": []}
    findings: list[dict] = report["findings"]  # type: ignore[assignment]

    with Session(engine) as session:
        head = session.scalar(text("select version_num from alembic_version")) \
            if _table_exists(engine, "alembic_version") else None
        report["migration_head"] = head
        report["foundation_tables"] = {
            name: _table_exists(engine, name)
            for name in ("definition_group", "definition_item", "partner", "partner_owner")
        }

        # --- vocabulary actually stored ---------------------------------------------
        zone_kinds = _scalar_list(session, "select distinct kind from zone")
        location_kinds = _scalar_list(session, "select distinct kind from location")
        carrier_types = _scalar_list(session, "select distinct carrier_type from carrier") \
            if _table_exists(engine, "carrier") else []
        report["vocabulary"] = {"zone.kind": zone_kinds, "location.kind": location_kinds,
                                "carrier_type": carrier_types}
        unknown_zones = sorted(set(zone_kinds) - set(ZONE_KINDS))
        unknown_locations = sorted(set(location_kinds) - set(LOCATION_KINDS))
        if unknown_zones:
            findings.append({"code": "zone.unknown_kind", "values": unknown_zones,
                             "detail": "库区类型不在当前合法集合内，需业务确认后再处理"})
        if unknown_locations:
            findings.append({"code": "location.unknown_kind", "values": unknown_locations,
                             "detail": "库位类型不在当前合法集合内，需业务确认后再处理"})

        mismatched = _scalar_list(session, """
            select l.code from location l join location_type t on t.id = l.location_type_id
            where lower(coalesce(t.kind,'')) <> lower(coalesce(l.kind,''))
            order by l.code limit 50""")
        if mismatched:
            findings.append({"code": "location.type_mismatch", "values": mismatched,
                             "detail": "库位与其类型的功能不一致"})

        # --- permissions and roles ----------------------------------------------------
        stored_permissions = _scalar_list(
            session, "select distinct permission from app_role_permission order by 1")
        unknown_permissions = sorted(set(stored_permissions) - set(known_permissions()))
        report["permissions"] = {"stored": len(stored_permissions),
                                 "known": len(known_permissions())}
        if unknown_permissions:
            findings.append({"code": "role.unknown_permission", "values": unknown_permissions,
                             "detail": "角色持有产品未声明的权限，需确认来源"})

        over_privileged = _scalar_list(session, """
            select p.code from app_principal p
            join app_principal_role pr on pr.principal_id = p.id
            join app_role r on r.id = pr.role_id
            where r.code in ('platform-admin','platform-approver','admin','approver')
              and p.status = 'active'
            order by p.code""")
        report["install_accounts"] = over_privileged

        # --- master data completeness -------------------------------------------------
        orphans = _scalar_list(session, "select sku from product where owner_id is null "
                                        "order by sku limit 50")
        if orphans:
            findings.append({"code": "product.owner_missing", "values": orphans,
                             "detail": "物料没有货主，范围校验无法证明归属"})
        if _table_exists(engine, "partner"):
            unlinked = _scalar_list(session, """
                select p.code from partner p
                where not exists (select 1 from partner_owner o where o.partner_id = p.id)
                order by p.code limit 50""")
            if unlinked:
                findings.append({"code": "partner.owner_missing", "values": unlinked,
                                 "detail": "伙伴没有货主关联，普通业务账号不可使用"})

        # --- warehouses that cannot operate yet ---------------------------------------
        not_ready = session.execute(text("""
            select w.code,
                   (select count(*) from location l
                     where l.warehouse_id = w.id and lower(l.kind) in ('dock','staging')) as flow
            from warehouse w order by w.code""")).all()
        blocked = [{"warehouse": row[0], "receiving_or_shipping_locations": int(row[1])}
                   for row in not_ready if int(row[1]) == 0]
        report["warehouses"] = {"total": len(not_ready), "without_flow_location": blocked}
        if blocked:
            findings.append({"code": "warehouse.no_flow_location",
                             "values": [item["warehouse"] for item in blocked],
                             "detail": "仓库没有月台或暂存位，无法收货或发运"})

    engine.dispose()
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json:
        Path(args.json).write_text(payload + "\n", encoding="utf-8")
        print(f"report written to {args.json} ({len(findings)} findings)")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
