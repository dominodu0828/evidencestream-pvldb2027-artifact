# EvidenceStream: Coverage-Aware Maintenance of Revisable Spatiotemporal Aggregates

**Hangyu Du**  
duhangyu2002@gmail.com  
dominohydu@hkust-gz.edu.cn  
The Hong Kong University of Science and Technology (Guangzhou)  
Guangzhou, China

**Si Qiao**  
siqiao@hkust-gz.edu.cn  
The Hong Kong University of Science and Technology (Guangzhou)  
Guangzhou, China

**Corresponding author:** Si Qiao (siqiao@hkust-gz.edu.cn).

## Abstract

Spatiotemporal aggregates must remain consistent when observations are corrected, retracted, or relocated and when quality declarations change. A numerical sum alone cannot distinguish a valid zero from missing or quality-excluded observations, while affected-query recomputation can rescan memberships shared by overlapping queries. We present EvidenceStream, a coverage-aware maintenance framework for versioned observations and quality declarations over fixed cell–time memberships. It defines an explicit event contract and maintains observation counts, observed partial sums, and coverage through cell-state delta propagation. We compare full-SQL reconstruction, indexed affected-partition recomputation, delta propagation, and a Feldera baseline under durable-input and complete-output requirements. A four-method verification produced 33,060 complete-output checks across thirteen frozen workloads without a mismatch. Across eleven scale workloads with synthetic revision histories, delta propagation had the lowest median online time, using 8,192 timed arrivals and five measured repetitions per method. All runs used a common HTTP and persistence profile, batches of 256 events, and full-output reads every 256 arrivals. Baseline-to-delta median time ratios were 1.11–7.08× for full SQL, 1.02–1.59× for indexed partition, and 1.28–1.42× for Feldera. EvidenceStream thus combines explicit coverage semantics with efficient incremental maintenance in the tested domain, although these configuration-specific ratios do not establish a universal algorithmic speedup.

**Keywords:** incremental view maintenance; revisable data; spatiotemporal aggregation; quality filtering; coverage; reproducibility.

## 1. Introduction

Spatiotemporal monitoring pipelines, including Earth-observation workflows built on Harmonized Landsat and Sentinel-2 (HLS) imagery, combine cell-level measurements and per-pixel quality masks into regional summaries [14, 18]. Observations may arrive out of order, be revised or retracted after recalibration, or be screened again when quality masks change. Monitoring queries also often overlap on grid cells. A sum alone cannot distinguish a valid zero from a missing measurement or a value excluded by a quality policy, so these systems need explicit observation-count and coverage semantics.

Classical incremental view maintenance (IVM) propagates base-relation changes into materialized views [3, 6, 7], while stream-processing engines support continuous stateful execution over evolving inputs [2, 4]. Revisable, quality-gated aggregates raise two system issues. If the system stores only quality-filtered values, reversing a quality decision requires it to reread raw history. Keeping observation presence separate from quality acceptance makes the change local. Independent query recomputation also revisits grid memberships shared by overlapping queries. In a deployed service, admission, durable logging, batching, and complete-snapshot reads all contribute to end-to-end latency.

We study how to maintain exact accepted-observation counts, observed partial sums, and coverage over a fixed universe of cell-time pairs and overlapping query memberships. The inputs are ordered streams of versioned observations and quality declarations. After each visible prefix, the service must return the correct state for every registered query, enforce deterministic replay and conflict rules, persist accepted events, and recover derived state after a restart. A fixed query denominator keeps missing coverage distinct from changes in query extent.

EvidenceStream addresses this problem by keeping raw observation state separate from quality decisions and propagating cell-level deltas to affected queries. We evaluate four maintenance strategies under the same contract for versioned admission, durable logging, and complete-snapshot visibility: full-SQL reconstruction (B0), indexed partition recomputation (B1), cell-state delta propagation (C), and a Feldera-based streaming engine baseline (B2).

This work makes four contributions:

- We define versioned upserts, retractions, relocations, reversible quality changes, replay and conflict handling, and empty-query behavior through a five-field output contract.
- Method C retains ungated cell-time state and pushes each pair-level delta through a reverse membership index, avoiding history scans when quality decisions change and repeated membership scans across overlapping queries.
- We verify all four implementations on 33,060 complete-output checks across thirteen frozen workloads and test version ordering, quality changes, relocations, fault boundaries, and log-based recovery.
- We compare full SQL (B0), indexed partition recomputation (B1), cell-state delta propagation (C), and a pinned Feldera adapter (B2) using real HLS measurements paired with synthetic revision histories. Under the matched scale profile, C has the lowest median online latency in all eleven conditions; baseline-to-C ratios range from 1.11–7.08 for B0, 1.02–1.59 for B1, and 1.28–1.42 for B2.

Section 2 reviews related work. Section 3 defines the data model and revision semantics, and Section 4 describes EvidenceStream's architecture and cell-state delta engine. Section 5 presents the experiments; Section 6 concludes.

## 2. Related Work

### 2.1 Incremental view maintenance and stream processing

Classical IVM maintains relational views by propagating base-table deltas: Gupta et al. introduced counting and delete-and-rederive algorithms for updates, negation, and aggregation [7] (surveyed in [6]), while DBToaster compiles higher-order delta queries for frequently refreshed views [10]. Dataflow systems generalize incrementalization further: Naiad enables low-latency iterative computation [13], Differential Dataflow tracks nested collection deltas [12], and DBSP formalizes incremental execution over rich query languages [3]. Stream-processing systems—including CQL [2], Apache Flink's dynamic tables [1, 4], and Materialize [11]—provide continuous stateful execution and incremental views over changelog streams. EvidenceStream focuses on the contract for revisable spatiotemporal coverage: observation presence remains separate from quality gating, and end-to-end cost includes durable admission and complete-snapshot visibility (Table 1).

