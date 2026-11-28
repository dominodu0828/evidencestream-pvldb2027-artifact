# BENCH_PROTOCOL_V3 — D1 event log, batched visibility

**Status:** contract draft for implementation; no V3 benchmark has run. This protocol is separate from and does not replace `BENCH_PROTOCOL_V2.md`.

## 1. Scope and modes

Methods: B0_full_sql, B1_indexed_partition, C_delta, B2_feldera. Profiles:

- ND: direct outer invocation, native persistence path.
- NH: shared outer HTTP service, native persistence path.
- CD: direct outer invocation, common D1 event log.
- CH: shared outer HTTP service, common D1 event log.

B2 continues to use its internal Feldera HTTP ingress/completion/query path in every profile. A common outer HTTP boundary does not make internal network paths identical and is not a pure-kernel comparison.

## 2. Frozen D1 admission contract

For CD/CH, each method owns a separate SQLite database. Every newly accepted event is validated and committed in its own transaction with WAL + `synchronous=FULL`. The transaction atomically performs:

1. schema/configuration identity checks;
2. event-id exact replay/conflict detection;
3. event key/version uniqueness validation;
4. append of the exact canonical raw payload and monotonically increasing sequence;
5. observation entity registration when applicable.

Only a successful `commit()` return produces a durable-log acknowledgement timestamp in the in-memory trace. No second durable acknowledgement write is permitted. Event-level FULL durability is not changed by batch size B.

A commit exception has uncertain outcome: fail closed and reopen to inspect the log. Never infer rollback from a missing response. Exact event-id/payload replay is idempotent and must not redeliver; same id with different payload and same semantic key/version conflicts are rejected. Configuration identity and the full duplicate/key-version check must be protected against concurrent writers in the same admission transaction; preflight-only checks do not satisfy this contract.

## 3. Derived state, visibility, and recovery

Input acceptance and derived visibility acknowledgements in CD/CH are volatile observations rebuilt from durable raw log. They are not persistent acknowledgement state and are not a claim that the derived state is independently durable.

State transition for each admitted sequence in a generation:

`durable_raw_log -> accepted_for_generation -> derived_visible_for_generation`

The first state is reconstructed from committed rows. The latter two are generation-scoped volatile/runtime evidence. After uncertain engine state, lost token, partial table ingress, or deployment change:

- fail closed; do not read or send later batches;
- abandon the uncertain generation;
- start a fresh derived generation;
- replay every committed raw event in sequence order;
- verify the complete output against an independent oracle before serving reads.

A durable event whose caller did not receive a response may appear after recovery. Replaying the exact event must not duplicate it. This contract does not claim host power-loss testing or Feldera native checkpoint durability.

### 3.1 Runtime acceptance barrier

For every batch, the coordinator must take the durable raw-log sequence set as the source of truth after admission. For each newly durable event, derived acceptance is recorded only after the actual downstream ingress request(s) are acknowledged as submitted. Derived visibility is recorded only after every ingress completion token for that batch is complete and bound to the current deployment/generation. Rejected and exact-replay inputs are not silently counted as newly accepted. A partial two-table submission, ambiguous request response, or missing token makes the generation uncertain and triggers fail-closed recovery; no output is served until replay and full-oracle validation succeed.

The protocol-binding JSON is an immutable execution receipt: it binds the plan CSV and JSON, this protocol, all implementation/runtime hashes, coverage receipt, and resource-gate policy. Its `status` must remain non-runnable until the review owner explicitly authorizes the next phase. The runner verifies every hash before allocating a new run directory, refuses to reuse an existing directory, and keeps all V1/V2 outputs read-only.

## 4. Batch and read schedule

B is the maximum number of accepted events submitted to derived methods in one batch: 1, 16, or 256. R is the full-snapshot read interval. Cost-alignment and scale primary comparisons use R=256; ND bridge uses R=1. Every new event still has its own D1 FULL transaction. Scale-input construction must be deterministic and self-check that realized universe, live-entity count, preload/timed event counts, key/version uniqueness, query count, and realized query-area/fanout match the frozen catalog. Generated inputs remain `GENERATED_NOT_COVERED` until boundary-exact coverage passes.

Batch admission is ordered but not batch-atomic: a bad/conflicting/replay event is handled individually; already accepted events remain accepted. If a non-new event occurs after a durable prefix, that prefix is submitted and must reach the visibility barrier before the call returns an admission-rejection result; the rejected/replay suffix is not ingressed. Timed inputs must be entirely new and accepted, and coverage must bind the actual processed arrival range.

The next batch is not submitted until the current batch is fully visible. No reads occur while a batch is in progress. A read is allowed only at scheduled batch-end prefixes and at the final prefix. B2 must await completion for every actual ingress token (including separate obs/claim requests), validate deployment identity, and fail closed if one token is missing or fails. A token for one input connector does not prove completion of another.

