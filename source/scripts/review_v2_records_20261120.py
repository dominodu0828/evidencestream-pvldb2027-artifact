"""Read existing V2 evidence only; no imports or execution of research engines."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import csv
import hashlib
import json
import statistics

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.now(ZoneInfo('Asia/Shanghai'))
OUT = ROOT / 'runs' / ('v2_record_review_' + NOW.strftime('%Y%m%d_%H%M%S_%f'))
OUT.mkdir()
G = ROOT / 'runs/gate_ab_correctness_20261119_041722_322085'
C = ROOT / 'runs/frozen_correctness_20261120_030517_115530'
B = ROOT / 'runs/bench_matrix_v2_20261120_030702_762376'

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def js(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def canon(x): return json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
def h(x): return hashlib.sha256(canon(x)).hexdigest()
def lines(p): return [json.loads(line) for line in p.read_text(encoding='utf-8').splitlines() if line]
def rows(p):
    with p.open(encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))

gm, cm, bm = js(G/'run_manifest.json'), js(C/'coverage_manifest.json'), js(B/'run_manifest.json')
checks = {}
def check(name, condition):
    checks[name] = bool(condition)
    if not condition: raise AssertionError(name)

check('functional_summary', gm['checks']==17281 and gm['mismatches']==0 and gm['exit_code']==0)
gr = rows(G/'correctness.csv')
check('functional_csv_count',len(gr)==17281)
hashes = {}
for relative, expected in gm['sources'].items():
    actual=sha(ROOT/relative)
    hashes[relative]={'expected':expected,'actual':actual,'matches':actual==expected}
check('functional_source_hashes',all(x['matches'] for x in hashes.values()))
check('semantics',sha(ROOT/'SEMANTICS_V1.md')==gm['semantics_sha256']==cm['semantics_sha256']==bm['semantics_sha256'])
check('coverage_source_hashes',all(sha(ROOT/name)==value for name,value in cm['sources'].items()))
check('coverage_manifest_binding',sha(C/'coverage_manifest.json')==bm['coverage_manifest_sha256'])
check('workload_manifest_binding',sha(ROOT/'experiments/bench_workloads_v1/manifest.json')==cm['workload_manifest_sha256']==bm['workload_manifest_sha256'])
for key,name in [('runner_sha256','run_matrix_v2.py'),('child_sha256','bench_child_v2.py'),('protocol_sha256','BENCH_PROTOCOL_V2.md')]:
    check(key,sha(ROOT/'experiments'/name)==bm[key])
check('coverage_status',cm['status']=='PASSED' and cm['checks']==11538 and cm['mismatches']==0 and len(cm['scenarios'])==6)
cr=rows(C/'correctness.csv')
check('coverage_csv',len(cr)==11538 and all(r['match']=='True' for r in cr))
oracles={}
coverage_outputs=0
for scenario,sc in cm['scenarios'].items():
    inp=ROOT/'experiments/bench_workloads_v1'/f'{scenario}.json'; w=js(inp)
    check(scenario+'_input',sha(inp)==sc['input_file_sha256'] and h(w['events'])==sc['event_sequence_sha256'] and h({'universe':w['universe'],'queries':w['queries']})==sc['query_config_sha256'])
    oracle=lines(C/sc['methods']['B0_full_sql']['output_evidence'])
    check(scenario+'_oracle_prefixes',[r['arrival_index'] for r in oracle]==list(range(641)))
    oracles[scenario]={r['arrival_index']:r for r in oracle}
    for method,mc in sc['methods'].items():
        check(scenario+'_'+method+'_actions',mc['status']=='PASSED' and mc['action_counts']=={'accepted':640,'replay':0,'rejected':0})
        observed=lines(C/mc['output_evidence']);coverage_outputs+=len(observed)
        check(scenario+'_'+method+'_outputs',len(observed)==641 and all(r['arrival_index']==i and r['output']==oracle[i]['output'] and h(r['output'])==r['output_sha256'] and r['action']==('initial' if i==0 else 'accepted') for i,r in enumerate(observed)))
        check(scenario+'_'+method+'_final',observed[-1]['output_sha256']==mc['final_output_sha256'])

check('matrix_shape',bm['status']=='PASSED' and bm['exit_code']==0 and bm['repeats']==5 and bm['warmups']==1 and len(bm['methods'])==3 and len(bm['scenarios'])==6 and len(bm['jobs'])==108)
br=rows(B/'bench.csv');summary=js(B/'summary.json'); metric_rows=[]; noutputs=0; nsamples=0
required=['command.json','stdout.log','stderr.log','process.json','metrics.json','timing_samples.jsonl','outputs.jsonl','state.sqlite']
for job in bm['jobs']:
    d=B/job['evidence']; tag=job['evidence'];m=js(d/'metrics.json')
    check(tag+'_files',all((d/n).is_file() for n in required))
    check(tag+'_process',job['exit_code']==js(d/'process.json')['exit_code']==0)
    interval=16 if job['scenario']=='high_accept_f32_r16' else 1
    want=list(range(interval,641,interval))
    check(tag+'_metrics',m['status']=='PASSED' and m['scheduled_output_ok'] and m['final_oracle_ok'] and m['recovery_output_ok'] and m['events']==640 and m['reads']==m['expected_reads']==len(want) and m['last_read_arrival']==640)
    check(tag+'_coverage_hash',m['coverage_manifest_sha256']==sha(C/'coverage_manifest.json'))
    output=lines(d/'outputs.jsonl');samples=lines(d/'timing_samples.jsonl');noutputs+=len(output);nsamples+=len(samples)
    check(tag+'_output_prefixes',[r['arrival_index'] for r in output]==want)
    check(tag+'_output_content',all(r['oracle_match'] and r['output']==oracles[job['scenario']][r['arrival_index']]['output'] and h(r['output'])==r['output_sha256'] for r in output))
    us=[r for r in samples if r['kind']=='update'];rs=[r for r in samples if r['kind']=='read']
    check(tag+'_sample_prefixes',[r['arrival_index'] for r in us]==list(range(1,641)) and [r['arrival_index'] for r in rs]==want)
    check(tag+'_sample_sums',abs(sum(r['elapsed_ns'] for r in us)/1e6-m['update_total_ms'])<1e-6 and abs(sum(r['elapsed_ns'] for r in rs)/1e6-m['read_total_ms'])<1e-6)
    check(tag+'_closure',m['stream_unallocated_ms']>=0 and abs(m['stream_e2e_ms']-m['update_total_ms']-m['read_total_ms']-m['stream_unallocated_ms'])<1e-6)
    check(tag+'_read_hashes',all(a['output_sha256']==b['output_sha256'] for a,b in zip(rs,output)))
    check(tag+'_final_hash',output[-1]['output_sha256']==cm['scenarios'][job['scenario']]['methods'][job['method']]['final_output_sha256'])
    metric_rows.append(dict(m,scenario=job['scenario']))

check('csv_rows',len(br)==108 and sum(r['warmup']=='0' for r in br)==90)
for row in br:
    metric=js(Path(row['raw_evidence'])/'metrics.json')
    check('csv_'+row['raw_evidence'],all(abs(float(row[k])-metric[k])<1e-6 for k in ['stream_e2e_ms','update_total_ms','read_total_ms','recovery_ms','stream_unallocated_ms']))
aggregate=[]
for scenario in bm['scenarios']:
    for method in bm['methods']:
        sel=[m for m in metric_rows if m['scenario']==scenario and m['method']==method and m['warmup']==0]
        values=[m['stream_e2e_ms'] for m in sel]
        med=statistics.median(values)
        check('summary_'+scenario+'_'+method,len(sel)==5 and med==summary[f'{scenario}/{method}']['stream_e2e_ms_median'])
        aggregate.append(dict(scenario=scenario,method=method,n=5,stream_e2e_ms_median=med,
            min_ms=min(values),max_ms=max(values),values_ms=values,
            update_p50_ms_median=statistics.median(m['update_p50_ms'] for m in sel),
            recovery_ms_median=statistics.median(m['recovery_ms'] for m in sel)))

report={'created_at':NOW.isoformat(),'review_type':'read_existing_records_only_no_engine_execution',
    'functional_run':str(G),'coverage_run':str(C),'benchmark_run':str(B),
    'source_hashes':hashes,'checks':checks,'check_count':len(checks),'all_passed':all(checks.values()),
    'coverage_output_records_compared':coverage_outputs,'benchmark_output_records_compared':noutputs,
    'timing_samples_read':nsamples,'children':len(metric_rows),
    'stream_unallocated_ms_range':[min(m['stream_unallocated_ms'] for m in metric_rows),max(m['stream_unallocated_ms'] for m in metric_rows)],
    'aggregate':aggregate,
    'limitations':['Recovery success checked from stored metrics and source, not rerun.',
    'No engine, functional regression, benchmark, SQL compilation, or B2 deployment executed.',
    'Full outputs and sample hashes recalculated; this audit is not a new independent SQL oracle run.',
    'Raw output evidence is not fully content-addressed by the original coverage manifest; review hashes are recorded separately.']}
(OUT/'evidence.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
files=[p for base in [C,B] for p in base.rglob('*') if p.is_file() and p.suffix in ['.json','.jsonl','.csv']]
files += [ROOT/'B2_ADAPTER_CONTRACT.md',ROOT/'paper_draft_v1_20261119/01_Manuscript_EN.md',Path(__file__)]
(OUT/'reviewed_files_sha256.json').write_text(json.dumps({str(p):sha(p) for p in files},ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'run':str(OUT),'checks':len(checks),'all_passed':True,'coverage_outputs':coverage_outputs,'benchmark_outputs':noutputs,'timing_samples':nsamples,'aggregate':aggregate},ensure_ascii=False,indent=2))
