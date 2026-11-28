"""Pinned Feldera HTTP transport for a dedicated, precompiled pipeline."""
from __future__ import annotations

import fcntl
import hashlib
import time
import urllib.parse
import urllib.request

from feldera_adapter import FelderaAdapter


class FelderaHTTPTransportV3:
    # Reuse the pinned manager API and complete query decoder from the native
    # adapter while keeping admission and all acknowledgement state in V3.
    _pipeline = FelderaAdapter._pipeline
    _wait_state = FelderaAdapter._wait_state
    _action = FelderaAdapter._action
    _stop = FelderaAdapter._stop
    read_complete_output = FelderaAdapter.read

    def __init__(self, log, *, base_url, pipeline, pipeline_id, lease_dir,
                 poll_seconds=0.01, timeout_seconds=60):
        if not pipeline or not pipeline_id:
            raise ValueError("dedicated pipeline name and pinned pipeline ID required")
        if not 0 < poll_seconds <= 1 or timeout_seconds <= 0:
            raise ValueError("invalid completion poll interval or timeout")
        self.universe, self.queries = log.universe, log.queries
        self.base_url = base_url.rstrip("/")
        self.endpoint = "/v0/pipelines/" + urllib.parse.quote(pipeline, safe="")
        self.pipeline_id = pipeline_id
        self.timeout = timeout_seconds
        self.poll_seconds = poll_seconds
        self.failed = False
        self.http_trace = []
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        key = hashlib.sha256((self.base_url + self.endpoint).encode()).hexdigest()
        self.lease = (lease_dir / (key + ".lock")).open("a")
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.reset_generation()
        except BaseException:
            self.lease.close()
            raise

    def _request(self, suffix="", payload=None, *, method=None, deadline=None):
        started = time.perf_counter_ns()
        record = {"path": suffix.split("?", 1)[0], "method": method or ("POST" if payload is not None else "GET")}
        try:
            status, body = FelderaAdapter._request(self, suffix, payload, method=method, deadline=deadline)
            record.update(status=status, response_bytes=len(body.encode()))
            return status, body
        except BaseException as exc:
            record.update(error=type(exc).__name__, status=getattr(exc, "code", None))
            raise
        finally:
            record["elapsed_ns"] = time.perf_counter_ns() - started
            self.http_trace.append(record)

    def deployment_identity(self):
        state = self._pipeline()
        if state["deployment_status"] != "Running" or not state.get("deployment_id"):
            raise RuntimeError("Feldera pipeline has no running deployment")
        return state["id"], state["deployment_id"]

    def _check_deployment(self):
        if self.deployment_identity() != (self.pipeline_id, self.deployment_id):
            raise RuntimeError("Feldera deployment identity changed")

    def _ensure_usable(self):
        if self.failed:
            raise RuntimeError("Feldera transport is fail-closed")

    def submit_array(self, table, rows):
        return FelderaAdapter._submit(self, table, rows)

    def completion(self, token, deadline):
        step = FelderaAdapter._completion(self, token, deadline)
        return {"status": "inprogress"} if step is None else {"status": "complete", "step": step}

    def replay_event(self, table, row):
        return self.submit_array(table, [row])

    def reset_generation(self):
        previous = self._pipeline().get("deployment_id")
        self._stop()
        if self._pipeline()["storage_status"] != "Cleared":
            self._action("/clear")
            self._wait_state("storage_status", "Cleared")
        self._action("/start?initial=running")
        active = self._wait_state("deployment_status", "Running")
        self.deployment_id = active["deployment_id"]
        if not self.deployment_id or self.deployment_id == previous:
            raise RuntimeError("Feldera did not start a fresh deployment")
        for table, rows in (
            ("universe", [{"cell": c, "bucket": b} for c, b in sorted(self.universe)]),
            ("queries", [{"query_id": q} for q in sorted(self.queries)]),
            ("membership", [{"query_id": q, "cell": c, "bucket": b}
                            for q, keys in sorted(self.queries.items()) for c, b in sorted(keys)]),
        ):
            if not rows:
                continue
            token = self.submit_array(table, rows)
            deadline = time.monotonic() + self.timeout
            while self.completion(token, deadline)["status"] == "inprogress":
                time.sleep(min(self.poll_seconds, max(0, deadline - time.monotonic())))
        self._check_deployment()
        self.failed = False
        return self.pipeline_id, self.deployment_id

    def close(self):
        try:
            self._stop()
        finally:
            self.lease.close()
