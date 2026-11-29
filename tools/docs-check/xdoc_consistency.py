"""Cross-document consistency checks for the WMS domain design docs.

Run:  python3 tools/docs-check/xdoc_consistency.py   (or: make docs-check)

Deterministic, dependency-free, read-only. Exit code 1 on any failure.

Checks beyond CAP-ID existence:
  C1  capability IDs referenced vs defined (no dangling / no orphan)
  C2  every CAP row has exactly one Scope and one status
  C3  scope/status statistics match the numbers written in §0.4
  C4  outbound posting model consistency: the S-05 quantity table, the lifecycle
      §7.0 time-point table and the domain-model §6.3 example agree numerically
  C5  no document claims outbound allocation/reservation posts stock
  C6  staging rules appear in all three places (domain-model, lifecycles, capabilities)
  C7  "托⊂托" (HU nesting used for stacking) must not appear anywhere
  C8  in-transit rule "timeout must not conclude arrival/loss" present in all relevant docs
  C9  identity transition mechanism described identically (conserving pair) everywhere
"""
import pathlib, re, sys, collections

ROOT = pathlib.Path(__file__).resolve().parents[2] / "docs"
files = {
    "cap": (ROOT / "domain/wms-business-capabilities.md").read_text(),
    "model": (ROOT / "domain/wms-domain-model.md").read_text(),
    "life": (ROOT / "domain/wms-lifecycles.md").read_text(),
    "scen": (ROOT / "domain/wms-business-scenarios.md").read_text(),
    "cov": (ROOT / "domain/wms-capability-coverage.md").read_text(),
    "road": (ROOT / "architecture/wms-implementation-roadmap.md").read_text(),
    "contract": (ROOT / "contracts/transport-execution.md").read_text(),
}
fails, notes = [], []

# C1
referenced = set()
for k in ("cap", "model", "life", "scen", "road"):
    referenced |= set(re.findall(r"CAP-[A-Z]+-[0-9]{3}", files[k]))
defined = set()
for line in files["cov"].splitlines():
    if line.startswith("| CAP-"):
        defined.add(line.split("|")[1].strip())
dangling = referenced - defined
orphan = defined - referenced
if dangling:
    fails.append(f"C1 dangling CAP ids (referenced, not defined): {sorted(dangling)}")
if orphan:
    notes.append(f"C1 defined but never referenced outside matrix: {sorted(orphan)}")

# C2 + C3
rows = [l for l in files["cov"].splitlines() if l.startswith("| CAP-")]
stat = collections.Counter()
bad_rows = []
for l in rows:
    cells = [c.strip() for c in l.strip().strip("|").split("|")]
    scope = cells[1]
    if scope not in {"BASELINE", "STANDARD", "PLUGIN", "ADAPTER"}:
        bad_rows.append((cells[0], scope))
    status = None
    for c in reversed(cells):
        m = re.match(r"^(IMPLEMENTED|PARTIAL|DESIGNED|NOT_IMPLEMENTED)", c)
        if m:
            status = m.group(1); break
    if status is None:
        bad_rows.append((cells[0], "NO_STATUS"))
    stat[(scope, status)] += 1
if bad_rows:
    fails.append(f"C2 rows with bad scope/status: {bad_rows}")
totals = collections.Counter()
for (sc, st), n in stat.items():
    totals[sc] += n
expected = {"BASELINE": 12, "STANDARD": 75, "PLUGIN": 3, "ADAPTER": 4}
if dict(totals) != expected:
    fails.append(f"C3 scope totals {dict(totals)} != documented {expected}")
std_impl = stat[("STANDARD", "IMPLEMENTED")]
if std_impl != 0:
    fails.append(f"C3 STANDARD IMPLEMENTED should be 0, got {std_impl}")
if "| `STANDARD` | 75 | 0 | 4 | 71 |" not in files["cov"]:
    fails.append("C3 §0.4 STANDARD row does not match computed (75/0/4/71)")

# C4: outbound numbers must agree across three documents
def must(cond, msg):
    if not cond:
        fails.append(msg)

