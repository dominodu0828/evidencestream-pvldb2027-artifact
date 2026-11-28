"""Durable raw-log behavior and fail-closed uncertain-commit checks."""
from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]
from common_durable_log_v3 import CommonDurableLogV3

UNIVERSE = [(0, 0)]
QUERIES = {"q": [(0, 0)]}
EVENT = {"event_id":"e1","kind":"obs","entity_id":"x","version":1,
         "op":"upsert","cell":0,"bucket":0,"value":3}


class CommonDurableLogV3Tests(unittest.TestCase):
    def test_commit_replay_conflict_and_full_commit_count(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "db.sqlite"
            log = CommonDurableLogV3(path, UNIVERSE, QUERIES)
            first = log.append(EVENT, batch_id="b1", arrival_index=1)
            replay = log.append(EVENT, batch_id="b2", arrival_index=2)
            conflict = dict(EVENT, value=4)
            rejected = log.append(conflict, batch_id="b2", arrival_index=3)
            self.assertEqual(first["status"], "durable")
            self.assertEqual(replay["status"], "replay")
            self.assertEqual(rejected["reason"], "conflicting_event_id")
            self.assertEqual(log.count(), 1)
            self.assertEqual(log.commit_summary()["raw_log_commit_count"], 1)
            log.close()

    def test_uncertain_commit_inspection_does_not_invent_ack(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "db.sqlite"
            log = CommonDurableLogV3(path, UNIVERSE, QUERIES)
            def fail_commit():
                raise RuntimeError("injected commit uncertainty")
            log.set_before_commit_hook_for_testing(fail_commit)
            with self.assertRaises(Exception):
                log.append(EVENT, batch_id="b1", arrival_index=1)
            self.assertTrue(log.failed)
            log.close()
            reopened = CommonDurableLogV3(path, UNIVERSE, QUERIES, expected_existing=True)
            inspection = reopened.inspect_after_uncertain(EVENT)
            self.assertFalse(inspection["durable"])
            self.assertEqual(inspection["input_accept_ack"], "NOT_PROVEN")
            self.assertEqual(inspection["derived_visible"], "NOT_PROVEN")
            reopened.close()

    def test_key_version_conflict_rejected_without_commit(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "db.sqlite"
            log = CommonDurableLogV3(path, UNIVERSE, QUERIES)
            first = dict(EVENT)
            first["event_id"] = "one"
            second = dict(EVENT, event_id="two", value=9)
            self.assertEqual(log.append(first, batch_id="b", arrival_index=1)["status"], "durable")
            result = log.append(second, batch_id="b", arrival_index=2)
            self.assertEqual(result["status"], "rejected")
            self.assertEqual(result["reason"], "key_version_conflict")
            self.assertEqual(log.commit_summary()["raw_log_commit_count"], 1)
            self.assertEqual(log.count(), 1)
            log.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