All methods must implement genuine batch-end consolidation:

- B0 admits in order and reconstructs the full result at read time.
- B1 updates raw/latest state in order, collects affected cells/queries, and recomputes each affected query once per batch.
- C applies ordered raw/latest changes, compares batch-start and batch-end gated cell values, and propagates only net cell deltas once per affected cell.
- B2 submits native arrays and waits for all corresponding completion tokens.

The batch result includes ordered admission decisions, per-event sequence IDs, per-batch visible prefix, complete query output, and a canonical output hash. Batch-level consolidation plus transport effects are jointly measured; do not describe the full delta as HTTP amortization.

## 5. Metrics and timing

`stream_e2e_ms` uses a monotonic clock from before the first timed batch request until the final complete output has been encoded/received. Top-level disjoint components are `update_call_total_ms`, `read_call_total_ms`, and `driver_unallocated_ms`; nested server traces explain but are not added again.

Record:

- per-event durable acknowledgement and visibility trace, including time spent waiting inside its batch;
- per-batch call latency and complete output bytes/hash;
- actual FULL commit calls, transaction elapsed times, and commit bytes (do not infer device fsync count);
- outer/inner HTTP request counts and bytes;
- B2 ingress request count, all tokens, completion queries/sleeps/wait time;
- setup, preload, shutdown, recovery replay, first correct recovery output, and recovery shutdown;
- complete serialized output at every visible scheduled prefix;
- resources per phase: component RSS samples, process-set aggregate at same sample instant, cgroup memory current/peak, CPU/time throttling, I/O bytes, disk allocated bytes, free space.

Batch latency is not per-event latency. `update_work_ms/events` is only amortized cost. Do not divide batch p99 by B. For small sample counts, mark tail percentiles as small-sample. Percentiles use `ceil(p*n)-1` nearest-rank and preserve n.

## 6. Output and correctness

All methods use identical sorted query IDs and canonical compact JSON encoding. Output includes every query ID and all five semantic values; no summary-only output. Coverage is bound to implementation, SQL, semantics, input, initial state, execution schedule (B and R), profile, binary/runtime, environment, oracle, and output bytes.

Direct and shared-HTTP modes must produce byte-identical canonical outputs for the same visible prefix. For B=16/256, every actual visible batch-end prefix and scheduled read point is compared to an independent reference and B0 SQL. Fixture tests must cover same-key multi-version order reversal, retract/reinsert, move, claim flips, net-zero batches, duplicate/replay, conflicting IDs, invalid events, partial two-table ingress, missing token, lost reply, deployment change, recovery interruption, and true pending when observable.

## 7. Native persistence comparison

ND/NH preserve each method's current persistence path as a bridge. CD/CH use D1. Do not add dummy commits or dummy HTTP calls to the three methods. B1 TEMP derived-table commits are separately classified (`raw_log`, `ack_metadata`, `temp_derived`, `setup`) and must not write to main/WAL. A count of SQLite commit API calls is not a count of device fsync operations.

## 8. Status and claims

This protocol is a specification, not proof of implementation or experiment execution. No planned job is an observation. Continue HOLD until implementation, fixed-version B2 fixtures, new exact coverage, smoke, staged cost matrix, scale resource gates, and local original-artifact audit all pass. Even after execution, B2 retains internal HTTP and results must not be presented as a pure-engine comparison.

## 9. R7 evidence-cache amendment (2026-11-25; prospective only)

R6 stopped after 105/264 formal scale jobs at the unchanged sustained-memory gate.
Its archived records remain authoritative and are not merged with R7 repetitions.
The R7 job schedule, input bytes, semantics, persistence, CPU/memory limits and
85%-for-10-seconds admission gate remain unchanged.

After a child has exited successfully and its complete artifacts are sealed and
validated, the runner revalidates each listed file, synchronizes that file, and
uses Linux `POSIX_FADV_DONTNEED` only for those closed evidence files. The same
operation follows verification of earlier sealed jobs or completed smoke ledgers.
It never drops global caches, changes file contents, deletes files, touches an
active database, or evicts inputs/runtime binaries. A fixed 50ms inter-job quiet
period follows synchronization. Advisory failure is fatal; successful advice does
not bypass the existing memory or disk gate if reclamation is insufficient.

Every operation writes a separate session-level cache-management receipt with
file paths, sizes, SHA-256 values, duration and before/after cgroup memory and I/O
statistics. These records sit outside immutable job seals. Management time is
excluded from job stream/setup/recovery timers but remains part of session wall
time and must be reported separately. Pilot budget extrapolation binds the full
phase wall time, including verification and cache management, rather than only
the sum of child timers. This is a harness-policy amendment, not an
algorithm optimization. Fresh source/runtime bindings, exact coverage, smoke and
formal phases are required; R6 runtime identities must not be reused or forged.
