"""Direct/HTTP canonical response equivalence checks for the V3 service."""
from __future__ import annotations
import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]
from common_durable_log_v3 import CommonDurableLogV3
from method_adapters_v3 import B0V3
from method_service_v3 import MethodHTTPServer, MethodService, canonical, direct_dispatch


class MethodServiceV3Tests(unittest.TestCase):
    def test_direct_and_http_dispatch_have_same_response_contract(self):
        universe = [(0, 0)]
        queries = {"q": [(0, 0)]}
        event = {"event_id":"e1","kind":"obs","entity_id":"x","version":1,
                 "op":"upsert","cell":0,"bucket":0,"value":2}
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            def service(name):
                return MethodService(B0V3(CommonDurableLogV3(Path(td) / f"{name}.sqlite", universe, queries)),
                                     method_name="B0_full_sql")
            direct = service("direct")
            request = {"op":"batch_apply","batch_id":"b1","first_arrival_index":1,"events":[event]}
            direct_result, _ = direct_dispatch(direct, request)
            http_service = service("http")
            server = MethodHTTPServer(("127.0.0.1", 0), http_service)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                payload = canonical(request)
                req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/v3/dispatch",
                                             data=payload, headers={"Content-Type":"application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=5) as response:
                        http_body = response.read()
                except urllib.error.HTTPError as exc:
                    self.fail(f"HTTP dispatch failed: {exc.code} {exc.read().decode('utf-8')}")
                actual = json.loads(http_body)
                self.assertEqual(http_body, canonical(actual))
                for reply in (actual, direct_result):
                    observed = reply["result"]
                    self.assertNotIn("output", observed)
                    decision = observed["decisions"][0]
                    self.assertGreaterEqual(observed.pop("derived_visible_monotonic_ns"),
                                            decision.pop("admitted_monotonic_ns"))
                    decision.pop("validation_and_log_elapsed_ns")
                    decision.pop("raw_log_commit_elapsed_ns")
                self.assertEqual(actual, direct_result)
                self.assertEqual(server.http_trace[0]["response_sha256"],
                                 __import__("hashlib").sha256(http_body).hexdigest())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                direct.close()
                http_service.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
