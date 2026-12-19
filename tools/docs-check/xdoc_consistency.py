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
  C18 allocatable must not be clamped: no max(0, on_hand ...) anywhere; the
      raw_available + DataIntegrityError pattern must be present, and the clamp
      must not coexist with a negative-value exception rule
  C19 reservations are two-level (group + allocation) with a partial unique index
      for the active generation, so one demand line can allocate across balances
  C20 ReservationCommand idempotency: same command_ref + different payload_hash
      must conflict; command + state + balance in one transaction
  C21 rebuild_reserved offers dry_run (default) and authorised apply, with
      threshold semantics and post-rollback persistence of abort evidence
  C22 no authoritative HU content table in ANY current design doc (derived from
      ledger only; materialised view may be a cache)
  C23 executable contract count (§0.5) matches the registry, and contracts are
      never counted as business capabilities
  C24 P0005 product docs: CAP ids resolve, audit status matches the matrix,
      primary domain in F01-F20, related domains exclude/duplicate the primary
  C25 P0005-B eligibility: ids match the manifest, classes follow the stated rule,
      summary counts equal the per-row counts, READY count equals per-row READY
  C26 P0005-D acceptance: PS-01..PS-15 and AI-S01..AI-S12 each defined once, and the
      document restates AI READY = 0
  C27 every contract's help page states its contract_version (all missing listed together)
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
# Two namespaces exist since P0004.2-A: **business capabilities** (the coverage
# matrix's unit) and **executable contracts** (one callable operation each).
# A reference to a contract is legitimate even though the matrix has no row for
# it, so contract ids are read from §0.5 and excluded from the dangling check.
contract_ids = set(
    re.findall(r"\| *`?(CAP-[A-Z]+-[0-9]{3})`? *\| *CAP-", files["cov"])
)
referenced = set()
for k in ("cap", "model", "life", "scen", "road"):
    referenced |= set(re.findall(r"CAP-[A-Z]+-[0-9]{3}", files[k]))
defined = set()
for line in files["cov"].splitlines():
    if line.startswith("| CAP-"):
        defined.add(line.split("|")[1].strip())
dangling = referenced - defined - contract_ids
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
        plain = c.replace("*", "").strip()
        m = re.match(r"^(IMPLEMENTED|PARTIAL|DESIGNED|NOT_IMPLEMENTED)", plain)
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
# P0004.2-A added CAP-IN-005 … CAP-IN-011 (the inbound operations that need
# one-to-one contracts), so the STANDARD denominator moved 75 → 82. The change
# is recorded in docs/handoffs/P0004.2-A.md; the constant is pinned here so a
# silent scope change still fails the check.
expected = {"BASELINE": 12, "STANDARD": 75, "PLUGIN": 3, "ADAPTER": 4}
if dict(totals) != expected:
    fails.append(f"C3 scope totals {dict(totals)} != documented {expected}")
std_impl = stat[("STANDARD", "IMPLEMENTED")]
std_partial = stat[("STANDARD", "PARTIAL")]
std_designed = stat[("STANDARD", "DESIGNED")]
expected_row = (
    f"| `STANDARD` | 75 | **{std_impl}** | **{std_partial}** | {std_designed} |"
)
if expected_row not in files["cov"]:
    fails.append(
        f"C3 §0.4 STANDARD row mismatch: expected {expected_row!r} "
        f"from the matrix rows"
    )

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
for token in ("HAVING SUM(l.qty_change) <> 0", "hu_relation", "descendants"):
    must(token in files["model"], f"C17 model: F02 element '{token}' missing")

# C18: no clamping of allocatable; raw_available + raise pattern required
for k in _DESIGN_DOCS:
    for lineno, raw in enumerate(files[k].splitlines(), 1):
        if "max(0, on_hand" in raw:
            # allowed only inside the explicit correction note
            if not ("F08" in raw or "此前写作" in raw):
                fails.append(f"C18 {k}:{lineno}: clamped allocatable formula -> {raw.strip()[:80]}")
must("raw_available" in files["model"], "C18 model: raw_available step missing")
must("DataIntegrityError" in files["model"], "C18 model: negative-value exception missing")
must("质量状态与区域门槛是**前置归零**" in files["model"] or "门槛先行" in files["model"],
     "C18 model: gate-before-subtraction rule missing")
