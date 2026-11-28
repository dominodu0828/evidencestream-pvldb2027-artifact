"""Verify packaged evidence without rerunning an engine or contacting a service."""
import argparse
import csv
import hashlib
import io
import json
import math
import statistics
import tarfile
from pathlib import Path, PurePosixPath


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()


def safe(root,name):
    path=PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name:
        raise ValueError('Unsafe path: '+name)
    result=(root/name).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError('Path escapes package')
    return result


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parent)
    parser.add_argument('--raw-archive',type=Path,help='Optional separately downloaded corrected cloud archive')
    args=parser.parse_args();root=args.root.resolve()
    manifest=json.loads((root/'PACKAGE_MANIFEST.json').read_bytes())
    for name,record in manifest['files'].items():
        raw=safe(root,name).read_bytes()
        require(len(raw)==record['bytes'] and sha(raw)==record['sha256'],'Package hash mismatch: '+name)
    h=root/'runs/codex_cloud_handoff_20261123_144725_169483'
    functional=h/'optimized_functional_received';matrix=h/'final_matrix_received'
    methods=['B0_full_sql','B1_indexed_partition','C_delta','B2_feldera']
    oracles={};coverage_checks=recovery_checks=0
    groups=[('matrix_old6','fourway-old6','bench_workloads_v1',15384),
            ('matrix_fix1seven','fourway-fix1seven','bench_workloads_v2_fix1_20261121_233227_178949',17676)]
    for group,covered,workloads,checks in groups:
        folder=functional/covered;raw=(folder/'coverage_manifest.json').read_bytes();coverage=json.loads(raw)
        require(coverage['status']=='PASSED' and coverage['mismatches']==0 and coverage['checks']==checks,'Coverage status')
        require(coverage['runtime_binding_sha256']==sha((functional/'runtime-binding.json').read_bytes()),'Runtime binding')
        require(coverage['semantics_sha256']==sha((root/'SEMANTICS_V1.md').read_bytes()),'Semantic contract')
        require(coverage['implementation_sha256']==sha(canonical(coverage['sources'])),'Implementation map')
        for name,digest in coverage['sources'].items():
            require(sha(safe(root,name).read_bytes())==digest,'Source binding: '+name)
        inputs=root/'experiments'/workloads
        require(sha((inputs/'manifest.json').read_bytes())==coverage['workload_manifest_sha256'],'Input manifest')
        for scenario,meta in coverage['scenarios'].items():
            input_raw=(inputs/(scenario+'.json')).read_bytes();workload=json.loads(input_raw)
            require(sha(input_raw)==meta['input_file_sha256'],'Input bytes')
            require(sha(canonical(workload['events']))==meta['event_sequence_sha256'],'Event order')
            require(sha(canonical({k:workload[k] for k in ('universe','queries')}))==meta['query_config_sha256'],'Query configuration')
            packed=json.loads((folder/'packed'/(scenario+'.json')).read_bytes());rows=[]
            require(len(packed['rows'])==len(workload['events'])+1,'Coverage row count')
            require(set(packed['queries'])==set(workload['queries']),'Complete query IDs')
            for i,(event_id,action,values) in enumerate(packed['rows']):
                require(event_id==(None if i==0 else workload['events'][i-1]['event_id']),'Event identity')
                require(action==('initial' if i==0 else 'accepted'),'Admission action')
                output=dict(zip(packed['queries'],values,strict=True))
                require(all(len(v)==5 for v in output.values()),'Output arity')
                rows.append(dict(arrival_index=i,event_id=event_id,action=action,output=output,output_sha256=sha(canonical(output))))
            reconstructed=b''.join(canonical(row)+b'\n' for row in rows)
            require(set(meta['methods'])==set(methods),'Four-method coverage')
            for method,result in meta['methods'].items():
                for prefix in ('output','oracle'):
                    require(sha(reconstructed)==result[prefix+'_evidence_sha256'] and len(reconstructed)==result[prefix+'_evidence_bytes'],'Exact coverage reconstruction')
                coverage_checks+=len(rows)
            recovered_raw=safe(folder,meta['recovery']['path']).read_bytes()
            require(sha(recovered_raw)==meta['recovery']['sha256'],'Recovery bytes')
            recovered=json.loads(recovered_raw)
            require(set(recovered)==set(methods),'Recovery methods')
            for result in recovered.values():
                require(result['output']==rows[-1]['output'],'Coverage recovery output')
                recovery_checks+=1
            oracles[group,scenario]={row['arrival_index']:row['output'] for row in rows}
    output_map=json.loads((matrix/'output-map.json').read_bytes())
    cached={};jobs_checked=outputs_checked=measured=0;statistics_checked=0
    table_rows=list(csv.DictReader((root/'paper_draft_v1_20261119/v05_table_source_data.csv').open(encoding='utf-8')))
    for group,covered,_,_ in groups:
        directory=matrix/group;run=json.loads((directory/'run_manifest.json').read_bytes())
        coverage_raw=(functional/covered/'coverage_manifest.json').read_bytes()
        require(run['coverage_manifest_sha256']==sha(coverage_raw),'Matrix coverage binding')
        require(run['status']=='PASSED' and run['repeats']==5 and run['warmups']==1,'Formal matrix parameters')
        rows=list(csv.DictReader((directory/'bench.csv').open(encoding='utf-8')))
        require(len(rows)==len(run['jobs'])==len(run['scenarios'])*24,'Matrix size')
        for job,row in zip(run['jobs'],rows):
            scenario=job['scenario'];oracle=oracles[group,scenario];n=max(oracle)
            path=safe(directory,job['evidence']);metrics=json.loads((path/'metrics.json').read_bytes())
            process=json.loads((path/'process.json').read_bytes())
            require(job['exit_code']==process['exit_code']==0 and metrics['status']=='PASSED','Job completion')
            require(row['method']==metrics['method']==job['method'],'Method')
            for key,value in metrics.items():
                if key not in row: continue
                if isinstance(value,float):
                    require(math.isclose(float(row[key]),value,rel_tol=1e-12,abs_tol=1e-6),'CSV/metrics: '+key)
                else: require(row[key]==('' if value is None else str(value)),'CSV/metrics: '+key)
            stride=16 if scenario=='high_accept_f32_r16' else 1
            arrivals=list(range(stride,n+1,stride))
            if not arrivals or arrivals[-1]!=n: arrivals.append(n)
            for name in ('outputs.jsonl','recovery_output.json'):
                key=group+'/'+job['evidence']+'/'+name;entry=output_map[key]
                if entry['sha256'] not in cached:
                    raw=safe(matrix,entry['payload']).read_bytes()
                    require(sha(raw)==entry['sha256'] and len(raw)==entry['bytes'],'Original output bytes')
                    cached[entry['sha256']]=raw
                raw=cached[entry['sha256']]
                if name=='recovery_output.json': require(json.loads(raw)==oracle[n],'Formal recovery output')
                else:
                    output_rows=[json.loads(x) for x in raw.splitlines()]
                    require([x['arrival_index'] for x in output_rows]==arrivals,'Read schedule')
                    for record in output_rows:
                        require(record['output']==oracle[record['arrival_index']] and record['oracle_match'] is True,'Scheduled output')
                        require(sha(canonical(record['output']))==record['output_sha256'],'Output digest')
                    outputs_checked+=len(output_rows)
            total=sum(metrics[k] for k in ('update_total_ms','read_total_ms','stream_unallocated_ms'))
            require(metrics['stream_unallocated_ms']>=0 and math.isclose(total,metrics['stream_e2e_ms'],abs_tol=1e-6),'Stream closure')
            jobs_checked+=1;measured+=int(job['warmup']==0)
        for entry in [r for r in table_rows if r['group']==group]:
            selected=[r for r in rows if r['scenario']==entry['scenario'] and r['method']==entry['method'] and r['warmup']=='0']
            require(len(selected)==5,'Five measured repetitions')
            values=[float(r['stream_e2e_ms']) for r in selected]
            for field,expected in [('median_ms',statistics.median(values)),('min_ms',min(values)),('max_ms',max(values))]:
                require(math.isclose(float(entry[field]),expected,rel_tol=1e-12),'Table statistic');statistics_checked+=1
    require((coverage_checks,recovery_checks,jobs_checked,outputs_checked,measured,statistics_checked)==(33060,52,312,169248,260,156),'Final evidence counts')
    raw_status={'status':'NOT_INCLUDED','database_rows_locally_audited':False}
    if args.raw_archive:
        expected=json.loads((root/'EXTERNAL_ARTIFACTS.json').read_bytes())['corrected_raw_archive']
        raw=args.raw_archive.read_bytes()
        require(len(raw)==expected['bytes'] and sha(raw)==expected['sha256'],'Full raw archive hash')
        count=0;seen=set()
        with tarfile.open(fileobj=io.BytesIO(raw),mode='r:xz') as tar:
            for member in tar:
                require(member.name not in seen,'Duplicate tar member');seen.add(member.name)
                if member.isfile():
                    stream=tar.extractfile(member);size=0
                    while chunk:=stream.read(1024*1024): size+=len(chunk)
                    require(size==member.size,'Tar member read');count+=1
        require(count==3003,'Corrected archive inventory count')
        raw_status={'status':'HASH_AND_ALL_MEMBER_READS_PASSED','regular_members':count,'database_rows_locally_audited':False}
    print(json.dumps(dict(package_integrity='PASSED',files_hashed=len(manifest['files']),
                         evidence_audit='PASSED',coverage_checks=coverage_checks,coverage_recovery_checks=recovery_checks,
                         formal_jobs=jobs_checked,scheduled_outputs=outputs_checked,formal_recovery_outputs=jobs_checked,
                         measured_jobs=measured,table_statistics=statistics_checked,
                         raw_archive=raw_status,experiment_reproduction='NOT_RUN',gate='HOLD_FOR_B2_OR_EVIDENCE'),indent=2))


if __name__=='__main__':
    main()
