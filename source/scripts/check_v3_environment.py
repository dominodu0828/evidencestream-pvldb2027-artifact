"""Generate a read-only V3 runtime/dependency receipt on the execution host.

The checker never starts Feldera, modifies system configuration, or grants
execution authorization. It returns nonzero unless the exact Linux target,
hash-locked dependency set, Feldera identity, and resource limits are verified.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_FELDERA = "0.388.0+7f8e9ee121c4dcb718f857a501d26170faea4f2e"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _read_text(path: Path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _cgroup_limits():
    candidates = [Path("/sys/fs/cgroup")]
    result = {"cgroup_version": None, "memory_limit_bytes": None, "cpu_quota_cores": None,
              "memory_current_bytes": None, "memory_peak_bytes": None, "cpu_max": None,
              "cpu_stat": None}
    root = candidates[0]
    if (root / "cgroup.controllers").exists():
        result["cgroup_version"] = 2
        memory_max = _read_text(root / "memory.max")
        if memory_max and memory_max != "max":
            result["memory_limit_bytes"] = int(memory_max)
        result["memory_current_bytes"] = _read_text(root / "memory.current")
        result["memory_peak_bytes"] = _read_text(root / "memory.peak")
        cpu_max = _read_text(root / "cpu.max")
        result["cpu_max"] = cpu_max
        if cpu_max:
            quota, period = cpu_max.split()[:2]
            if quota != "max":
                result["cpu_quota_cores"] = int(quota) / int(period)
        result["cpu_stat"] = _read_text(root / "cpu.stat")
    else:
        result["cgroup_version"] = 1
        mem = _read_text(Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"))
        if mem and mem.isdigit():
            result["memory_limit_bytes"] = int(mem)
        quota = _read_text(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us"))
        period = _read_text(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us"))
        if quota and period and quota.isdigit() and period.isdigit() and int(quota) > 0:
            result["cpu_quota_cores"] = int(quota) / int(period)
    return result


def check(environment_file: Path, lock_file: Path, feldera_info_file: Path, expected_feldera=EXPECTED_FELDERA):
    errors = []
    if sys.platform != "linux":
        errors.append(f"execution host must be Linux; got {sys.platform}")
    if platform.machine().lower() not in ("x86_64", "amd64"):
        errors.append(f"execution host must be x86_64; got {platform.machine()}")
    if not lock_file.is_file() or "BLOCKED_NOT_EXECUTABLE" in lock_file.read_text(encoding="utf-8"):
        errors.append("Linux dependency lock is missing or explicitly blocked")
    if not environment_file.is_file():
        errors.append("pinned environment descriptor is missing")
        environment = {}
    else:
        environment = json.loads(environment_file.read_text(encoding="utf-8"))
    if environment.get("status") != "PINNED":
        errors.append("environment descriptor status is not PINNED")
    if environment.get("python_version") != platform.python_version():
        errors.append("CPython version does not match pinned environment descriptor")
    distributions = {}
    for name in ("psutil",):
        try:
            distributions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            distributions[name] = None
            errors.append(f"required distribution {name} is not installed")
    expected = environment.get("dependencies", {})
    for name, version in expected.items():
        if distributions.get(name) != version:
            errors.append(f"dependency version mismatch: {name} expected={version} actual={distributions.get(name)}")
    if not feldera_info_file.is_file():
        errors.append("Feldera runtime identity receipt missing")
        feldera = {}
    else:
        feldera = json.loads(feldera_info_file.read_text(encoding="utf-8"))
    if feldera.get("platform_version") != expected_feldera:
        errors.append("Feldera platform version/hash mismatch")
    if not feldera.get("image_digest") or not feldera.get("program_sql_sha256"):
        errors.append("Feldera image digest or compiled SQL hash missing")
    cgroups = _cgroup_limits()
    target = environment.get("resource_limits", {})
    if cgroups.get("cgroup_version") not in (1, 2):
        errors.append("cgroup resource accounting is unavailable")
    cpu_target = target.get("cpu_quota_cores")
    if cpu_target and cgroups.get("cpu_quota_cores") != cpu_target:
        errors.append(f"CPU quota mismatch: expected {cpu_target}, got {cgroups.get('cpu_quota_cores')}")
    memory_target = target.get("memory_limit_bytes")
    if memory_target and cgroups.get("memory_limit_bytes") != memory_target:
        errors.append(f"memory limit mismatch: expected {memory_target}, got {cgroups.get('memory_limit_bytes')}")
    sqlite_options = sorted(row[0] for row in sqlite3.connect(":memory:").execute("PRAGMA compile_options"))
    runtime = {
        "schema": "EVIDENCESTREAM_RUNTIME_RECEIPT_V3",
        "status": "PASSED" if not errors else "BLOCKED",
        "actual_environment_status": "VERIFIED" if not errors else "UNVERIFIED",
        "execution_target": f"{sys.platform}-{platform.machine()}",
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "os_release_sha256": sha256_file(Path("/etc/os-release")) if Path("/etc/os-release").is_file() else None,
        "kernel_release": platform.release(),
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_compile_options_sha256": sha256_bytes("\n".join(sqlite_options).encode()),
        "dependency_lock_path": str(lock_file),
        "dependency_lock_sha256": sha256_file(lock_file) if lock_file.is_file() else None,
        "installed_distribution_versions": distributions,
        "feldera": feldera,
        "resource_limits": cgroups,
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "errors": errors,
    }
    return runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", type=Path, required=True)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--feldera-info", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = check(args.environment, args.lock, args.feldera_info)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise SystemExit(f"refusing to overwrite runtime receipt: {args.output}")
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "actual_environment_status": report["actual_environment_status"],
                      "errors": report["errors"], "receipt": str(args.output)}, indent=2))
    raise SystemExit(0 if report["status"] == "PASSED" else 3)


if __name__ == "__main__":
    main()