### 2.2 Materialization, recomputation, and system-level cost

Materialized-view maintenance balances update cost and stored state against query-time latency, so view selection and refresh policies depend on the workload [6, 8]. This trade-off motivates our comparison of full reconstruction (B0), affected-partition recomputation (B1), and eager delta propagation (C). Stream benchmarks such as NEXMark evaluate continuous operators under standardized workloads [15, 17]. Our evaluation measures the full service path, from durable input admission and batching to scheduled complete-output reads, and includes both an in-process engine and an external incremental system.

### 2.3 Incomplete information and quality-bearing spatial data

Relational models of incomplete information distinguish absent or unknown values from valid numerical entries [9], whereas standard SQL aggregates silently ignore NULL inputs without recording why values are missing [16]. Earth-observation products expose explicit screening metadata—for instance, HLS distributes per-pixel Fmask quality layers identifying cloud, shadow, and snow alongside surface reflectance [14, 18]. Building on these semantics, EvidenceStream treats a quality rejection as a reversible gate that suppresses a present observation from an aggregate while retaining its raw value and version history.

**Table 1. Positioning of representative approaches.**

| Approach | Revision semantics | Observation and quality state | Aggregate maintenance | Evaluation status |
|---|---|---|---|---|
| Full SQL reconstruction (B0) | Query-defined | Represented in query | Rebuilt per snapshot | Evaluated baseline |
| General IVM (DBToaster/DBSP) | Query-defined | Expressible in query | Expressible in maintained views | Conceptual comparison |
| Stream processing (Flink) | Application-defined | Stateful operators | Stateful operators | Conceptual comparison |
| EvidenceStream (C) | Explicit event rules | Decoupled pair state | Cell-state delta push | Evaluated |
| Feldera adapter (B2) | Adapter and SQL relation | Explicit in relation | Maintained SQL view | Evaluated via adapter |

## 3. Problem Formulation

### 3.1 Fixed universe, queries, and notation

Let $U$ be a finite universe of cell-time pairs $k = (c, b)$, where $c$ is a grid cell and $b$ is a time bucket. Each registered query $q \in Q$ has a membership set $U_q \subseteq U$. Because $U_q$ is a set, duplicate specifications do not inflate a query's denominator; a single pair $k$ may belong to multiple overlapping queries. The universe, grid geometry, bucket mapping, and query memberships remain static throughout a run. The model also permits an empty universe, an empty query set, or queries with $U_q = \emptyset$. Table 2 summarizes our notation.

For this configuration and an ordered stream of observation and quality-declaration events, the system returns a complete five-field aggregate for every $q \in Q$ after each visible event prefix. Arrival indices define snapshot progression. This formulation focuses on revisions to measurements and quality decisions within a fixed spatial and temporal configuration.

**Table 2. Principal mathematical notation.**

| Symbol | Meaning |
|---|---|
| $U, k=(c,b)$ | Universe and a cell-time pair |
| $q, U_q$ | Registered query and its membership set |
| $A(k), x_a$ | Active entities at $k$ and the integer value of entity $a$ |
| $d(k)$ | Latest quality acceptance decision at $k$ |
| $n(k), s(k)$ | Ungated observation count and sum at $k$ |
| $v(k), g(k)$ | Coverage indicator and gated contribution vector |
| $N_q, S_q, C_q$ | Accepted observation count, observed partial sum, and covered-pair count |
| $D_q, R_q$ | Fixed query denominator and coverage ratio |

### 3.2 Versioned observations and declarations

An observation event carries a stable event ID, an entity ID, a positive integer version, an operation (upsert or retract), a pair $k = (c, b)$, and an integer value. For each entity, the highest accepted version determines its effective state: a highest-version retract acts as a tombstone even if an older upsert arrives later, and a relocation moves the entity from its previous pair to the new pair rather than creating a second entity.

A quality-declaration event carries an event ID, an audit label, a version, a pair $k = (c, b)$, and an acceptance bit $d(k) \in \{0, 1\}$. Declarations are versioned per pair $k$ (not per audit label), and an undeclared pair defaults to $d(k) = 0$. Observation and quality-declaration streams maintain independent version namespaces so that measurement corrections and quality-policy updates can arrive asynchronously.

Replaying an identical (event ID, payload) pair is an idempotent no-op. Reusing an event ID with a different payload is rejected. A distinct event ID is also rejected if its (entity, version) or (pair, version) slot is already occupied, including when the payloads match. Malformed events are rejected before the log or derived state changes. Obsolete, non-conflicting versions remain in the audit log.

All observation values are bounded integers ensuring exact signed 64-bit arithmetic; Boolean values are rejected for integer fields, and retract records retain a placeholder value field to preserve a uniform schema.

### 3.3 Numerical contributions and coverage

Let $A(k)$ denote the set of entities whose effective record is an upsert at pair $k$. The ungated count and sum are

\[
n(k) = |A(k)|,\qquad s(k) = \sum_{a \in A(k)} x_a. \tag{1}
\]

The coverage indicator is

\[
v(k) = \mathbb{1}\{d(k) = 1 \wedge n(k) > 0\}. \tag{2}
\]

The gated contribution vector of pair $k$ is

\[
g(k) = \bigl(v(k)n(k),\; v(k)s(k),\; v(k)\bigr). \tag{3}
\]

For every query $q \in Q$, the required five-field output is

