"""Check live B2 mixed no-op/version ordering and non-atomic rejection semantics."""
import argparse
import json
import time
import urllib.error
from pathlib import Path

from feldera_batch_adapter_v3 import BatchUncertain
from test_method_adapters_v3 import EVENTS, QUERIES, UNIVERSE
from verify_boundary_workloads_v3 import oracle
from verify_v3_local_semantics import open_b2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    args.root.mkdir()
    adapter = open_b2(args.root/"events.sqlite", UNIVERSE, QUERIES,
                      json.loads(args.runtime.read_bytes()))
    proof = {}
    t = adapter.transport
    try:
        events = [*reversed(EVENTS)]
        rejected = {**events[0], "covered":1-events[0]["covered"]}
        unwanted = {**events[0], "event_id":"unused", "version":999}
        submit = t.submit_array
        completion_observations = []
        def observe_first_state(table, rows):
            token = submit(table, rows)
            first_state = t.completion(token, time.monotonic()+5)
            completion_observations.append({"table":table,"token":token,"first_state":first_state})
            return token
        t.submit_array = observe_first_state
        record = adapter.apply_batch([*events,rejected,unwanted],batch_id="mixed",
                                     first_arrival_index=1)
        assert record["processed_input_count"] == len(events)+1
        assert record["durable_count"] == len(events)
        assert record["decisions"][-1]["status"] == "rejected"
        assert len(record["completions"]) == 2
        for decision in record["decisions"][:-1]:
            assert decision["admitted_monotonic_ns"] <= decision["input_accept_monotonic_ns"]
        for completed in record["completions"]:
            accepted = record["ingress_acceptances"][completed["table"]]
            assert completed["token"] == accepted["token"]
            assert accepted["input_accept_monotonic_ns"] <= completed["complete_monotonic_ns"] <= record["derived_visible_monotonic_ns"]
        expected = oracle(adapter.log.universe, adapter.log.queries, events)
        assert adapter.read() == expected
        t.submit_array = submit
        proof["first_completion_observations"] = completion_observations
        proof["inprogress_observed"] = any(x["first_state"]["status"]=="inprogress"
                                           for x in completion_observations)
        proof["prefix"] = record
        old_obs = next(e for e in events if e["event_id"] == "o0v4")
        stale = dict(old_obs, event_id="stale", version=0)
        # Use a new semantic key/version lower than its current maximum.
        stale["version"] = 1
        newer = dict(old_obs, event_id="newest", entity_id="new-entity", version=3)
        stale["entity_id"] = newer["entity_id"]
        adapter.apply_batch([newer],batch_id="newer",first_arrival_index=len(events)+2)
        no_op = adapter.apply_batch([stale],batch_id="stale",first_arrival_index=len(events)+3)
        assert no_op["durable_count"] == 1 and len(no_op["completions"]) == 1
        expected = oracle(adapter.log.universe, adapter.log.queries,[*events,newer,stale])
        assert adapter.read() == expected
        proof["no_op"] = no_op
        old_token = no_op["completions"][0]["token"]
        replay = t.replay_event
        count = 0
        def interrupt(table, row):
            nonlocal count
            token = replay(table,row)
            count += 1
            if count==2:
                raise ConnectionError("interrupted after real replay ingress")
            return token
        t.replay_event = interrupt
        try:
            adapter.recover()
            raise AssertionError("interrupted generation unexpectedly succeeded")
        except BatchUncertain:
            pass
        t.replay_event = replay
        try:
            response = t.completion(old_token,time.monotonic()+5)
        except urllib.error.HTTPError as exc:
            proof["stale_token"] = {"http_status":exc.code}
        else:
            raise AssertionError(f"old token was accepted on a different generation: {response}")
        assert adapter.recover() == expected
        proof["recovery"] = expected
        missing_event = dict(newer, event_id="lost-token", version=4)
        def missing_token(table, rows):
            token = submit(table, rows)
            proof["withheld_real_token"] = token
            return None
        t.submit_array = missing_token
        try:
            adapter.apply_batch([missing_event], batch_id="missing-token", first_arrival_index=len(events)+4)
            raise AssertionError("missing ingress token accepted")
        except BatchUncertain:
            assert "withheld_real_token" in proof
        t.submit_array = submit
        events = [*events,newer,stale,missing_event]
        expected = oracle(adapter.log.universe,adapter.log.queries,events)
        assert adapter.recover() == expected

        # Force one real input into a paused pipeline, then immediately query its
        # actual completion endpoint. A completed response cannot prove pending.
        pending = dict(newer,event_id="paused-input",version=5)
        def paused_submit(table, rows):
            # Pause only after the adapter has verified a running generation.
            # A pre-paused pipeline is correctly rejected before ingress and
            # therefore cannot demonstrate an accepted-but-pending token.
            pause_status, _ = t._request("/pause",method="POST")
            proof["pause_http_status"] = pause_status
            paused = t._wait_state('deployment_status','Paused')
            proof['paused_deployment_id'] = paused['deployment_id']
            assert paused['deployment_id'] == t.deployment_id
            status, raw = t._request(f"/ingress/{table}?format=json&array=true&force=true",
                                     [{"insert":row} for row in rows])
            assert status == 200
            token = json.loads(raw)["token"]
            proof["paused_token"] = token
            checked = t.completion(token,time.monotonic()+5)
            proof["paused_completion"] = checked
            if checked["status"] == "inprogress":
                raise ConnectionError("interrupted after observed live inprogress token")
            return token

        t.submit_array = paused_submit
        try:
            adapter.apply_batch([pending],batch_id="pending",first_arrival_index=len(events)+2)
        except BatchUncertain as exc:
            proof["pending_exception"] = str(exc)
        finally:
            t.submit_array = submit
        observed = proof.get("paused_completion",{}).get("status") == "inprogress"
        if not observed:
            proof["status"] = "PENDING_NOT_OBSERVED"
            raise AssertionError("live pending requirement was not observed")
        expected = oracle(adapter.log.universe,adapter.log.queries,[*events,pending])
        assert adapter.recover() == expected
        proof["pending_recovery"] = expected
        proof["status"] = "PASS"
    finally:
        adapter.close()
        proof["http_trace"] = t.http_trace
        proof["barriers"] = adapter.barrier_trace
        (args.root/"receipt.json").write_text(json.dumps(proof,indent=2)+"\n")


if __name__=="__main__":
    main()
