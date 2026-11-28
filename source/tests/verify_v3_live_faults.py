"""Exercise uncertain B2 delivery against the configured real HTTP runtime."""
import argparse
import json
from pathlib import Path

from common_durable_log_v3 import canonical
from feldera_batch_adapter_v3 import BatchUncertain
from verify_boundary_workloads_v3 import oracle
from verify_v3_local_semantics import open_b2
from test_method_adapters_v3 import UNIVERSE, QUERIES, EVENTS


def run_case(root, runtime, fail_table):
    adapter = open_b2(root / "events.sqlite", UNIVERSE, QUERIES, runtime)
    transport = adapter.transport
    accepted = []
    submit = transport.submit_array
    old_generation = transport.deployment_id

    def drop_response(table, rows):
        token = submit(table, rows)
        accepted.append({"table":table, "token":token})
        if table == fail_table:
            raise ConnectionError("test dropped real ingress response after server acceptance")
        return token

    try:
        transport.submit_array = drop_response
        try:
            adapter.apply_batch(EVENTS, batch_id="mixed", first_arrival_index=1)
            raise AssertionError("lost response must fail closed")
        except BatchUncertain:
            pass
        try:
            adapter.read()
            raise AssertionError("uncertain generation is unreadable")
        except BatchUncertain:
            pass
        inspection = adapter.log.inspect_after_uncertain(EVENTS[-1])
        assert inspection["durable"]
        assert inspection["input_accept_ack"] == "REQUIRES_GENERATION_REPLAY_TOKEN"
        assert adapter.log.count() == len(EVENTS)
    finally:
        adapter.close()
        (root / "before-recovery.json").write_text(canonical(
            {"deployment":old_generation, "ingress":accepted, "http":transport.http_trace})+"\n")

    adapter = open_b2(root / "events.sqlite", UNIVERSE, QUERIES, runtime, existing=True)
    try:
        output = adapter.recover()
        assert adapter.transport.deployment_id != old_generation
        assert output == oracle(adapter.log.universe, adapter.log.queries, EVENTS)
        assert len(adapter.barrier_trace) == len(EVENTS)
        receipt = adapter.apply_batch([EVENTS[0]], batch_id="replay", first_arrival_index=1)
        assert receipt["decisions"][0]["status"] == "replay"
        assert not receipt["table_tokens"]
        return {"status":"PASS", "inspection":inspection, "new_generation":adapter.transport.deployment_id,
                "recovery_output":output, "replay_barriers":adapter.barrier_trace, "retry":receipt}
    finally:
        adapter.close()
        (root / "recovery-http.json").write_text(canonical(adapter.transport.http_trace)+"\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("runtime", type=Path)
    p.add_argument("root", type=Path)
    args = p.parse_args()
    runtime = json.loads(args.runtime.read_text())
    args.root.mkdir()
    for table in ("obs_events", "claim_events"):
        d = args.root / table
        d.mkdir()
        receipt = run_case(d, runtime, table)
        (d / "receipt.json").write_text(canonical(receipt)+"\n")
        print(table, "PASS", flush=True)


if __name__ == "__main__":
    main()
