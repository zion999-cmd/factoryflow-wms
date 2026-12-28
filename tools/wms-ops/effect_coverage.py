"""Join test observations to registry at the same revision, preserving missing actions."""

import csv
import sys
from pathlib import Path
from permission_matrix import _registry, variants


def report(source, destination):
    with Path(source).open() as f:
        seen = {}
        for row in csv.DictReader(f):
            if row["identity"] != "verified":
                continue
            key = row["capability"]
            action = row["action"]
            if (key, action) == ("CAP-OUT-005", "-"):
                action = "ship"
            record = seen.setdefault((key, action), [0, set()])
            record[0] += int(row["returns"])
            record[1].update(row["tables"].split())
    declared = {
        (c.capability_id, a or "-"): c.side_effect_level.value
        for c in _registry().all()
        for a, _ in variants(c)
    }
    if seen.keys() - declared.keys():
        raise ValueError(sorted(seen.keys() - declared.keys()))
    unexpected = []
    with Path(destination).open("w", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(
            [
                "能力",
                "顶层动作",
                "声明",
                "有身份的成功返回次数",
                "观察到的写表（空白不证明无写入）",
            ]
        )
        for k, level in sorted(declared.items()):
            count, tables = seen.get(k, (0, set()))
            writer.writerow([*k, level, count, " ".join(sorted(tables))])
            if level == "read" and tables - {"audit_event"}:
                unexpected.append(k)
    print(
        "有返回的契约数",
        len({k[0] for k in seen}),
        "覆盖",
        len(seen),
        "独立动作总数",
        len(declared),
    )
    for level in sorted(set(declared.values())):
        missing = [k for k, v in declared.items() if v == level and k not in seen]
        print(level, "缺少", len(missing), "共", list(declared.values()).count(level))
    if unexpected:
        raise ValueError(("只读出现非审计写表", unexpected))


if __name__ == "__main__":
    report(*sys.argv[1:])
