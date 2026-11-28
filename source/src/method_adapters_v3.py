"""V3 raw SQL, indexed partition and incremental query adapters."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import time
from typing import Any
from itertools import islice

from engines import out
from common_durable_log_v3 import CommonDurableLogV3

ZERO = (0, 0, 0)
TRUTH = (Path(__file__).with_name("truth_v1.sql").read_text(encoding="utf-8")
         .replace("FROM events WHERE", "FROM raw_events WHERE"))


class MethodAdapterV3:
    name = "abstract"

    def __init__(self, log: CommonDurableLogV3, *, recovery_batch_size=1):
        if type(recovery_batch_size) is not int or recovery_batch_size < 1:
            raise ValueError('positive recovery batch size required')
        self.recovery_batch_size = recovery_batch_size
        self.log = log
        self.universe = log.universe
        self.queries = log.queries
        self.failed = False
        self.batch_trace: list[dict[str, Any]] = []
        self._last_arrival_index = 0
        self._visible_seq = log.db.execute("SELECT COALESCE(MAX(seq),0) FROM raw_events").fetchone()[0]

    def _assert(self):
        if self.failed:
            raise RuntimeError("method adapter fail-closed; rebuild derived state from raw log")
        self.log.ensure_usable()

    def apply_batch(self, events: list[dict[str, Any]], *, batch_id: str, first_arrival_index: int) -> dict[str, Any]:
        self._assert()
        if not events:
            raise ValueError("empty batch")
        if not isinstance(batch_id, str) or not batch_id or type(first_arrival_index) is not int or first_arrival_index < 1:
            raise ValueError("batch_id and positive integer first_arrival_index are required")
        if first_arrival_index <= self._last_arrival_index:
            raise ValueError("arrival indices must advance monotonically across batches")
        admitted = []
        rejected = []
        decisions = []
        try:
            for offset, event in enumerate(events):
                receipt = self.log.append(event, batch_id=batch_id, arrival_index=first_arrival_index + offset)
                decisions.append(receipt)
                if receipt["status"] == "durable":
                    admitted.append((receipt, event))
                elif receipt["status"] in ("rejected", "replay"):
                    rejected.append(receipt)
                    break
        except BaseException:
            self.failed = True
            raise
        try:
            self._after_batch(admitted)
        except BaseException:
            self.failed = True
            raise
        if admitted:
            self._visible_seq = admitted[-1][0]["seq"]
        record = {"batch_id": batch_id, "first_arrival_index": first_arrival_index,
                  "event_count": len(events), "processed_input_count": len(decisions),
                  "durable_count": len(admitted), "decisions": decisions,
                  "seqs": [receipt["seq"] for receipt, _ in admitted],
                  "admission_stopped_on_nonnew": bool(rejected),
                  "rejected_or_replayed": rejected, "visible_prefix_seq": self._visible_seq,
                  "derived_visible_monotonic_ns": time.perf_counter_ns()}
        self.batch_trace.append(record)
        self._last_arrival_index = first_arrival_index + len(decisions) - 1
        return record

    def _after_batch(self, admitted):
        pass

    def recover(self):
        self._assert()
        return self.read()

    def _history_batches(self):
        history = iter(self.log.history())
        while batch := list(islice(history, self.recovery_batch_size)):
            yield batch

    def close(self):
        self.log.close()


class B0V3(MethodAdapterV3):
    name = "B0_full_sql"

    def read(self):
        self._assert()
        return {r[0]: tuple(r[1:]) for r in self.log.db.execute(TRUTH)}


class B1V3(MethodAdapterV3):
    name = "B1_indexed_partition"

    def __init__(self, log, *, recovery_batch_size=1):
        super().__init__(log, recovery_batch_size=recovery_batch_size)
        self.temp_derived_trace = []
        self.log.db.executescript("""
        CREATE TEMP TABLE latest_obs(entity_id TEXT PRIMARY KEY,version INTEGER,op TEXT,cell INTEGER,bucket INTEGER,value INTEGER);
        CREATE INDEX temp.active_cell ON latest_obs(cell,bucket,op);
        CREATE TEMP TABLE latest_claim(cell INTEGER,bucket INTEGER,version INTEGER,covered INTEGER,PRIMARY KEY(cell,bucket));
        CREATE TEMP TABLE cell_state(cell INTEGER,bucket INTEGER,n INTEGER,s INTEGER,covered INTEGER,PRIMARY KEY(cell,bucket));
        CREATE TEMP TABLE result(query_id TEXT PRIMARY KEY,n INTEGER,s INTEGER,covered INTEGER,expected INTEGER);
        INSERT INTO cell_state SELECT cell,bucket,0,0,0 FROM universe;
        INSERT INTO result SELECT q.query_id,0,0,0,COUNT(m.cell) FROM queries q LEFT JOIN membership m USING(query_id) GROUP BY q.query_id;
                """)
        for batch in self._history_batches():
            self._apply(batch, phase="recovery" if self._visible_seq else "setup")

    def _after_batch(self, admitted):
        self._apply((e for _, e in admitted), phase="batch")

    def _apply(self, events, *, phase):
        db = self.log.db
        touched = set()
        started = time.perf_counter_ns()
        db.execute("BEGIN")
        try:
            for e in events:
                key = (e["cell"], e["bucket"])
                if e["kind"] == "obs":
                    old = db.execute("SELECT version,op,cell,bucket FROM latest_obs WHERE entity_id=?",
                                     (e["entity_id"],)).fetchone()
                    if old and old[0] >= e["version"]:
                        continue
                    if old and old[1] == "upsert":
                        touched.add((old[2], old[3]))
                    if e["op"] == "upsert":
                        touched.add(key)
                    db.execute("INSERT OR REPLACE INTO latest_obs VALUES (?,?,?,?,?,?)",
                               tuple(e[k] for k in ("entity_id","version","op","cell","bucket","value")))
                else:
                    row = db.execute("""INSERT INTO latest_claim VALUES (?,?,?,?)
                        ON CONFLICT(cell,bucket) DO UPDATE SET version=excluded.version,covered=excluded.covered
                        WHERE excluded.version > latest_claim.version""", (*key,e["version"],e["covered"]))
                    if row.rowcount:
                        touched.add(key)
            affected = set()
            for key in sorted(touched):
                n, s = db.execute("""SELECT COUNT(o.entity_id),COALESCE(SUM(o.value),0)
                    FROM latest_obs o JOIN latest_claim c USING(cell,bucket)
                    WHERE o.cell=? AND o.bucket=? AND o.op='upsert' AND c.covered=1""", key).fetchone()
                changed = db.execute("""UPDATE cell_state SET n=?,s=?,covered=?
                    WHERE cell=? AND bucket=? AND (n<>? OR s<>? OR covered<>?)""",
                    (n,s,int(n > 0),*key,n,s,int(n > 0)))
                if changed.rowcount:
                    affected.update(q for q, in db.execute(
                        "SELECT query_id FROM membership WHERE cell=? AND bucket=?", key))
            for q in sorted(affected):
                n,s,c = db.execute("""SELECT COALESCE(SUM(c.n),0),COALESCE(SUM(c.s),0),COALESCE(SUM(c.covered),0)
                    FROM membership m JOIN cell_state c USING(cell,bucket) WHERE m.query_id=?""", (q,)).fetchone()
                db.execute("UPDATE result SET n=?,s=?,covered=? WHERE query_id=?", (n,s,c,q))
            commit_started = time.perf_counter_ns()
            db.execute("COMMIT")
            ended = time.perf_counter_ns()
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        self.last_batch_recomputed_queries = len(affected)
        self.temp_derived_trace.append({"phase":phase, "commit_class":"temp_derived",
                                        "cells":len(touched), "queries":len(affected),
                                        "elapsed_ns":ended-started, "commit_ns":ended-commit_started})

    def read(self):
        self._assert()
        return {q:out(n,s,c,d) for q,n,s,c,d in self.log.db.execute(
            "SELECT * FROM result ORDER BY query_id")}


class CDeltaV3(MethodAdapterV3):
    name = "C_delta"

    def __init__(self, log, *, recovery_batch_size=1):
        super().__init__(log, recovery_batch_size=recovery_batch_size)
        self._latest_obs = {}
        self._claims = {}
        self._raw = {}
        self._reverse = defaultdict(list)
        self._results = {}
        for q, members in sorted(self.queries.items()):
            self._results[q] = out(0,0,0,len(members))
            for key in members:
                self._reverse[key].append(q)
        for batch in self._history_batches():
            self._apply(batch)

    def _gated(self, key):
        n,s = self._raw.get(key, (0,0))
        claim = self._claims.get(key)
        return (n,s,1) if n and claim and claim["covered"] else ZERO

    def _after_batch(self, admitted):
        self._apply(e for _, e in admitted)

    def _apply(self, events):
        before = {}

        def adjust(event, sign):
            key = (event["cell"], event["bucket"])
            if key not in before:
                before[key] = self._gated(key)
            n,s = self._raw.get(key, (0,0))
            if n + sign:
                self._raw[key] = n + sign, s + sign * event["value"]
            else:
                self._raw.pop(key)

        for e in events:
            if e["kind"] == "obs":
                entity = e["entity_id"]
                old = self._latest_obs.get(entity)
                if old and old["version"] >= e["version"]:
                    continue
                if old and old["op"] == "upsert":
                    adjust(old, -1)
                self._latest_obs[entity] = e.copy()
                if e["op"] == "upsert":
                    adjust(e, 1)
            else:
                key = (e["cell"], e["bucket"])
                old = self._claims.get(key)
                if old and old["version"] >= e["version"]:
                    continue
                if key not in before:
                    before[key] = self._gated(key)
                self._claims[key] = e.copy()
        changes = defaultdict(lambda: [0,0,0])
        propagated = 0
        for key, prior in before.items():
            after = self._gated(key)
            if after == prior:
                continue
            propagated += 1
            for q in self._reverse.get(key, ()):
                dn,ds,dc = changes[q]
                changes[q] = [dn+after[0]-prior[0], ds+after[1]-prior[1], dc+after[2]-prior[2]]
        for q, (dn,ds,dc) in changes.items():
            n,s,c,d,_ = self._results[q]
            self._results[q] = out(n+dn,s+ds,c+dc,d)
        self.last_batch_propagated_cells = propagated
        self.last_batch_affected_queries = len(changes)

    def read(self):
        self._assert()
        return self._results.copy()


METHODS_V3 = {c.name: c for c in (B0V3, B1V3, CDeltaV3)}
