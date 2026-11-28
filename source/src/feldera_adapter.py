"""EvidenceStream admission and completion-token client for Feldera v0.388.0."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from engines import config, validate


PLATFORM = "0.388.0+7f8e9ee121c4dcb718f857a501d26170faea4f2e"
OUTPUTS = ("observation_count", "observed_sum", "covered_cells", "expected_cells", "coverage_ratio")
EVENT_COLUMNS = "seq,event_id,kind,entity_id,version,op,cell,bucket,value,covered,payload"
EVENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS accepted_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL, entity_id TEXT NOT NULL, version INTEGER NOT NULL,
    op TEXT NOT NULL, cell INTEGER NOT NULL, bucket INTEGER NOT NULL,
    value INTEGER, covered INTEGER, payload TEXT NOT NULL, durable_log_ack_ns INTEGER
)
"""
SQL = Path(__file__).with_name("feldera_program.sql").read_bytes().decode()


class FelderaAdapter:
    """Own one dedicated pipeline while open and rebuild only its derived state."""

    def __init__(self, path, universe, queries, *, base_url=None, pipeline=None, request_timeout=60):
        self.universe, self.queries = config(universe, queries)
        self.base_url = (base_url or os.environ.get("FELDERA_BASE_URL", "http://127.0.0.1:18080")).rstrip("/")
        name = pipeline or os.environ.get("FELDERA_PIPELINE")
        if not name:
            raise ValueError("configure a dedicated FELDERA_PIPELINE to own and reset")
        self.path = Path(path)
        self.endpoint = "/v0/pipelines/" + urllib.parse.quote(name, safe="")
        self.timeout = request_timeout
        self.poll_seconds = float(os.environ.get("FELDERA_COMPLETION_POLL_SECONDS", "0.01"))
        if not 0 < self.poll_seconds <= 1:
            raise ValueError("completion poll interval must be between 0 and 1 second")
        self.last_barrier = None
        self.barrier_totals = dict(queries=0, sleeps=0, sleep_ns=0, wait_ns=0)
        self.failed = False
        self.started = False
        self.pipeline_id = None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        key = hashlib.sha256((self.base_url + self.endpoint).encode()).hexdigest()
        lock_root = Path(os.environ["FELDERA_LOCK_DIR"])
        self.lease = (lock_root / (key + ".lock")).open("a")
        self.db = None
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(self.path, timeout=request_timeout, check_same_thread=False)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA foreign_keys=ON")
            self._initialize_log()
            self._rebuild()
        except BaseException:
            self._release()
            raise

    def _initialize_log(self):
        configuration = json.dumps([sorted(self.universe), {q: sorted(v) for q, v in self.queries.items()}],
                                   sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        fingerprint = hashlib.sha256(configuration.encode()).hexdigest()
        self.db.execute("BEGIN IMMEDIATE")
        with self.db:
            columns = {r["name"] for r in self.db.execute("PRAGMA table_info(accepted_events)")}
            if columns and "durable_log_ack_ns" not in columns:
                legacy_queries = {row[0]: set() for row in self.db.execute("SELECT query_id FROM queries")}
                for q, c, b in self.db.execute("SELECT query_id,cell,bucket FROM membership"):
                    legacy_queries[q].add((c, b))
                legacy_universe = {tuple(row) for row in self.db.execute("SELECT cell,bucket FROM universe")}
                if (legacy_universe, legacy_queries) != (self.universe, self.queries):
                    raise ValueError("legacy log configuration differs from supplied configuration")
                self.db.execute("ALTER TABLE accepted_events RENAME TO legacy_events")
                self.db.execute(EVENT_SCHEMA)
                self.db.execute(f"INSERT INTO accepted_events({EVENT_COLUMNS}) SELECT {EVENT_COLUMNS} FROM legacy_events")
                self.db.execute("DROP TABLE legacy_events")
            else:
                self.db.execute(EVENT_SCHEMA)
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS obs_versions ON accepted_events"
                            "(entity_id,version) WHERE kind='obs'")
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS claim_versions ON accepted_events"
                            "(cell,bucket,version) WHERE kind='claim'")
            self.db.execute("CREATE TABLE IF NOT EXISTS obs_entities(entity_id TEXT PRIMARY KEY)")
            self.db.execute("INSERT OR IGNORE INTO obs_entities SELECT DISTINCT entity_id "
                            "FROM accepted_events WHERE kind='obs'")
            self.db.execute("CREATE TABLE IF NOT EXISTS configuration(id INTEGER PRIMARY KEY CHECK(id=1),"
                            " fingerprint TEXT NOT NULL, json TEXT NOT NULL)")
            self.db.execute("INSERT OR IGNORE INTO configuration VALUES(1,?,?)", (fingerprint, configuration))
            row = self.db.execute("SELECT fingerprint,json FROM configuration WHERE id=1").fetchone()
            if tuple(row) != (fingerprint, configuration):
                raise ValueError("log configuration differs from supplied configuration")
            self.db.execute("CREATE TABLE IF NOT EXISTS generations("
                            "generation INTEGER PRIMARY KEY, pipeline_id TEXT NOT NULL, deployment_id TEXT NOT NULL)")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS deliveries(
                    seq INTEGER NOT NULL REFERENCES accepted_events(seq),
                    generation INTEGER NOT NULL REFERENCES generations(generation),
                    state TEXT NOT NULL CHECK(state IN ('logged_pending','engine_accepted','derived_visible')),
                    input_accept_ack_ns INTEGER, token TEXT, derived_visible_ack_ns INTEGER, step INTEGER,
                    PRIMARY KEY(seq,generation)
                )
            """)
        self.entity_count = self.db.execute("SELECT COUNT(*) FROM obs_entities").fetchone()[0]
        if self.entity_count > 10**6:
            raise ValueError("existing log exceeds the observation entity bound")

    def _request(self, suffix="", payload=None, *, method=None, deadline=None):
        remaining = self.timeout if deadline is None else deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Feldera request deadline passed for {suffix}")
        data = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        request = urllib.request.Request(self.base_url+self.endpoint+suffix, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        with self.opener.open(request, timeout=min(self.timeout, remaining)) as response:
            return response.status, response.read().decode()

    def _pipeline(self, deadline=None):
        status, raw = self._request(deadline=deadline)
        state = json.loads(raw)
        if (status != 200 or state["platform_version"] != PLATFORM or state["program_code"] != SQL
                or state["program_status"] != "Success"
                or (self.pipeline_id is not None and state["id"] != self.pipeline_id)):
            raise RuntimeError("dedicated pipeline does not match the compiled v0.388.0 project SQL")
        return state

    def _wait_state(self, column, target):
        deadline = time.monotonic()+self.timeout
        while True:
            state = self._pipeline(deadline)
            if state[column] == target:
                return state
            if target == "Running" and state.get("deployment_error"):
                raise RuntimeError(state["deployment_error"])
            time.sleep(.05)

    def _action(self, suffix):
        status, raw = self._request(suffix, method="POST")
        if status != 202:
            raise RuntimeError(f"unexpected lifecycle response {status}: {raw}")

    def _stop(self):
        if self._pipeline()["deployment_status"] != "Stopped":
            self._action("/stop?force=true")
            self._wait_state("deployment_status", "Stopped")

    def _rebuild(self):
        previous = self._pipeline()
        self.pipeline_id = previous["id"]
        if previous["deployment_status"] == "Running":
            self._reconcile(previous["deployment_id"])
        self._stop()
        if self._pipeline()["storage_status"] != "Cleared":
            self._action("/clear")
            self._wait_state("storage_status", "Cleared")
        self._action("/start?initial=running")
        self.started = True
        active = self._wait_state("deployment_status", "Running")
        self.deployment_id = active["deployment_id"]
        if not self.deployment_id:
            raise RuntimeError("running pipeline did not report its deployment identity")
        with self.db:
            cursor = self.db.execute("INSERT INTO generations(pipeline_id,deployment_id) VALUES (?,?)",
                                     (self.pipeline_id, self.deployment_id))
            self.generation = cursor.lastrowid

        self._load("universe", [{"cell": c, "bucket": b} for c, b in sorted(self.universe)])
        self._load("queries", [{"query_id": q} for q in sorted(self.queries)])
        self._load("membership", [{"query_id": q, "cell": c, "bucket": b}
                                  for q in sorted(self.queries) for c, b in sorted(self.queries[q])])
        for row in self.db.execute("SELECT seq,payload FROM accepted_events ORDER BY seq"):
            with self.db:
                self._stage_delivery(row["seq"])
            self._deliver(row["seq"], json.loads(row["payload"]))

    def _reconcile(self, deployment_id):
        rows = self.db.execute(
            "SELECT d.seq,d.generation,d.token FROM deliveries d JOIN generations g USING(generation) "
            "WHERE d.state='engine_accepted' AND g.pipeline_id=? AND g.deployment_id=?",
            (self.pipeline_id, deployment_id))
        for row in rows:
            try:
                step = self._completion(row["token"], time.monotonic()+min(self.timeout, 2))
            except (TimeoutError, urllib.error.URLError):
                continue
            if step is not None:
                self._visible(row["seq"], row["generation"], step)

    def _submit(self, table, rows):
        status, raw = self._request(f"/ingress/{table}?format=json&array=true",
                                    [{"insert": row} for row in rows])
        token = json.loads(raw).get("token")
        if status != 200 or not isinstance(token, str) or not token:
            raise RuntimeError(f"missing input receipt for {table}")
        return token

    def _completion(self, token, deadline):
        suffix = "/completion_status?" + urllib.parse.urlencode({"token": token})
        status, raw = self._request(suffix, deadline=deadline)
        result = json.loads(raw)
        if status == 200 and result.get("status") == "complete" and type(result.get("step")) is int:
            return result["step"]
        if status not in (200, 202) or result.get("status") != "inprogress":
            raise RuntimeError(f"unexpected completion response {status}: {raw}")
        return None

    def _wait_token(self, token):
        deadline = time.monotonic()+self.timeout
        started = time.perf_counter_ns()
        queries = sleeps = slept = 0
        while True:
            queries += 1
            step = self._completion(token, deadline)
            if step is not None:
                self.last_barrier = dict(queries=queries,sleeps=sleeps,sleep_ns=slept,
                                         wait_ns=time.perf_counter_ns()-started)
                for metric, value in self.last_barrier.items():
                    self.barrier_totals[metric] += value
                return step
            before_sleep = time.perf_counter_ns()
            time.sleep(self.poll_seconds)
            slept += time.perf_counter_ns()-before_sleep
            sleeps += 1

    def _load(self, table, rows):
        if rows:
            self._wait_token(self._submit(table, rows))

    def _visible(self, seq, generation, step):
        with self.db:
            self.db.execute("UPDATE deliveries SET state='derived_visible',step=?,derived_visible_ack_ns=? "
                            "WHERE seq=? AND generation=? AND state='engine_accepted'",
                            (step, time.time_ns(), seq, generation))

    def _check_deployment(self):
        active = self._pipeline()
        if active["deployment_status"] != "Running" or active["deployment_id"] != self.deployment_id:
            raise RuntimeError("pipeline deployment changed")

    def _stage_delivery(self, seq):
        self.db.execute("INSERT INTO deliveries(seq,generation,state) VALUES (?,?,'logged_pending')",
                        (seq, self.generation))

    def _deliver(self, seq, event):
        self._check_deployment()
        table = "obs_events" if event["kind"] == "obs" else "claim_events"
        row = {key: value for key, value in event.items() if key != "kind"}
        token = self._submit(table, [{**row, "seq": seq}])
        input_ack = time.time_ns()
        self._check_deployment()
        with self.db:
            self.db.execute("UPDATE deliveries SET state='engine_accepted',token=?,input_accept_ack_ns=? "
                            "WHERE seq=? AND generation=?", (token, input_ack, seq, self.generation))
        step = self._wait_token(token)
        self._check_deployment()
        self._visible(seq, self.generation, step)

    def _ensure_usable(self):
        if self.failed or self.db is None:
            raise RuntimeError("adapter is fail-closed; reopen to reconcile and rebuild")

    def update(self, event):
        self._ensure_usable()
        self.last_barrier = None
        try:
            payload = validate(event, self.universe)
        except (ValueError, TypeError, KeyError):
            return "rejected"

        try:
            self.db.execute("BEGIN IMMEDIATE")
            old = self.db.execute(
                "SELECT e.payload,d.state FROM accepted_events e LEFT JOIN deliveries d "
                "ON d.seq=e.seq AND d.generation=? WHERE e.event_id=?",
                (self.generation, event["event_id"])).fetchone()
            if old:
                self.db.rollback()
                if old["payload"] != payload:
                    return "rejected"
                if old["state"] != "derived_visible":
                    raise RuntimeError("replayed event is not proven visible in this generation")
                self._check_deployment()
                return "replay"
            new_entity = event["kind"] == "obs" and self.db.execute(
                "SELECT 1 FROM obs_entities WHERE entity_id=?", (event["entity_id"],)).fetchone() is None
            if new_entity and self.entity_count >= 10**6:
                self.db.rollback()
                return "rejected"

            try:
                cursor = self.db.execute(
                    "INSERT INTO accepted_events(event_id,kind,entity_id,version,op,cell,bucket,value,covered,payload) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    tuple(event.get(k) for k in ("event_id","kind","entity_id","version","op",
                                                 "cell","bucket","value","covered"))+(payload,))
            except sqlite3.IntegrityError:
                self.db.rollback()
                return "rejected"
            if new_entity:
                self.db.execute("INSERT INTO obs_entities VALUES (?)", (event["entity_id"],))
            seq = cursor.lastrowid
            self._stage_delivery(seq)
            self.db.commit()
            durable_ack = time.time_ns()
            self.entity_count += int(new_entity)
            with self.db:
                self.db.execute("UPDATE accepted_events SET durable_log_ack_ns=? WHERE seq=?", (durable_ack, seq))
            self._deliver(seq, event)
            return True
        except BaseException:
            self.failed = True
            self.db.rollback()
            raise

    def read(self):
        self._ensure_usable()
        try:
            self._check_deployment()
            suffix = "/query?" + urllib.parse.urlencode({
                "sql": "SELECT * FROM query_output ORDER BY query_id", "format": "json"})
            _, raw = self._request(suffix)
            result = {}
            for line in raw.splitlines():
                row = json.loads(line)
                query_id = row["query_id"]
                if query_id in result:
                    raise RuntimeError(f"duplicate query row {query_id!r}")
                values = tuple(row[key] for key in OUTPUTS)
                if any(type(value) is not int for value in values[:4]):
                    raise RuntimeError(f"non-integer counts or sum for {query_id!r}")
                ratio = values[-1]
                if ratio is not None and type(ratio) not in (int, float):
                    raise RuntimeError(f"invalid ratio for {query_id!r}")
                result[query_id] = (*values[:4], None if ratio is None else float(ratio))
            if set(result) != self.queries.keys():
                raise RuntimeError("incomplete output")
            self._check_deployment()
            return result
        except BaseException:
            self.failed = True
            raise

    def log_count(self):
        self._ensure_usable()
        return self.db.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0]

    def _release(self):
        try:
            if self.db is not None:
                self.db.close()
                self.db = None
        finally:
            self.lease.close()

    def close(self):
        try:
            if self.started and self.db is not None:
                self._stop()
        finally:
            self._release()
