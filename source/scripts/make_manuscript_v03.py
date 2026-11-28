"""Create manuscript v0.3 from v0.2 by targeted replacements (addendum integration).

Writes a NEW file; v0.2 and the review ZIP are not modified.
"""
import hashlib, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
src = ROOT / 'paper_draft_v1_20261119' / '01_Manuscript_EN.md'
s = src.read_text(encoding='utf-8')
n_replacements = 0

def rep(old, new):
    global s, n_replacements
    assert old in s, 'NOT FOUND: ' + old[:80]
    s = s.replace(old, new)
    n_replacements += 1

# 1. Header + draft status
rep("**Working manuscript v0.2 — 19 November 2026 — for technical review**",
    "**Working manuscript v0.3 — 20 November 2026 — for technical review**")
rep("A V2 exact-input and timing harness has been implemented and smoke-tested, but the full revised performance matrix has not been run. Proposed extensions are explicitly separated from implemented mechanisms.",
    "A revised V2 protocol has since produced exact-input correctness coverage for all six frozen workloads and a completed three-method performance matrix with complete serialized outputs and separated setup, online, shutdown, and recovery intervals. A mature incremental-engine baseline has not been executed, and the corrected measurements do not establish an algorithmic advance. Proposed extensions are explicitly separated from implemented mechanisms.")

# 2. Abstract
rep("The preliminary timing study does not support comparative performance conclusions because its workloads were not linked to exact-input correctness coverage and its reported end-to-end interval included recovery. We present the semantics, reference maintenance rules, evidence limits, and the comparison needed to determine whether coverage-aware maintenance warrants further algorithmic development.",
    "A separate exact-input verification covers all six frozen performance workloads, with 11,538 successful checks including initial snapshots and oracle self-comparisons. Under the revised protocol, the three reference implementations were measured with complete serialized outputs and separate setup, online, shutdown, and recovery intervals. Cell-state delta propagation achieved the lowest median online time in each of the six small workloads, although repeat-to-repeat variation was substantial in several cases. A mature incremental-engine comparison remains unavailable, so these measurements do not establish an algorithmic advance or an advantage over mature IVM systems. We present the semantics, reference maintenance rules, evidence limits, and the comparison needed to determine whether coverage-aware maintenance warrants further algorithmic development.")

# 3. Section 4.1 revision note
rep("The v0.2 revision added a functional regression, one exact-input correctness run, and a single-method V2 harness smoke test; it did not execute a revised performance matrix or B2.",
    "The v0.2 revision added a functional regression, one exact-input correctness run, and a single-method V2 harness smoke test. The v0.3 revision replaces the preliminary performance findings of Section 4.3 with the completed six-workload exact-input verification and three-method V2 matrix, and adds a corrected B2 integration contract; B2 has not been compiled or executed.")

