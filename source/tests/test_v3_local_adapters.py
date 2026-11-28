"""Self-contained invocation of the local V3 adapter fixture."""
from __future__ import annotations
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments"), str(ROOT / "tests")]

import test_method_adapters_v3


class LocalV3AdapterTests(unittest.TestCase):
    def test_three_methods_batch_and_recovery(self):
        result = test_method_adapters_v3.run()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["events"], 10)
        self.assertEqual(result["raw_commits_per_method"], 10)
        self.assertEqual(result["methods"], ["B0_full_sql", "B1_indexed_partition", "C_delta"])

    def test_arrival_order_is_monotonic(self):
        import tempfile
        from pathlib import Path
        from common_durable_log_v3 import CommonDurableLogV3
        from method_adapters_v3 import B0V3
        universe = [(0, 0)]
        queries = {"q": [(0, 0)]}
        event = {"event_id":"one","kind":"obs","entity_id":"e","version":1,
                 "op":"upsert","cell":0,"bucket":0,"value":1}
        with tempfile.TemporaryDirectory() as td:
            adapter = B0V3(CommonDurableLogV3(Path(td) / "db.sqlite", universe, queries))
            adapter.apply_batch([event], batch_id="b1", first_arrival_index=1)
            with self.assertRaises(ValueError):
                adapter.apply_batch([dict(event, event_id="two", version=2)], batch_id="b2", first_arrival_index=1)
            self.assertEqual(adapter.log.count(), 1)
            adapter.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