\[
\begin{aligned}
(N_q, S_q, C_q, D_q, R_q) &= \Bigl(\sum_{k \in U_q} v(k)n(k),\\
&\quad \sum_{k \in U_q} v(k)s(k),\\
&\quad \sum_{k \in U_q} v(k),\\
&\quad |U_q|,\; \frac{C_q}{D_q}\Bigr)
\end{aligned}
\tag{4}
\]

where $R_q = \text{null}$ when $D_q = 0$. Consequently, an empty-member query returns $(0, 0, 0, 0, \text{null})$, and an empty query set returns no rows.

Under this contract, $D_q$ remains fixed regardless of quality changes, $S_q$ represents an observed partial sum (with zero identity over accepted inputs rather than imputation for missing cells), and $C_q$ counts accepted cell-time pairs rather than individual entities—multiple accepted entities in one pair increment $N_q$ while contributing at most one unit to $C_q$.

**Example.** For $U_q = \{a, b\}$, an accepted zero observation at $a$ yields $(1, 0, 1, 2, 0.5)$, distinguishing a valid zero from missing data (Figure 2(a)). Adding a second observation of $7$ at $a$ yields $(2, 7, 1, 2, 0.5)$. Setting $d(a) = 0$ changes the output to $(0, 0, 0, 2, 0)$ while retaining both raw observations internally, so restoring $d(a) = 1$ immediately recovers $(2, 7, 1, 2, 0.5)$. Retracting both entities at $a$ drops coverage to zero even while $d(a) = 1$.

**Pair-level quality gating.** A declaration $d(k)$ records the binary outcome of a screening policy applied to pair-level metadata, such as HLS Fmask layers [14]. Rejection suppresses observations from the aggregate while preserving their raw measurements. The pair key represents a shared screening decision for entities in the same cell-time pair; a policy that assigns different decisions within a pair can use a more specific declaration key.

## 4. Proposed Method

### 4.1 System architecture and visibility contract

EvidenceStream decouples event admission from view maintenance. The admission layer validates event IDs and version keys, rejects conflicting payloads, and commits accepted events to a durable input log. A pluggable maintenance backend then updates or reconstructs derived query state, and the output layer serves a complete five-field snapshot for all registered queries at each completed prefix. Figure 1 illustrates this shared service path and our cell-state delta engine (C), alongside the alternative backends (B0, B1, and B2) evaluated under the identical contract.

![Figure 1. EvidenceStream architecture](figures/evidencestream_architecture_v2.pdf)

**Figure 1.** Common admission and durable logging feed effective-version selection, ungated pair state, quality-gated delta propagation, and complete query snapshots. Alternative backends share the input and output contract.

![Figure 2. Coverage semantics and update-path contrast](figures/evidencestream_semantics_updates.pdf)

**Figure 2.** The left panel distinguishes a valid zero, a quality-rejected observation, and a missing or retracted observation. The right panel contrasts B1 query-member rescans with C updates to queries in the reverse membership of the changed pair.

### 4.2 Coverage-aware cell-state delta propagation

For each cell-time pair $k$, method C maintains the ungated observation count $n(k)$ and sum $s(k)$, the latest quality decision $d(k)$, and the current gated contribution vector $g(k)$. It also maintains a map of active versioned records per entity, a reverse membership index $\text{Rev}(k) = \{q \in Q : k \in U_q\}$, and materialized query accumulators $(N_q, S_q, C_q)$. Retaining ungated pair state allows any quality flip to suppress or restore observations in $O(1)$ pair work without scanning input history.

Algorithm 1 details delta application. As illustrated in Figure 2(b), an effective observation upsert removes the entity's prior value (if any) from $k_{\text{old}}$ and inserts the new value at $k_{\text{new}}$, touching at most two pairs atomically on a relocation. An effective retract removes the prior active value, whereas a quality declaration touches only its keyed pair $k$. Replays, conflicts, and superseded versions produce no state change. For every touched pair $k \in T$, C computes $\Delta g(k) = g_{\text{new}}(k) - g_{\text{old}}(k)$ and adds this vector only to queries in $\text{Rev}(k)$, replacing overlapping query-membership rescans with work proportional strictly to the fanout of modified pairs.

```text
Algorithm 1: Apply one event
Input: event e; current entity, quality, and pair state; reverse membership;
       query accumulators; durable input log.
Output: admission result and complete five-field query snapshots.
Validate schema and values; reject malformed events without mutation.
If event_id exists:
    If payload is identical, return the current snapshot (replay).
    Otherwise reject the conflicting event ID.
If (entity, version) or (pair, version) is occupied, reject.
Commit the newly accepted event to the durable input log.
If e is obsolete, retain it in the log and return the current snapshot.
T := affected pair(s) of e (old and new pair for relocation).
Atomically save old g(k), update pair state, and compute new g(k) for k in T.
For each k in T:
    delta := g_new(k) - g_old(k).
    For each q in Rev(k): accum[q] := accum[q] + delta.
Return all query snapshots; derive R_q from fixed D_q.
```

### 4.3 Maintenance invariant and complexity

**Proposition 1 (Maintenance Invariant).** After every admitted event prefix, each maintained query tuple $(N_q, S_q, C_q)$ equals $\sum_{k \in U_q} g(k)$.

**Proof sketch.** Initially all contributions and accumulators are zero. Each effective event modifies only its touched pair set $T$; replacing $g_{\text{old}}(k)$ with $g_{\text{new}}(k)$ updates the accumulators of exactly those queries $q \in \text{Rev}(k)$ by $\Delta g(k)$. Replays and obsolete versions yield zero delta. By induction over the admitted prefix, the invariant holds whenever version selection and accumulator updates execute atomically.

