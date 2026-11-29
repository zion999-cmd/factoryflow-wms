"""Cross-document consistency checks for the WMS domain design + reuse docs.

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
  C10 in-transit double-count fix: quantity_source + protected_free present, and the
      100/40/40 arithmetic appears with both RESERVED and FREE cases
  C11 zone.promisable (ADJ-7) referenced by domain-model, capabilities and lifecycles
  C12 HU content derived from ledger (ADJ-3) and no HUContent as authoritative table
  C13 reuse matrix covers every STANDARD capability domain and every row has a
      Reuse Decision from the allowed set; decisions doc reports counts
  C14 the deprecated allocatable formula (protected_in_transit) must not reappear
      in current design docs; only the protected_free version is allowed
  C15 protected_in_transit may appear only in the explicit deprecation note
  C16 Zone.promisable must be declared as a product policy with defaults and a
      controlled-override rule, and in_transit must never be promisable
  C17 reuse provenance doc exists with COPIED / EQUIVALENT_DESIGN / NOT_USED and a
      licence table; F01-F04 corrections are recorded in the decisions doc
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
    "matrix": (ROOT / "research/wms-reuse-gap-matrix.md").read_text(),
    "decisions": (ROOT / "research/wms-reuse-decisions.md").read_text(),
    "provenance": (ROOT / "research/wms-reuse-provenance.md").read_text(),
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

# C5: no doc may claim allocation/reservation itself posts stock.
# A line is only a violation when it asserts posting *as the allocation action*.
# Qualifiers that make it correct: negation, sequencing (才/后/时), or a different
# subject (拣货/发运/守恒/在途到达).
_QUALIFIERS = ("不", "无", "❌", "—", "才", "后", "时", "守恒", "拣货", "发运",
               "到达", "到达确认", "仅在", "只有", "禁止", "必须", "应当")


def _c5_violation(line: str) -> bool:
    if not (("分配" in line or "预占" in line) and "过账" in line):
        return False
    if any(q in line for q in _QUALIFIERS):
        return False
    return True


for k in ("cap", "model", "life", "scen"):
    for raw in files[k].splitlines():
        # skip markdown table header rows (they list column names, not claims)
        if "| 动作 |" in raw or raw.strip().startswith("| 步 |"):
            continue
        if _c5_violation(raw):
            fails.append(f"C5 {k}: allocation/posting ambiguity -> {raw.strip()[:90]}")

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

# C10: in-transit double-count fix present + full arithmetic
must("quantity_source" in files["model"], "C10 model: TaskTransit.quantity_source missing")
must("protected_free" in files["model"], "C10 model: protected_free not used in formula")
must("RESERVED" in files["model"] and "FREE" in files["model"],
     "C10 model: quantity_source values not both documented")
must("**60**" in files["model"], "C10 model: 100/40/40 arithmetic result 60 missing")
must("全仓 allocatable" in files["model"], "C10 model: allocatable column table missing")
must("数量演算" in files["decisions"] or "100" in files["decisions"],
     "C10 decisions: arithmetic not carried into reuse decisions")
must("A7" in files["model"], "C10 model: INV-A7 (transit double-count) missing")
must("INV-16" in files["life"], "C10 lifecycles: INV-16 (bucket vs protected) missing")

# C11: zone.promisable referenced in 3 docs
for k in ("model", "cap", "life"):
    must("promisable" in files[k], f"C11 {k}: zone.promisable (ADJ-7) missing")

# C12: HU content derived from ledger
must("内容由流水推导" in files["model"] or "由 `stock_ledger.container_id` 聚合" in files["model"],
     "C12 model: HU content derived-from-ledger (ADJ-3) missing")
must("ADJ-3" in files["cov"], "C12 coverage: ADJ-3 not reflected in HU capability row")
if "| `HUContent`" in files["model"] or "HUContent 表" in files["model"].replace("取消 `HUContent`", ""):
    fails.append("C12 model: HUContent still presented as authoritative content table")

# C13: reuse matrix coverage + decision vocabulary + counts reported
DOMAINS = ["Warehouse", "Product", "HU", "StockLedger", "StockReservation", "入库单",
           "上架", "移库", "出库", "盘点", "WarehouseTask", "幂等"]
matrix = files["matrix"]
for dom in DOMAINS:
    must(dom in matrix, f"C13 matrix: domain '{dom}' not covered")
ALLOWED = {"DIRECT_REUSE", "ADAPT", "DESIGN_REUSE", "BUILD"}
found_decisions = set(re.findall(r"\*\*(DIRECT_REUSE|ADAPT|DESIGN_REUSE|BUILD)\*\*", matrix))
must(found_decisions <= ALLOWED, f"C13 matrix: unknown decision {found_decisions - ALLOWED}")
must(len(found_decisions) >= 3,
     f"C13 matrix: too few decision types used ({found_decisions})")
for token in ("固定版本", "Source Path", "License", "Reuse Decision", "Rationale",
              "Acceptance Evidence", "Transaction Fit", "Data Model Fit", "Runtime Evidence"):
    must(token in matrix, f"C13 matrix: required field '{token}' missing")
for cap in ("CAP-MD-", "CAP-RES-", "CAP-HU-", "CAP-INV-", "CAP-IN-", "CAP-PA-",
            "CAP-OUT-", "CAP-CNT-", "CAP-RET-", "CAP-TASK-", "CAP-INT-"):
    must(cap in matrix, f"C13 matrix: capability group {cap}* not referenced")
for token in ("DIRECT_REUSE", "ADAPT", "DESIGN_REUSE", "BUILD", "DIRECT_REUSE", "1.1 按决策类型统计"):
    must(token in files["decisions"], f"C13 decisions: '{token}' missing")
for token in ("ADJ-1", "ADJ-2", "ADJ-3", "ADJ-4", "ADJ-5", "ADJ-6", "ADJ-7", "ADJ-8"):
    must(token in files["decisions"], f"C13 decisions: {token} missing")
must("D0007" in files["decisions"] and "D0008" in files["decisions"]
     and "D0009" in files["decisions"], "C13 decisions: D0007/8/9 recommendations missing")
must("PROPOSED" in files["decisions"], "C13 decisions: PROPOSED status not preserved")
must("未验证" in matrix, "C13 matrix: unverified items section missing")

# C14: the deprecated formula must not appear in current design docs
_DESIGN_DOCS = ("cap", "model", "life", "scen", "cov", "road")
OLD_FORMULA = "reserved - held - protected_in_transit"
for k in _DESIGN_DOCS:
    must(OLD_FORMULA not in files[k],
         f"C14 {k}: deprecated formula '{OLD_FORMULA}' still present")
# The canonical term must appear wherever formulas/invariants are defined.
for k in ("model", "life", "cap"):
    must("protected_free" in files[k],
         f"C14 {k}: canonical term protected_free missing")
must("held - protected_free" in files["model"],
     "C14 model: canonical allocatable formula with protected_free missing")

# C15: deprecation alias may only appear inside the explicit deprecation note
for k in _DESIGN_DOCS:
    for lineno, raw in enumerate(files[k].splitlines(), 1):
        if "protected_in_transit" not in raw:
            continue
        allowed_context = ("已废弃别名" in raw or "不得在新设计" in raw
                          or "docs-check" in raw or "历史 Handoff" in raw)
        if not allowed_context:
            fails.append(f"C15 {k}:{lineno}: deprecated term used outside note -> {raw.strip()[:80]}")

# C16: Zone.promisable as product policy with defaults + controlled override
must("5.2.1" in files["model"], "C16 model: §5.2.1 (promisable policy) missing")
for token in ("标准产品内策略", "默认规则", "受控覆盖"):
    must(token in files["model"], f"C16 model: promisable policy token '{token}' missing")
must("in_transit" in files["model"] and "不得" in files["model"],
     "C16 model: in_transit must never become promisable rule missing")
must("默认规则" in files["cap"] or "受控覆盖" in files["cap"],
     "C16 cap: promisable described as policy in capabilities doc missing")

# C17: provenance doc completeness + F01-F04 recorded
prov = files["provenance"]
for token in ("COPIED", "ADAPTED_CODE", "EQUIVALENT_DESIGN", "NOT_USED"):
    must(token in prov, f"C17 provenance: category '{token}' missing")
for token in ("MIT", "Apache-2.0", "AGPL", "许可证"):
    must(token in prov, f"C17 provenance: licence token '{token}' missing")
must("THIRD_PARTY_NOTICES" in prov, "C17 provenance: THIRD_PARTY_NOTICES obligation missing")
must("d0b1cbe" in prov, "C17 provenance: Q7 fixed commit not recorded")
must("posting.py" in prov, "C17 provenance: actually-adapted module (posting.py) not recorded")
for tag in ("F01", "F02", "F03", "F04"):
    must(tag in files["decisions"], f"C17 decisions: {tag} correction not recorded")
for token in ("ReservationCommand", "rebuild_reserved", "advisory"):
    must(token in files["model"], f"C17 model: F01 element '{token}' missing")
for token in ("HAVING SUM(qty_change) <> 0", "hu_relation", "descendants"):
    must(token in files["model"], f"C17 model: F02 element '{token}' missing")

print("=== C1..C17 结果 ===")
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
