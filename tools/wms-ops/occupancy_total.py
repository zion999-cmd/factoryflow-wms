"""Sum the on-hand quantity the Designer occupancy view reports (acceptance helper).

Deliberately reads through `designer_service.occupancy` - the same code path the console uses -
so the E2E assertion is about the product's read path rather than a private SQL query.
"""
from __future__ import annotations

import argparse
import os
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Warehouse
from factoryflow.security import PrincipalType, TrustedPrincipal, build_authorization_context
from factoryflow.security.authorization import DataScope
from factoryflow.services import designer_service


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--warehouse", required=True)
    parser.add_argument("--owner", default="DSN-OWNER",
                        help="owner code the fixture granted to the acceptance principal")
    args = parser.parse_args()
    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        raise SystemExit("FFWMS_DATABASE_URL is required")

    engine = create_engine(url)
    with Session(engine) as session:
        warehouse = session.scalar(select(Warehouse).where(Warehouse.code == args.warehouse))
        owner = session.scalar(select(Owner).where(Owner.code == args.owner))
        if owner is None:
            raise SystemExit(f"unknown owner {args.owner}")
        context = build_authorization_context(
            principal=TrustedPrincipal(principal_id="occupancy-fixture",
                                       principal_type=PrincipalType.USER),
            permissions={"designer.read"}, warehouse_ids={warehouse.id},
            owner_ids={owner.id}, session_id="occupancy-fixture")
        scope = DataScope.from_context(context)
        data = designer_service.occupancy(session, scope=scope,
                                          warehouse_id=warehouse.id, limit=5000)
        total = Decimal(0)
        for row in data["rows"]:
            for item in row["on_hand_by_uom"]:
                total += Decimal(item["qty"])
        print(total)
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
