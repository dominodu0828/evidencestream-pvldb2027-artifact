"""Create manuscript v0.5 from the frozen v0.4 and audited same-VM evidence."""
import csv
import hashlib
import json
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT/'paper_draft_v1_20261119'
HANDOFF = ROOT/'runs/codex_cloud_handoff_20261123_144725_169483'
BASE = HANDOFF/'final_matrix_received'
OLD = PAPER/'01_Manuscript_EN_v0.4_20261122.md'
NEW = PAPER/'01_Manuscript_EN_v0.5_20261124.md'
assert not NEW.exists()
old_bytes = OLD.read_bytes()
old = old_bytes.decode('utf-8').replace('\r\n','\n')
for name in ('final_matrix_local_review.json','optimized_coverage_local_review.json','final_integration_review.json'):
    assert json.loads((HANDOFF/name).read_bytes())['status'] == 'PASSED'
manifest = json.loads((BASE/'MANIFEST.json').read_bytes())
methods = ['B0_full_sql','B1_indexed_partition','C_delta','B2_feldera']
all_groups, source_rows = {}, []


def checked(relative):
    raw = (BASE/relative).read_bytes()
    m = manifest[relative]
    assert len(raw) == m['bytes'] and hashlib.sha256(raw).hexdigest() == m['sha256']
    return raw


def table(group):
    run = json.loads(checked(group+'/run_manifest.json'))
    rows = list(csv.DictReader(checked(group+'/bench.csv').decode().splitlines()))
    assert len(rows) == len(run['scenarios'])*24
    lines = ['| Workload | B0 | B1 | C | B2 |','|---|---:|---:|---:|---:|']
    all_groups[group] = {}
    for scenario in run['scenarios']:
        cells = []
        for method in methods:
            selected = [r for r in rows if r['scenario']==scenario and r['method']==method and r['warmup']=='0']
            assert len(selected)==5
            all_groups[group][scenario+'/'+method] = selected
            values = [float(r['stream_e2e_ms']) for r in selected]
            lo,med,hi = min(values),statistics.median(values),max(values)
            source_rows.append(dict(group=group,scenario=scenario,method=method,repetitions=5,
                                    median_ms=med,min_ms=lo,max_ms=hi,
                                    source_csv_sha256=manifest[group+'/bench.csv']['sha256']))
            cells.append(f'{med:.1f} [{lo:.1f}, {hi:.1f}]')
        lines.append('| '+scenario+' | '+' | '.join(cells)+' |')
    return '\n'.join(lines)


table2, table3 = table('matrix_old6'),table('matrix_fix1seven')
b2_groups = [v for g in all_groups.values() for k,v in g.items() if k.endswith('/B2_feldera')]
cost_fields = [('Setup','setup_ms'),('Online updates','update_total_ms'),('Online complete-output reads','read_total_ms'),
               ('Completion waiting (within updates)','completion_wait_ms'),('Actual sleeps (within waiting)','completion_sleep_ms'),
               ('Shutdown','shutdown_ms'),('Recovery','recovery_ms'),('Recovery shutdown','recovery_shutdown_ms')]
cost_lines = ['| Component | Minimum group median (ms) | Maximum group median (ms) |','|---|---:|---:|']
cost_rows = []
for label,field in cost_fields:
    values=[statistics.median(float(r[field]) for r in rows) for rows in b2_groups]
    cost_rows.append(dict(component=field,min_group_median_ms=min(values),max_group_median_ms=max(values)))
    cost_lines.append(f'| {label} | {min(values):.3f} | {max(values):.3f} |')
table4='\n'.join(cost_lines)