# 4. Section 4.3: V2 evidence first, historical V1 retained as diagnostic
old_43 = """An artifact audit found that none of the six performance inputs matched a frozen workload in the cited correctness run when comparing universe, query membership, and ordered events. The performance runner attached the latest correctness run identifier without verifying exact workload coverage. Its recovery comparison checked a method against its own pre-recovery answer, not against an independent oracle for the performance workload. Accordingly, the existing functional results cannot be used as automatic correctness certification for the timing inputs.

The timing boundary also changes the interpretation of the measurements. The reported E2E interval began before setup and ended after recovery and a second close. Routine read timings excluded the canonical serialization promised by the protocol, and the final snapshot was read an additional time even when the last event already triggered a read. The runner removed per-repetition raw files, limiting independent reconstruction of the timing statistics. Table 2 illustrates the consequence of the interval mismatch, rather than reporting a validated method comparison.

**Table 2. Diagnostic decomposition of the existing high-fanout CSV.** Values are medians across five repetitions for the 640-arrival, fanout-31 scenario. Each column is aggregated separately and need not add to another column. The update-plus-read column is a diagnostic sum of recorded components, not a corrected online E2E measurement. Exact-input correctness and complete output costs remain unresolved.

| Method | Previously reported E2E (ms) | Recorded update + read (ms) | Recorded recovery (ms) |
|---|---:|---:|---:|
| B0 | 4,448.7 | 4,335.7 | 20.4 |
| B1 | 5,337.0 | 3,060.7 | 2,193.2 |
| C | 954.8 | 850.4 | 26.8 |

The apparent B1-versus-B0 ordering depends on including B1's substantial replay recovery cost. We therefore withdraw the interpretation that this table establishes worse online execution for B1. We likewise do not use C's lower recorded values to claim a validated speedup. A separate scale probe labeled 500, 2,000, and 8,000 used databases containing the same 324 distinct events; it cannot support a scaling conclusion. These qualifications affect the central comparative claim and are retained in the main text."""
new_43 = """#### 4.3.1 Exact-input verification and revised three-method measurements

The revised performance experiment uses the same six frozen workload files as the historical V1 study. Each contains 640 arrivals. Before timing, B0, B1, and C were evaluated against the independent B0 SQL output at every arrival, with an additional initial snapshot per method. All arrivals were newly accepted; there were no replayed or rejected events in these timing inputs. The verification record contains 11,538 comparisons with no mismatch. Input bytes, ordered events, fixed universe and query membership, semantics, and implementation hashes bind this coverage to the measured run. This repairs the input-coverage gap in the historical V1 evidence without retroactively validating the old timings.

Each scenario and method was executed in a separate process with a fresh database for one warmup and five measured repetitions. The method order rotated with repetition. All scheduled reads returned and serialized the full query output. The five every-arrival scenarios therefore made 640 reads each, and the every-16-arrivals scenario made 40 reads, with the final read at arrival 640. Setup, shutdown, recovery, and recovery shutdown were timed outside the online interval. Original per-repetition logs, outputs, timing samples, metrics, and databases were retained.

**Table 2. V2 online time in milliseconds, median [minimum, maximum] over five measured repetitions.** The ranges are observed ranges, not confidence intervals. The measurements describe these small inputs and the current Python/SQLite implementations under the D1 durable-input guarantee. They do not include B2.

| Workload | B0 | B1 | C |
|---|---:|---:|---:|
| qa_excluded_f4 | 2174 [2136, 3262] | 1132 [1110, 1295] | 926 [896, 3103] |
| mixed_f4 | 2326 [2210, 2543] | 1374 [1171, 1545] | 953 [913, 4050] |
| high_accept_f4 | 2894 [2213, 3665] | 1725 [1161, 1951] | 1120 [875, 1763] |
| high_accept_f32 | 4747 [4719, 5322] | 3622 [3396, 4366] | 961 [926, 1136] |
| high_accept_f32_r16 | 1142 [1092, 1282] | 3282 [3191, 3669] | 1019 [880, 2911] |
| nodata_edge_shuffle | 2163 [2102, 2589] | 1250 [1086, 2127] | 1050 [919, 1826] |

C had the lowest median in all six scenarios. This is a median ordering, not a claim that it won every repetition or has stable tail performance. For example, C's mixed-acceptance measurements ranged from 913 to 4050 ms. Five repetitions and the available environment records do not establish the cause of this variation or statistical significance.

The two high-fanout workloads share their input events and query membership while changing the full-output read interval. B0's median decreased from 4747 to 1142 ms as reads became less frequent, narrowing the median gap to C. B1 retained substantial update-side work: its median of per-repetition update medians was 5.0522 ms in the every-arrival case, while its separately measured median recovery time was 2323.9 ms. These observations are consistent with the implementations' placement of recomputation on reads or updates. They do not demonstrate a new adaptive policy; all reads still request all queries.

A subsequent record audit rechecked 58,320 scheduled outputs against the frozen oracle and 127,440 timing samples across all 108 child processes, including warmups. The output hashes, read schedules, component sums, and reported medians matched the retained records. This was an audit of saved evidence, not an additional engine experiment or a new correctness proof.

#### 4.3.2 Historical V1 evidence, retained as a diagnostic

The preliminary V1 run used the same six workloads but suffered three defects: none of its performance inputs matched a frozen workload in the cited correctness run; its reported E2E interval began before setup and ended after recovery and a second close; and its routine read timings excluded the canonical serialization, with per-repetition raw files removed by the runner. **Table 3** illustrates the interval mismatch in that historical record; it is not a validated comparison and is superseded by Table 2 for all comparative readings.

**Table 3. Diagnostic decomposition of the historical V1 high-fanout record (superseded).** Values are medians across five repetitions for the 640-arrival, fanout-31 scenario. Each column is aggregated separately and need not add to another column.

| Method | Previously reported E2E (ms) | Recorded update + read (ms) | Recorded recovery (ms) |
|---|---:|---:|---:|
| B0 | 4,448.7 | 4,335.7 | 20.4 |
| B1 | 5,337.0 | 3,060.7 | 2,193.2 |
| C | 954.8 | 850.4 | 26.8 |

A separate scale probe labeled 500, 2,000, and 8,000 used databases containing the same 324 distinct events; it cannot support a scaling conclusion. The historical defects motivate the V2 protocol; they are not attributed to the V2 measurements."""
rep(old_43, new_43)