Let $F(k) = |\text{Rev}(k)|$ and $Q_T = \bigcup_{k \in T} \text{Rev}(k)$. Excluding validation, persistence, and serialization, C performs $O(\sum_{k \in T} F(k))$ accumulator updates per event (with $|T| \le 2$ for relocations) and $O(|Q|)$ work to emit a full snapshot. By contrast, B1 recomputes every affected query from its full membership set, incurring $O(\sum_{q \in Q_T} |U_q|)$ worst-case work. Method C maintains current entity state, pair state, $\text{Rev}(k)$, query accumulators, and the append-only durable log, whose size grows linearly with accepted events.

### 4.4 Durable logging, execution profiles, and recovery

The reference backends (B0, B1, and C) persist accepted inputs in SQLite using write-ahead logging (WAL) with synchronous=FULL, acknowledging an event only after its log commit succeeds. If derived-state maintenance fails, the service fails closed; upon restart, it replays the committed input log to rebuild exact derived state. The Feldera backend (B2) decouples durable-log acknowledgment, engine ingestion, and derived-output visibility via completion tokens, exposing snapshot reads only for completed prefixes.

The evaluation harness runs all four backends behind a common service interface. It supports direct or HTTP invocation, configurable input batching, and scheduled complete-output reads, so the measurements include service and durability overheads for every backend.

Our recovery suite exercises process termination, injected derived-state faults, delivery boundaries, and lost client replies by rebuilding derived state from the durable input log. Section 5.1 specifies the exact execution profiles, and Section 5.7 summarizes the fault-model boundaries.

## 5. Experiments

### 5.1 Experimental Setup

**Implementations.** B0 reconstructs query results from versioned history on each read by ranking versions, filtering tombstones, and applying the latest quality declaration in SQL. B1 maintains indexed tables of current observations and declarations, recomputing touched pair states and affected queries from their memberships on updates. C implements the cell-state delta engine from Section 4. B2 runs Feldera v0.388.0 [5], where compiled SQL ranks versions, applies the quality gate, and materializes query views, while an adapter enforces admission, conflict detection, durable logging, and completion-token visibility.

**Environment and Dataset.** All experiments run on a single Linux VM allocated 4 vCPUs and 16 GiB RAM, using Python 3.12.14, SQLite 3.53.1, and an optimized build of Feldera 0.388.0 (7f8e9ee, one dataflow worker, four HTTP workers). Spatial inputs and quality flags are extracted from NASA HLS product HLS.L30.T15TWE.2024179T165305.v2.0 (DOI: 10.5067/HLS/HLSL30.002, acquired 2024-06-27) [14]. We extract Band 4 (B04) and the Fmask QA band from five $32 \times 32$ patches of this tile and use a $16 \times 16$ inner window for the small-workload suites (Table 3). Following the HLS QA bit specification in Table 4 [14], B04 = -9999 denotes an absent observation, and a QA byte $f$ is accepted iff $f \neq 255$, $(f \ \& \ 30) = 0$, and $(f \ \& \ 192) \neq 192$ (excluding cloud, cloud-adjacent, cloud-shadow, snow/ice, and high-aerosol pixels, while permitting low/medium aerosol values 64 and 128). Because HLS distributes static product snapshots rather than update logs, we pair these real spatial and QA values with synthetic revision histories. An automated suite of 43 checks verifies patch extraction, georeferencing, hashes, and policy equivalence.

**Table 3. Inner-window input properties.** QA acceptance is reported separately from numerical presence.

| Patch | Selection role | Pairs | Numerical values present | QA-accepted pairs |
|---|---|---:|---:|---:|
| 0 | Initially selected, all QA-excluded | 256 | 256 | 0 |
| 1 | Initially selected, all QA-excluded | 256 | 256 | 0 |
| 2 | High acceptance | 256 | 256 | 256 |
| 3 | Mixed acceptance | 256 | 256 | 183 |
| 4 | NoData boundary | 256 | 188 | 17 |


**Workloads.** We evaluate two small-workload suites plus a scale suite. The periodic-fanout suite (labeled ``historical'' in the artifact) contains six frozen 640-arrival workloads. Its periodic query memberships use generator parameters f4 and f32, which yield actual reverse fanouts of 3 and 31 (excluding the anchor pair). One high-fanout input is held fixed while full-snapshot reads occur either after every arrival or every 16 arrivals (r16). The controlled suite contains seven frozen templates sharing event structures across QA slices (640 arrivals each, except the sparser NoData boundary case with 572 arrivals), plus a contiguous rectangular-mask workload (rect_f8, mean fanout 2.1, max 6).

**Execution Profiles and Protocols.** We test four service profiles that combine two durability modes (C = common SQLite WAL log, N = backend-native persistence) with two invocation modes (D = direct in-process call, H = shared outer HTTP service):

- **CD / CH:** Common durable log with direct (CD) or HTTP (CH) invocation; batch size 1 by default, with batched variants CH-b16 and CH-b256.
- **ND / NH:** Backend-native persistence with direct (ND) or HTTP (NH) invocation; ND-bridge additionally enables a per-event service-boundary adapter.
- Across all profiles, B2's internal Feldera HTTP ingress and completion-token waits are included in measured runtime.

