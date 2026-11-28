"""Local V3 method-adapter fixtures; no network, cloud, or benchmark runner."""
from __future__ import annotations
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]

from common_durable_log_v3 import CommonDurableLogV3
from method_adapters_v3 import B0V3, B1V3, CDeltaV3

UNIVERSE = [(0, 0), (0, 1), (1, 0), (1, 1)]
QUERIES = {"q_all": UNIVERSE, "q_left": [(0, 0), (0, 1)], "q_empty": []}
EVENTS = [
    {"event_id":"c0","kind":"claim","entity_id":"cell00","version":1,"op":"set","cell":0,"bucket":0,"covered":1},
    {"event_id":"c1","kind":"claim","entity_id":"cell01","version":1,"op":"set","cell":0,"bucket":1,"covered":1},
    {"event_id":"c2","kind":"claim","entity_id":"cell10","version":1,"op":"set","cell":1,"bucket":0,"covered":0},
    {"event_id":"o0","kind":"obs","entity_id":"e0","version":1,"op":"upsert","cell":0,"bucket":0,"value":10},
    {"event_id":"o1","kind":"obs","entity_id":"e1","version":1,"op":"upsert","cell":0,"bucket":1,"value":-4},
    {"event_id":"o0v2","kind":"obs","entity_id":"e0","version":2,"op":"upsert","cell":1,"bucket":0,"value":7},
    {"event_id":"o0v3","kind":"obs","entity_id":"e0","version":3,"op":"retract","cell":1,"bucket":0,"value":0},
    {"event_id":"o0v4","kind":"obs","entity_id":"e0","version":4,"op":"upsert","cell":0,"bucket":0,"value":10},
    {"event_id":"c0v2","kind":"claim","entity_id":"cell00","version":2,"op":"set","cell":0,"bucket":0,"covered":0},
    {"event_id":"c0v3","kind":"claim","entity_id":"cell00","version":3,"op":"set","cell":0,"bucket":0,"covered":1},
]


def _new(method, db):
    return method(CommonDurableLogV3(db, UNIVERSE, QUERIES))


def run():
    outputs = {}
    with tempfile.TemporaryDirectory(prefix="evidencestream-v3-fixture-") as td:
        for method in (B0V3, B1V3, CDeltaV3):
            adapter = _new(method, Path(td) / f"{method.name}.sqlite")
            batch_sizes = [3, 4, 3]
            cursor = 0
            method_outputs = []
            for batch_no, size in enumerate(batch_sizes):
                rec = adapter.apply_batch(EVENTS[cursor:cursor+size], batch_id=f"b{batch_no}",
                                          first_arrival_index=cursor+1)
                assert "output" not in rec
                method_outputs.append(adapter.read())
                cursor += size
            method_outputs.append(adapter.recover())
            assert adapter.log.commit_count == len(EVENTS), (method.name, adapter.log.commit_count)
            assert adapter.log.count() == len(EVENTS)
            adapter.close()
            outputs[method.name] = method_outputs
    reference = outputs["B0_full_sql"]
    for name, actual in outputs.items():
        assert actual == reference, (name, actual, reference)
    return {"status":"PASS", "methods":list(outputs), "events":len(EVENTS),
            "batches":[3,4,3], "reads_including_recovery":4,
            "raw_commits_per_method":len(EVENTS), "output_hash":hashlib.sha256(
                json.dumps(reference[-1],sort_keys=True,separators=(",",":")).encode()).hexdigest()}


class MethodAdapterV3Tests(unittest.TestCase):
    def test_three_method_batch_outputs_and_recovery_match(self):
        result = run()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["events"], 10)
        self.assertEqual(result["batches"], [3, 4, 3])
        self.assertEqual(result["raw_commits_per_method"], 10)

    def test_arrival_index_must_advance_across_batches(self):
        with tempfile.TemporaryDirectory() as td:
            adapter = _new(B0V3, Path(td) / "db.sqlite")
            adapter.apply_batch([EVENTS[0]], batch_id="b1", first_arrival_index=1)
            with self.assertRaises(ValueError):
                adapter.apply_batch([EVENTS[1]], batch_id="b2", first_arrival_index=1)
            self.assertEqual(adapter.log.count(), 1)
            adapter.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