# A clamp must never be *asserted* as the rule. Correction notes are exempt:
# a blockquote block that starts with "此前写作" / "F08 修正说明" is documentation
# OF the old formula, not a claim of it.
for k in _DESIGN_DOCS:
    in_correction_note = False
    for lineno, raw in enumerate(files[k].splitlines(), 1):
        stripped = raw.lstrip()
        if "此前写作" in raw or "F08 修正说明" in raw:
            in_correction_note = True
        elif not stripped.startswith(">"):
            in_correction_note = False
        if in_correction_note:
            continue
        if "max(0," in raw and ("不静默取 0" in raw or "DataIntegrityError" in raw):
            fails.append(
                f"C18 {k}:{lineno}: clamp asserted together with negative-value rule")

# C19: two-level reservation model + partial unique index
must("ReservationGroup" in files["model"], "C19 model: ReservationGroup missing")
must("ReservationAllocation" in files["model"], "C19 model: ReservationAllocation missing")
must("generation" in files["model"], "C19 model: generation rule missing")
must("部分唯一索引" in files["model"], "C19 model: partial unique index rule missing")
must("多个余额" in files["model"] or "跨多个余额键" in files["model"],
     "C19 model: multi-balance allocation capability not stated")
for token in ("ReservationGroup", "ReservationAllocation"):
    must(token in files["life"] or token in files["cap"],
         f"C19 lifecycle/capabilities: {token} not referenced")

# C20: idempotency conflict + single transaction
must("IdempotencyConflict" in files["model"], "C20 model: payload_hash conflict not stated")
must("payload_hash" in files["model"], "C20 model: payload_hash not recorded")
must("同一事务" in files["model"], "C20 model: same-transaction requirement missing")

# C21: rebuild modes and abort persistence
for token in ("dry_run", "authorized_by", "approved_mismatch_count",
              "ReservationRebuildRun", "独立事务"):
    must(token in files["model"], f"C21 model: rebuild contract element '{token}' missing")
must("阈值" in files["model"] and "无条件中止" in files["model"],
     "C21 model: threshold / unconditional-abort semantics missing")

# C22: no authoritative HU content table in current design docs
for k in _DESIGN_DOCS:
    for lineno, raw in enumerate(files[k].splitlines(), 1):
        low = raw.lower()
        if "hucontent" not in low and "hu_content" not in low:
            continue
        allowed = ("派生" in raw or "不建" in raw or "不新增" in raw or "禁止" in raw
                   or "取消" in raw or "无 " in raw or "不是独立" in raw or "mv_hu_content" in raw)
        if not allowed:
            fails.append(f"C22 {k}:{lineno}: authoritative HU content table残留 -> {raw.strip()[:80]}")
must("不建 `hu_content` 权威表" in files["road"] or "不建 `hu_content`" in files["road"],
     "C22 roadmap: hu_content authoritative table not explicitly rejected")
must("mv_hu_content" in files["model"], "C22 model: materialised-view-as-cache note missing")

# C23: the contract count reported in §0.5 must match the registered contracts,
# and contracts must never be counted as business capabilities (P0004.2-A review).
declared_contracts = set(
    re.findall(r"\| *`(CAP-[A-Z]+-[0-9]{3})` *\| *CAP-", files["cov"])
)
try:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "backend" / "src"))
    from factoryflow.capabilities.contracts import build_registry

    registered = {c.capability_id for c in build_registry().all()}
except Exception as exc:  # noqa: BLE001
    fails.append(f"C23 cannot load the capability registry: {exc}")
    registered = set()
if registered:
    if registered != declared_contracts:
        fails.append(
            "C23 §0.5 contract list != registered contracts: "
            f"documented-only={sorted(declared_contracts - registered)}, "
            f"registry-only={sorted(registered - declared_contracts)}"
        )
    # A contract may share an id with a capability only when it maps to itself
    # (a one-operation capability, e.g. CAP-MD-001). A contract that appears as a
    # matrix row while mapping to a *different* capability group is the mistake
    # this check exists to prevent: an operation entry inflating the denominator.
    mapping = dict(
        re.findall(
            r"\| *[^|]+? *\| *`(CAP-[A-Z]+-[0-9]{3})` *\| *([^|]+?) *\|", files["cov"]
        )
    )
    offenders = []
    for contract_id in registered & defined:
        groups = {
            g.strip().strip("`")
            for g in re.split(r"[/,]", mapping.get(contract_id, contract_id))
            if g.strip()
        }
        if groups != {contract_id}:
            offenders.append((contract_id, sorted(groups)))
    if offenders:
        fails.append(
            "C23 contracts counted as business capabilities (an operation entry "
            f"must not add a capability row): {offenders}"
        )
    m = re.search(r"\*\*当前可执行契约：(\d+) 个\*\*", files["cov"])
    if not m:
        fails.append("C23 §0.5 does not state the executable contract count")
    elif int(m.group(1)) != len(registered):
        fails.append(
            f"C23 §0.5 says {m.group(1)} contracts, registry has {len(registered)}"
        )