abstract = '''Spatiotemporal aggregates can change when measurements are revised or when their quality acceptance changes. A numerical sum alone does not distinguish a valid zero from absent or excluded contributions. We study exact maintenance of observation count, observed partial sum, and coverage over fixed cell–time memberships under versioned corrections, retractions, relocation, and quality declarations. EvidenceStream specifies this contract and implements persistent SQL reconstruction, indexed affected-partition recomputation, and cell-state delta propagation, together with a Feldera baseline that maintains the same relation. A same-environment verification over thirteen frozen workloads produced 33,060 complete-output checks without a mismatch. The workloads use spatial and quality distributions from one HLS acquisition with synthetic revision histories. In two four-method matrices, each with one warmup and five measured repetitions per workload and method, cell-state delta propagation had the lowest median online cost in all thirteen scenarios. These measurements include complete serialized outputs and separate online processing from setup and recovery. The Feldera adapter, however, performs additional durable acknowledgment transactions and HTTP operations; the observed ordering does not isolate the cost of incremental computation. The resulting artifact establishes finite agreement under an explicit event contract and measures the costs of the tested implementations. Determining an algorithmic advantage requires comparisons that control interface and batching costs and vary workload scale.'''

s = old.replace('**Working manuscript v0.4 — 22 November 2026 — for technical review**',
                '**Working manuscript v0.5 — 24 November 2026 — for technical review**')
start=s.index('**Draft status.**');end=s.index('## Abstract',start)
s=s[:start]+'''**Draft status.** The fixed-version Feldera baseline has now been compiled, executed, and evaluated alongside B0, B1, and C on the same Linux VM. This revision incorporates the audited four-method results and replaces deployment-pending statements. It remains a research draft: the measurements establish complete-adapter costs on small inputs, not an algorithmic advantage or submission readiness. Earlier Windows results and invalid preliminary timings are retained separately in the historical appendix.

'''+s[end:]
start=s.index('## Abstract');end=s.index('**Keywords:**',start)
s=s[:start]+'## Abstract\n\n'+abstract+'\n\n'+s[end:]
old_intro='''EvidenceStream currently serves as a reference implementation and evaluation framework for this question. Its contract fixes query membership and the meaning of coverage, rejects conflicting revisions, and distinguishes a zero-valued observation from a missing or excluded contribution. Three implementations exercise different maintenance choices while using durable event logs. The empirical record establishes finite correctness agreement and provides real spatial inputs for future comparisons. It also exposes evaluation defects that prevent the preliminary timings from establishing an advantage.'''
new_intro='''EvidenceStream serves as a reference implementation and evaluation framework for this question. Its contract fixes query membership and the meaning of coverage, rejects conflicting revisions, and distinguishes a zero-valued observation from a missing or excluded contribution. Three reference implementations exercise different maintenance choices, and a fourth implementation uses Feldera to maintain the same relation. All four retain durable accepted-input logs and return complete query snapshots. Their agreement on frozen workloads supports the implemented contract within the tested domain; the same-VM measurements expose the importance of interface and acknowledgment costs when interpreting an incremental-engine comparison.'''
assert old_intro in s;s=s.replace(old_intro,new_intro)
s=s.replace('Both B1 and C rebuild their state from committed history. The guarantee should therefore',
'''Both B1 and C rebuild their state from committed history. B2 uses an external incremental pipeline with a materialized output relation and reconstructs it from its own accepted-input log on reopen (Section 3.6). The guarantee should therefore''')
insert='''### 3.6 B2: fixed-version Feldera relation and adapter

B2 was implemented with Feldera v0.388.0. The compiled SQL ranks observation events by version within entity and declaration events by version within cell–time pair, filters observation tombstones after version selection, aggregates active observations by pair, applies the quality predicate, and aggregates over fixed query membership. A materialized `query_output` view exposes the complete five-field result for every registered query, including queries with empty membership. The adapter performs admission and conflict checks but does not resolve effective versions or precompute cell contributions outside Feldera.

The adapter separates durable-log acknowledgment, engine-input acceptance, and derived-output visibility. It appends an accepted event and a pending delivery record before ingress, records the returned completion token, and exposes the event prefix only after that token is complete in the matching pipeline deployment. A relocation is submitted as a single observation revision; reads occur after the completed prefix rather than between its induced removal and insertion. Exact replays, conflicting identifiers, and occupied historical version keys follow the contract in Section 2.2. Uncertain delivery outcomes fail closed until recovery.

On reopen, the adapter checks prior delivery state, starts a fresh pipeline generation, restores the fixed configuration, and replays the durable accepted history. The tested runtime disables engine fault tolerance and uses this adapter-level reconstruction; it is not an evaluation of native Feldera checkpoint recovery. Each newly accepted event uses four SQLite FULL transactions to record the raw event and pending state, the durable acknowledgment timestamp, input acceptance, and derived visibility. These extra transactions, HTTP calls, and visibility waits are included in B2's measured costs. B0, B1, and C primarily use one raw-log commit per newly accepted event. The comparison therefore matches the selected durable-input contract without making their physical persistence or interface paths identical.

'''
s=s.replace('## 4. Evaluation and Available Evidence',insert+'## 4. Evaluation and Available Evidence',1)

