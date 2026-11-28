"""D1_EVENT_LOG_BATCH_VISIBLE_V3 common durable raw-event log.

This module is intentionally independent of the V1/V2 implementation.
Each newly accepted event commits exactly once to its own SQLite FULL transaction.
Acknowledgement and derived visibility traces are volatile, not persisted.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import threading
from pathlib import Path
from typing import Any, Iterable

from engines import config, validate

PROTOCOL = "D1_EVENT_LOG_BATCH_VISIBLE_V3"


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class AdmissionError(ValueError):
    pass


class CommitOutcomeUncertain(RuntimeError):
    """A commit raised; the caller must reopen and inspect durable rows."""


class CommonDurableLogV3:
    """One independent method log; one transaction/commit per newly accepted event."""

    def __init__(self, path: str | Path, universe, queries, *, expected_existing: bool = False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists()
        if existed and not expected_existing:
            raise FileExistsError(f"refusing to reuse existing V3 database: {self.path}")
        self.universe, self.queries = config(universe, queries)
        self.db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        self._before_commit_hook = None
        sync = self.db.execute("PRAGMA synchronous").fetchone()[0]
        mode = self.db.execute("PRAGMA journal_mode").fetchone()[0]
        if sync != 2 or str(mode).lower() != "wal":
            self.db.close()
            raise RuntimeError(f"V3 requires WAL + synchronous=FULL; got {mode}/{sync}")
        if not existed:
            self._create_schema()
        self.failed: str | None = None
        self.trace: list[dict[str, Any]] = []
        self.commit_count = 0
        self.commit_ns_total = 0
        self.commit_bytes = 0
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self._refresh_transaction_state()
        finally:
            self.db.execute("ROLLBACK")

    def _create_schema(self) -> None:
        # DDL/config setup commits are classified as setup, not per-event log commits.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            # sqlite3.executescript implicitly commits an open transaction; issue DDL first,
            # then insert the frozen configuration in one explicit transaction.
            self.db.executescript("""
                CREATE TABLE universe(cell INTEGER NOT NULL,bucket INTEGER NOT NULL,
                    PRIMARY KEY(cell,bucket));
                CREATE TABLE queries(query_id TEXT PRIMARY KEY);
                CREATE TABLE membership(query_id TEXT NOT NULL,cell INTEGER NOT NULL,bucket INTEGER NOT NULL,
                    PRIMARY KEY(query_id,cell,bucket));
                CREATE INDEX membership_reverse ON membership(cell,bucket,query_id);
                CREATE TABLE raw_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,entity_id TEXT NOT NULL,version INTEGER NOT NULL,op TEXT NOT NULL,
                    cell INTEGER NOT NULL,bucket INTEGER NOT NULL,value INTEGER,covered INTEGER,
                    payload TEXT NOT NULL,created_monotonic_ns INTEGER NOT NULL);
                CREATE UNIQUE INDEX obs_versions ON raw_events(entity_id,version) WHERE kind='obs';
                CREATE UNIQUE INDEX claim_versions ON raw_events(cell,bucket,version) WHERE kind='claim';
                CREATE TABLE obs_entities(entity_id TEXT PRIMARY KEY);
            """)
            self.db.execute("BEGIN IMMEDIATE")
            self.db.executemany("INSERT INTO universe VALUES (?,?)", sorted(self.universe))
            self.db.executemany("INSERT INTO queries VALUES (?)", [(q,) for q in sorted(self.queries)])
            self.db.executemany("INSERT INTO membership VALUES (?,?,?)",
                [(q, c, b) for q in sorted(self.queries) for c, b in sorted(self.queries[q])])
            self.db.execute("COMMIT")
        except BaseException:
            try:
                self.db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def _validate_existing_schema(self) -> None:
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"universe", "queries", "membership", "raw_events", "obs_entities"}
        for table, names in {"raw_events": {"obs_versions", "claim_versions"}}.items():
            unique = {r[1] for r in self.db.execute(f"PRAGMA index_list({table})") if r[2]}
            if not names <= unique:
                raise ValueError("existing V3 DB missing unique key/version indexes")
        if not required <= tables:
            raise ValueError(f"existing V3 DB missing tables: {sorted(required-tables)}")
        found_u = {tuple(r) for r in self.db.execute("SELECT cell,bucket FROM universe")}
        found_q = {q: set() for q, in self.db.execute("SELECT query_id FROM queries")}
        for q, c, b in self.db.execute("SELECT query_id,cell,bucket FROM membership"):
            found_q[q].add((c, b))
        if found_u != self.universe or found_q != self.queries:
            raise ValueError("existing V3 DB configuration differs from supplied configuration")

    def _refresh_transaction_state(self) -> None:
        self._validate_existing_schema()
        self.entity_count = self.db.execute("SELECT count(*) FROM obs_entities").fetchone()[0]
        self._data_version = self.db.execute("PRAGMA data_version").fetchone()[0]

    def ensure_usable(self) -> None:
        if self.failed:
            raise RuntimeError(self.failed)

    def set_before_commit_hook_for_testing(self, hook) -> None:
        """Install a deterministic test-only failure hook; never used by runners."""
        self._before_commit_hook = hook

    def append(self, event: dict[str, Any], *, batch_id: str, arrival_index: int) -> dict[str, Any]:
        with self._lock:
            return self._append_locked(event, batch_id=batch_id, arrival_index=arrival_index)

    def _append_locked(self, event: dict[str, Any], *, batch_id: str, arrival_index: int) -> dict[str, Any]:
        self.ensure_usable()
        if not batch_id or arrival_index < 1:
            raise ValueError("batch_id and positive arrival_index are required")
        started = time.perf_counter_ns()
        try:
            payload = validate(event, self.universe)
        except (ValueError, TypeError, KeyError) as exc:
            return {"status": "rejected", "reason": str(exc), "event_id": event.get("event_id") if isinstance(event, dict) else None}

        try:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("PRAGMA data_version").fetchone()[0] != self._data_version:
                self._refresh_transaction_state()
            old = self.db.execute("SELECT seq,payload FROM raw_events WHERE event_id=?", (event["event_id"],)).fetchone()
            if old:
                self.db.execute("ROLLBACK")
                if old["payload"] != payload:
                    return {"status": "rejected", "reason": "conflicting_event_id", "event_id": event["event_id"]}
                return {"status": "replay", "seq": int(old["seq"]), "event_id": event["event_id"]}
            new_entity = event["kind"] == "obs" and self.db.execute(
                "SELECT 1 FROM obs_entities WHERE entity_id=?", (event["entity_id"],)).fetchone() is None
            if new_entity and self.entity_count >= 10**6:
                self.db.execute("ROLLBACK")
                return {"status": "rejected", "reason": "entity_bound", "event_id": event["event_id"]}
            cursor = self.db.execute("""
                INSERT INTO raw_events(event_id,kind,entity_id,version,op,cell,bucket,value,covered,payload,created_monotonic_ns)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, tuple(event.get(k) for k in ("event_id", "kind", "entity_id", "version", "op", "cell", "bucket", "value", "covered"))
                 + (payload, time.perf_counter_ns()))
            if new_entity:
                self.db.execute("INSERT INTO obs_entities VALUES (?)", (event["entity_id"],))
            commit_started = time.perf_counter_ns()
            if self._before_commit_hook is not None:
                self._before_commit_hook()
            self.db.execute("COMMIT")
            commit_elapsed = time.perf_counter_ns() - commit_started
            seq = int(cursor.lastrowid)
            self.entity_count += int(new_entity)
            self.commit_count += 1
            self.commit_ns_total += commit_elapsed
            self.commit_bytes += len(payload.encode("utf-8"))
            record = {
                "status": "durable", "seq": seq, "event_id": event["event_id"],
                "batch_id": batch_id, "arrival_index": arrival_index,
                "admitted_monotonic_ns": time.perf_counter_ns(),
                "validation_and_log_elapsed_ns": time.perf_counter_ns() - started,
                "raw_log_commit_elapsed_ns": commit_elapsed,
                "payload_bytes": len(payload.encode("utf-8")),
            }
            self.trace.append(record)
            return record.copy()
        except sqlite3.IntegrityError as exc:
            try:
                self.db.execute("ROLLBACK")
            except sqlite3.Error:
                self.failed = "integrity outcome uncertain; reopen and inspect raw log"
                raise CommitOutcomeUncertain(self.failed) from exc
            text = str(exc)
            reason = "key_version_conflict" if "UNIQUE" in text or "unique" in text.lower() else "integrity_error"
            if reason == "integrity_error":
                self.failed = f"unexpected integrity failure after admission began: {exc!r}; reopen and inspect raw log"
                raise CommitOutcomeUncertain(self.failed) from exc
            return {"status": "rejected", "reason": reason, "event_id": event["event_id"]}
        except BaseException as exc:
            self.failed = f"commit outcome uncertain after {exc!r}; reopen and inspect raw log"
            raise CommitOutcomeUncertain(self.failed) from exc

    def history(self) -> list[dict[str, Any]]:
        self.ensure_usable()
        return [json.loads(r[0]) for r in self.db.execute("SELECT payload FROM raw_events ORDER BY seq")]

    def rows(self) -> list[dict[str, Any]]:
        self.ensure_usable()
        return [dict(r) for r in self.db.execute("SELECT * FROM raw_events ORDER BY seq")]

    def count(self) -> int:
        self.ensure_usable()
        return int(self.db.execute("SELECT count(*) FROM raw_events").fetchone()[0])

    def commit_summary(self) -> dict[str, int]:
        return {"raw_log_commit_count": self.commit_count, "raw_log_commit_ns_total": self.commit_ns_total,
                "raw_log_payload_bytes": self.commit_bytes}

    def inspect_after_uncertain(self, event: dict[str, Any]) -> dict[str, Any]:
        """Read durable outcome from a fresh connection after an uncertain COMMIT.

        This intentionally does not mutate in-memory ack/visibility traces. A
        present row is durable raw-log evidence only; generation replay and full
        oracle validation are still required before claiming derived visibility.
        """
        payload = validate(event, self.universe)
        db = sqlite3.connect(self.path, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            row = db.execute("SELECT seq,payload FROM raw_events WHERE event_id=?", (event["event_id"],)).fetchone()
            if row is None:
                return {"durable": False, "event_id": event["event_id"],
                        "raw_log_durable_ack": "ROW_ABSENT", "input_accept_ack": "NOT_PROVEN",
                        "derived_visible": "NOT_PROVEN"}
            if row["payload"] != payload:
                return {"durable": False, "event_id": event["event_id"],
                        "reason": "conflicting_event_id_in_durable_log",
                        "raw_log_durable_ack": "PAYLOAD_CONFLICT", "input_accept_ack": "NOT_PROVEN",
                        "derived_visible": "NOT_PROVEN"}
            return {"durable": True, "seq": int(row["seq"]), "event_id": event["event_id"],
                    "raw_log_durable_ack": "RECONSTRUCTED_FROM_COMMITTED_RAW_LOG",
                       "input_accept_ack": "REQUIRES_GENERATION_REPLAY_TOKEN",
                    "derived_visible": "REQUIRES_GENERATION_REPLAY_AND_OUTPUT_VALIDATION"}
        finally:
            db.close()

    def close(self) -> None:
        if self.db is not None:
            self.db.close()


def reconstruct_ack_trace(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reconstruct durable sequence only; never invent volatile accepted/visible timestamps."""
    result = []
    for row in rows:
        result.append({"seq": int(row["seq"]), "event_id": row["event_id"], "durable": True,
                       "raw_log_durable_ack": "RECONSTRUCTED_FROM_COMMITTED_RAW_LOG",
                       "input_accept_ack": "REQUIRES_GENERATION_REPLAY_TOKEN",
                       "derived_visible": "REQUIRES_GENERATION_REPLAY_AND_OUTPUT_VALIDATION"})
    return result