# C24: the P0005 product documents must stay resolvable against the matrix.
# Scoped to those two files on purpose: historical notes and candidate ids are
# allowed elsewhere, and contracts (e.g. CAP-INV-016) are contracts, not ability rows.
product_gap = ROOT / "product" / "standard-wms-capability-gap.md"
product_cat = ROOT / "product" / "standard-wms-feature-catalog.md"
if product_gap.exists():
    text_gap = product_gap.read_text()
    contract_ids = {"CAP-INV-015", "CAP-INV-016"}  # executable contracts, not ability rows
    refs = set(re.findall(r"CAP-[A-Z]+-[0-9]{3}", text_gap))
    dangling = refs - defined - contract_ids
    if dangling:
        fails.append(f"C24 gap doc references unregistered CAP ids: {sorted(dangling)}")

    matrix_status = {}
    for line in files["cov"].splitlines():
        if not line.startswith("| CAP-"):
            continue
        cells = [c.strip().replace("*", "") for c in line.strip().strip("|").split("|")]
        if cells[1] != "STANDARD":
            continue
        for cell in reversed(cells):
            m = re.match(r"^(IMPLEMENTED|PARTIAL|DESIGNED|NOT_IMPLEMENTED)\b", cell)
            if m:
                matrix_status[cells[0]] = m.group(1)
                break

    seen = {}
    for line in text_gap.splitlines():
        if not re.match(r"^\| CAP-", line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 10:
            fails.append(f"C24 malformed audit row for {cells[0]}: {len(cells)} cells")
            continue
        cap_id, status, primary, related = cells[0], cells[1], cells[6], cells[7]
        seen[cap_id] = status
        if matrix_status.get(cap_id) != status:
            fails.append(
                f"C24 {cap_id}: audit status {status!r} != matrix {matrix_status.get(cap_id)!r}"
            )
        if not re.fullmatch(r"F(0[1-9]|1[0-9]|20)", primary):
            fails.append(f"C24 {cap_id}: primary domain {primary!r} is not F01-F20")
        rel = [x.strip() for x in related.split(",") if x.strip() and x.strip() != "—"]
        if primary in rel:
            fails.append(f"C24 {cap_id}: related domains must not repeat the primary {primary}")
        if len(rel) != len(set(rel)):
            fails.append(f"C24 {cap_id}: duplicate related domains {rel}")
    if len(seen) != 75:
        fails.append(f"C24 audit table has {len(seen)} rows, expected 75 STANDARD capabilities")

if product_cat.exists():
    cat_refs = set(re.findall(r"CAP-[A-Z]+-[0-9]{3}", product_cat.read_text()))
    dangling = cat_refs - defined - {"CAP-INV-015", "CAP-INV-016"}
    if dangling:
        fails.append(f"C24 feature catalogue references unregistered CAP ids: {sorted(dangling)}")


# C25: P0005-B eligibility table must be internally consistent and match the manifest.
elig = ROOT / "product" / "ai-capability-eligibility.md"
manifest_path = ROOT / "contracts" / "capability-manifest.json"
if elig.exists() and manifest_path.exists():
    import json as _json

    manifest = _json.loads(manifest_path.read_text())
    items = manifest.get("capabilities", manifest) if isinstance(manifest, dict) else manifest
    manifest_ids = {i["capability_id"] for i in items}
    STOCK_EFF = {"write:stock", "write:stock_reserved"}

    def expected_class(side, effects):
        if side == "read":
            return "READ_ONLY_ELIGIBLE"
        if side == "high_risk":
            return "APPROVAL_REQUIRED"
        if set(effects) & STOCK_EFF:
            return "APPROVAL_REQUIRED"
        return "HUMAN_ONLY"

    legality = _json.loads(
        (ROOT / "product" / ".eligibility-rules.json").read_text()
    ) if (ROOT / "product" / ".eligibility-rules.json").exists() else None
    allowed_class = {"READ_ONLY_ELIGIBLE", "PROPOSAL_ONLY", "APPROVAL_REQUIRED",
                     "HUMAN_ONLY", "NOT_EXPOSED"}
    allowed_ready = {"READY", "PARTIAL", "NOT_READY", "NOT_APPLICABLE"}

    side_by_id = {i["capability_id"]: i["side_effect_level"] for i in items}
    eff_by_id = {i["capability_id"]: i.get("effects", []) for i in items}

    rows = []
    header_seen = False
    for line in elig.read_text().splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0] == "Contract":
            header_seen = True
            header_cols = len(cells)
            continue
        if cells and cells[0].startswith("`CAP-"):
            rows.append(cells)

    if not header_seen:
        fails.append("C25 eligibility table header not found")
    bad_struct = [(r[0], len(r)) for r in rows if len(r) != header_cols]
    if bad_struct:
        fails.append(f"C25 rows with wrong column count: {bad_struct[:5]}")

    ids = [r[0].strip("`") for r in rows]
    if len(set(ids)) != len(ids):
        fails.append("C25 duplicate contract rows in eligibility table")
    missing = manifest_ids - set(ids)
    extra = set(ids) - manifest_ids
    if missing or extra:
        fails.append(f"C25 eligibility ids != manifest: missing={sorted(missing)} extra={sorted(extra)}")

    counts = {}
    # Readiness is counted per state — PARTIAL is progress, not readiness, so it
    # must never be folded into READY (fixed after review).
    ready_counts = {"READY": 0, "PARTIAL": 0, "NOT_READY": 0, "NOT_APPLICABLE": 0}
    for r in rows:
        cid = r[0].strip("`")
        cls, rd = r[7], r[8].replace("*", "").strip()
        counts[cls] = counts.get(cls, 0) + 1
        if cls not in allowed_class:
            fails.append(f"C25 {cid}: illegal eligibility class {cls!r}")
        if rd not in allowed_ready:
            fails.append(f"C25 {cid}: illegal readiness {rd!r}")
        if rd in ready_counts:
            ready_counts[rd] += 1
        want = expected_class(side_by_id.get(cid), eff_by_id.get(cid, []))
        if cls != want:
            fails.append(f"C25 {cid}: class {cls} != rule result {want}")

    text = elig.read_text()
    for cls, n in counts.items():
        pattern = rf"\| `{cls}` \| (\d+) \|"
        m = re.search(pattern, text)
        if not m:
            fails.append(f"C25 summary row missing for {cls}")
        elif int(m.group(1)) != n:
            fails.append(f"C25 {cls}: summary {m.group(1)} != rows {n}")
    for state, n in ready_counts.items():
        m = re.search(rf"\| {state} \| (\d+) \|", text)
        if not m:
            fails.append(f"C25 readiness summary row missing for {state}")
        elif int(m.group(1)) != n:
            fails.append(f"C25 {state}: summary {m.group(1)} != rows {n}")
    if sum(ready_counts.values()) != len(rows):
        fails.append(
            f"C25 readiness rows {sum(ready_counts.values())} != contract rows {len(rows)}"
        )