data_start=old.index('The real input is HLS product')
data_end=old.index('The implemented policy treats',data_start)
data_block=old[data_start:data_end]
evaluation='''## 4. Evaluation and Available Evidence

### 4.1 Environment and input data

The four methods were measured on one Linux VM with a CPU quota of four cores and a memory limit of 16 GiB. The allowed CPU set contained logical CPUs 0–4; this did not increase the four-core quota. Python was 3.12.14 and SQLite was 3.53.1. Feldera was pinned to `0.388.0+7f8e9ee121c4dcb718f857a501d26170faea4f2e`, compiled with the optimized profile, and configured with one dataflow worker, one host, and four HTTP workers. Source, SQL, executable, resource configuration, and runtime bindings were checked before timing. Both workload families used the same binding. The earlier Windows experiments are preserved in the historical appendix and are not combined with these measurements.

'''+data_block+'''The implemented policy treats B04=−9999 as absent and accepts a QA byte f when f≠255, (f & 30)=0, and (f & 192)≠192. Stored integer values are aggregated directly; the sum is not interpreted as a physical regional total. The updated data-verification record contains 43 passing checks covering pixel extraction, georeferencing, source hashes, policy equivalence, and boundary cases. A separate transcription of the archived official QA table resolves the aerosol-label ambiguity: byte 64 denotes low aerosol and byte 128 medium aerosol. Correcting the former label did not change acceptance behavior. A versioned data manifest repairs the earlier path-valued hash fields while preserving the original manifest and the stated limits of timestamp-based provenance. These checks establish consistency of this transformation, not universal suitability of the chosen acceptance policy.

### 4.2 Functional verification and recovery

The three-reference verification suite was rerun on Linux using the original real-data CSV and recorded 17,281 checks without a mismatch across 19 generated workloads and additional focused checks. Complete-output comparisons cover valid zeros, multiple entities at one pair, late versions, replay, declaration changes, tombstones, relocation, and empty queries. Hand-derived expectations supplement the SQL oracle. The suite includes nine process-termination recovery cases, two injected derived-state failures, and four detected faulty variants. These are finite checks with correlated comparisons and shared dependencies, not independent correctness propositions or a proof of implementation correctness.

The optimized B2 adapter passed six frozen acceptance fixtures comprising 29 stepwise checks. Additional directed cases covered declaration-key conflicts, a sum of three billion, cancellation, empty configuration, and normal reopen. Fault tests terminated adapter processes at three delivery boundaries and simulated a lost client reply in a fourth case. The third termination occurred after the engine token was complete but before the local derived-visible acknowledgment was durable. Thus, the observed recovery evidence does not cover the alternative engine-still-pending interleaving, every transaction-interior failure, or host power loss.

Before timing, all four methods were checked at every arrival and at the initial snapshot for each of the thirteen frozen workloads. The historical six-input family produced 15,384 comparisons and the controlled seven-input family 17,676, totaling 33,060 with no mismatch. All 8,252 arrivals were newly accepted. Each of the 52 workload–method pairs also passed a final reopen-output check. Input bytes, event order, universe, queries, semantics, implementation, and runtime binding identify the exact tested domain. Counts include B0 self-comparisons; the oracle is supplemented, not made independent, by adding more methods. A separate local audit reconstructed all 52 output JSONL files byte-for-byte and compared the 8,265 initial/arrival snapshots with the previously retained B0 evidence.

### 4.3 Workloads and measurement protocol

The historical family contains six frozen workloads of 640 arrivals each. They cover quality-excluded, mixed, high-acceptance, and NoData inputs, with periodic synthetic query memberships whose actual reverse fanout is 3 or 31. The scenario names retain their original f4/f32 identifiers. The high-fanout pair uses identical events and membership but requests all-query snapshots after every arrival or every 16 arrivals.

The controlled-template family freezes seven inputs. One seeded sequence over abstract entity and position slots is shared across quality slices, with slice-specific values; generation and shuffle random streams are separated. Six scenarios contain 640 arrivals and the NoData scenario 572 because its initial population is smaller. Per-arrival classifications distinguish effective version changes, raw state changes, relocation, gated contribution changes, and query-output changes. The seventh scenario uses contiguous rectangular masks with mean actual fanout 2.1 and maximum 6; periodic memberships remain as stress cases. Both families derive their spatial and QA distributions from the same acquisition, and all revision histories are synthetic.

Each workload–method pair used a fresh process and database, one warmup, and five measured repetitions. Method order rotated across repetitions; jobs ran serially on the same VM. The two matrices contain 144 and 168 jobs, respectively: 52 warmups and 260 measured jobs in 52 groups. A separate four-job smoke test is excluded. Every scheduled read returned all registered queries and included canonical serialization. Reads occurred at the stated interval and at the final arrival; the every-16 case made 40 reads, every-arrival cases made 640 or 572.

The online interval covers the input stream and its scheduled full outputs. Setup, shutdown, recovery, and recovery shutdown are measured separately. Compilation and the control services were prepared before each matrix; per-job pipeline startup is part of setup. Output comparison and evidence-file writing follow the timed stream. A post-run audit checked 169,248 scheduled outputs and 312 recovery outputs against the bound oracle, the read schedules, and the timing-component arithmetic. A second local audit reproduced these output checks and all reported medians from retained metrics and CSV records. This is evidence verification, not another performance experiment.

### 4.4 Same-VM four-method costs

C had the lowest median online time in each scenario of both workload families (Tables 2 and 3). The comparison describes these implementations under the complete-output and durable-input contract. Five repetitions provide observed variability but do not establish statistical significance, stable tail behavior, or scaling. No Windows/cloud speed ratio is reported.

**Table 2. Historical frozen inputs, rerun with all four methods on the Linux VM.** Online time in milliseconds, median [minimum, maximum] over five measured repetitions; warmups are excluded. Ranges are observed ranges, not confidence intervals. All methods use the same input bytes and read schedule; B2 includes the adapter costs in Section 3.6.

'''+table2+'''

**Table 3. Controlled-template (fix1) inputs on the same Linux VM.** Metric and repetition rules are identical to Table 2. The NoData input has 572 arrivals; other inputs have 640. The rectangular workload controls query geometry but is not a second real dataset.

'''+table3+'''

The read-interval contrast exposes where work is performed. In the controlled high-fanout pair, reducing full reads from 640 to 40 lowered B0's median from 2,266.0 to 317.6 ms and B2's from 12,630.3 to 7,259.9 ms. B1 remained at 1,595.5 and 1,579.9 ms because it recomputes affected query results on updates. This is consistent with the implementations' placement of work; the experiment does not isolate each cause of the elapsed-time difference. In the rectangular case, B1's median was 266.1 ms, compared with 184.3 ms for C. Neither comparison evaluates an adaptive selector, since every scheduled snapshot requests every query.

The B2 ordering cannot be interpreted as a measurement of the Feldera computation kernel alone. Its four FULL transactions, HTTP deployment checks and ingress, complete-result query path, and completion-token handling differ from the three in-process reference paths. These operations are charged to B2 rather than hidden, but their inclusion does not make this an interface-controlled algorithm comparison. Table 4 separates the observed B2 components. The fixed polling interval was 10 ms, yet actual sleeping totaled only 10.092–50.450 ms per stream when expressed as the range of group medians. Multiplying the interval by the number of arrivals would therefore misdescribe the measurements. The present counters do not uniquely apportion the remaining time among HTTP, persistence, and incremental computation.

**Table 4. B2 cost components across the thirteen workload groups.** For each group, first take the median over five measured jobs; the columns give the minimum and maximum of those thirteen medians. They are not the extrema of individual repetitions. Waiting is contained in update time, and sleeping is contained in waiting, so these rows must not be added to their parents. Different columns need not refer to the same workload.

'''+table4+'''

Recovery reconstructs the pipeline from the full accepted history, explaining the operation measured rather than proving a causal breakdown of its duration. No checkpoint-based recovery, history compaction, or recovery scaling was evaluated. For memory, metrics retain separate setup, stream, evidence, shutdown, and recovery phase samples for the client, pipeline, manager, and embedded PostgreSQL. CSV peak-RSS columns are lifecycle maxima; stream memory must be read from the stream phase. Component peaks can occur at different times and count shared pages more than once, so their sum is not a simultaneous memory footprint.

'''
start=s.index('## 4. Evaluation and Available Evidence');end=s.index('## 5. Research Directions',start)
s=s[:start]+evaluation+s[end:]
discussion='''## 7. Discussion

The four-method agreement supports the explicit event contract over the tested prefixes and provides an executable mature-engine realization of the same coverage relation. Retaining ungated numerical state allows a quality change to restore a contribution without re-ingesting the observation, while a fixed denominator separates absent coverage from changes in query extent. These properties organize the model; ordinary change propagation, maintained aggregates, and materialization remain established IVM mechanisms [1–3]. The present prototype does not establish a new maintenance algorithm.

The same-VM result advances the comparison beyond a missing baseline but leaves a different uncertainty: how much of the measured ordering is attributable to maintenance rather than the surrounding implementation. C avoids B1's affected-query rescans, whereas B2 pays an HTTP interface and additional acknowledgment persistence. The cost counters also rule out describing the entire B2 stream as one fixed sleep per arrival. An experiment that matches batching, interface work, and acknowledgment persistence is needed before attributing a residual difference to the maintenance strategy. Such an experiment must retain the same full-output and durability contract; removing charged work from only one method would change the comparison.

The application evidence remains confined to one acquisition. Shared revision templates improve control across QA slices, and contiguous rectangles complement periodic high-overlap memberships, but these controls do not turn synthetic revisions into observed source-version histories. Larger workloads should independently vary history length, effective contribution changes, fanout, and read frequency. That design would test whether structural cost differences persist after fixed interface costs are amortized, rather than merely replicating a small-input timing ratio.

Recovery adds a separate design constraint. All methods retain accepted history, and B2's tested adapter rebuilds its derived state by replay. No bounded-history rule or native engine checkpoint policy has been evaluated. The tested interruption boundaries support the observed reopen behavior but leave engine-pending and power-loss cases unresolved. Any state-retention or checkpoint extension must preserve historical conflict detection and idempotent retries as well as the visible aggregate.

The next discriminating comparison is therefore an interface- and batching-controlled experiment followed by controlled scale variation. If the observed gap disappears, the artifact remains useful as a semantic and evaluation reference without supporting a specialized performance claim. If a residual trade-off persists, it would motivate the distinct materialization hypotheses in Section 5, whose query contract and switching costs still require implementation and evaluation.

## 8. Conclusion

EvidenceStream specifies exact partial-sum and coverage maintenance under revisable observations and quality declarations and realizes the contract in three reference methods and a fixed-version Feldera baseline. Frozen-input verification and same-VM four-method measurements establish finite output agreement and the complete costs of the tested small-workload implementations. Cell-state delta propagation had the lowest median online cost in this domain, but unequal interface and acknowledgment paths prevent attributing that ordering to an algorithmic advantage. The artifact provides a reproducible basis for the more controlled comparison needed to assess coverage-aware maintenance beyond conventional IVM.

## Data and Code Availability

The current local review artifact contains versioned source, fixed inputs, semantics and runtime bindings, the two four-method matrices, and independent audit receipts. The received review package retains per-job commands, process results, metrics, CSV summaries, and lossless representations from which complete scheduled and recovery outputs were restored with matching hashes. The full SQLite databases, per-event timing samples, and service logs remain in a separately retained cloud archive; these raw files have not been independently downloaded and audited on the local review machine. The corrected archive includes both optimized coverage runs, which were absent from the first matrix-only archive. Appendix A identifies both the received evidence and the corrected full archive without claiming that they are the same deliverable.

Original raster files and versioned data manifests remain in the project directory. The corrected manifest records file hashes and the archived QA interpretation while retaining the original manifest and provenance qualifications. Earlier Windows results and invalid preliminary timing records remain available in the historical appendix and are not pooled with the Linux results. No public repository, archive DOI, or publication release is asserted. Author information and a publication release remain to be supplied.

'''
start=s.index('## 7. Discussion');end=s.index('## References',start)
s=s[:start]+discussion+s[end:]
appendix='''
## Appendix A. Review evidence and reproducibility pointers

All paths below are relative to the project root `D:\\PVLDB_2027\\EvidenceStream`. The common evidence directory is `runs/codex_cloud_handoff_20261123_144725_169483/` (abbreviated H below). These paths describe the private review artifact, not a public repository.

| Evidence | Location | Scope |
|---|---|---|
| Model and final implementations | `SEMANTICS_V1.md`, `src/engines.py`, `src/truth_v1.sql`, `src/feldera_adapter.py`, `src/feldera_program.sql` | Event contract, three references, and the executed B2 relation/adapter |
| Final protocol and runtime accounting | `experiments/BENCH_PROTOCOL_V2.md`, `experiments/run_matrix_v2.py`, `experiments/bench_child_v2.py`, `experiments/b2_runtime.py` | Timing boundaries, evidence gates, and component accounting |
| Frozen input families | `experiments/bench_workloads_v1/`, `experiments/bench_workloads_v2_fix1_20261121_233227_178949/` | Exact historical-six and controlled-seven inputs |
| Optimized coverage and binding | `H/optimized_functional_received/`, `H/optimized_functional_restored/` | Original manifests, final source, completion/fault evidence, and hash-restored JSONL |
| Linux regression | `H/matrix_source_received/evidence/linux-regression-run_manifest.json` | 19 workloads, 17,281 checks; original CSV, explicit Linux data-path override |
| Tables 2–3 | `H/final_matrix_received/matrix_old6/bench.csv`, `H/final_matrix_received/matrix_fix1seven/bench.csv` | 312 jobs, of which 260 are measured |
| Table 4 | Same CSV files, B2 rows with `warmup=0` | Range of thirteen per-group medians for each component |
| Independently checked outputs | `H/final_matrix_restored/`, `H/final_matrix_local_review.json`, `H/optimized_coverage_local_review.json` | 169,248 scheduled and 312 recovered outputs; 33,060 coverage checks |
| QA and corrected data manifest | `runs/qa_bit_verify_20261121/table4_transcription.json`, `runs/data_verify_20261121_073451_633441/verify_report.json`, `data/hls_l30_slices_20261118_033833_832361/data_manifest_v2.json` | Archived domain interpretation, 43 checks, and corrected provenance |
| Table source data and revision audit | `paper_draft_v1_20261119/v05_table_source_data.csv`, `v05_cost_component_source_data.csv`, `v05_revision_audit.json` in that same paper directory | Unrounded statistics, source hashes, and manuscript consistency checks |
| Historical measurements | `paper_draft_v1_20261119/06_HISTORICAL_RESULTS_v0.5_20261124.md` | Preserved v0.4 performance section; its table numbering is local to that appendix |

The binding SHA-256 is `30dab2ae0f5f086dfac44b40279c38b83dbc0945d165badaac250563e2776d74`; the executed optimized binary SHA-256 is `4decf747cd8a572bcd58e067f5926199ec3928bde34154bdd0ab16b6cd3ecb89`. These identify the tested build and are not promises that a new build on another machine will have identical timings or bytes.

The received small review archive is 437,700 bytes with SHA-256 `3f384d708dfb75e9a916c51e03ca07b1be8f7b84e8b665bba3f645db0534afa3`. The corrected full cloud archive is `/workspace/scratch/evidencestream-optimized-matrix-raw-with-coverage-20261123T162854Z.tar.xz`, 7,610,584 bytes, SHA-256 `0ab55889b82e2f86d9485800840bdfe0122b8404c9ea70dcdc810a35274fe65b`. Its cloud audit read all 3,003 regular members and matched their hashes to retained disk files. The original matrix-only archive is preserved; its sealing session returned exit code 1 for an unrecovered reason. This provenance issue is recorded rather than assigned an inferred cause. The corrected archive's coverage and the local review's narrower scope are documented in `H/cloud_archive_audit_receipt.json` and `H/EVIDENCE_INDEX.md`.
'''
s=s.rstrip()+'\n'+appendix
NEW.write_bytes(s.encode('utf-8'))
historical=old[old.index('### 4.3 Performance evidence'):old.index('### 4.4 Required mature-engine comparison')]
(PAPER/'06_HISTORICAL_RESULTS_v0.5_20261124.md').write_text(
    '# Historical performance evidence retained from manuscript v0.4\n\n'
    'This appendix preserves the v0.4 performance section verbatim. Its table labels are local historical labels. '
    'Statements that B2 was pending describe that earlier evidence stage; the current same-VM comparison is in v0.5, Section 4.4. '
    'Do not pool these Windows results with the current Linux measurements.\n\n'+historical,encoding='utf-8')