Each workload-method pair runs serially in rotated method order with a fresh process and database, one warmup, and five measured repetitions. Every scheduled read fetches all registered queries in canonical order, plus a final read at the last arrival. We run three matrices: (i) the small-workload matrix (13 workloads $\times$ 4 methods, reading after every arrival except r16, which performs 40 scheduled reads); (ii) the cost-alignment matrix (14 profile/batching configurations on two workloads, reading every 256 arrivals under alignment and batching and every arrival under bridge); and (iii) the scale matrix (11 conditions $\times$ 8,192 timed arrivals under CH-b256 with one durable commit per accepted event and a full-output read every 256 arrivals, varying state size $U$, preloaded history $H$ up to 262,144 events, fanout $f$, and membership density $d$). We report online stream time (updates, scheduled reads, and driver overhead) separately from setup, preload, shutdown, and recovery, using medians across the five repetitions (with min/max ranges in Tables 4 and 5).

### 5.2 Functional Verification and Recovery

Before performance benchmarking, we compared the complete outputs of all four methods at initialization and after every arrival across all thirteen frozen workloads—6 historical workloads (15,384 checks) and 7 controlled workloads (17,676 checks)—achieving 33,060 complete-output checks with zero mismatches. All 52 workload–method pairs also passed post-restart output equivalence checks. Directed unit and integration tests further verified valid zeros, multi-entity pairs, out-of-order versions, idempotent replay, quality toggles, tombstones, relocations, conflicts, 64-bit boundary sums, and empty configurations.

Our recovery suite exercised nine process-termination points and two injected derived-state failures, alongside B2-specific tests covering three delivery boundaries and a lost client reply. In all cases, reopening reconstructed exact derived state from the durable input log.

### 5.3 Small-Workload Comparison

Tables 4 and 5 compare all four backends across the periodic-fanout and controlled small-workload suites. Method C has the lowest median online time in each scenario. On high_accept_f32, C completes in 236.6 ms; B0 takes 2,266.0 ms (9.58$\times$ C's time) and B1 takes 1,595.5 ms (6.74$\times$ C's time). With snapshots every 16 arrivals (high_accept_f32_r16), B0's median falls to 317.6 ms, while B1 takes 1,579.9 ms because it recomputes affected queries on every update. C takes 176.2 ms. On the lower-fanout rectangular workload (high_accept_rect_f8), C takes 184.3 ms and B1 takes 266.1 ms. These results show the different costs of B0's history scans and B1's query-membership rescans. B2's multi-second runtimes in Tables 4 and 5 reflect per-event HTTP ingress and completion-token synchronization at batch size 1; Section 5.6.2 breaks down these costs, and Section 5.6.3 shows how batching amortizes them.

**Table 4.** Online runtime (ms) on periodic-fanout frozen workloads (Linux VM), reported as median [min, max] across five measured repetitions excluding warmups. B2 includes the adapter path described in Section 5.1.

| Workload | B0 | B1 | C | B2 |
|---|---:|---:|---:|---:|
| qa_excluded_f4 | 917.2 [812.8, 1002.2] | 370.7 [327.5, 418.9] | 263.1 [174.0, 272.8] | 13575.4 [11543.9, 14678.4] |
| mixed_f4 | 926.5 [856.0, 1029.5] | 393.5 [341.1, 508.6] | 233.5 [200.9, 412.2] | 13029.2 [12537.8, 13299.8] |
| high_accept_f4 | 841.4 [775.9, 952.5] | 363.3 [305.8, 511.9] | 179.4 [164.4, 217.5] | 12276.7 [11842.0, 13069.6] |
| high_accept_f32 | 2414.1 [2392.4, 2906.0] | 1638.9 [1555.1, 1988.9] | 283.5 [236.9, 451.2] | 12856.4 [11690.3, 14955.6] |
| high_accept_f32_r16 | 307.5 [285.7, 355.4] | 1597.1 [1501.7, 1688.6] | 185.5 [178.4, 196.3] | 7532.9 [7280.6, 8209.8] |
| nodata_edge_shuffle | 820.5 [813.1, 876.1] | 342.3 [321.7, 360.9] | 207.5 [180.5, 219.3] | 11851.4 [11304.4, 12665.8] |

**Table 5.** Online runtime (ms) on controlled-template workloads (same protocol as Table 4). The NoData workload has 572 arrivals; all others have 640.

| Workload | B0 | B1 | C | B2 |
|---|---:|---:|---:|---:|
| qa_excluded_f4 | 857.5 [819.3, 975.2] | 397.3 [356.3, 424.8] | 223.8 [178.2, 243.5] | 12351.8 [11674.1, 12965.3] |
| mixed_f4 | 816.2 [745.9, 848.2] | 361.6 [342.6, 394.5] | 196.8 [173.1, 223.0] | 12281.5 [11519.5, 12428.3] |
| high_accept_f4 | 846.6 [797.1, 871.8] | 364.5 [334.2, 379.0] | 238.7 [204.3, 267.8] | 12098.2 [11778.5, 15264.9] |
| high_accept_f32 | 2266.0 [2170.6, 2487.7] | 1595.5 [1550.5, 1938.8] | 236.6 [184.3, 328.3] | 12630.3 [11749.6, 13519.7] |
| high_accept_f32_r16 | 317.6 [282.4, 339.4] | 1579.9 [1553.6, 1664.7] | 176.2 [155.1, 222.4] | 7259.9 [7031.7, 7656.1] |
| nodata_edge_shuffle | 772.8 [710.3, 837.3] | 354.6 [298.0, 409.9] | 218.3 [179.4, 277.1] | 11186.0 [10632.9, 13313.9] |
| high_accept_rect_f8 | 811.8 [779.6, 825.3] | 266.1 [260.4, 305.5] | 184.3 [172.1, 205.4] | 11606.8 [10946.7, 14292.9] |

### 5.4 Scalability Evaluation

