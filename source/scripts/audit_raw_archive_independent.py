"""Offline full-population audit. Frozen evidence is never edited or executed.

Reads SQLite copies with mode=ro&immutable=1. Independent Python reconstruction
checks every frozen prefix; recorded SQL is additionally queried on relational DBs.
This validates recorded evidence, not physical durability or fresh runtime behavior.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import sqlite3
import statistics
import tarfile
import traceback
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
METHODS = ['B0_full_sql', 'B1_indexed_partition', 'C_delta', 'B2_feldera']
ARCHIVE_SHA = '0ab55889b82e2f86d9485800840bdfe0122b8404c9ea70dcdc810a35274fe65b'
WORKLOADS = {'old6': 'bench_workloads_v1', 'fix1seven': 'bench_workloads_v2_fix1_20261121_233227_178949'}
FROZEN_SOURCE = ROOT/'runs/codex_cloud_handoff_20261123_144725_169483/optimized_functional_restored/source'
COUNTS = Counter()
DETAILS = {'databases': [], 'timing': [], 'coverage': [], 'packages': {}}
MEMBERS = {}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def canon(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def require(ok, context):
    if not ok:
        raise AssertionError(context)


def close(a, b, context):
    require(math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, abs_tol=1e-8, rel_tol=1e-12), (context, a, b))


def get(suffix):
    found = [k for k in MEMBERS if k.endswith('/' + suffix)]
    require(len(found) == 1, ('unique member', suffix, found))
    return found[0]


def obj(name):
    return json.loads(MEMBERS[name])


def lines(name):
    return [json.loads(b) for b in MEMBERS[name].splitlines()]


def csvrows(name):
    return list(csv.DictReader(io.StringIO(MEMBERS[name].decode('utf-8'))))


def reconstruction(w):
    """Full prefix reconstruction; no production engine imports or cached deltas."""
    obs, claims, seen_ids, seen_versions = {}, {}, set(), set()
    universe = {tuple(v) for v in w['universe']}
    queries = {q: {tuple(v) for v in members} for q, members in w['queries'].items()}
    require(all(v <= universe for v in queries.values()), 'query membership outside universe')
    result = []
    for e in [None] + w['events']:
        if e is not None:
            key = e['entity_id'] if e['kind'] == 'obs' else (e['cell'], e['bucket'])
            version_key = (e['kind'], key, e['version'])
            require(e['event_id'] not in seen_ids and version_key not in seen_versions, 'inputs must be newly accepted')
            require((e['cell'], e['bucket']) in universe, 'event outside universe')
            seen_ids.add(e['event_id']); seen_versions.add(version_key)
            target = obs if e['kind'] == 'obs' else claims
            if key not in target or e['version'] > target[key]['version']:
                target[key] = e
        cells = defaultdict(lambda: [0, 0, 0])
        for o in obs.values():
            k = (o['cell'], o['bucket'])
            if o['op'] == 'upsert' and claims.get(k, {}).get('covered') == 1:
                cells[k][0] += 1; cells[k][1] += o['value']; cells[k][2] = 1
        output = {}
        for q, members in queries.items():
            n, s, c = (sum(cells[k][j] for k in members) for j in range(3))
            d = len(members)
            output[q] = [n, s, c, d, c / d if d else None]
        result.append(output)
    return result


def db_audit(name, w, expected_output, copy_path, expected_hash=None, recovery=None):
    raw = MEMBERS[name]
    if expected_hash:
        require(sha(raw) == expected_hash, ('database hash', name))
    copy_path.write_bytes(raw)
    con = sqlite3.connect(copy_path.as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        require(con.execute('PRAGMA integrity_check').fetchall() == [('ok',)], ('integrity', name))
        require(con.execute('PRAGMA foreign_key_check').fetchall() == [], ('foreign keys', name))
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        b2 = 'accepted_events' in tables
        require(b2 == ('B2_feldera' in name), ('schema/method', name))
        expected_tables = {'accepted_events','sqlite_sequence','obs_entities','configuration','generations','deliveries'} if b2 else {'universe','queries','membership','events','obs_entities'}
        require(tables == expected_tables, ('tables', name, tables))
        events_table = 'accepted_events' if b2 else 'events'
        fields = ['event_id','kind','entity_id','version','op','cell','bucket','value','covered']
        rows = con.execute('SELECT seq,' + ','.join(fields) + ',payload FROM ' + events_table + ' ORDER BY seq').fetchall()
        require(len(rows) == len(w['events']), ('event count', name))
        for i, (row, e) in enumerate(zip(rows, w['events']), 1):
            require(row[0] == i and list(row[1:-1]) == [e.get(k) for k in fields] and row[-1].encode() == canon(e), ('event row', name, i))
        require({r[0] for r in con.execute('SELECT entity_id FROM obs_entities')} == {e['entity_id'] for e in w['events'] if e['kind']=='obs'}, ('entities', name))
        info = {'member':name,'sha256':sha(raw),'bytes':len(raw),'events_checked':len(rows), 'status':'PASSED'}
        if b2:
            cfgs = con.execute('SELECT id,fingerprint,json FROM configuration').fetchall()
            require(len(cfgs) == 1 and cfgs[0][0] == 1, ('config count', name))
            cfg = [sorted(w['universe']), {q: sorted(v) for q,v in sorted(w['queries'].items())}]
            require(json.loads(cfgs[0][2]) == cfg and cfgs[0][1] == sha(canon(cfg)), ('config binding', name))
            gens = con.execute('SELECT generation,pipeline_id,deployment_id FROM generations ORDER BY generation').fetchall()
            require(len(gens)==2 and [r[0] for r in gens]==[1,2] and gens[0][1]==gens[1][1] and gens[0][2]!=gens[1][2] and all(all(r) for r in gens), ('generations',name))
            if recovery:
                require(recovery['generation']==gens[-1][0] and recovery['deployment_id']==gens[-1][2], ('recovery deployment',name))
            acks = con.execute('SELECT d.generation,d.seq,d.state,a.durable_log_ack_ns,d.input_accept_ack_ns,d.derived_visible_ack_ns,d.token,d.step FROM deliveries d JOIN accepted_events a USING(seq) ORDER BY d.generation,d.seq').fetchall()
            n = len(rows)
            require(len(acks)==con.execute('SELECT count(*) FROM deliveries').fetchone()[0]==2*n, ('ack count',name))
            require([(r[0],r[1]) for r in acks] == [(g,i) for g in (1,2) for i in range(1,n+1)], ('ack coverage',name))
            for g in (1,2):
                previous_visible, previous_step, tokens = 0,0,set()
                for generation,seq,state,durable,accepted,visible,token,step in acks[(g-1)*n:g*n]:
                    require(state=='derived_visible' and all(type(x) is int for x in [durable,accepted,visible,step]) and 0<durable<=accepted<=visible and previous_visible<=accepted and step>0 and step>=previous_step and isinstance(token,str) and bool(token) and token not in tokens, ('ack row',name,g,seq))
                    previous_visible, previous_step = visible,step
                    tokens.add(token)
            require(acks[n][4] >= acks[n-1][5], ('generation time ordering',name))
            require(con.execute('SELECT name,seq FROM sqlite_sequence').fetchall()==[('accepted_events',n)], ('autoincrement',name))
            info['ack_counts_by_generation'] = [[1,n],[2,n]]
            COUNTS['b2_databases'] += 1
            COUNTS['coverage_ack_rows' if '/coverage-' in name else 'timing_ack_rows'] += len(acks)
        else:
            require(set(con.execute('SELECT cell,bucket FROM universe'))=={tuple(k) for k in w['universe']}, ('universe',name))
            require({r[0] for r in con.execute('SELECT query_id FROM queries')}==set(w['queries']), ('queries',name))
            require(set(con.execute('SELECT query_id,cell,bucket FROM membership'))=={(q,*k) for q,v in w['queries'].items() for k in v}, ('memberships',name))
            sql_output = {r[0]:list(r[1:]) for r in con.execute((ROOT/'src/truth_v1.sql').read_text(encoding='utf-8'))}
            require(sql_output==expected_output, ('SQL final reconstruction',name))
            COUNTS['relational_databases'] += 1
        COUNTS['sqlite_databases'] += 1
        COUNTS['sqlite_event_rows'] += len(rows)
        DETAILS['databases'].append(info)
        return info
    finally:
        con.close()


def run(args):
    archive = args.archive.read_bytes()
    require(len(archive)==7610584 and sha(archive)==ARCHIVE_SHA, 'archive bytes/hash')
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:xz') as tf:
        for m in tf:
            p = PurePosixPath(m.name)
            require(not p.is_absolute() and '..' not in p.parts and not m.issym() and not m.islnk(), ('unsafe archive member',m.name))
            if m.isfile():
                require(m.name not in MEMBERS, ('duplicate member',m.name))
                MEMBERS[m.name] = tf.extractfile(m).read()
    require(len(MEMBERS)==3003, 'member count')
    inventory = {k:{'bytes':len(v),'sha256':sha(v)} for k,v in MEMBERS.items()}
    (args.output/'member_inventory.json').write_text(json.dumps(inventory,indent=2), encoding='utf-8')
    copy_path = args.output/'readonly_database_copy.sqlite'
    cache = {}
    for group, workload_dir in WORKLOADS.items():
        cov_path = get('coverage-'+group+'/coverage_manifest.json'); base = cov_path.rsplit('/',1)[0]
        cov = obj(cov_path)
        require(cov['status']=='PASSED' and cov['mismatches']==0, ('coverage status',group))
        require(cov['workload_manifest_sha256']==sha((ROOT/'experiments'/workload_dir/'manifest.json').read_bytes()), ('workload manifest',group))
        require(cov['semantics_sha256']==sha((ROOT/'SEMANTICS_V1.md').read_bytes()), 'semantics hash')
        for path,digest in cov['sources'].items():
            require(sha((FROZEN_SOURCE/path).read_bytes())==digest, ('frozen source hash',path))
        expected_csv = {}
        for scenario, meta in cov['scenarios'].items():
            b = (ROOT/'experiments'/workload_dir/(scenario+'.json')).read_bytes(); w=json.loads(b)
            require(sha(b)==meta['input_file_sha256'] and sha(canon(w['events']))==meta['event_sequence_sha256'] and sha(canon({k:w[k] for k in ('universe','queries')}))==meta['query_config_sha256'], ('input binding',group,scenario))
            oracle = reconstruction(w)
            require(len(w['events'])==meta['arrivals']==meta['unique_events'], ('arrivals',group,scenario))
            cache[(group,scenario)] = (w,oracle,cov_path,meta)
            COUNTS['independent_prefix_reconstructions'] += len(oracle)
            recovery_path = base+'/'+meta['recovery']['path']
            require(sha(MEMBERS[recovery_path])==meta['recovery']['sha256'], ('recovery hash',scenario))
            recovery = obj(recovery_path)
            for method in METHODS:
                mm=meta['methods'][method]; output_path=base+'/'+mm['output_evidence']; raw=MEMBERS[output_path]
                require(sha(raw)==mm['output_evidence_sha256'] and len(raw)==mm['output_evidence_bytes'], ('coverage hash',output_path))
                oracle_raw=MEMBERS[base+'/'+mm['oracle_evidence']]
                require(sha(oracle_raw)==mm['oracle_evidence_sha256'] and len(oracle_raw)==mm['oracle_evidence_bytes'], ('oracle hash',output_path))
                output_rows=lines(output_path)
                require(len(output_rows)==len(oracle), ('prefix count',output_path))
                for i,(row,expected) in enumerate(zip(output_rows,oracle)):
                    action='initial' if i==0 else 'accepted'; event_id=None if i==0 else w['events'][i-1]['event_id']; digest=sha(canon(expected))
                    require(row==dict(action=action,arrival_index=i,event_id=event_id,output=expected,output_sha256=digest), ('coverage full output',output_path,i))
                    expected_csv[(scenario,i,method)] = (event_id or '',action,digest,mm['output_evidence'])
                require(recovery[method]['output']==oracle[-1] and recovery[method]['output_sha256']==sha(canon(oracle[-1])), ('coverage recovery',group,scenario,method))
                db_name=base+'/'+scenario+'_'+method+'.sqlite'
                db_audit(db_name,w,oracle[-1],copy_path,meta['b2_ack_log']['sha256'] if method=='B2_feldera' else None,recovery[method] if method=='B2_feldera' else None)
                COUNTS['coverage_output_rows'] += len(output_rows); COUNTS['coverage_recoveries']+=1
            DETAILS['coverage'].append({'group':group,'scenario':scenario,'arrivals':len(w['events']),'prefixes':len(oracle),'status':'PASSED'})
        cr=csvrows(base+'/correctness.csv'); keys=set()
        require(len(cr)==len(expected_csv)==cov['checks'], ('coverage CSV count',group))
        for row in cr:
            key=(row['scenario'],int(row['arrival_index']),row['method']); require(key not in keys, ('duplicate CSV key',group,key));keys.add(key)
            eid,action,digest,path=expected_csv[key]
            require(row['event_id']==eid and row['action']==action and row['match']=='True' and row['expected_digest']==row['actual_digest']==digest and row['evidence'].endswith(path), ('coverage CSV row',group,key))
        COUNTS['coverage_csv_rows']+=len(cr)
        print('Coverage completed:',group,flush=True)
    for matrix in ['matrix_old6','matrix_fix1seven','smoke']:
        matrix_path=get(matrix+'/run_manifest.json'); base=matrix_path.rsplit('/',1)[0]; manifest=obj(matrix_path)
        jobs=obj(base+'/jobs.json'); rows=csvrows(base+'/bench.csv'); collected=defaultdict(list)
        require(len(jobs)==len(rows) and jobs==manifest['jobs'] and manifest['status']=='PASSED' and manifest['exit_code']==0, ('matrix manifest',matrix))
        closure={ (r['scenario'],r['method'],r['warmup'],r['repeat']):r for r in obj(base+'/closure_check.json') }
        for job,csvrow in zip(jobs,rows):
            directory=base+'/'+job['evidence']; m=obj(directory+'/metrics.json'); scenario=job['scenario'];method=job['method']
            group='fix1seven' if 'coverage-fix1seven' in m['coverage_manifest'] else 'old6'
            w,oracle,cov_path,meta=cache[(group,scenario)]
            require(m['status']=='PASSED' and m['workload']==scenario and m['method']==method and obj(directory+'/process.json')['exit_code']==job['exit_code']==0, ('job status',directory))
            require(m['input_sha256']==meta['input_file_sha256'] and m['event_sequence_sha256']==meta['event_sequence_sha256'] and m['config_sha256']==meta['query_config_sha256'] and m['coverage_manifest_sha256']==sha(MEMBERS[cov_path]), ('job hashes',directory))
            for key,value in csvrow.items():
                if key in m:
                    if type(m[key]) is float: close(float(value),m[key],(directory,key))
                    else: require(value==('' if m[key] is None else str(m[key])), ('CSV metric',directory,key))
            n=len(w['events']); stride=w.get('stats',{}).get('read_every',16 if scenario.endswith('_r16') else 1)
            schedule=list(range(stride,n+1,stride))
            if not schedule or schedule[-1]!=n: schedule.append(n)
            require(m['events']==n and m['reads']==m['expected_reads']==len(schedule) and m['read_every']==stride and m['last_read_arrival']==n, ('schedule metrics',directory))
            samples=lines(directory+'/timing_samples.jsonl'); outputs=lines(directory+'/outputs.jsonl')
            expected_order=[]
            for i in range(1,n+1):
                expected_order.append(('update',i))
                if i in schedule: expected_order.append(('read',i))
            require([(s['kind'],s['arrival_index']) for s in samples]==expected_order, ('sample order',directory))
            updates=[s for s in samples if s['kind']=='update']; reads=[s for s in samples if s['kind']=='read']
            for i,s in enumerate(updates):
                require(s['event_id']==w['events'][i]['event_id'], ('sample event',directory,i))
            require(all(type(s['elapsed_ns']) is int and s['elapsed_ns']>=0 for s in samples), ('timing sign',directory))
            quantile_diffs={}; quantile_alternatives={}
            for kind,ss in [('update',updates),('read',reads)]:
                ns=sorted(s['elapsed_ns'] for s in ss)
                require(sum(ns)/1e6==m[kind+'_total_ms'], ('total timing',directory,kind))
                for p in (50,95,99):
                    # Exact frozen expression reduces to floor(p*n/100)-1, NOT ceil.
                    rank=max(0,min(len(ns)-1,int(p/100*len(ns))-1))
                    value=ns[rank]/1e6; key=kind+'_p'+str(p)+'_ms'
                    require(value==m[key], ('exact percentile',directory,key,value,m[key]))
                    quantile_diffs[key]=value-m[key]
                    nearest_rank=max(0,min(len(ns)-1,math.ceil(p/100*len(ns))-1))
                    if nearest_rank!=rank:
                        quantile_alternatives[key]={'recorded_floor_ms':value,'ceil_nearest_rank_ms':ns[nearest_rank]/1e6,'delta_ms':ns[nearest_rank]/1e6-value}
            require([r['arrival_index'] for r in outputs]==schedule, ('output schedule',directory))
            for out,s in zip(outputs,reads):
                payload=canon(oracle[out['arrival_index']]);digest=sha(payload)
                require(out['output']==oracle[out['arrival_index']] and out['output_sha256']==digest and out['oracle_match'] is True and s['output_sha256']==digest and s['output_bytes']==len(payload), ('full output',directory,out['arrival_index']))
            require(obj(directory+'/recovery_output.json')==oracle[-1] and all(m[k] is True for k in ['scheduled_output_ok','final_oracle_ok','recovery_output_ok']), ('timing recovery',directory))
            require(m['output_bytes_total']==sum(s['output_bytes'] for s in reads) and m['output_bytes']==reads[-1]['output_bytes'], ('output sizes',directory))
            close(m['stream_e2e_ms'],m['update_total_ms']+m['read_total_ms']+m['stream_unallocated_ms'], ('closure',directory))
            require(m['stream_unallocated_ms']>=0, ('unallocated sign',directory))
            ck=(scenario,method,job['warmup'],job['repeat'])
            for key in ['stream_e2e_ms','update_total_ms','read_total_ms','stream_unallocated_ms']:
                require(closure[ck][key]==m[key], ('closure artifact',directory,key))
            db=db_audit(directory+'/state.sqlite',w,oracle[-1],copy_path,m['b2_ack_database_sha256'] if method=='B2_feldera' else None)
            if method=='B2_feldera':
                require(db['ack_counts_by_generation']==m['b2_triple_ack_counts_by_generation'], ('ack metrics',directory))
                sums={k:sum(s['barrier'][k] for s in updates) for k in ('queries','sleeps','sleep_ns','wait_ns')}
                require(sums==m['completion_by_phase']['stream'], ('barrier sums',directory))
                for k in ['queries','sleeps']: require(sums[k]==m['completion_'+k], ('barrier metric',directory,k))
                for k in ['sleep','wait']: require(sums[k+'_ns']/1e6==m['completion_'+k+'_ms'], ('barrier metric',directory,k))
                for s in updates:
                    b=s['barrier'];require(b['queries']>=1 and b['sleeps']>=0 and 0<=b['sleep_ns']<=b['wait_ns']<=s['elapsed_ns'], ('barrier sample',directory,s['arrival_index']))
            if not job['warmup']: collected[scenario+'/'+method].append(m)
            COUNTS['timing_jobs']+=1;COUNTS['timing_sample_rows']+=len(samples);COUNTS['timing_update_rows']+=len(updates);COUNTS['timing_read_rows']+=len(reads)
            prefix='smoke' if matrix=='smoke' else 'formal'
            COUNTS[prefix+'_jobs']+=1;COUNTS[prefix+'_outputs']+=len(outputs);COUNTS[prefix+'_recoveries']+=1
            COUNTS['quantiles_exactly_recomputed']+=6
            DETAILS['timing'].append({'member':directory,'samples':len(samples),'updates':len(updates),'reads':len(reads),'percentile_max_error_ms':max(abs(v) for v in quantile_diffs.values()),'ceil_alternatives':quantile_alternatives,'status':'PASSED'})
        require(len(closure)==len(jobs), ('closure length',matrix))
        summary=obj(base+'/summary.json');require(set(summary)==set(collected), ('summary keys',matrix))
        for key,data in collected.items():
            require(len(data)==summary[key]['repetitions'], ('summary repetitions',matrix,key))
            for field,value in summary[key].items():
                if field.endswith('_median'):
                    values=[d[field[:-7]] for d in data]
                    if value is None: require(all(v is None for v in values), ('summary null',field))
                    else: close(value,statistics.median(values), ('summary',matrix,key,field))
        print('Matrix completed:',matrix,flush=True)
    require(COUNTS['sqlite_databases']==368 and COUNTS['timing_jobs']==316 and COUNTS['formal_jobs']==312 and COUNTS['coverage_output_rows']==33060 and COUNTS['formal_outputs']==169248 and COUNTS['smoke_outputs']==2560, ('total counts',dict(COUNTS)))
    require(len([k for k in MEMBERS if k.endswith('.sqlite')])==COUNTS['sqlite_databases'] and len([k for k in MEMBERS if k.endswith('.jsonl')])==2*COUNTS['timing_jobs']+52, 'full population')
    # Audit mutable directory independently of the frozen ZIP, without repairing it.
    package=ROOT/'review_packages/EvidenceStream_v05_20261124_095320_093194'
    with zipfile.ZipFile(str(package)+'.zip') as z:
        require(sha(Path(str(package)+'.zip').read_bytes())=='b4bed1f9d112e885b69402526900c3ca472b5421caec35dd043d069169c6c391', 'frozen ZIP hash')
        require(z.testzip() is None,'ZIP CRC')
        differences=[]
        for n in z.namelist():
            if n.endswith('/'): continue
            local=package/n
            if not local.exists():
                local=package/Path(n).relative_to(package.name) if n.startswith(package.name+'/') else local
            if not local.exists() or local.read_bytes()!=z.read(n): differences.append(n)
        DETAILS['packages']={'zip_sha256_verified':True,'zip_crc_verified':True,'directory_files_differing_from_zip':differences,'directory_status':'UNCHANGED' if not differences else 'MODIFIED_SINCE_FREEZE'}
    require(sha(args.archive.read_bytes())==ARCHIVE_SHA,'archive unchanged')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive',type=Path,default=ROOT/'raw_archives/evidencestream-optimized-matrix-raw-with-coverage-20261123T162854Z.tar.xz')
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    receipt={'started_utc':datetime.now(timezone.utc).isoformat(),'script_sha256':sha(Path(__file__).read_bytes()),'archive_sha256':ARCHIVE_SHA,'frozen_source_root':str(FROZEN_SOURCE),'status':'IN_PROGRESS','gate':'HOLD_FOR_B2_OR_EVIDENCE','protocol_deviation':'Frozen percentile implementation uses floor(p*n)-1, while BENCH_PROTOCOL_V2 requires ceil(p*n)-1. Original values are reproduced exactly; ceil_alternatives records protocol corrections. Stream totals and repetition medians are unchanged.'}
    try:
        run(args);receipt['status']='PASSED_WITH_REPORTING_CORRECTIONS'
    except Exception:
        receipt['status']='FAILED';receipt['failure']=traceback.format_exc()
    receipt.update(completed_utc=datetime.now(timezone.utc).isoformat(),counts=dict(COUNTS),details=DETAILS)
    (args.output/'audit_receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in receipt.items() if k!='details'},ensure_ascii=False,indent=2),flush=True)
    if receipt['status']=='FAILED': raise SystemExit(1)


if __name__=='__main__':
    main()
