"""Isolated profile only. Never reinitialize an existing database when resuming."""

from pathlib import Path
from decimal import Decimal
from time import monotonic
import os
from sqlalchemy import create_engine, select, text, func
from sqlalchemy.orm import Session
from factoryflow.domain.masterdata import Owner, Uom, Zone
from factoryflow.domain.models import (
    Warehouse,
    Product,
    Location,
    StockBalance,
    StockLedger,
    InventoryIdentity,
)
from factoryflow.domain.posting import (
    post,
    compute_payload_hash,
    PostingLine,
    resolve_identity,
)
from factoryflow.identity import create_principal, create_role, grant_role, set_scopes
from p0008_plant import database
from test_p00051_capability_http_matrix import scene


def test_profile(db, scene):
    assert "plantvolume" in database()
    wh = scene["wh"]
    scene["product"].sku = "CONTROL"
    if db.scalar(select(Uom).filter_by(code="EA")) is None:
        db.add(Uom(code="EA", name="件"))
    db.add_all(
        [
            Location(
                warehouse_id=wh.id,
                zone_id=scene["bin"].zone_id,
                code=f"STORE-{i:04d}",
                name="高位",
                kind="bulk",
            )
            for i in range(1000)
        ]
    )
    db.add_all(
        [Product(sku=f"MAT-{i:04d}", name=f"标准件{i}", uom="EA") for i in range(2000)]
    )
    db.commit()
    from secrets import token_urlsafe

    folder = Path(os.environ["FFWMS_REHEARSAL"])
    create_role(
        db,
        code="planner",
        permissions={
            "stock.read",
            "outbound.read",
            "outbound.write",
            "outbound.cancel",
        },
    )
    with (folder / "accounts").open("x") as f:
        os.chmod(f.name, 0o600)
        for i in range(12):
            secret = token_urlsafe(24)
            code = f"staff{i}"
            create_principal(db, code=code, kind="user", password=secret)
            grant_role(db, code=code, role_code="planner")
            set_scopes(db, code=code, warehouse_ids={wh.id}, owner_ids={scene["ox"].id})
            print(code, secret, file=f)
    db.commit()


def dimensions(db):
    (wh,) = db.scalars(select(Warehouse))
    (owner,) = db.scalars(select(Owner).where(Owner.code.like("OX%")))
    (other,) = db.scalars(select(Owner).where(Owner.code.like("OY%")))
    locations = list(
        db.scalars(
            select(Location.id)
            .where(Location.code.like("STORE-%"))
            .order_by(Location.code)
        )
    )
    products = list(
        db.scalars(
            select(Product.id).where(Product.sku.like("MAT-%")).order_by(Product.sku)
        )
    )
    assert (len(locations), len(products)) == (1000, 2000)
    return wh.id, owner.id, other.id, locations, products


def seed(db):
    wh, owner, other, places, products = dimensions(db)
    started = monotonic()
    # One authoritative identity per product and owner. No hand-written balances.
    locations = list(db.scalars(select(Location)))
    materials = list(db.scalars(select(Product)))
    assert materials and locations
    for offset in range(0, len(products), 20):
        lines = []
        items = []
        for i in range(offset, offset + 20):
            for who, sequence in [(owner, range(25)), (other, [25])]:
                item = resolve_identity(
                    db,
                    product_id=products[i],
                    owner_id=who,
                    uom="EA",
                    lot_code=None,
                    serial_no=None,
                    quality_status="AVAILABLE",
                    hu_id=None,
                )
                items.append(item)
                for j in sequence:
                    lines.append(
                        PostingLine(
                            location_id=places[(i * 25 + j) % 1000],
                            identity_id=item.id,
                            owner_id=who,
                            product_id=products[i],
                            qty_change=Decimal(100 if who == owner else 13),
                            uom="EA",
                            actor="workload",
                            movement_type="receipt",
                            note="合成负载底账",
                        )
                    )
        response = post(
            db,
            command_ref=f"volume-{offset}",
            payload_hash=compute_payload_hash(lines),
            lines=lines,
        )
        assert len(response.ledger_rows) == 520
        db.commit()
        print(
            "底账",
            offset + 20,
            "物料",
            (offset + 20) * 26,
            "流水",
            round(monotonic() - started, 2),
            flush=True,
        )
    assert db.scalar(select(func.count(StockLedger.id))) == 52000
    assert (
        db.scalar(select(func.count(StockBalance.id)).where(StockBalance.on_hand > 0))
        == 52000
    )
    db.execute(text("ANALYZE"))
    db.commit()


if __name__ == "__main__":
    assert "plantvolume" in database()
    with Session(create_engine(database()), expire_on_commit=False) as db:
        seed(db)