Table 6 reports median online times across eleven scale conditions under CH-b256, varying one dimension at a time. Method C has the lowest median runtime in every condition, between 2.40 and 2.60 s. Each condition processes 8,192 arrivals with one synchronous=FULL SQLite WAL commit per accepted event. The nearly flat times are consistent with the durable admission path dominating end-to-end latency under this profile; the experiment did not isolate commit cost as a separate measurement.

**Preloaded history ($H$).** Full-SQL reconstruction (B0) takes longer as history grows. At $H = 262{,}144$, B0 takes 18,404.7 ms and C takes 2,598.0 ms, a 7.08$\times$ baseline-to-C ratio. At the smallest baseline state ($U = 256$), the ratio is 1.11$\times$.

**State size ($U$).** Scaling $U$ by 64$\times$ (from 256 to 16,384) increases C's latency by 6.2% (2,395.0 to 2,543.6 ms). B0 grows by 2.18$\times$ (2,668.0 to 5,813.2 ms), widening the B0/C ratio to 2.29$\times$.

**Query fanout ($f$).** As fanout grows from 2 to 32, the B1/C ratio rises from 1.11$\times$ to 1.59$\times$. C remains near 2,474 ms across these conditions.

**Membership density ($d$).** Varying entities per pair ($d \in \{1, 4, 16\}$) yields B1/C ratios of 1.09–1.12$\times$ and B2/C ratios of 1.36–1.38$\times$. The B0/C ratio is 3.26–3.41$\times$ in these conditions. Across all eleven settings, B2/C ranges from 1.28$\times$ to 1.42$\times$ under batched HTTP execution.

**Table 6.** Scale results under CH-b256 (median online time in ms over five measured repetitions). Ratios divide each baseline median by C median.

| Scale condition | B0 full SQL | B1 indexed partition | C delta | B2 Feldera | B0/C | B1/C | B2/C |
|---|---:|---:|---:|---:|---:|---:|---:|
| State U=256 | 2,668.0 | 2,442.8 | 2,395.0 | 3,071.3 | 1.11× | 1.02× | 1.28× |
| State U=4,096 | 3,472.6 | 2,678.0 | 2,435.8 | 3,302.1 | 1.43× | 1.10× | 1.36× |
| State U=16,384 | 5,813.2 | 3,006.4 | 2,543.6 | 3,465.8 | 2.29× | 1.18× | 1.36× |
| History H=65,536 | 8,317.8 | 2,757.1 | 2,559.2 | 3,442.2 | 3.25× | 1.08× | 1.35× |
| History H=262,144 | 18,404.7 | 2,807.0 | 2,598.0 | 3,605.9 | 7.08× | 1.08× | 1.39× |
| Fanout f=2 | 3,481.1 | 2,736.1 | 2,474.4 | 3,371.3 | 1.41× | 1.11× | 1.36× |
| Fanout f=8 | 3,829.1 | 3,023.7 | 2,476.2 | 3,459.1 | 1.55× | 1.22× | 1.40× |
| Fanout f=32 | 4,676.4 | 3,926.1 | 2,472.0 | 3,505.6 | 1.89× | 1.59× | 1.42× |
| Density d=1 | 8,571.7 | 2,772.8 | 2,510.6 | 3,410.6 | 3.41× | 1.10× | 1.36× |
| Density d=4 | 8,295.1 | 2,776.4 | 2,543.6 | 3,485.8 | 3.26× | 1.09× | 1.37× |
| Density d=16 | 8,454.1 | 2,812.2 | 2,521.4 | 3,474.8 | 3.35× | 1.12× | 1.38× |

### 5.5 Mechanism-Level Ablation

Because B0, B1, and C share admission, durable logging, and output behavior, their pairwise comparisons show the effect of each maintenance choice.

Indexing current state removes full history scans. At $H = 262{,}144$, this reduces median latency by 84.7% (Table 6: 18,404.7 to 2,807.0 ms). With infrequent reads and a short history, however, B1 shifts work to updates: on high_accept_f32_r16, it takes 1,579.9 ms versus 317.6 ms for B0 because each update rescans affected query memberships.

C adds ungated pair state and pushes $O(F(k))$ deltas through the reverse index. This reduces median latency by 85.2% on high_accept_f32 (1,595.5 to 236.6 ms), by 88.8% on high_accept_f32_r16 (1,579.9 to 176.2 ms), and by 30.7% on the low-fanout high_accept_rect_f8 workload (266.1 to 184.3 ms).

### 5.6 Cost and Sensitivity Analysis

#### 5.6.1 Read Frequency and Query Geometry

Comparing high_accept_f32 (640 full reads) against high_accept_f32_r16 (40 full reads) in Table 5 exposes where each strategy concentrates work. Reducing full-snapshot frequency by 16$\times$ lowers B0's median time by 86.0% (2,266.0 → 317.6 ms) and B2's by 42.5% (12,630.3 → 7,259.9 ms), whereas B1 barely moves (1,595.5 → 1,579.9 ms) because its bottleneck is update-time query recomputation. Method C keeps both update and read paths lightweight, dropping from 236.6 ms to 176.2 ms.

#### 5.6.2 Feldera Adapter Cost Breakdown

Table 7 breaks down B2's lifecycle latency across the thirteen small-workload groups. Each online update traverses four SQLite FULL transactions, HTTP ingress into Feldera, and completion-token synchronization, accounting for 6,969.9–8,402.2 ms of median update time across groups; completion waiting contributes 602.8–765.8 ms (of which 10.1–50.5 ms is actual sleep under a 10 ms polling interval). Full-snapshot retrieval adds 293.2–5,156.1 ms depending on read frequency. On restart, replaying the entire accepted log to rebuild the Feldera pipeline takes 8.47–9.99 s across groups.

