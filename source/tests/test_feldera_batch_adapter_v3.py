"""Contract tests for V3 multi-token batching using a deterministic fake transport.

These tests exercise orchestration only. They are not evidence for Feldera v0.388.0.
"""
from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]
from common_durable_log_v3 import CommonDurableLogV3
from feldera_batch_adapter_v3 import BatchUncertain, FelderaBatchAdapterV3

UNIVERSE = [(0, 0), (1, 0)]
QUERIES = {"q_all": UNIVERSE}


def obs(event_id, entity_id, cell, version=1, value=1):
    return {"event_id":event_id,"kind":"obs","entity_id":entity_id,"version":version,
            "op":"upsert","cell":cell,"bucket":0,"value":value}


def claim(event_id, cell, version=1, covered=1):
    return {"event_id":event_id,"kind":"claim","entity_id":f"cell-{cell}-0","version":version,
            "op":"set","cell":cell,"bucket":0,"covered":covered}


class FakeTransport:
    def __init__(self, *, missing_token_table=None, pending_forever=False,
                 fail_completion_token=None, change_deployment_after_submit=False,
                 duplicate_claim_version=False):
        self.pipeline = "pipe-v3"
        self.deployment = "deploy-1"
        self.missing_token_table = missing_token_table
        self.pending_forever = pending_forever
        self.fail_completion_token = fail_completion_token
        self.change_deployment_after_submit = change_deployment_after_submit
        self.duplicate_claim_version = duplicate_claim_version
        self.tokens = {}
        self.submissions = []
        self.completion_calls = []
        self.outputs = {"q_all": (0, 0, 0, 2, 0.0)}
        self.rows = []
        self.after_first_table = None
        self.read_count = 0

    def deployment_identity(self):
        return self.pipeline, self.deployment

    def submit_array(self, table, rows):
        self.submissions.append((table, list(rows)))
        if table == self.missing_token_table:
            return ""
        if self.duplicate_claim_version and table == "claim_events":
            token = next(iter(self.tokens))
        else:
            token = f"t{len(self.tokens)+1}"
        self.tokens[token] = {"status":"inprogress", "step":len(self.tokens)+1, "polls":0}
        self.rows.extend(rows)
        if self.after_first_table is None:
            self.after_first_table = table
        if self.change_deployment_after_submit:
            self.deployment = "deploy-2"
        return token

    def completion(self, token, deadline):
        self.completion_calls.append(token)
        if token == self.fail_completion_token:
            return {"status":"failed"}
        item = self.tokens[token]
        item["polls"] += 1
        if self.pending_forever or item["polls"] == 1:
            return {"status":"inprogress"}
        item["status"] = "complete"
        return {"status":"complete", "step":item["step"]}

    def read_complete_output(self):
        self.read_count += 1
        return self.outputs

    def reset_generation(self):
        self.pipeline = "pipe-v3"
        self.deployment = "deploy-recovered"
        self.tokens = {}
        return self.pipeline, self.deployment

    def replay_event(self, table, row):
        self.submissions.append((table, [row]))
        token = f"r{len(self.tokens)+1}"
        self.tokens[token] = {"status":"inprogress", "step":len(self.tokens)+1, "polls":1}
        return token


