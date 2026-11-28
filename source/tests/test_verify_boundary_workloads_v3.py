"""Unit tests for boundary-exact workload coverage and receipt binding."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments"), str(ROOT / "tests")]
from verify_boundary_workloads_v3 import (  # noqa: E402
    SCHEMA, canonical, oracle, validate_local_method, validate_workload, verify_binding,
)

U = [[0, 0], [1, 0]]
Q = {"q_all": U, "q0": [[0, 0]]}
PRELOAD = [
    {"event_id": "claim-0", "kind": "claim", "entity_id": "c0", "version": 1,
     "op": "set", "cell": 0, "bucket": 0, "covered": 1},
    {"event_id": "obs-0", "kind": "obs", "entity_id": "e0", "version": 1,
     "op": "upsert", "cell": 0, "bucket": 0, "value": 3},
    {"event_id": "claim-1", "kind": "claim", "entity_id": "c1", "version": 1,
     "op": "set", "cell": 1, "bucket": 0, "covered": 0},
]
TIMED = [
    {"event_id": f"t{i}", "kind": "obs", "entity_id": "e0", "version": i + 2,
     "op": "upsert", "cell": i % 2, "bucket": 0, "value": i + 4}
    for i in range(3)
]


class BoundaryCoverageTests(unittest.TestCase):
    def test_workload_checks_schema_and_semantic_key_version_uniqueness(self):
        workload = {"universe": U, "queries": Q, "preload_events": PRELOAD, "events": TIMED}
        checked = validate_workload(workload, read_every=2)
        self.assertEqual(checked["timed_event_count"], 3)
        self.assertEqual(checked["scheduled_timed_prefixes"], [2, 3])
        self.assertEqual(checked["read_every"], 2)
        checked_r1 = validate_workload(workload, read_every=1)
        self.assertEqual(checked_r1["scheduled_timed_prefixes"], [1, 2, 3])
        self.assertEqual(checked["preload_final_output"], oracle({tuple(k) for k in U},
                                                                    {q: {tuple(k) for k in cells} for q, cells in Q.items()},
                                                                    PRELOAD))
        self.assertEqual(checked["preload_final_output_sha256"],
                         hashlib.sha256(canonical(checked["preload_final_output"])).hexdigest())
        broken = json.loads(json.dumps(workload))
        broken["events"][1]["entity_id"] = "e0"
        broken["events"][1]["version"] = 2
        with self.assertRaisesRegex(ValueError, "duplicate observation semantic key/version"):
            validate_workload(broken, read_every=2)

    def test_local_coverage_receipt_contains_every_prefix_and_recovery_for_batch_schedules(self):
        workload = {"universe": U, "queries": Q, "preload_events": PRELOAD, "events": TIMED}
        for batch_size, read_every in ((1, 1), (1, 2), (1, 3)):
            with self.subTest(batch_size=batch_size, read_every=read_every), tempfile.TemporaryDirectory() as td:
                receipt = validate_local_method(workload, method="B0_full_sql", profile="CH",
                                                batch_size=batch_size, read_every=read_every,
                                                scratch_dir=Path(td) / "scratch")
                expected_prefixes = list(range(read_every, len(TIMED) + 1, read_every))
                if not expected_prefixes or expected_prefixes[-1] != len(TIMED):
                    expected_prefixes.append(len(TIMED))
                self.assertEqual([x["arrival_index"] for x in receipt["outputs"] if x["phase"] == "timed"],
                                 expected_prefixes)
                self.assertEqual(receipt["scheduled_timed_prefixes"], expected_prefixes)

    def test_local_coverage_receipt_contains_every_prefix_and_recovery(self):
        workload = {"universe": U, "queries": Q, "preload_events": PRELOAD, "events": TIMED}
        with tempfile.TemporaryDirectory() as td:
            receipt = validate_local_method(workload, method="B0_full_sql", profile="CH",
                                            batch_size=1, read_every=2,
                                            scratch_dir=Path(td) / "scratch",
                                            input_file_sha256="fixture-file-hash")
        self.assertEqual(receipt["status"], "PASSED")
        self.assertEqual(receipt["scheduled_timed_prefixes"], [2, 3])
        self.assertEqual([x["arrival_index"] for x in receipt["outputs"]], [0, 1, 2, 3, 3])
        self.assertEqual([x["phase"] for x in receipt["outputs"]],
                         ["preload-final", "coverage-only", "timed", "timed", "recovery-final"])
        self.assertTrue(all(len(x["output"]) == len(Q) for x in receipt["outputs"]))
        for record in receipt["outputs"]:
            self.assertEqual(record["output_sha256"],
                             hashlib.sha256(canonical(record["output"])).hexdigest())
        self.assertEqual(receipt["outputs_sha256"], hashlib.sha256(canonical(receipt["outputs"])).hexdigest())

    def test_binding_rejects_noninteger_oracle_output_change(self):
        expected = {"q": (1, 3, 1, 1, 1.0)}
        actual = {"q": (2, 3, 1, 1, 1.0)}
        from verify_boundary_workloads_v3 import _compare_output
        with self.assertRaisesRegex(AssertionError, "integer semantic values differ"):
            _compare_output(expected, actual, context="negative-control")

    def test_validator_rejects_unsupported_runtime_profiles_fail_closed(self):
        workload = {"universe": U, "queries": Q, "preload_events": PRELOAD, "events": TIMED}
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError, "not implemented"):
                validate_local_method(workload, method="B2_feldera", profile="CH",
                                      batch_size=1, read_every=2, scratch_dir=Path(td) / "b2")
            with self.assertRaisesRegex(RuntimeError, "not implemented"):
                validate_local_method(workload, method="B0_full_sql", profile="ND",
                                      batch_size=1, read_every=2, scratch_dir=Path(td) / "nd")
            self.assertFalse((Path(td) / "b2").exists())
            self.assertFalse((Path(td) / "nd").exists())

    def test_binding_rejects_schedule_and_workload_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "workload.json"
            path.write_bytes(canonical({"universe": U, "queries": Q,
                                        "preload_events": PRELOAD, "events": TIMED}))
            runtime = {"actual_environment_status": "VERIFIED", "runtime": "fixture"}
            runtime_path = Path(td) / "runtime.json"
            runtime_path.write_bytes(canonical(runtime))
            runtime_hash = hashlib.sha256(canonical(runtime)).hexdigest()
            binding = {
                "schema": SCHEMA,
                "status": "READY_FOR_COVERAGE_ONLY",
                "timing_enabled": False,
                "input_file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "workload_canonical_sha256": hashlib.sha256(canonical(json.loads(path.read_text(encoding="utf-8")))).hexdigest(),
                "execution": {"method": "B0_full_sql", "profile": "CH", "batch_size": 1, "read_every": 256},
                "runtime_binding_sha256": runtime_hash,
                "runtime_receipt_sha256": hashlib.sha256(runtime_path.read_bytes()).hexdigest(),
                "implementation_sha256": {"src/method_adapters_v3.py": "not-the-hash"},
            }
            binding["input_file_sha256"] = "not-the-file-hash"
            with self.assertRaisesRegex(ValueError, "workload file-byte hash mismatch"):
                verify_binding(binding, workload_path=path, method="B0_full_sql", profile="CH",
                               batch_size=1, read_every=256, runtime_binding=runtime,
                               runtime_binding_path=runtime_path)
            binding["input_file_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            binding["implementation_sha256"] = {"src/method_adapters_v3.py": "not-the-hash"}
            with self.assertRaisesRegex(ValueError, "implementation hash mismatch"):
                verify_binding(binding, workload_path=path, method="B0_full_sql", profile="CH",
                               batch_size=1, read_every=256, runtime_binding=runtime,
                               runtime_binding_path=runtime_path)
            with self.assertRaisesRegex(ValueError, "method/profile/batch/read schedule mismatch"):
                verify_binding(binding, workload_path=path, method="B0_full_sql", profile="CD",
                               batch_size=1, read_every=256, runtime_binding=runtime,
                               runtime_binding_path=runtime_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