**Table 7.** B2 lifecycle cost breakdown across the thirteen small-workload groups (min and max of group medians, in ms). Completion waiting is included within online updates, and actual sleeps within waiting.

| Component | Minimum group median (ms) | Maximum group median (ms) |
|---|---:|---:|
| Setup | 1733.1 | 2420.9 |
| Online updates | 6969.9 | 8402.2 |
| Online complete-output reads | 293.2 | 5156.1 |
| Completion wait | 602.8 | 765.8 |
| Actual sleep | 10.1 | 50.5 |
| Shutdown | 66.6 | 71.0 |
| Recovery | 8472.5 | 9986.1 |
| Recovery shutdown | 65.1 | 70.6 |


#### 5.6.3 Interface, Persistence, and Batching

Table 8 reports the effects of service interface, durability, and batching on runtime. Moving from direct invocation (CD/ND) to the shared HTTP layer (CH/NH) adds about 150–180 ms to B0 and C; for B1, the increase ranges from 182 to 227 ms across the two workloads and persistence paths. Batching reduces B2's per-event service-boundary overhead. Under CH, with reads every 256 arrivals and the same workloads, increasing the batch size from 1 to 256 reduces B2's median latency by 93.5% on high_accept_f32 (5,579.3 to 364.5 ms); the B2/C ratio falls from 12.59$\times$ to 1.36$\times$. On high_accept_rect_f8, latency falls by 93.7% (5,485.4 to 343.1 ms), and the B2/C ratio falls from 12.03$\times$ to 1.26$\times$. With a short history of 640 events and reads every 256 arrivals, B0 leads C by 3.0–16.3 ms on three of the four CD/ND alignment rows; C is 16.5 ms faster on alignment_high_accept_f32_ND. At higher read frequencies (ND-bridge) or with longer histories (Table 6), C has lower latency.

**Table 8.** Cost-alignment matrix. Online stream time is the median over five measured repetitions (ms). Alignment and batching rows read every 256 arrivals; bridge rows read every arrival.

| Condition | Profile | B0 | B1 | C | B2 |
|---|---|---:|---:|---:|---:|
| alignment_high_accept_f32_CD | CD | 281.1 | 966.5 | 284.1 | 5,261.7 |
| alignment_high_accept_f32_CH | CH | 449.3 | 1,193.0 | 443.2 | 5,579.3 |
| alignment_high_accept_f32_ND | ND | 299.8 | 1,590.7 | 283.3 | 5,953.0 |
| alignment_high_accept_f32_NH | NH | 473.6 | 1,800.4 | 461.1 | 6,220.8 |
| alignment_high_accept_rect_f8_CD | CD | 290.4 | 327.1 | 301.2 | 5,278.1 |
| alignment_high_accept_rect_f8_CH | CH | 456.6 | 509.4 | 456.1 | 5,485.4 |
| alignment_high_accept_rect_f8_ND | ND | 301.7 | 366.1 | 318.0 | 5,957.9 |
| alignment_high_accept_rect_f8_NH | NH | 471.0 | 548.4 | 466.8 | 6,245.2 |
| batching_high_accept_f32_b16 | CH | 293.9 | 396.4 | 286.5 | 699.3 |
| batching_high_accept_f32_b256 | CH | 284.1 | 291.1 | 267.3 | 364.5 |
| batching_high_accept_rect_f8_b16 | CH | 295.6 | 315.5 | 296.9 | 727.2 |
| batching_high_accept_rect_f8_b256 | CH | 283.0 | 283.0 | 272.0 | 343.1 |
| bridge_high_accept_f32 | ND | 2,059.7 | 1,629.2 | 315.5 | 9,848.1 |
| bridge_high_accept_rect_f8 | ND | 796.8 | 398.1 | 309.1 | 9,715.7 |

### 5.7 Scope and Limitations

**Workload coverage.** The workloads combine real surface-reflectance and Fmask values from one HLS acquisition with synthetic revision histories. Evaluation across multiple tiles and naturally occurring reprocessing traces would show how the measured costs extend to operational archives. The current formulation fixes the universe, geometry, bucket mapping, and query memberships for each run; dynamic geometries and query extents are natural extensions.

**Operational behavior.** Five measured repetitions report medians and observed ranges across the experimental matrix. Longer continuous runs would characterize extreme tail latencies such as p99.9. Recovery tests cover process termination and reconstruction from the committed input log. Bounded log compaction, deduplication-state expiration, native-engine checkpoints, and host-level power-loss testing remain extensions for long-running deployments. The reported ratios measure end-to-end latency under matched persistence, HTTP, batching, and complete-snapshot profiles.


## 6. Conclusion

EvidenceStream maintains coverage-aware aggregates as observations are revised, retracted, relocated, or re-screened. Separating ungated pair state from quality decisions lets the system represent valid zeros, missing observations, and excluded values distinctly; reverse-membership delta propagation updates overlapping queries without rescanning their memberships.

All four implementations matched on 33,060 complete-output checks across thirteen frozen workloads and passed log-based restart recovery. Under matched HTTP, batching, and durable-logging profiles, C had the lowest median online latency across eleven scale conditions, with baseline-to-C ratios of 1.11–7.08 for full SQL, 1.02–1.59 for indexed partition recomputation, and 1.28–1.42 for Feldera. C's 2.40–2.60 s range across the scale matrix is consistent with durable admission and per-event logging dominating latency under the tested profile; the commit path was not isolated as a separate cost. Future work includes operational revision traces, bounded log compaction, and dynamic query geometries.

