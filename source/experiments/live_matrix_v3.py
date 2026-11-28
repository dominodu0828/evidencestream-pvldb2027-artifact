"""Run the authorized 24 cost schedules, with exact coverage before smoke."""
import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from live_job_v3 import ROOT, emit, sha256_file, canonical

PLAN = ROOT / "experiments/plans/b2_alignment_scale_v3_20261124_r2"
PINNED = "4decf747cd8a572bcd58e067f5926199ec3928bde34154bdd0ab16b6cd3ecb89"


def read(path):
    return json.loads(path.read_bytes())


def live(runtime):
    request = runtime["base_url"] + "/v0/pipelines/" + runtime["name"]
    with urllib.request.urlopen(request, timeout=5) as response:
        actual = json.load(response)
    for key in ("id","program_status","platform_version","program_config","runtime_config"):
        if actual[key] != runtime["pipeline"][key]:
            raise RuntimeError(f"runtime mismatch: {key}")
    if actual["program_code"].encode() != (ROOT / "src/feldera_program.sql").read_bytes():
        raise RuntimeError("live program SQL mismatch")
    if sha256_file(Path(runtime["binary"])) != runtime["binary_sha256"]:
        raise RuntimeError("unpinned binary")
    argv = Path(f'/proc/{runtime["manager_pid"]}/cmdline').read_bytes().split(b"\0")
    if (not argv[0].endswith(b"pipeline-manager")
        or str(Path(runtime["lease_dir"]).parent/"pg").encode() not in argv
        or sha256_file(Path(runtime["manager_binary"])) != runtime["manager_sha256"]):
        raise RuntimeError("manager binary changed")


def planned():
    plan = read(PLAN/"plan.json")
    conditions = {v["condition_id"]:v["workload_id"] for v in plan["conditions"]}
    with (PLAN/"jobs_plan.csv").open(newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if r["kind"]=="smoke"]
    if len(rows)!=24 or sum(int(r["expected_timed_reads"]) for r in rows)!=5168:
        raise RuntimeError("unexpected smoke schedule")
    results = []
    for row in rows:
        entry = plan["workload_catalog"][conditions[row["condition_id"]]]
        path = ROOT / entry["path"]
        if sha256_file(path)!=entry["sha256"]:
            raise RuntimeError(f"frozen input mismatch: {path}")
        results.append((row,path))
    return results


def ledger(directory):
    return {p.relative_to(directory).as_posix():{"bytes":p.stat().st_size,"sha256":sha256_file(p)}
            for p in sorted(directory.rglob("*")) if p.is_file() and p.name!="ledger.json"}


def compare_four_way(root, jobs):
    groups = {}
    for job, path in jobs:
        key = (path.name,job["profile"],job["batch_size"],job["read_every"])
        d = root/job["job_id"]/"evidence"
        record = tuple(sha256_file(d/name) for name in ("initial.json","outputs.json","recovery.json"))
        group = groups.setdefault(key,{})
        group[job["method"]] = record
    if len(groups)!=6 or any(len(group)!=4 or len(set(group.values()))!=1 for group in groups.values()):
        raise RuntimeError("four-way serialized snapshots disagree")
    return [{"config":list(key),"initial_output_recovery_sha256":list(next(iter(group.values())))}
            for key,group in sorted(groups.items())]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("runtime",type=Path)
    p.add_argument("root",type=Path)
    p.add_argument("--coverage",type=Path,help="Use complete sealed coverage to run authorized smoke")
    args=p.parse_args()
    import fcntl
    runtime=read(args.runtime)
    with (Path(runtime["lease_dir"])/"live-matrix.lock").open("a") as lease:
        fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        live(runtime)
        run(args, planned())


