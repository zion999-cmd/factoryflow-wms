"""Write a real Designer import workbook (P0006.2 Excel acceptance fixture).

Two batches in one sheet:
  * 320 new locations in zone `XLS` (so the run can prove creations beyond a 200-row preview);
  * 320 updates of existing `BIG-A` locations (capacity 88).

With `--bad` one extra row references an unknown zone: the batch must then be refused as a whole.

    backend/.venv/bin/python tools/wms-ops/make_excel_batch.py --warehouse DSN-WH \
        --out tmp/designer-batch.xlsx [--bad]
"""
from __future__ import annotations

import argparse
import os

from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from factoryflow.domain.masterdata import Zone
from factoryflow.domain.models import Location, Warehouse


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--warehouse", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--bad", action="store_true")
    args = parser.parse_args()
    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        raise SystemExit("FFWMS_DATABASE_URL is required")

    engine = create_engine(url)
    with Session(engine) as session:
        warehouse = session.scalar(select(Warehouse).where(Warehouse.code == args.warehouse))
        if warehouse is None:
            raise SystemExit(f"unknown warehouse {args.warehouse}")
        zone = session.scalar(select(Zone).where(
            Zone.warehouse_id == warehouse.id, Zone.code == "XLS"))
        if zone is None:
            zone = Zone(warehouse_id=warehouse.id, code="XLS", name="Excel 导入区",
                        kind="bulk")
            session.add(zone)
            session.commit()
            zone = session.scalar(select(Zone).where(
                Zone.warehouse_id == warehouse.id, Zone.code == "XLS"))
        big = session.scalars(select(Location).where(
            Location.warehouse_id == warehouse.id,
            Location.code.startswith("BIG-A"))).all()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "locations"
    headers = ("code", "name", "zone_code", "aisle_code", "rack_code", "level_no",
               "x_m", "y_m", "length_cm", "width_cm", "height_cm",
               "capacity", "capacity_uom", "max_weight", "storage_mode", "mixing",
               "access", "pick_sequence", "location_type_code", "active")
    sheet.append(headers)

    for index in range(320):
        sheet.append((f"XLS-{index + 1:04d}", f"Excel 新增 {index + 1}", "XLS", "", "", 1,
                      str(500 + index), "0", "120", "100", "180", "50", "DSN-EA", "",
                      "mixed", "mixed", "ground", 0, "", "true"))

    # A blank row in the middle: error row numbers must still point at the real sheet row.
    sheet.append(())
    for row in big[:320]:
        sheet.append((row.code, row.name, "BIG-A", "", "", row.level_no,
                      None if row.x_m is None else str(row.x_m),
                      None if row.y_m is None else str(row.y_m),
                      None if row.length_cm is None else str(row.length_cm),
                      None if row.width_cm is None else str(row.width_cm),
                      None if row.height_cm is None else str(row.height_cm),
                      "88", "DSN-EA", "", "mixed", "mixed", "ground", 0, "", "true"))

    if args.bad:
        sheet.append((f"BAD-{os.urandom(2).hex()}", "非法行", "NO-SUCH-ZONE", "", "", 1,
                      "0", "0", "120", "100", "180", "10", "DSN-EA", "", "mixed", "mixed",
                      "ground", 0, "", "true"))

    workbook.save(args.out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