for name,rows in [('v05_table_source_data.csv',source_rows),('v05_cost_component_source_data.csv',cost_rows)]:
    with (PAPER/name).open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
assert OLD.read_bytes()==old_bytes
stale=['has not been compiled or executed','B2 remains the missing','B2 has not been executed','mature baseline remains outstanding','absence of any mature-engine comparison','B2 is pending','41 passing checks']
assert not any(x in s for x in stale)
assert len(source_rows)==52 and len(cost_rows)==8
assert all(len(r)==5 for g in all_groups.values() for r in g.values())
assert len(re.findall(r'^\*\*Table [1-4]\.',s,re.M))==4
assert '33,060' in s and '169,248' in s and '312 recovery' in s
data_report=json.loads((ROOT/'runs/data_verify_20261121_073451_633441/verify_report.json').read_bytes())
assert len(data_report['checks'])==43 and all(x['pass'] for x in data_report['checks'])
def wc(text): return len(re.findall(r'\S+',text))
receipt=dict(status='PASSED',old_manuscript_sha256=hashlib.sha256(old_bytes).hexdigest(),
             new_manuscript_sha256=hashlib.sha256(NEW.read_bytes()).hexdigest(),
             before_words=wc(old),after_words=wc(s),abstract_words=wc(abstract),
             evaluation_before_words=wc(old[old.index('## 4.'):old.index('## 5.')]),
             evaluation_after_words=wc(evaluation),table_groups=52,table_repetitions_per_group=5,
             reported_table_statistics=156,cost_component_ranges=8,old_version_preserved=True,
             experiments_rerun=False,gate='HOLD_FOR_B2_OR_EVIDENCE',
             source_csv_hashes={g:manifest[g+'/bench.csv']['sha256'] for g in all_groups},
             checks=['CSV bytes/hash verified','warmups excluded','52 group medians/minima/maxima derived from five rows each',
                     'B2 component ranges computed across 13 group medians','four main table captions unique',
                     'stale deployment-pending claims absent','43 QA data checks verified','v0.4 preserved byte-for-byte'])
(PAPER/'v05_revision_audit.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
print(json.dumps(receipt,indent=2))
