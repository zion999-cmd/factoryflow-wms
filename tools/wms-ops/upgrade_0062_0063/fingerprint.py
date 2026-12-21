"""Fingerprint of business facts (sorted-row digests), to prove an upgrade changed no stock fact.

Usage:
  fingerprint.py <url> [--skip table.column ...]   # print JSON fingerprint
  fingerprint.py compare <before.json> <after.json>  # print changed tables (by digest/columns)
"""
import hashlib
import json
import sys

from sqlalchemy import create_engine, text

TABLES = (
    "stock_ledger", "stock_balance", "inventory_identity", "handling_unit",
    "reservation_group", "reservation_allocation", "stock_hold",
    "outbound_order", "outbound_line", "outbound_allocation", "staging_binding",
    "warehouse_task", "task_line", "posting_command", "packing_unit",
    "staging_pack_event", "outbound_disposition",
)


def fingerprint(url: str, skip: dict[str, set[str]] | None = None) -> dict:
    skip = skip or {}
    engine = create_engine(url)
    out = {}
    try:
        with engine.connect() as conn:
            for table in TABLES:
                columns = [row[0] for row in conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name=:t ORDER BY ordinal_position"),
                    {"t": table})]
                columns = [c for c in columns if c not in skip.get(table, set())]
                if not columns:
                    continue
                cols = ", ".join(columns)
                rows = conn.execute(text(f"SELECT {cols} FROM {table}")).fetchall()
                normalized = sorted("|".join(str(v) for v in row) for row in rows)
                digest = hashlib.sha256("\n".join(normalized).encode()).hexdigest()
                out[table] = {"rows": len(rows), "sha256": digest, "columns": columns}
    finally:
        engine.dispose()
    return out


def main(argv):
    if argv and argv[0] == "compare":
        before = json.load(open(argv[1]))
        after = json.load(open(argv[2]))
        changed = [t for t in before
                   if before[t]["columns"] != after[t]["columns"]
                   or before[t]["sha256"] != after[t]["sha256"]]
        print(json.dumps({"tables": len(before), "changed": changed}, ensure_ascii=False))
        return
    skip: dict[str, set[str]] = {}
    args = [a for a in argv if not a.startswith("--")]
    rest = argv[len(args):]
    for i, flag in enumerate(argv):
        if flag == "--skip" and i + 1 < len(argv):
            table, column = argv[i + 1].split(".", 1)
            skip.setdefault(table, set()).add(column)
    print(json.dumps(fingerprint(args[0], skip), indent=2, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1:])
