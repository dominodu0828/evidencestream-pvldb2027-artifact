"""Fail-closed V3 batch coordinator for Feldera ingress/completion tokens.

This module deliberately separates orchestration from transport. Production use
requires a version-bound transport against the pinned Feldera runtime and must
not be inferred from the local fake-transport contract tests.
"""
from __future__ import annotations

import json
import time
from typing import Any, Protocol

from engines import validate


class FelderaBatchTransport(Protocol):
    def deployment_identity(self) -> tuple[str, str]: ...
    def submit_array(self, table: str, rows: list[dict[str, Any]]) -> str: ...
    def completion(self, token: str, deadline: float) -> dict[str, Any] | None: ...
    def read_complete_output(self) -> dict[str, Any]: ...
    def reset_generation(self) -> tuple[str, str]: ...
    def replay_event(self, table: str, row: dict[str, Any]) -> str: ...


class BatchUncertain(RuntimeError):
    """Batch outcome is uncertain; no later batch or read is allowed."""


class FelderaBatchAdapterV3:
    """Submit an admitted ordered batch and await every per-table token.

    `durable_log` must implement the CommonDurableLogV3 interface. This class
    never changes or batches durable commits: each newly admitted input is
    appended individually before any engine ingress call.
    """

    def __init__(self, durable_log, transport: FelderaBatchTransport, *,
                 poll_seconds: float = 0.01, timeout_seconds: float = 60.0, recovery_batch_size=1):
        if type(recovery_batch_size) is not int or recovery_batch_size < 1:
            raise ValueError('positive recovery batch size required')
        self.recovery_batch_size = recovery_batch_size
        if not 0 < poll_seconds <= 1:
            raise ValueError("poll_seconds must be in (0, 1]")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.log = durable_log
        self.transport = transport
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds
        self.pipeline_id, self.deployment_id = transport.deployment_identity()
        if not self.pipeline_id or not self.deployment_id:
            raise ValueError("transport must report pipeline and deployment identity")
        self.generation = 1
        self.failed = False
        self.batch_trace: list[dict[str, Any]] = []
        self.barrier_trace: list[dict[str, Any]] = []
        self._last_arrival_index = 0
        self._last_accepted_seq = self.log.count()

    def _ensure_usable(self):
        if self.failed:
            raise BatchUncertain("B2 V3 adapter fail-closed; recover a fresh generation")
        self.log.ensure_usable()

    def _check_deployment(self):
        identity = self.transport.deployment_identity()
        if identity != (self.pipeline_id, self.deployment_id):
            raise BatchUncertain(f"deployment changed: expected {(self.pipeline_id, self.deployment_id)!r}, got {identity!r}")

    def _await_token(self, token: str, *, deadline: float) -> dict[str, Any]:
        if not isinstance(token, str) or not token:
            raise BatchUncertain("ingress response omitted a completion token")
        started = time.perf_counter_ns()
        polls = sleeps = sleep_ns = 0
        while True:
            polls += 1
            result = self.transport.completion(token, deadline)
            if result is None or result.get("status") == "inprogress":
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"completion token timed out: {token}")
                before = time.perf_counter_ns()
                time.sleep(self.poll_seconds)
                sleep_ns += time.perf_counter_ns() - before
                sleeps += 1
                continue
            if result.get("status") != "complete":
                raise BatchUncertain(f"completion token failed: {token}: {result!r}")
            if type(result.get("step")) is not int:
                raise BatchUncertain(f"completion token lacks integer step: {token}")
            receipt = {"token": token, "step": result["step"], "polls": polls,
                       "sleeps": sleeps, "sleep_ns": sleep_ns,
                       "wait_ns": time.perf_counter_ns() - started,
                       "complete_monotonic_ns": time.perf_counter_ns(),
                       "deployment_id": self.deployment_id, "generation": self.generation}
            self.barrier_trace.append(receipt)
            return receipt

    @staticmethod
    def _split_by_table(events: list[tuple[dict[str, Any], dict[str, Any]]]):
        grouped: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {"obs_events": [], "claim_events": []}
        for receipt, event in events:
            table = "obs_events" if event["kind"] == "obs" else "claim_events"
            row = {key: value for key, value in event.items() if key != "kind"}
            row["seq"] = receipt["seq"]
            grouped[table].append((receipt, row))
        return grouped

    def apply_batch(self, events: list[dict[str, Any]], *, batch_id: str,
                    first_arrival_index: int) -> dict[str, Any]:
        self._ensure_usable()
        if not events:
            raise ValueError("empty batch")
        if not isinstance(batch_id, str) or not batch_id:
            raise ValueError("batch_id is required")
        if type(first_arrival_index) is not int or first_arrival_index < 1:
            raise ValueError("first_arrival_index must be a positive integer")
        if first_arrival_index <= self._last_arrival_index:
            raise ValueError("arrival indices must increase across batches")
        before_count = self.log.count()
        if before_count != self._last_accepted_seq:
            raise BatchUncertain("raw log contains an unaccounted durable suffix; recover before submitting")
        admitted: list[tuple[dict[str, Any], dict[str, Any]]] = []
        decisions = []
        try:
            # D1 per-event admission is strictly serial and independently durable.
            rejected_or_replayed = False
            for offset, event in enumerate(events):
                decision = self.log.append(event, batch_id=batch_id,
                                           arrival_index=first_arrival_index + offset)
                decisions.append(decision)
                if decision["status"] == "durable":
                    admitted.append((decision, event))
                elif decision["status"] in ("rejected", "replay"):
                    # The protocol defines ordered, non-atomic admission: preserve
                    # already durable rows, stop at the first non-new event, and
                    # submit the accepted prefix rather than discarding it.
                    rejected_or_replayed = True
                    break
            # Timed workloads must be entirely new and accepted. For negative
            # contract calls, a non-new event truncates the ordered batch here;
            # any previously accepted prefix is still submitted and made visible.
            if not admitted:
                self._check_deployment()
                record = {"batch_id":batch_id,"generation":self.generation,
                          "pipeline_id":self.pipeline_id,"deployment_id":self.deployment_id,
                          "first_arrival_index":first_arrival_index,"event_count":len(events),
                          "processed_input_count":len(decisions),"admission_stopped_on_nonnew":rejected_or_replayed,
                          "arrival_index_end":first_arrival_index + len(decisions) - 1,
                          "durable_count":0,"seqs":[],"decisions":decisions,
                          "table_tokens":{},"completions":[],
                          "visible_prefix_seq":self._last_accepted_seq,"derived_visible_monotonic_ns":time.perf_counter_ns()}
                self.batch_trace.append(record)
                processed_end = first_arrival_index + len(decisions) - 1
                self._last_arrival_index = processed_end
                return record
            self._check_deployment()
            new_sequences = [int(receipt["seq"]) for receipt, _ in admitted]
            expected_sequences = list(range(self._last_accepted_seq + 1,
                                            self._last_accepted_seq + len(admitted) + 1))
            if new_sequences != expected_sequences:
                raise BatchUncertain(f"durable raw-log sequences are not a contiguous admitted prefix: {new_sequences!r}")
            grouped = self._split_by_table(admitted)
            token_groups: dict[str, list[str]] = {}
            ingress_acceptances = {}
            # Submit one array per non-empty input table. A later submit failure
            # after an earlier table was accepted is uncertain and fail-closed.
            for table in ("obs_events", "claim_events"):
                rows = [row for _, row in grouped[table]]
                if rows:
                    token = self.transport.submit_array(table, rows)
                    if not isinstance(token, str) or not token:
                        raise BatchUncertain(f"{table} ingress response omitted token")
                    token_groups[table] = [token]
                    accepted_ns = time.perf_counter_ns()
                    ingress_acceptances[table] = {"token": token, "input_accept_monotonic_ns": accepted_ns,
                                                   "seqs": [receipt["seq"] for receipt, _ in grouped[table]]}
                    for receipt, _ in grouped[table]:
                        receipt["input_accept_monotonic_ns"] = accepted_ns
            self._check_deployment()
            deadline = time.monotonic() + self.timeout_seconds
            completions = []
            # Await all actual tokens independently. Never use one table's token
            # as a proxy for another table's completion.
            for table in ("obs_events", "claim_events"):
                for token in token_groups.get(table, []):
                    completions.append({"table": table, **self._await_token(token, deadline=deadline)})
            self._check_deployment()
            visible_prefix = self._last_accepted_seq + len(admitted)
            record = {
                "batch_id": batch_id,
                "generation": self.generation,
                "pipeline_id": self.pipeline_id,
                "deployment_id": self.deployment_id,
                "first_arrival_index": first_arrival_index,
                "event_count": len(events),
                "processed_input_count": len(decisions),
                "admission_stopped_on_nonnew": rejected_or_replayed,
                "arrival_index_end": first_arrival_index + len(decisions) - 1,
                "durable_count": len(admitted),
                "seqs": [int(receipt["seq"]) for receipt, _ in admitted],
                "decisions": decisions,
                "table_tokens": token_groups,
                "ingress_acceptances": ingress_acceptances,
                "completions": completions,
                "visible_prefix_seq": visible_prefix,
                "derived_visible_monotonic_ns": time.perf_counter_ns(),
            }
            self.batch_trace.append(record)
            processed_end = first_arrival_index + len(decisions) - 1
            self._last_arrival_index = processed_end
            self._last_accepted_seq += len(admitted)
            return record
        except BaseException as exc:
            self.failed = True
            raise BatchUncertain(f"batch {batch_id} uncertain after durable prefix {self.log.count()} (started at {before_count}): {exc!r}") from exc

    def read(self):
        self._ensure_usable()
        try:
            self._check_deployment()
            output = self.transport.read_complete_output()
            if not isinstance(output, dict) or set(output) != set(self.log.queries):
                raise BatchUncertain("B2 output is incomplete or has unexpected query IDs")
            self._check_deployment()
            return output
        except BaseException:
            self.failed = True
            raise

    def recover(self) -> dict[str, Any]:
        """Abandon the uncertain deployment, replay durable log, verify keys.

        Full semantic equality with an independent SQL oracle is intentionally
        delegated to the separate V3 coverage/recovery validator.
        """
        self.failed = True
        try:
            self.pipeline_id, self.deployment_id = self.transport.reset_generation()
            if not self.pipeline_id or not self.deployment_id:
                raise BatchUncertain("fresh generation identity missing")
            self.generation += 1
            recovered_rows = self.log.rows()
            recovered_sequences = [int(row["seq"]) for row in recovered_rows]
            if recovered_sequences != list(range(1, len(recovered_rows) + 1)):
                raise BatchUncertain("durable raw-log sequence is not contiguous during replay")
            for start in range(0, len(recovered_rows), self.recovery_batch_size):
                tables = {}
                for row in recovered_rows[start:start+self.recovery_batch_size]:
                    event = json.loads(row['payload'])
                    table = 'obs_events' if event['kind'] == 'obs' else 'claim_events'
                    payload = {key:value for key,value in event.items() if key != 'kind'}
                    payload['seq'] = int(row['seq'])
                    tables.setdefault(table, []).append(payload)
                self._check_deployment()
                tokens = [self.transport.replay_event(table, rows[0]) if self.recovery_batch_size == 1
                          else self.transport.submit_array(table, rows) for table,rows in tables.items()]
                deadline = time.monotonic() + self.timeout_seconds
                for token in tokens:
                    self._await_token(token, deadline=deadline)
                self._check_deployment()
            self._last_accepted_seq = len(recovered_rows)
            self._check_deployment()
            output = self.transport.read_complete_output()
            if not isinstance(output, dict) or set(output) != set(self.log.queries):
                raise BatchUncertain("recovery output is incomplete")
            # Recovery only clears local fail state after complete output retrieval;
            # an independent oracle comparison is still mandatory before serving.
            self.failed = False
            return output
        except BaseException as exc:
            self.failed = True
            raise BatchUncertain(f"generation replay failed closed: {exc!r}") from exc

    def close(self):
        try:
            close_transport = getattr(self.transport, "close", None)
            if close_transport is not None:
                close_transport()
        finally:
            self.log.close()