# domain-model §6.3 table
must("| 预占 40（无过账） | 100 | **40** | 0 | 0 | 100 | **60** |" in files["model"],
     "C4 domain-model §6.3 reserve row missing/incorrect")
must("| 拣货确认 40（守恒） | **60** | **0** | **40** | **40** | **100** | **60** |" in files["model"],
     "C4 domain-model §6.3 pick row missing/incorrect")
must("| 发运确认 40 | 60 | 0 | **0** | **0** | **60** | **60** |" in files["model"],
     "C4 domain-model §6.3 ship row missing/incorrect")
# lifecycles §7.0
must("| 拣货确认 Pick | ✅ | 守恒对：`−q @BIN`、`+q @STAGE` | **不变** |" in files["life"],
     "C4 lifecycles §7.0 pick rule missing")
must("| 发运确认 Ship | ✅ | 单行：`−q @STAGE` | **−q** |" in files["life"],
     "C4 lifecycles §7.0 ship rule missing")
must("| 分配 Allocation | ❌ | — | 不变 |" in files["life"],
     "C4 lifecycles §7.0 allocation rule missing")
# scenarios S-05
must("| ③ 拣货确认 40 | `picking → picked` |" in files["scen"], "C4 S-05 pick row missing")
must("| ④ 发运确认 40 | `packed → shipped` |" in files["scen"], "C4 S-05 ship row missing")
must("**3 条 / 2 个命令**" in files["scen"], "C4 S-05 ledger count statement missing")
# capabilities §8.1
must("| ① | 分配 Allocation | `open → allocated` | ❌ 无 | 不变 | 不变 |" in files["cap"],
     "C4 capabilities §8.1 allocation row missing")
must("| ③ | 拣货确认 Pick | `allocated → picking → picked` | ✅ 守恒对" in files["cap"],
     "C4 capabilities §8.1 pick row missing")

# C5: no doc may claim allocation/reservation posts stock
for k in ("cap", "model", "life", "scen"):
    text = files[k]
    for m in re.finditer(r"[^\n]*分配[^\n]*过账[^\n]*", text):
        line = m.group(0)
        if ("不" not in line and "无" not in line and "❌" not in line
                and "守恒" not in line and "拣货" not in line and "后" not in line):
            fails.append(f"C5 {k}: allocation/posting ambiguity -> {line.strip()[:90]}")

# C6: staging rules present in three docs
for k, needle in (("model", "StagingBinding"), ("life", "暂存库存不可再分配"),
                  ("cap", "StagingBinding"), ("scen", "StagingBinding")):
    must(needle in files[k], f"C6 {k}: staging rule '{needle}' missing")

# C7: HU nesting must not be used for stacking
for k, text in files.items():
    if "托⊂托" in text:
        fails.append(f"C7 {k}: still uses HU nesting '托⊂托' for stacking")

# C8: timeout rule
for k in ("model", "life", "scen", "contract", "cap"):
    text = files[k]
    ok = ("超时" in text and ("不得" in text or "绝不" in text or "**无**" in text))
    must(ok, f"C8 {k}: timeout-must-not-conclude rule missing")

# C9: identity transition = conserving pair
must("同一库位内一对守恒流水" in files["model"], "C9 model: conserving-pair rule statement missing")
must("守恒转换过账" in files["life"] or "守恒过账对" in files["life"],
     "C9 lifecycles: conserving transition not referenced")
must("守恒过账对" in files["scen"], "C9 scenarios: conserving pair not referenced in S-17")

print("=== C1..C9 结果 ===")
print(f"能力定义数: {len(defined)}  引用数: {len(referenced)}  悬空: {len(dangling)}")
print("Scope/Status 统计:", dict(sorted(stat.items())))
print("Scope 合计:", dict(totals))
for n in notes:
    print("NOTE:", n)
if fails:
    print("\nFAILED:")
    for f in fails:
        print("  ✗", f)
    sys.exit(1)
print("\n全部检查通过 ✅")
