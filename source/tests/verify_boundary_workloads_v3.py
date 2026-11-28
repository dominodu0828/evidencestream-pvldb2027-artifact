"""Boundary-exact V3 workload coverage and receipt validator.

This module is deliberately independent of the production adapters. It computes
semantic state from the raw canonical event stream, checks every scheduled
visible prefix, and binds the receipt to exact input/implementation/runtime bytes.
It does not start timed benchmark jobs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]
from engines import config, validate  # noqa: E402
from method_adapters_v3 import B0V3, B1V3, CDeltaV3  # noqa: E402

SCHEMA = "EVIDENCESTREAM_BOUNDARY_EXACT_COVERAGE_V3"
METHODS = ("B0_full_sql", "B1_indexed_partition", "C_delta", "B2_feldera")
PROFILES = ("ND", "NH", "CD", "CH")


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def oracle(universe, queries, events):
    """Independent pure-Python full-state oracle (does not import adapter logic)."""
    latest_obs: dict[str, dict[str, Any]] = {}
    latest_claim: dict[tuple[int, int], dict[str, Any]] = {}
    for event in events:
        if event["kind"] == "obs":
            prior = latest_obs.get(event["entity_id"])
            if prior is None or event["version"] > prior["version"]:
                latest_obs[event["entity_id"]] = event
        else:
            key = (event["cell"], event["bucket"])
            prior = latest_claim.get(key)
            if prior is None or event["version"] > prior["version"]:
                latest_claim[key] = event
    raw: dict[tuple[int, int], list[int]] = {}
    for event in latest_obs.values():
        if event["op"] != "upsert":
            continue
        key = (event["cell"], event["bucket"])
        aggregate = raw.setdefault(key, [0, 0])
        aggregate[0] += 1
        aggregate[1] += event["value"]
    output = {}
    for query_id in sorted(queries):
        n = total = covered = 0
        for key in queries[query_id]:
            claim = latest_claim.get(key)
            observations = raw.get(key, (0, 0))
            if claim is not None and claim["covered"] == 1 and observations[0] > 0:
                n += observations[0]
                total += observations[1]
                covered += 1
        expected = len(queries[query_id])
        output[query_id] = (n, total, covered, expected, covered / expected if expected else None)
    return output


def oracle_latest_events(events):
    latest_obs = {}
    latest_claim = {}
    for event in events:
        if event["kind"] == "obs":
            prior = latest_obs.get(event["entity_id"])
            if prior is None or event["version"] > prior["version"]:
                latest_obs[event["entity_id"]] = event
        else:
            key = (event["cell"], event["bucket"])
            prior = latest_claim.get(key)
            if prior is None or event["version"] > prior["version"]:
                latest_claim[key] = event
    return latest_obs, latest_claim


def validate_workload(workload: dict[str, Any], *, read_every: int) -> dict[str, Any]:
    if not isinstance(workload, dict) or not {"universe", "queries", "events"} <= set(workload):
        raise ValueError("workload must contain universe, queries, and events")
    universe, queries = config(workload["universe"], workload["queries"])
    preload = workload.get("preload_events", [])
    timed = workload["events"]
    if not isinstance(preload, list) or not isinstance(timed, list):
        raise ValueError("preload_events and events must be arrays")
    all_events = preload + timed
    seen_event_ids = set()
    obs_versions = set()
    claim_versions = set()
    for index, event in enumerate(all_events):
        payload = validate(event, universe)
        del payload
        event_id = event["event_id"]
        if event_id in seen_event_ids:
            raise ValueError(f"duplicate event_id at combined index {index}: {event_id}")
        seen_event_ids.add(event_id)
        if event["kind"] == "obs":
            key = (event["entity_id"], event["version"])
            if key in obs_versions:
                raise ValueError(f"duplicate observation semantic key/version: {key}")
            obs_versions.add(key)
        else:
            key = (event["cell"], event["bucket"], event["version"])
            if key in claim_versions:
                raise ValueError(f"duplicate claim semantic key/version: {key}")
            claim_versions.add(key)
    final = oracle(universe, queries, preload)
    if workload.get("stats"):
        stats = workload["stats"]
        if stats.get("universe_pairs") is not None and int(stats["universe_pairs"]) != len(universe):
            raise ValueError("workload stats universe_pairs does not match realized universe")
        if stats.get("live_entities") is not None and int(stats["live_entities"]) != len({e["entity_id"] for e in preload if e["kind"] == "obs"}):
            raise ValueError("workload stats live_entities does not match realized preload")
        areas = [len(members) for members in queries.values() if members]
        if stats.get("query_area_cells_mean") is not None and abs(float(stats["query_area_cells_mean"]) - sum(areas) / len(areas)) > 1e-12:
            raise ValueError("workload stats query_area_cells_mean does not match realized query membership")
    if not isinstance(read_every, int) or isinstance(read_every, bool) or read_every <= 0:
        raise ValueError("read_every must be a positive integer")
    timed_prefixes = list(range(read_every, len(timed) + 1, read_every))
    if not timed_prefixes or timed_prefixes[-1] != len(timed):
        timed_prefixes.append(len(timed))
    if not timed:
        timed_prefixes = [0]
    latest_obs, latest_claim = oracle_latest_events(preload)
    return {
        "universe": universe,
        "queries": queries,
        "preload": preload,
        "timed": timed,
        "preload_final_output": final,
        "preload_final_output_sha256": sha256_bytes(canonical(final)),
        "preload_live_entity_count": len(latest_obs),
        "preload_final_active_entities": sum(1 for e in latest_obs.values() if e["op"] == "upsert"),
        "preload_final_claim_covered_cells": sum(1 for e in latest_claim.values() if e["covered"] == 1),
        "read_every": read_every,
        "scheduled_timed_prefixes": timed_prefixes,
        "workload_canonical_sha256": sha256_bytes(canonical(workload)),
        "preload_event_count": len(preload),
        "timed_event_count": len(timed),
    }


def _compare_output(expected, actual, *, context: str):
    if set(expected) != set(actual):
        raise AssertionError(f"{context}: query IDs differ: expected={sorted(expected)} actual={sorted(actual)}")
    for query_id in sorted(expected):
        left, right = expected[query_id], actual[query_id]
        if len(left) != 5 or len(right) != 5:
            raise AssertionError(f"{context}/{query_id}: output tuple must contain all five fields")
        if tuple(left[:4]) != tuple(right[:4]):
            raise AssertionError(f"{context}/{query_id}: integer semantic values differ: {left!r} != {right!r}")
        if left[4] is None or right[4] is None:
            if left[4] is not right[4]:
                raise AssertionError(f"{context}/{query_id}: NULL ratio mismatch")
        elif abs(float(left[4]) - float(right[4])) > 1e-12:
            raise AssertionError(f"{context}/{query_id}: ratio mismatch {left[4]!r} != {right[4]!r}")


def _make_adapter(method: str, profile: str, workload, db_path: Path):
    universe, queries = workload["universe"], workload["queries"]
    if profile in ("CD", "CH"):
        from common_durable_log_v3 import CommonDurableLogV3
        from method_adapters_v3 import METHODS_V3
        if method == "B2_feldera":
            raise RuntimeError("B2 exact runtime coverage requires a version-bound Feldera transport; offline oracle-only validation is not an integration receipt")
        log = CommonDurableLogV3(db_path, universe, queries)
        return METHODS_V3[method](log)
    raise RuntimeError(f"native persistence profile {profile} is not implemented for {method}")


def _apply_batches(client, events, *, batch_size: int, first_arrival_index: int, phase: str):
    records = []
    events_per_batch = batch_size
    for start in range(0, len(events), events_per_batch):
        batch = events[start:start + events_per_batch]
        record = client.call({"op":"batch_apply", "events":batch, "batch_id":f"{phase}-{start:08d}",
                               "first_arrival_index":first_arrival_index + start})
        if record["durable_count"] != len(batch) or record.get("admission_stopped_on_nonnew"):
            raise AssertionError(f"coverage fixture contains a rejected/replayed event at {phase}:{start}")
        records.append(record)
    return records


def validate_local_method(workload: dict[str, Any], *, method: str, profile: str,
                          batch_size: int, read_every: int, scratch_dir: Path,
                          input_file_sha256: str | None = None) -> dict[str, Any]:
    from method_service_v3 import MethodClient, MethodService
    from common_durable_log_v3 import CommonDurableLogV3
    from method_adapters_v3 import METHODS_V3

    if not isinstance(read_every, int) or isinstance(read_every, bool) or read_every <= 0:
        raise ValueError("read_every must be a positive integer")
    checked = validate_workload(workload, read_every=read_every)
    if method == "B2_feldera" or profile in ("ND", "NH"):
        raise RuntimeError("requested method/profile requires persistence/runtime integration not implemented by this local validator")
    if batch_size > read_every or read_every % batch_size:
        raise ValueError("batch_size must divide read_every and cannot exceed it")
    scratch_dir.mkdir(parents=True, exist_ok=False)
    client = None
    try:
        adapter = _make_adapter(method, profile, checked, scratch_dir / "state.sqlite")
        client = MethodClient(MethodService(adapter, method_name=method), http=profile == "CH")
        preload_batch_size = 256
        preload_records = _apply_batches(client, checked["preload"], batch_size=preload_batch_size,
                                         first_arrival_index=1, phase="preload")
        preload_actual = client.call({"op":"read"})["output"]
        _compare_output(checked["preload_final_output"], preload_actual, context=f"{method}/{profile}/preload-final")
        outputs = [{"phase": "preload-final", "arrival_index": 0,
                    "visible_prefix_seq": adapter.log.count(),
                    "expected_output_sha256": checked["preload_final_output_sha256"],
                    "output": preload_actual,
                    "output_sha256": sha256_bytes(canonical(preload_actual)),
                    "output_bytes": len(canonical(preload_actual))}]
        timed = checked["timed"]
        batch_records = []
        scheduled = set(checked["scheduled_timed_prefixes"])
        for offset in range(0, len(timed), batch_size):
            part = timed[offset:offset+batch_size]
            batch_records.extend(_apply_batches(client, part, batch_size=batch_size,
                                                first_arrival_index=len(checked["preload"]) + offset + 1,
                                                phase=f"timed-{offset:08d}"))
            end = offset + len(part)
            prefix = checked["preload"] + timed[:end]
            expected = oracle(checked["universe"], checked["queries"], prefix)
            actual = client.call({"op":"read"})["output"]
            _compare_output(expected, actual, context=f"{method}/{profile}/prefix={end}")
            encoded = canonical(actual)
            outputs.append({"phase": "timed" if end in scheduled else "coverage-only",
                            "arrival_index": end, "visible_prefix_seq": adapter.log.count(),
                            "expected_output_sha256": sha256_bytes(canonical(expected)),
                            "output": actual, "output_sha256": sha256_bytes(encoded),
                            "output_bytes": len(encoded)})
        coverage_requests = client.trace
        client.close()
        client = None
        log = CommonDurableLogV3(scratch_dir / "state.sqlite", checked["universe"], checked["queries"],
                                 expected_existing=True)
        adapter = METHODS_V3[method](log)
        client = MethodClient(MethodService(adapter, method_name=method), http=profile == "CH")
        recovery = client.call({"op":"recover_validate"})["output"]
        expected_final = oracle(checked["universe"], checked["queries"], checked["preload"] + timed)
        _compare_output(expected_final, recovery, context=f"{method}/{profile}/recovery-final")
        recovery_record = {"phase": "recovery-final", "arrival_index": len(timed),
                           "visible_prefix_seq": adapter.log.count(),
                           "expected_output_sha256": sha256_bytes(canonical(expected_final)),
                           "output": recovery,
                           "output_sha256": sha256_bytes(canonical(recovery)),
                           "output_bytes": len(canonical(recovery))}
        outputs.append(recovery_record)
        expected_arrivals = checked["scheduled_timed_prefixes"]
        actual_arrivals = [record["arrival_index"] for record in outputs if record["phase"] == "timed"]
        if actual_arrivals != expected_arrivals:
            raise AssertionError(f"scheduled timed prefix receipt mismatch: {actual_arrivals} != {expected_arrivals}")
        return {"status": "PASSED", "method": method, "profile": profile,
                "batch_size": batch_size, "read_every": read_every,
                "preload_live_entity_count": checked["preload_live_entity_count"],
                "preload_final_active_entities": checked["preload_final_active_entities"],
                "preload_final_claim_covered_cells": checked["preload_final_claim_covered_cells"],
                "preload_final_output_sha256": checked["preload_final_output_sha256"],
                "workload_canonical_sha256": checked["workload_canonical_sha256"],
                "input_file_sha256": input_file_sha256,
                "scheduled_timed_prefixes": checked["scheduled_timed_prefixes"],
                "preload_event_count": len(checked["preload"]),
                "timed_event_count": len(timed), "outputs": outputs,
                "requests": coverage_requests, "recovery_requests": client.trace,
                "batch_count": len(batch_records), "preload_batch_count": len(preload_records),
                "recovery_output_sha256": sha256_bytes(canonical(recovery)),
                "recovery_visible_prefix_seq": adapter.log.count(),
                "outputs_sha256": sha256_bytes(canonical(outputs)),
                "oracle_sha256": sha256_file(Path(__file__).resolve())}
    finally:
        if client is not None:
            client.close()


def verify_binding(binding: dict[str, Any], *, workload_path: Path, method: str,
                   profile: str, batch_size: int, read_every: int, runtime_binding: dict[str, Any] | None,
                   runtime_binding_path: Path):
    errors = []
    if binding.get("schema") != SCHEMA or binding.get("status") != "READY_FOR_COVERAGE_ONLY":
        errors.append("coverage binding schema/status must be explicit READY_FOR_COVERAGE_ONLY")
    if binding.get("timing_enabled") is not False:
        errors.append("coverage-only binding must explicitly keep timing disabled")
    if binding.get("oracle_sha256") != sha256_file(Path(__file__).resolve()):
        errors.append("independent oracle implementation hash mismatch")
    if binding.get("coverage_implementation_sha256") != sha256_file(Path(__file__).resolve()):
        errors.append("coverage validator hash mismatch")
    if binding.get("input_file_sha256") != sha256_file(workload_path):
        errors.append("workload file-byte hash mismatch")
    canonical_workload = json.loads(workload_path.read_text(encoding="utf-8"))
    if binding.get("workload_canonical_sha256") != sha256_bytes(canonical(canonical_workload)):
        errors.append("canonical workload-content hash mismatch")
    execution = binding.get("execution", {})
    if (execution.get("method"), execution.get("profile"), execution.get("batch_size"), execution.get("read_every")) != (method, profile, batch_size, read_every):
        errors.append("method/profile/batch/read schedule mismatch")
    if runtime_binding is None or runtime_binding.get("actual_environment_status") != "VERIFIED":
        errors.append("actual runtime binding is absent or not VERIFIED")
    else:
        if binding.get("runtime_binding_sha256") != sha256_bytes(canonical(runtime_binding)):
            errors.append("runtime binding hash mismatch")
        if binding.get("runtime_receipt_sha256") != sha256_file(runtime_binding_path):
            errors.append("runtime receipt file-byte hash mismatch")
    expected_impls = binding.get("implementation_sha256", {})
    if not expected_impls:
        errors.append("implementation hash map is empty")
    else:
        for relative, expected in expected_impls.items():
            path = (ROOT / relative).resolve()
            if not path.is_file() or sha256_file(path) != expected:
                errors.append(f"implementation hash mismatch: {relative}")
    if errors:
        raise ValueError("coverage binding rejected: " + "; ".join(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", type=Path, required=True)
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--batch-size", type=int, choices=(1, 16, 256), required=True)
    parser.add_argument("--read-every", type=int, required=True)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--runtime-binding", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        workload_path = args.workload.resolve()
        binding = json.loads(args.binding.read_text(encoding="utf-8"))
        runtime = json.loads(args.runtime_binding.read_text(encoding="utf-8"))
        verify_binding(binding, workload_path=workload_path, method=args.method, profile=args.profile,
                       batch_size=args.batch_size, read_every=args.read_every, runtime_binding=runtime,
                       runtime_binding_path=args.runtime_binding.resolve())
        workload = json.loads(workload_path.read_text(encoding="utf-8"))
        result = validate_local_method(workload, method=args.method, profile=args.profile,
                                       batch_size=args.batch_size, read_every=args.read_every,
                                       scratch_dir=args.scratch_dir,
                                       input_file_sha256=sha256_file(workload_path))
        result.update({"schema": SCHEMA, "binding_sha256": sha256_file(args.binding),
                       "coverage_implementation_sha256": sha256_file(Path(__file__).resolve()),
                       "input_file_sha256": sha256_file(workload_path),
                       "runtime_binding_sha256": sha256_bytes(canonical(runtime)),
                       "runtime_receipt_sha256": sha256_file(args.runtime_binding),
                       "implementation_sha256": binding["implementation_sha256"],
                       "scheduled_timed_prefixes": result["scheduled_timed_prefixes"],
                       "outputs_sha256": result["outputs_sha256"],
                       "coverage_status": "PASSED", "timing_enabled": False})
        args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.output.exists():
            raise FileExistsError(f"refusing to overwrite coverage receipt: {args.output}")
        args.output.write_bytes(canonical(result) + b"\n")
        print(json.dumps({"status": "PASSED", "receipt": str(args.output),
                          "input_file_sha256": result["input_file_sha256"],
                          "workload_canonical_sha256": result["workload_canonical_sha256"], "method": args.method,
                          "profile": args.profile, "prefixes": len(result["outputs"])}, indent=2))
    except BaseException as exc:
        print(json.dumps({"status": "BLOCKED", "benchmark_started": False,
                          "error": type(exc).__name__, "message": str(exc)}, indent=2))
        raise SystemExit(3)


if __name__ == "__main__":
    main()