def run(args, jobs):
    source_file = ROOT/"experiments/bench_protocol_v3.json"
    source=read(source_file)
    for rel, expected in source["implementations"].items():
        if sha256_file(ROOT/rel)!=expected:
            raise RuntimeError(f"implementation mismatch: {rel}")
    if sha256_file(ROOT/source["protocol_path"])!=source["protocol_sha256"]:
        raise RuntimeError("protocol mismatch")
    runtime_dir=args.runtime.parent
    regression=runtime_dir/"four-way-regression/receipt.json"
    fixture=read(regression)
    if fixture["status"]!="PASS" or len(fixture["results"])!=19 or len(fixture["methods"])!=4:
        raise RuntimeError("four-way exact semantic regression incomplete")
    fault_files=[runtime_dir/"live-faults"/table/"receipt.json" for table in ("obs_events","claim_events")]
    if any(read(f)["status"]!="PASS" for f in fault_files):
        raise RuntimeError("live fault checks failed")
    binding = {
        "runtime_sha256":sha256_file(args.runtime),"protocol_binding_sha256":sha256_file(source_file),
        "plan_sha256":sha256_file(PLAN/"plan.json"),"jobs_plan_sha256":sha256_file(PLAN/"jobs_plan.csv"),
        "semantic_regression_sha256":sha256_file(regression),"faults_sha256":[sha256_file(f) for f in fault_files],
        "research_gate":"HOLD", "stage":"COVERAGE_ONLY"}
    gate_path = None
    if args.coverage:
        edge_receipt = runtime_dir / "batch-edges/receipt.json"
        if read(edge_receipt)["status"] != "PASS":
            raise RuntimeError("live mixed-batch/version/recovery edge checks failed")
        if read(args.coverage/"execution-binding.json") != binding:
            raise RuntimeError("coverage binding changed")
        if ledger(args.coverage) != read(args.coverage/"ledger.json"):
            raise RuntimeError("coverage raw artifact ledger changed")
        if read(args.coverage/"four-way.json") != compare_four_way(args.coverage,jobs):
            raise RuntimeError("four-way coverage receipt mismatch")
        bound_jobs = {}
        for job,path in jobs:
            receipt = (args.coverage/job["job_id"]/"evidence/receipt.json").resolve()
            row = read(receipt)
            if row["status"]!="PASS" or not row["coverage"] or row["job"]!=job or row["input_sha256"]!=sha256_file(path):
                raise RuntimeError("coverage job mismatch")
            bound_jobs[job["job_id"]] = {"job":job,"input_sha256":row["input_sha256"],
                "coverage_receipt":str(receipt),"coverage_receipt_sha256":sha256_file(receipt)}
        args.root.mkdir()
        gate_path=args.root/"smoke-gate.json"
        emit(gate_path,{"status":"SMOKE_ONLY","runtime_sha256":binding["runtime_sha256"],
                       "research_gate":"HOLD","jobs":bound_jobs})
        binding={**binding,"stage":"SMOKE","edge_receipt_sha256":sha256_file(edge_receipt)}
    else:
        args.root.mkdir()
    emit(args.root/"execution-binding.json",binding)
    for job, path in jobs:
        d = args.root/job["job_id"]
        d.mkdir()
        emit(d/"job.json",job)
        command=[sys.executable,"-B",str(ROOT/"experiments/live_job_v3.py"),str(d/"job.json"),
                 str(path),str(args.runtime),str(d/"evidence")]
        if gate_path:
            command += ["--smoke-gate",str(gate_path)]
        emit(d/"command.json",command)
        with (d/"stdout").open("xb") as stdout,(d/"stderr").open("xb") as stderr:
            try:
                code = subprocess.run(command,stdout=stdout,stderr=stderr,timeout=int(job["timeout_seconds"])).returncode
            except subprocess.TimeoutExpired:
                code = 124
        emit(d/"exit.json",{"code":code})
        if code:
            raise RuntimeError(f"coverage job failed: {d}")
        receipt=read(d/"evidence/receipt.json")
        if receipt["status"] != "PASS" or receipt["scheduled_reads"] != int(job["expected_timed_reads"]):
            raise RuntimeError(f"coverage receipt failed: {d}")
        print(d.name,"PASS",flush=True)
    emit(args.root/"four-way.json",compare_four_way(args.root,jobs))
    emit(args.root/"ledger.json",ledger(args.root))
    from sealed_evidence_cache_v3 import release_smoke_ledger
    release_smoke_ledger(args.root,args.root.parent,'completed_smoke_phase')


if __name__=="__main__":
    main()