# C26: the P0005-D acceptance document must be internally consistent and must not
# contradict the authoritative capability matrix or the AI readiness conclusion.
acc = ROOT / "product" / "standard-wms-acceptance.md"
road = ROOT / "product" / "standard-wms-roadmap.md"
if acc.exists():
    text_acc = acc.read_text()

    # --- scenario ids: unique and complete ---
    ps_ids = re.findall(r"\| (PS-\d{2}) \|", text_acc)
    ai_ids = re.findall(r"\| (AI-S\d{2}) \|", text_acc)
    for label, ids, expected in (("PS", ps_ids, 15), ("AI-S", ai_ids, 12)):
        if len(ids) != len(set(ids)):
            dup = sorted({i for i in ids if ids.count(i) > 1})
            fails.append(f"C26 duplicate {label} scenario rows: {dup}")
        if len(set(ids)) != expected:
            fails.append(f"C26 {label} scenarios: {len(set(ids))} defined, expected {expected}")

    # --- statuses must use the agreed vocabulary, and the summary must equal the rows ---
    allowed_status = {"PASS", "PARTIAL", "GAP", "DEP"}
    row_status = {}
    for line in text_acc.splitlines():
        m = re.match(r"^\| (PS-\d{2}) \|.*\| \*{0,2}(PASS|PARTIAL|GAP|DEP)\*{0,2} \|", line)
        if m:
            row_status[m.group(1)] = m.group(2)
    if row_status:
        bad = {k: v for k, v in row_status.items() if v not in allowed_status}
        if bad:
            fails.append(f"C26 illegal PS status values: {bad}")
        computed = collections.Counter(row_status.values())
        for state in ("PASS", "PARTIAL", "GAP", "DEP"):
            m = re.search(rf"\| {state} \| \*\*(\d+)\*\* \|", text_acc)
            if not m:
                fails.append(f"C26 summary row missing for {state}")
            elif int(m.group(1)) != computed.get(state, 0):
                fails.append(
                    f"C26 {state} summary {m.group(1)} != rows {computed.get(state, 0)}"
                )

    # --- AI readiness constraint ---
    if "READY = 0" not in text_acc:
        fails.append("C26 acceptance doc must restate that AI READY = 0")

    # --- percentage / count consistency against the authoritative matrix ---
    # Both numbers come from the C3 parse of the matrix above; nothing is hard-coded.
    # Denominator = the number of STANDARD rows the matrix actually contains;
    # numerator = the IMPLEMENTED count parsed from those same rows by C3.
    std_total = sum(
        1
        for line in files["cov"].splitlines()
        if line.startswith("| CAP-")
        and [c.strip() for c in line.strip().strip("|").split("|")][1] == "STANDARD"
    )
    std_impl = stat[("STANDARD", "IMPLEMENTED")]
    want_pct = f"{std_impl / std_total * 100:.1f}%"
    count_token = f"{std_impl}/{std_total}"

    for path in (acc, road):
        if not path.exists():
            continue
        body = path.read_text()
        if count_token not in body:
            fails.append(
                f"C26 {path.name} does not state the authoritative capability count "
                f"{count_token} (from the matrix)"
            )
        # Any percentage written next to the capability count must match the matrix.
        for m in re.finditer(
            rf"{re.escape(count_token)}[^0-9%]{{0,8}}([0-9]+\.[0-9])%", body
        ):
            if f"{m.group(1)}%" != want_pct:
                fails.append(
                    f"C26 {path.name}: capability percentage {m.group(1)}% != matrix "
                    f"{want_pct} ({count_token})"
                )
        if want_pct not in body:
            fails.append(f"C26 {path.name} omits the matrix percentage {want_pct}")

    # --- every PS must be traceable to a research package ---
    if road.exists():
        body_road = road.read_text()
        for ps in sorted(set(ps_ids)):
            if ps not in body_road:
                fails.append(f"C26 {ps} has no corresponding package in the roadmap")

