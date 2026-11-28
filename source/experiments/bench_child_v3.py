"""Fail-closed V3 boundary coverage child.

The child can run non-timed exact coverage for the implemented local CD/CH
methods only. It explicitly rejects all timed invocations and all B2/ND/NH jobs
until a separately reviewed execution harness/runtime is complete.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments"), str(ROOT / "tests")]
from verify_boundary_workloads_v3 import METHODS, PROFILES, SCHEMA, validate_local_method  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", default="BENCH_PROTOCOL_V3")
    parser.add_argument("--workload", type=Path, required=True)
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--batch-size", type=int, choices=(1, 16, 256), required=True)
    parser.add_argument("--read-every", type=int, required=True)
    parser.add_argument("--coverage-binding", type=Path, required=True)
    parser.add_argument("--runtime-binding", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--scratch-dir", type=Path, required=True)
    parser.add_argument("--timed", action="store_true")
    args = parser.parse_args()
    try:
        if args.timed:
            raise RuntimeError("timed execution is disabled in this child; no authorized full runner exists")
        if args.method == "B2_feldera" or args.profile in ("ND", "NH"):
            raise RuntimeError("requested method/profile is not implemented for exact coverage")
        if args.receipt.exists():
            raise FileExistsError("refusing to overwrite coverage output receipt")
        binding = json.loads(args.coverage_binding.read_text(encoding="utf-8"))
        runtime = json.loads(args.runtime_binding.read_text(encoding="utf-8"))
        from verify_boundary_workloads_v3 import verify_binding, sha256_bytes, canonical, sha256_file
        verify_binding(binding, workload_path=args.workload, method=args.method, profile=args.profile,
                       batch_size=args.batch_size, read_every=args.read_every, runtime_binding=runtime,
                       runtime_binding_path=args.runtime_binding.resolve())
        workload = json.loads(args.workload.read_text(encoding="utf-8"))
        result = validate_local_method(workload, method=args.method, profile=args.profile,
                                       batch_size=args.batch_size, read_every=args.read_every,
                                       scratch_dir=args.scratch_dir,
                                       input_file_sha256=sha256_file(args.workload))
        result.update({"schema": SCHEMA, "coverage_status": "PASSED", "timing_enabled": False,
                       "coverage_implementation_sha256": sha256_file(ROOT / "tests/verify_boundary_workloads_v3.py"),
                       "input_file_sha256": sha256_file(args.workload),
                       "coverage_binding_sha256": sha256_file(args.coverage_binding),
                       "runtime_binding_sha256": sha256_bytes(canonical(runtime)),
                       "runtime_receipt_sha256": sha256_file(args.runtime_binding),
                       "implementation_sha256": binding["implementation_sha256"],
                       "scheduled_timed_prefixes": result["scheduled_timed_prefixes"],
                       "outputs_sha256": result["outputs_sha256"],
                       "protocol": args.protocol})
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_bytes(canonical(result) + b"\n")
        print(json.dumps({"status": "PASSED", "benchmark_started": False,
                          "coverage_status": "PASSED", "receipt": str(args.receipt),
                          "prefix_count": len(result["outputs"])}, indent=2))
    except BaseException as exc:
        print(json.dumps({"status": "BLOCKED", "benchmark_started": False,
                          "error": type(exc).__name__, "message": str(exc)}, indent=2))
        raise SystemExit(3)


if __name__ == "__main__":
    main()
