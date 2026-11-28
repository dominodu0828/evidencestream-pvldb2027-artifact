"""Read frozen inputs/evidence; independently check state-change labels, not timings."""
from pathlib import Path
import json, hashlib, csv, datetime

ROOT=Path(__file__).resolve().parents[1]
WD=ROOT/'experiments/bench_workloads_v2_fix1_20261121_233227_178949'
CD=ROOT/'runs/frozen_correctness_20261121_233831_283991'
def js(p): return json.loads(p.read_text(encoding='utf-8'))
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(value): return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def lines(p): return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s]
wm=js(WD/'manifest.json'); cm=js(CD/'coverage_manifest.json')
assert sha(ROOT/'experiments/gen_bench_workloads_v2.py')==wm['generator_sha256']
assert cm['status']=='PASSED' and cm['checks']==13257 and cm['mismatches']==0
assert sha(WD/'manifest.json')==cm['workload_manifest_sha256']
for rel,h in cm['sources'].items(): assert sha(ROOT/rel)==h
results=[]; structures={}; count=0; reference_count=0
for name,meta in wm['files'].items():
    path=WD/(name+'.json'); assert sha(path)==meta['sha256']
    cls_path=WD/meta['classification_jsonl']; assert sha(cls_path)==meta['classification_jsonl_sha256']
    w=js(path);records=lines(cls_path);assert len(records)==len(w['events'])
    cov=cm['scenarios'][name]
    assert sha(path)==cov['input_file_sha256']
    oracles={}
    for method,mc in cov['methods'].items():
        for kind in ['output','oracle']:
            ep=CD/mc[kind+'_evidence']
            assert sha(ep)==mc[kind+'_evidence_sha256'] and ep.stat().st_size==mc[kind+'_evidence_bytes']
        actual=lines(CD/mc['output_evidence'])
        assert len(actual)==len(w['events'])+1
        oracles[method]=actual
    oracle=oracles['B0_full_sql']
    for method,actual in oracles.items():
        for i,(a,b) in enumerate(zip(actual,oracle)):
            assert a['arrival_index']==i and a['output']==b['output'] and a['action']==('initial' if i==0 else 'accepted')
            reference_count+=1
    # Normalize entity and position bindings using the declared present-slot policy.
    entity_cells=sorted(int(e['entity_id']) for e in w['events'] if e['event_id'].startswith('obs'))
    slots={cell:i for i,cell in enumerate(entity_cells)}
    positions={tuple(u):i for i,u in enumerate(w['universe'])}
    structures[name]=sorted((e['event_id'],e['kind'],e['op'],e['version'],
        slots[int(e['entity_id'].split(':')[0])],
        ('position_slot',positions[(e['cell'],e['bucket'])]) if w['requested_ops'][e['event_id']]=='move' else ('entity_slot',slots[e['cell']]),
        e.get('covered'),w['requested_ops'][e['event_id']])
        for e in w['events'] if e['event_id'].startswith('r'))
    obs={};claims={};universe=[tuple(u) for u in w['universe']]
    def reconstruct():
        raw={k:[0,0] for k in universe}
        for e in obs.values():
            if e['op']=='upsert':
                raw[(e['cell'],e['bucket'])][0]+=1
                raw[(e['cell'],e['bucket'])][1]+=e['value']
        gated={k:(*v,1) if v[0] and claims.get(k,{}).get('covered',0) else (0,0,0) for k,v in raw.items()}
        return raw,gated
    prevraw,prevg=reconstruct();gerrors=[];rerrors=[];version_errors=[];late_effective=0;late_obsolete=0
    for i,(e,record) in enumerate(zip(w['events'],records),1):
        assert record['arrival_index']==i and record['event_id']==e['event_id']
        assert record['query_output_digest']==digest(oracle[i]['output'])[:16]
        assert record['query_output_change']==(oracle[i]['output']!=oracle[i-1]['output'])
        key=e['entity_id'] if e['kind']=='obs' else (e['cell'],e['bucket'])
        mapping=obs if e['kind']=='obs' else claims
        prior=mapping.get(key); effective=prior is None or e['version']>prior['version']
        if record['version_effective']!=effective: version_errors.append(i)
        if record['requested_op']=='late':
            if effective:late_effective+=1
            else:late_obsolete+=1
        if effective:mapping[key]=e
        raw,g=reconstruct()
        if (g!=prevg)!=record['gated_contribution_change']:
            changed=[{'pair':k,'before':prevg[k],'after':g[k],
                'containing_queries':[q for q,ms in w['queries'].items() if list(k) in ms]}
                for k in g if g[k]!=prevg[k]]
            gerrors.append({'arrival':i,'event':e,'recorded':record['gated_contribution_change'],
                'expected':g!=prevg,'changed_cells':changed,'query_output_change':record['query_output_change']})
        if (raw!=prevraw)!=record['raw_state_change']:
            rerrors.append({'arrival':i,'event':e,'prior_effective_record':prior,
                'recorded':record['raw_state_change'],'expected':raw!=prevraw})
        prevraw,prevg=raw,g;count+=1
    results.append({'scenario':name,'arrivals':len(records),'gated_flag_mismatches':len(gerrors),
        'raw_flag_mismatches':len(rerrors),'version_flag_mismatches':len(version_errors),
        'requested_late_effective':late_effective,'requested_late_obsolete':late_obsolete,
        'gated_counterexamples':gerrors,'raw_counterexamples':rerrors})
assert all(s==next(iter(structures.values())) for s in structures.values())
negative_dir=ROOT/'runs/gate_negatives_20261121_233823_622553'
neg=js(negative_dir/'results.json');assert neg['all_passed'] and all(c['passed'] for c in neg['cases'])
assert js(negative_dir/'case0_positive_control/state.sqlite.metrics.json')['status']=='PASSED'
historical=js(ROOT/'runs/v2_record_review_20261120_035232_999708/reviewed_files_sha256.json')
old={p:h for p,h in historical.items() if 'frozen_correctness_20261120_030517_115530' in p or 'bench_matrix_v2_20261120_030702_762376' in p}
assert all(sha(Path(p))==h for p,h in old.items())
now=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
out=ROOT/'runs'/('generator_fix1_review_'+now.strftime('%Y%m%d_%H%M%S_%f'));out.mkdir()
report={'created_at':now.isoformat(),'mode':'read_frozen_artifacts_independent_state_reconstruction_no_engine_runs',
    'coverage_records_recompared':reference_count,'arrival_classifications_checked':count,
    'shared_normalized_template_all_seven':True,'coverage_hash_chain_valid':True,
    'saved_gate_positive_and_negative_results':neg,'historical_files_unchanged':len(old),
    'gated_flag_mismatches':sum(s['gated_flag_mismatches'] for s in results),
    'raw_flag_mismatches':sum(s['raw_flag_mismatches'] for s in results),
    'results':results,'limitations':['Position-change semantics not accepted as independently verified.',
        'Saved negative tests target child, not an independently executed parent-runner test.',
        'No new benchmark, B2, production generator or regression executed.']}
(out/'evidence.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'evidence':str(out/'evidence.json'),'coverage_records':reference_count,
    'classifications':count,'shared_template':True,'gated_mismatches':report['gated_flag_mismatches'],
    'raw_mismatches':report['raw_flag_mismatches'],
    'raw_counterexamples':[e for s in results for e in s['raw_counterexamples']]},ensure_ascii=False,indent=2))