## Data and Code Availability

The public supplementary repository at \url{https://github.com/dominodu0828/evidencestream-pvldb2027-artifact} contains the source code, frozen HLS-derived inputs, workload definitions, experimental protocols, dependency locks, and reproduction scripts. It also archives the correctness matrix, per-run execution receipts and raw measurements, and independent audit reports with SHA-256 manifests. The repository README documents the Linux x86-64 and pinned Feldera requirements and the reproduction workflow. A DOI-backed archival snapshot will accompany the publication release.

## References

[1] P. Carbone, A. Katsifodimos, S. Ewen, V. Markl, S. Haridi, and K. Tzoumas, “Apache Flink: Stream and batch processing in a single engine,” *IEEE Data Eng. Bull.*, vol. 38, no. 4, pp. 28–38, 2015.
[2] A. Arasu, S. Babu, and J. Widom, “The CQL continuous query language: Semantic foundations and query execution,” *VLDB J.*, vol. 15, pp. 121–142, 2006, doi: 10.1007/s00778-004-0147-z.
[3] M. Budiu, L. Ryzhyk, G. Zellweger, B. Pfaff, L. Suresh, S. Kassing, A. Gyawali, M. Budiu, T. Chajed, F. McSherry, and V. Tannen, “DBSP: Automatic incremental view maintenance for rich query languages,” *VLDB J.*, vol. 34, Art. no. 39, 2025, doi: 10.1007/s00778-025-00922-y.
[4] Apache Software Foundation, “Dynamic tables,” Apache Flink documentation. [Online]. Available: https://nightlies.apache.org/flink/flink-docs-stable/docs/dev/table/concepts/dynamic_tables/. Accessed: Nov. 27, 2026.
[5] Feldera, “Materialized tables and views,” product documentation. [Online]. Available: https://docs.feldera.com/sql/materialized/. Accessed: Nov. 26, 2026.
[6] A. Gupta and I. S. Mumick, “Maintenance of materialized views: Problems, techniques, and applications,” *IEEE Data Eng. Bull.*, vol. 18, no. 2, pp. 3–18, 1995.
[7] A. Gupta, I. S. Mumick, and V. S. Subrahmanian, “Maintaining views incrementally,” in *Proc. 1993 ACM SIGMOD Int. Conf. Management of Data*, 1993, pp. 157–166, doi: 10.1145/170035.170066.
[8] H. Gupta, V. Harinarayan, A. Rajaraman, and J. D. Ullman, “Index selection for OLAP,” in *Proc. 13th Int. Conf. Data Engineering*, 1997, pp. 208–219, doi: 10.1109/ICDE.1997.581755.
[9] T. Imieliński and W. Lipski, Jr., “Incomplete information in relational databases,” *J. ACM*, vol. 31, no. 4, pp. 761–791, 1984, doi: 10.1145/1634.1886.
[10] C. Koch, Y. Ahmad, O. Kennedy, M. Nikolic, A. Nötzli, D. Lupei, and A. Shaikhha, “DBToaster: Higher-order delta processing for dynamic, frequently fresh views,” *VLDB J.*, vol. 23, no. 2, pp. 253–278, 2014, doi: 10.1007/s00778-013-0348-4.
[11] Materialize, “Views and materialized views,” product documentation. [Online]. Available: https://materialize.com/docs/fundamentals/concepts/views/. Accessed: Nov. 27, 2026.
[12] F. McSherry, D. G. Murray, R. Isaacs, and M. Isard, “Differential dataflow,” in *Proc. 7th Biennial Conf. Innovative Data Systems Research (CIDR)*, 2013.
[13] D. G. Murray, F. McSherry, R. Isaacs, M. Isard, P. Barham, and M. Abadi, “Naiad: A timely dataflow system,” in *Proc. 24th ACM Symp. Operating Systems Principles*, 2013, pp. 439–455, doi: 10.1145/2517349.2522738.
[14] NASA HLS Science Team, “Harmonized Landsat and Sentinel-2 (HLS) data products,” product documentation (including QA-layer Table 4). [Online]. Available: https://hls.gsfc.nasa.gov/data-products/. Accessed: Nov. 26, 2026.
[15] NEXMark Project, “Benchmarks for queries over continuous data streams,” GitHub repository. [Online]. Available: https://github.com/nexmark/nexmark. Accessed: Nov. 26, 2026.
[16] PostgreSQL Global Development Group, “Aggregate functions,” PostgreSQL documentation. [Online]. Available: https://www.postgresql.org/docs/current/functions-aggregate.html. Accessed: Nov. 27, 2026.
[17] P. Tucker, K. Tufte, V. Papadimos, and D. Maier, “NEXMark – A Benchmark for Queries over Data Streams,” draft benchmark specification. [Online]. Available: https://datalab.cs.pdx.edu/niagara/pstream/nexmark.pdf. Accessed: Nov. 27, 2026.
[18] Z. Zhu, S. Wang, and C. E. Woodcock, “Improvement and expansion of the Fmask algorithm: Cloud, cloud shadow, and snow detection for Landsats 4–7, 8, and Sentinel 2 images,” *Remote Sens. Environ.*, vol. 159, pp. 269–277, 2015, doi: 10.1016/j.rse.2014.12.014.

## Appendix A. Reproduction artifact structure

The artifact package is organized into `src/`, `data/`, `experiments/`, `tests/`, and `raw_archives/`, with `README_Reproduction.md` at the root. The guide lists runtime and resource requirements and the commands for correctness, cost-alignment, and scale experiments. Each run writes to a new directory and preserves the supplied reference evidence.

