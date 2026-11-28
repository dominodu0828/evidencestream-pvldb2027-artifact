"""Create manuscript v0.4 from v0.3: integrate the fix1 controlled-template matrix.

Writes a NEW file; v0.3, v0.2, and the review archives are not modified.
"""
import hashlib, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
src = ROOT / 'paper_draft_v1_20261119' / '01_Manuscript_EN_v0.3_20261120.md'
s = src.read_text(encoding='utf-8')
n = 0

def rep(old, new):
    global s, n
    assert old in s, 'NOT FOUND: ' + old[:80]
    s = s.replace(old, new, 1)
    n += 1

rep("**Working manuscript v0.3 — 20 November 2026 — for technical review**",
    "**Working manuscript v0.4 — 22 November 2026 — for technical review**")

rep("A revised V2 protocol has since produced exact-input correctness coverage for all six frozen workloads and a completed three-method performance matrix with complete serialized outputs and separated setup, online, shutdown, and recovery intervals. A mature incremental-engine baseline has not been executed, and the corrected measurements do not establish an algorithmic advance. Proposed extensions are explicitly separated from implemented mechanisms.",
    "Revised V2 protocols have since produced exact-input correctness coverage for the six historical frozen workloads and for seven controlled-template workloads, and two completed three-method performance matrices with complete serialized outputs and separated setup, online, shutdown, and recovery intervals. A mature incremental-engine baseline has not been executed, and the corrected measurements do not establish an algorithmic advance. Proposed extensions are explicitly separated from implemented mechanisms.")

rep("Cell-state delta propagation achieved the lowest median online time in each of the six small workloads, although repeat-to-repeat variation was substantial in several cases. A mature incremental-engine comparison remains unavailable, so these measurements do not establish an algorithmic advance or an advantage over mature IVM systems.",
    "Cell-state delta propagation achieved the lowest median online time in every workload of both matrices — six historical frozen workloads and seven controlled-template workloads that share one event template across quality slices — although repeat-to-repeat variation was substantial in several cases. A mature incremental-engine comparison remains unavailable, so these measurements do not establish an algorithmic advance or an advantage over mature IVM systems.")

rep("The v0.3 revision replaces the preliminary performance findings of Section 4.3 with the completed six-workload exact-input verification and three-method V2 matrix, and adds a corrected B2 integration contract; B2 has not been compiled or executed.",
    "The v0.3 revision replaced the preliminary performance findings of Section 4.3 with the completed six-workload exact-input verification and three-method V2 matrix, and added a corrected B2 integration contract. The v0.4 revision adds a second matrix over seven controlled-template workloads (Section 4.3.2, Table 3); B2 has not been compiled or executed.")

# insert 4.3.2 before the historical subsection, renumber historical to 4.3.3 / Table 4
old_hist_header = """#### 4.3.2 Historical V1 evidence, retained as a diagnostic"""
new_block = """#### 4.3.2 Controlled-template workloads and the seven-scenario matrix

A subsequent workload generator revision froze seven new inputs whose revision streams instantiate a single event template — one seeded operation sequence over abstract entity and position slots — across all quality slices, with per-slice value instantiation only. The template seed is independent of patch, fanout, and query layout, so the four fixed-fanout scenarios share one normalized revision sequence, the two fanout-31 scenarios share it with the fixed-fanout scenarios, and cross-slice comparisons vary the quality distribution and query set rather than the event structure. The generator records, for every arrival of the final frozen order, separate classification dimensions (version effectiveness, raw state change, position change, gated contribution change, query output change), each defined as a before/after comparison over affected pairs and validated against the B0 oracle's per-arrival outputs; a same-cell same-value version bump, a change at a pair covered by no query, and an in-query cancellation where cell contributions change while every query aggregate is preserved are documented as explicit counterexamples.

All seven inputs passed the same exact-input verification before timing: 13,257 complete-output comparisons with no mismatch, with every arrival newly accepted (six scenarios of 640 arrivals and the NoData scenario of 572). The matrix protocol is identical to Section 4.3.1: one warmup and five measured repetitions per scenario and method, separate processes with fresh databases, rotated method order, complete serialized reads, and online intervals excluding setup, shutdown, and recovery.

**Table 3. Controlled-template (fix1) online time in milliseconds, median [minimum, maximum] over five measured repetitions.** The observations and their limits are those of Table 2; in addition, the NoData workload contains 572 arrivals because the shared template length is fixed while its initial population is smaller. These measurements do not include B2.

| Workload | B0 | B1 | C |
|---|---:|---:|---:|
| qa_excluded_f4 | 2323 [1992, 2554] | 1379 [982, 1557] | 890 [807, 1061] |
| mixed_f4 | 2693 [2225, 3820] | 1250 [906, 1364] | 972 [830, 1033] |
| high_accept_f4 | 1788 [1598, 1932] | 945 [848, 1049] | 749 [730, 807] |
| high_accept_f32 | 4230 [3707, 4517] | 2807 [2639, 3100] | 775 [740, 799] |
| high_accept_f32_r16 | 901 [896, 925] | 2736 [2526, 2980] | 730 [686, 802] |
| nodata_edge_shuffle | 1426 [1368, 1544] | 780 [767, 806] | 650 [644, 702] |
| high_accept_rect_f8 | 1621 [1598, 1822] | 804 [787, 813] | 742 [728, 781] |

C again had the lowest median in every scenario. The seventh workload replaces periodic query membership with contiguous rectangular masks (mean reverse-membership fanout 2.1, maximum 6): B1's per-event full recomputation of affected queries becomes competitive there (804 versus C's 742 ms), which is consistent with the structural cost model — B1's disadvantage grows with fanout — and does not by itself support any adaptive-selection claim, since all reads still request all queries. Reducing read frequency (high_accept_f32_r16) again lowered B0's median to 901 ms while B1 remained at 2736 ms because its cost is on the update side.

#### 4.3.3 Historical V1 evidence, retained as a diagnostic"""
rep(old_hist_header, new_block)