# 5. Section 4.4
rep("B2 is planned as a Feldera implementation of the same relation. It has not been run.",
    "B2 is planned as a Feldera implementation of the same relation. It has not been compiled or executed. A written integration contract (v2) fixes version selection, idempotency and full-history version-occupancy rejection, atomic admission, a three-state retry model (logged, accepted, visible) with an explicit pipeline-generation and rebuild rule, and machine-readable minimal acceptance fixtures that have been validated for executability against the three reference methods. The accompanying SQL draft is uncompiled, its materialization choices are explicitly left to the pinned engine version, and the contract must not be described as ready for acceptance until an adapter passes the fixtures and the frozen-input coverage.")
rep("The V2 protocol and harness now require exact-input coverage before timing, separate setup, online stream, shutdown, and recovery intervals, and canonical serialization at every scheduled read. Output evidence is compared with the frozen B0 oracle outside the timed stream, and raw per-repetition files are retained. A smoke test on one 640-arrival input produced the expected 40 scheduled reads and matched the oracle and recovery output. This was a harness check, not a performance result: the six-workload V2 matrix has not been run.",
    "The V2 protocol and harness require exact-input coverage before timing, separate setup, online stream, shutdown, and recovery intervals, and canonical serialization at every scheduled read. Output evidence is compared with the frozen B0 oracle outside the timed stream, and raw per-repetition files are retained. The three-method matrix under this protocol is now complete (Section 4.3.1); B2 remains the missing fourth member.")

# 6. Discussion
rep("The candidate currently applies conventional deltas, and its apparent timing benefit has plausible explanations unrelated to a new algorithm: query-wide rescans in B1, different execution layers, incomplete output costs, and recovery included in the reported E2E interval. Matching a mature engine and repairing the measurement boundary are therefore necessary to distinguish a substantive opportunity from implementation constants.",
    "The candidate currently applies conventional deltas. The corrected measurements now separate setup, online, shutdown, and recovery intervals, serialize every scheduled read completely, and bind the timing inputs to exact-input coverage, so the earlier measurement-boundary defects no longer explain the ordering. Plausible non-algorithmic explanations remain: query-wide rescans in B1, implementation-language constants across engines, and the absence of any mature-engine comparison. Matching a mature engine is therefore necessary to distinguish a substantive opportunity from implementation constants.")

# 7. Conclusion
rep("The available verification record supports the contract over finite synthetic and real-snapshot-derived workloads. The abstract recurrence follows ordinary incremental maintenance principles. The mature baseline and corrected performance evaluation remain outstanding, so no algorithmic or systems-performance advantage is established in this draft.",
    "The available verification record supports the contract over finite synthetic and real-snapshot-derived workloads, and a corrected same-input three-reference comparison with complete serialized outputs now exists. The abstract recurrence follows ordinary incremental maintenance principles. The corrected measurements support a bounded implementation-cost observation on small inputs; the mature baseline remains outstanding, so no algorithmic or systems-performance advantage is established in this draft.")

# 8. Data availability
rep("The review package contains the manuscript, source and test snapshots, selected data/protocol manifests, correctness records, preliminary timing records, and the subsequent audit.",
    "The review package contains the manuscript, source and test snapshots, selected data/protocol manifests, correctness records, the preliminary timing records and their audit (historical), the completed V2 exact-input coverage and three-method matrix, and the V2 record audit.")

out = ROOT / 'paper_draft_v1_20261119' / '01_Manuscript_EN_v0.3_20261120.md'
out.write_text(s, encoding='utf-8')
print('replacements:', n_replacements)
print('written:', out.name, out.stat().st_size, 'bytes, sha256[:16]=',
      hashlib.sha256(out.read_bytes()).hexdigest()[:16])
