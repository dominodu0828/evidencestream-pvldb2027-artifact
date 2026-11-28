"""Expose single-event native paths through the V3 batch/visibility contract."""
from __future__ import annotations

import time

from engines import B0, B1, Candidate
from feldera_adapter import FelderaAdapter

NATIVE_METHODS = {cls.name: cls for cls in (B0, B1, Candidate)}
NATIVE_METHODS["B2_feldera"] = FelderaAdapter


class NativeMethodAdapterV3:
    def __init__(self, name, path, universe, queries, **options):
        self.name = name
        self._open = lambda: NATIVE_METHODS[name](path, universe, queries, **options)
        self.engine = self._open()
        self.is_b2 = name == "B2_feldera"
        self._prefix = self._read_count()
        self.log = self
        self.failed = False
        self.last_arrival = 0
        self.batch_trace = []

    def count(self):
        return self._prefix

    def _read_count(self):
        if self.is_b2:
            return self.engine.log_count()
        return self.engine.log.db.execute("SELECT count(*) FROM events").fetchone()[0]

    def apply_batch(self, events, *, batch_id, first_arrival_index):
        if self.failed:
            raise RuntimeError("native V3 adapter is fail-closed")
        if len(events) != 1 or not batch_id or first_arrival_index <= self.last_arrival:
            raise ValueError("native profile requires B=1 and monotonic arrival indices")
        event = events[0]
        try:
            try:
                result = self.engine.update(event)
            except (ValueError, TypeError, KeyError):
                if self.is_b2 or self.engine.log.failed or getattr(self.engine, "failed", False):
                    raise
                result = "rejected"
            status = "durable" if result is True else "replay" if result is False else result
            if status not in ("durable", "replay", "rejected"):
                raise RuntimeError(f"unexpected native decision {status!r}")
            visible = time.perf_counter_ns()
            self._prefix += int(status == "durable")
            prefix = self._prefix
            decision = {"status":status, "event_id":event.get("event_id") if isinstance(event, dict) else None,
                        "arrival_index":first_arrival_index}
            seqs = []
            if status == "durable":
                decision["seq"] = prefix
                seqs.append(prefix)
            record = {"batch_id":batch_id, "first_arrival_index":first_arrival_index,
                      "event_count":1, "processed_input_count":1, "decisions":[decision],
                      "durable_count":len(seqs), "seqs":seqs,
                      "admission_stopped_on_nonnew":not seqs, "visible_prefix_seq":prefix,
                      "derived_visible_monotonic_ns":visible}
            if self.is_b2 and self.engine.last_barrier is not None:
                record["native_barrier"] = self.engine.last_barrier
            self.batch_trace.append(record)
            self.last_arrival = first_arrival_index
            return record
        except BaseException:
            self.failed = True
            raise

    def read(self):
        if self.failed:
            raise RuntimeError("native V3 adapter is fail-closed")
        return self.engine.read()

    def recover(self):
        self.engine.close()
        self.engine = self._open()
        self._prefix = self._read_count()
        self.failed = False
        return self.read()

    def close(self):
        self.engine.close()