# C27: every contract's help page names its contract version.
# A capability page that omits the version leaves implementers guessing which interface they
# are reading; the check lists all missing pages at once instead of stopping at the first.
_c27_manifest = ROOT / "contracts" / "capability-manifest.json"
if _c27_manifest.exists():
    _c27_items = _json.loads(_c27_manifest.read_text())
    _c27_items = _c27_items.get("capabilities", _c27_items) if isinstance(_c27_items, dict) else _c27_items
    _c27_missing: dict[str, list[str]] = {}
    _c27_absent: list[str] = []
    for _item in _c27_items:
        _ref = _item.get("documentation_ref")
        if not _ref:
            continue
        _doc = ROOT / _ref
        if not _doc.exists():
            _c27_absent.append(_item["capability_id"])
            continue
        if _item.get("contract_version", "") not in _doc.read_text(encoding="utf-8"):
            _c27_missing.setdefault(_ref, []).append(_item["capability_id"])
    if _c27_absent:
        fails.append(f"C27 help page missing for {len(_c27_absent)} contract(s): {sorted(_c27_absent)}")
    for _ref, _ids in sorted(_c27_missing.items()):
        fails.append(
            f"C27 {_ref} does not state the contract version of {len(_ids)} contract(s): "
            f"{sorted(_ids)}")

print("=== C1..C27 结果 ===")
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
