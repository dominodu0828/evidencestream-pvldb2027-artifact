"""Strict structural audit for EvidenceStream V3 job plans. Read-only."""
from __future__ import annotations
import argparse, csv, json
from collections import Counter, defaultdict
from pathlib import Path

METHODS = {"B0_full_sql", "B1_indexed_partition", "C_delta", "B2_feldera"}
EXPECTED_FORMAL_REPEATS = {0, 1, 2, 3, 4}


def audit(plan_dir: Path) -> dict:
    plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    with (plan_dir / "jobs_plan.csv").open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    errors = []
    warnings = []
    plan_id = plan.get("plan_id")
    if not plan_id:
        errors.append("plan_id is missing")
    if plan.get("status") != "PLAN_ONLY" or plan.get("execution_status") != "NOT_RUN":
        errors.append("plan status must remain PLAN_ONLY / NOT_RUN")
    required = {"sequence", "job_id", "phase", "kind", "condition_id", "method", "warmup", "repeat", "status"}
    if rows:
        missing = sorted(required - set(rows[0]))
        if missing:
            errors.append(f"missing CSV columns: {missing}")
    ids = [r.get("job_id", "") for r in rows]
    duplicates = sorted(k for k, n in Counter(ids).items() if not k or n > 1)
    if duplicates:
        errors.append(f"blank/duplicate job_id count={len(duplicates)} examples={duplicates[:10]}")
    seq = [int(r["sequence"]) for r in rows if r.get("sequence", "").isdigit()]
    if seq != list(range(1, len(rows) + 1)):
        errors.append("sequence is not a contiguous 1..N ordering")

    by_kind_phase = Counter((r.get("phase"), r.get("kind")) for r in rows)
    formal = [r for r in rows if r.get("kind") == "formal"]
    smoke = [r for r in rows if r.get("kind") == "smoke"]
    pilot = [r for r in rows if r.get("kind") == "pilot"]

    # Expected full blocks: each formal condition x 4 methods x (warmup + 5 repeats).
    blocks = defaultdict(list)
    for r in formal:
        blocks[r.get("condition_id", "")].append(r)
    formal_defects = []
    for cond in sorted(blocks):
        cr = blocks[cond]
        methods = {r["method"] for r in cr}
        tuples = Counter((r["method"], int(r["warmup"]), int(r["repeat"])) for r in cr)
        expected = {(m, 1, 0) for m in METHODS} | {(m, 0, rep) for m in METHODS for rep in EXPECTED_FORMAL_REPEATS}
        got = set(tuples)
        missing = sorted(expected - got)
        extra = sorted(got - expected)
        dup = [k for k, n in tuples.items() if n > 1]
        if methods != METHODS or missing or extra or dup or len(cr) != 24:
            formal_defects.append({"condition_id": cond, "rows": len(cr), "methods": sorted(methods),
                                   "missing": missing, "extra": extra, "duplicate_tuples": dup})

    # Validate blocks for bridge/alignment/batching formal totals and scale complete conditions.
    plan_formal_conditions = [c for c in plan.get("conditions", []) if c.get("phase") in {"bridge", "alignment", "batching"}]
    scale_conditions = [c for c in plan.get("conditions", []) if c.get("phase") == "scale"]
    expected_condition_ids = {c["condition_id"] for c in plan_formal_conditions + scale_conditions}
    actual_formal_condition_ids = set(blocks)
    missing_conditions = sorted(expected_condition_ids - actual_formal_condition_ids)
    extra_conditions = sorted(actual_formal_condition_ids - expected_condition_ids)

    # Per-phase counts and implied totals.
    formal_by_phase = Counter(r["phase"] for r in formal)
    scale_per_condition = {k: len(v) for k, v in blocks.items() if k.startswith("scale_")}

    # Paired block order positions must contain exactly 0..3 for each condition/warmup/repeat.
    order_defects = []
    order_groups = defaultdict(list)
    for r in formal:
        order_groups[(r["condition_id"], r["warmup"], r["repeat"])].append(r)
    for key, rr in order_groups.items():
        positions = sorted(int(r["method_order_position"]) for r in rr)
        if len(rr) != 4 or positions != [0, 1, 2, 3]:
            order_defects.append({"block": key, "rows": len(rr), "positions": positions})

    # Every pilot condition should have one full four-method block.
    pilot_by_condition = defaultdict(list)
    for r in pilot:
        pilot_by_condition[r["condition_id"]].append(r)
    pilot_defects = []
    for cond, rr in sorted(pilot_by_condition.items()):
        if len(rr) != 4 or {r["method"] for r in rr} != METHODS:
            pilot_defects.append({"condition_id": cond, "rows": len(rr), "methods": sorted({r["method"] for r in rr})})

    # Ensure formal/smoke/pilot have planned-only status.
    nonplanned = [r["job_id"] for r in rows if r.get("status") != "PLANNED"]
    if nonplanned:
        warnings.append(f"non-PLANNED rows: {len(nonplanned)} (expected plan-only)")

    report = {
        "schema": "EVIDENCESTREAM_PLAN_STRUCTURAL_AUDIT_V1",
        "plan_status": plan.get("status"),
        "execution_status": plan.get("execution_status"),
        "harness_status": plan.get("harness_status"),
        "gate": plan.get("gate"),
        "csv_rows": len(rows),
        "counts_by_phase_kind": {f"{p}/{k}": n for (p, k), n in sorted(by_kind_phase.items())},
        "formal_jobs": len(formal),
        "smoke_jobs": len(smoke),
        "pilot_jobs": len(pilot),
        "formal_jobs_by_phase": dict(formal_by_phase),
        "formal_conditions": len(blocks),
        "expected_formal_conditions_from_plan": len(expected_condition_ids),
        "missing_formal_conditions": missing_conditions,
        "extra_formal_conditions": extra_conditions,
        "formal_block_defect_count": len(formal_defects),
        "formal_block_defects": formal_defects[:30],
        "paired_order_defect_count": len(order_defects),
        "paired_order_defects": order_defects[:30],
        "scale_formal_jobs_by_condition": scale_per_condition,
        "scale_formal_conditions_in_csv": len(scale_per_condition),
        "pilot_block_defect_count": len(pilot_defects),
        "pilot_block_defects": pilot_defects,
        "duplicate_or_blank_job_ids": duplicates[:30],
        "warnings": warnings,
        "errors": errors,
        "status": "PASS" if not errors and not formal_defects and not order_defects and not pilot_defects and not missing_conditions and not extra_conditions else "FAIL",
    }
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan_dir", type=Path)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    report = audit(args.plan_dir)
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    raise SystemExit(0 if report["status"] == "PASS" else 2)

if __name__ == "__main__":
    main()