class FelderaBatchAdapterV3Tests(unittest.TestCase):
    def make_adapter(self, path, transport):
        log = CommonDurableLogV3(path, UNIVERSE, QUERIES)
        return FelderaBatchAdapterV3(log, transport, poll_seconds=0.0001, timeout_seconds=0.05)

    def test_mixed_batch_submits_two_arrays_and_waits_for_both_tokens(self):
        with tempfile.TemporaryDirectory() as td:
            transport = FakeTransport()
            adapter = self.make_adapter(Path(td) / "raw.sqlite", transport)
            try:
                # No claim preload is needed: first-time version-1 claim is valid.
                record = adapter.apply_batch([obs("o1", "e1", 0), claim("c1", 1, version=1, covered=1)],
                                             batch_id="mix", first_arrival_index=1)
                self.assertEqual(record["table_tokens"], {"obs_events":["t1"],"claim_events":["t2"]})
                self.assertEqual(len(record["completions"]), 2)
                self.assertEqual(set(transport.completion_calls), {"t1", "t2"})
                self.assertEqual(transport.read_count, 0)
                self.assertNotIn("output", record)
                adapter.read()
                self.assertEqual(transport.read_count, 1)
                self.assertEqual(adapter.log.commit_summary()["raw_log_commit_count"], 2)
                # One token completes while the other is still pending: adapter
                # must not read output or claim visibility until both are complete.
                self.assertEqual(record["visible_prefix_seq"], 2)
            finally:
                adapter.close()

    def test_missing_token_after_partial_ingress_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            transport = FakeTransport(missing_token_table="claim_events")
            adapter = self.make_adapter(Path(td) / "raw.sqlite", transport)
            try:
                with self.assertRaises(BatchUncertain):
                    adapter.apply_batch([obs("o1", "e1", 0), claim("c1", 1, version=1, covered=1)],
                                        batch_id="partial", first_arrival_index=1)
                self.assertTrue(adapter.failed)
                self.assertEqual(transport.read_count, 0)
                with self.assertRaises(RuntimeError):
                    adapter.read()
                self.assertEqual(adapter.log.count(), 2)
                self.assertEqual([table for table, _ in transport.submissions], ["obs_events", "claim_events"])
            finally:
                adapter.close()

    def test_completion_failure_stops_later_reads_and_batches(self):
        with tempfile.TemporaryDirectory() as td:
            transport = FakeTransport(fail_completion_token="t1")
            adapter = self.make_adapter(Path(td) / "raw.sqlite", transport)
            try:
                with self.assertRaises(BatchUncertain):
                    adapter.apply_batch([obs("o1", "e1", 0)], batch_id="fail", first_arrival_index=1)
                with self.assertRaises(RuntimeError):
                    adapter.apply_batch([obs("o2", "e2", 1, version=1)], batch_id="later", first_arrival_index=2)
            finally:
                adapter.close()

    def test_pending_token_times_out_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            transport = FakeTransport(pending_forever=True)
            adapter = self.make_adapter(Path(td) / "raw.sqlite", transport)
            try:
                with self.assertRaises(BatchUncertain):
                    adapter.apply_batch([obs("o1", "e1", 0)], batch_id="pending", first_arrival_index=1)
                self.assertTrue(adapter.failed)
            finally:
                adapter.close()

    def test_deployment_change_after_submit_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            transport = FakeTransport(change_deployment_after_submit=True)
            adapter = self.make_adapter(Path(td) / "raw.sqlite", transport)
            try:
                with self.assertRaises(BatchUncertain):
                    adapter.apply_batch([obs("o1", "e1", 0)], batch_id="deploy", first_arrival_index=1)
                self.assertTrue(adapter.failed)
            finally:
                adapter.close()

    def test_recovery_replays_durable_rows_into_new_generation(self):
        with tempfile.TemporaryDirectory() as td:
            transport = FakeTransport(fail_completion_token="t1")
            adapter = self.make_adapter(Path(td) / "raw.sqlite", transport)
            try:
                # One accepted durable prefix row is submitted before the invalid
                # second event; recovery must reset then replay that durable row.
                adapter.log.append(claim("preclaim", 1, covered=0), batch_id="pre", arrival_index=1)
                with self.assertRaises(BatchUncertain):
                    adapter.apply_batch([obs("o1", "e1", 0), claim("c1", 1, version=2, covered=1)],
                                        batch_id="partial", first_arrival_index=2)
                self.assertEqual(adapter.log.count(), 1)
                transport.fail_completion_token = None
                output = adapter.recover()
                self.assertEqual(set(output), {"q_all"})
                self.assertFalse(adapter.failed)
                self.assertEqual(adapter.generation, 2)
                # The invalid second claim must be rejected before any row in
                # this test's malformed batch is submitted; recovery still sends
                # the pre-existing durable log row exactly once.
                self.assertEqual(sum(len(rows) for _, rows in transport.submissions), 1)
                self.assertEqual([len(rows) for _, rows in transport.submissions], [1])
            finally:
                adapter.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