rep("""**Table 3. Diagnostic decomposition of the historical V1 high-fanout record (superseded).**""",
    """**Table 4. Diagnostic decomposition of the historical V1 high-fanout record (superseded).**""")

rep("""**Table 3** illustrates the interval mismatch in that historical record; it is not a validated comparison and is superseded by Table 2 for all comparative readings.""",
    """**Table 4** illustrates the interval mismatch in that historical record; it is not a validated comparison and is superseded by Tables 2 and 3 for all comparative readings.""")

rep("The three-method matrix under this protocol is now complete (Section 4.3.1); B2 remains the missing fourth member.",
    "The three-method matrix under this protocol is complete for both the historical frozen workloads (Section 4.3.1) and the controlled-template workloads (Section 4.3.2); B2 remains the missing fourth member.")

rep("The candidate currently applies conventional deltas. The corrected measurements now separate setup, online, shutdown, and recovery intervals, serialize every scheduled read completely, and bind the timing inputs to exact-input coverage, so the earlier measurement-boundary defects no longer explain the ordering. Plausible non-algorithmic explanations remain: query-wide rescans in B1, implementation-language constants across engines, and the absence of any mature-engine comparison. Matching a mature engine is therefore necessary to distinguish a substantive opportunity from implementation constants.",
    "The candidate currently applies conventional deltas. The corrected measurements now separate setup, online, shutdown, and recovery intervals, serialize every scheduled read completely, and bind the timing inputs to exact-input coverage, so the earlier measurement-boundary defects no longer explain the ordering; the controlled-template matrix additionally holds the event stream constant across quality slices and shows the same median ordering with B1's disadvantage concentrated at high fanout. Plausible non-algorithmic explanations remain: query-wide rescans in B1, implementation-language constants across engines, and the absence of any mature-engine comparison. Matching a mature engine is therefore necessary to distinguish a substantive opportunity from implementation constants.")

rep("The available verification record supports the contract over finite synthetic and real-snapshot-derived workloads, and a corrected same-input three-reference comparison with complete serialized outputs now exists. The abstract recurrence follows ordinary incremental maintenance principles. The corrected measurements support a bounded implementation-cost observation on small inputs; the mature baseline remains outstanding, so no algorithmic or systems-performance advantage is established in this draft.",
    "The available verification record supports the contract over finite synthetic and real-snapshot-derived workloads, and corrected same-input three-reference comparisons with complete serialized outputs now exist for two workload families. The abstract recurrence follows ordinary incremental maintenance principles. The corrected measurements support a bounded implementation-cost observation on small inputs; the mature baseline remains outstanding, so no algorithmic or systems-performance advantage is established in this draft.")

rep("The review package contains the manuscript, source and test snapshots, selected data/protocol manifests, correctness records, the preliminary timing records and their audit (historical), the completed V2 exact-input coverage and three-method matrix, and the V2 record audit.",
    "The review package contains the manuscript, source and test snapshots, selected data/protocol manifests, correctness records, the preliminary timing records and their audit (historical), the completed V2 exact-input coverages and three-method matrices for both workload families, the controlled-template generator with per-arrival classification evidence, and the record audits.")

out = ROOT / 'paper_draft_v1_20261119' / '01_Manuscript_EN_v0.4_20261122.md'
out.write_text(s, encoding='utf-8')
print('replacements:', n)
print('written:', out.name, out.stat().st_size, 'bytes, sha256[:16]=',
      hashlib.sha256(out.read_bytes()).hexdigest()[:16])
