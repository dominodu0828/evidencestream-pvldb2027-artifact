"""Generate or validate an experiment PLAN. Never starts services or benchmarks."""
import argparse
import csv
import hashlib
import io
import json
import random
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
METHODS=['B0_full_sql','B1_indexed_partition','C_delta','B2_feldera']
EXPECTED_CHILD='d0cb47dc6f05d7801b0649446995a2c9ab7a2750e5e29c88eeeaf9edea6b0fb0'
ORDER_SEED=20261124


def sha(raw): return hashlib.sha256(raw).hexdigest()
def dump(obj): return json.dumps(obj,ensure_ascii=False,indent=2)+'\n'


def build():
    assert sha((ROOT/'experiments/bench_child_v2.py').read_bytes())==EXPECTED_CHILD
    conditions=[]
    catalog={}
    workload_dir='experiments/bench_workloads_v2_fix1_20261121_233227_178949'
    for name in ['high_accept_f32','high_accept_rect_f8']:
        p=ROOT/workload_dir/(name+'.json');raw=p.read_bytes();w=json.loads(raw)
        assert len(w['events'])==640
        catalog[name]={'status':'EXISTING_FROZEN_INPUT','path':p.relative_to(ROOT).as_posix(),'sha256':sha(raw),'arrivals':len(w['events']),'preload_events':0,'input_declared_read_every':w['stats']['read_every'],'runtime_schedule_bound_separately':True}
        conditions.append(dict(condition_id='bridge_'+name,phase='bridge',workload_id=name,profile='ND',batch_size=1,read_every=1,timed_events=640,preload_events=0))
        for profile in ['ND','NH','CD','CH']:
            conditions.append(dict(condition_id='alignment_'+name+'_'+profile,phase='alignment',workload_id=name,profile=profile,batch_size=1,read_every=256,timed_events=640,preload_events=0))
        for batch in [16,256]:
            conditions.append(dict(condition_id='batching_'+name+'_b'+str(batch),phase='batching',workload_id=name,profile='CH',batch_size=batch,read_every=256,timed_events=640,preload_events=0))
    def scale(name,U,H,L,Q,area,axes):
        catalog[name]={'status':'NOT_GENERATED','path':None,'sha256':None,'universe_pairs':U,'live_entities':H,'preload_events':L,'timed_events':8192,'nonempty_queries':Q,'total_queries':Q+1,'query_area_cells':area,'nominal_mean_fanout':Q*area/U,'axis_membership':axes,'provenance':'SYNTHETIC_SCALE_FROM_HLS_TEMPLATE','template_seed':4242,'query_seed':20261124,'value_seed':90210,'shuffle_seed':271828}
        conditions.append(dict(condition_id='scale_'+name,phase='scale',workload_id=name,profile='CH',batch_size=256,read_every=256,timed_events=8192,preload_events=L))
    for U in [256,4096,16384]:
        scale('state_u'+str(U),U,U,2*U,8,U//4,['state']+(['history_anchor'] if U==4096 else []))
    for L in [65536,262144]: scale('history_l'+str(L),4096,4096,L,8,1024,['history'])
    for fanout,area in [(2,64),(8,256),(32,1024)]: scale('fanout_f'+str(fanout),4096,4096,8192,128,area,['fanout'])
    for density in [1,4,16]: scale('density_d'+str(density),4096,4096*density,69632,8,1024,['density'])
    profiles={
        'ND':{'outer_interface':'direct','persistence':'native','inner_b2_interface':'HTTP','ack_metadata':'native_persistent'},
        'NH':{'outer_interface':'common_HTTP','persistence':'native','inner_b2_interface':'HTTP','ack_metadata':'native_persistent'},
        'CD':{'outer_interface':'direct','persistence':'common_D1_one_commit_per_new_event','inner_b2_interface':'HTTP','ack_metadata':'volatile_rebuilt_from_raw_log'},
        'CH':{'outer_interface':'common_HTTP','persistence':'common_D1_one_commit_per_new_event','inner_b2_interface':'HTTP','ack_metadata':'volatile_rebuilt_from_raw_log'},
    }
    sources=['src/engines.py','src/truth_v1.sql','src/feldera_adapter.py','src/feldera_program.sql','SEMANTICS_V1.md','experiments/bench_child_v2.py','experiments/b2_runtime.py','experiments/run_matrix_v2.py','experiments/BENCH_PROTOCOL_V2.md','tests/test_percentile_protocol.py','10_B2成本对齐与规模实验方案_20261124.md','11_ZCode_下一轮执行单_20261124.md']
    plan={'schema':'EVIDENCESTREAM_EXPERIMENT_PLAN_V3','created_utc':datetime.now(timezone.utc).isoformat(),'status':'PLAN_ONLY','execution_status':'NOT_RUN','harness_status':'NOT_IMPLEMENTED','gate':'HOLD_FOR_B2_OR_EVIDENCE','methods':METHODS,'profiles':profiles,'conditions':conditions,'workload_catalog':catalog,'axis_aliases':{'history_l8192':'state_u4096'},'source_snapshot':{s:sha((ROOT/s).read_bytes()) for s in sources},'source_snapshot_role':'Planning inputs only. New V3 code must receive a new execution binding and coverage; this snapshot does not authorize timing.','planned_runtime':{'version':'0.388.0+7f8e9ee121c4dcb718f857a501d26170faea4f2e','profile':'optimized','dataflow_workers':1,'manager_http_workers':4,'completion_poll_seconds':0.01,'fault_tolerance':'none','cpu_quota_cores_target':4,'memory_limit_gib_target':16,'actual_environment_status':'REPROBE_REQUIRED'},'schedule':{'order_seed':ORDER_SEED,'warmups':1,'measured_repeats':5,'parallel_jobs':1,'methods_form_paired_block':True,'read_rule':'Every R timed arrivals plus final partial prefix; preload-final is outside timed reads.','batch_rule':'B divides R. All ingress tokens complete before batch visibility; every accepted event still has its own FULL raw-log commit in CD/CH.'},'resource_policy':{'job_timeout_seconds':1800,'initial_active_run_budget_seconds':28800,'budget_status':'REESTIMATE_FROM_PILOT_BEFORE_FORMAL','memory_no_new_block_fraction':0.85,'memory_threshold_sustained_seconds':10,'min_disk_free_gib':2,'disk_reserve_next_block_uncompressed_multiplier':2,'partial_conditions':'REPORT_INCOMPLETE_OR_CENSORED_NO_FOURWAY_RANKING'},'planned_coverage':'BOUNDARY_EXACT_COVERAGE_V3','coverage_status':'NOT_RUN','new_implementation_required':True}
    plan['plan_revision']=2
    plan['supersedes_planning_draft']='b2_alignment_scale_v3_20261124'
    plan['transaction_classes']=['raw_log','ack_metadata','temp_derived','setup']
    plan['one_commit_contract']='One main-database FULL raw-log transaction per accepted event in CD/CH, not one total commit API call; preserve B1 TEMP transactions separately.'
    plan['batch_apply_strategy']={'B0_full_sql':'log_only_then_full_SQL_on_read','B1_indexed_partition':'ordered_version_state_then_unique_affected_cell_and_query_recompute','C_delta':'ordered_version_state_then_net_gated_cell_delta','B2_feldera':'raw_event_arrays_native_engine_incremental_processing'}
    return plan


def expand(plan):
    jobs=[]
    def add(c,kind,rep,warmup,position,method):
        n,r=c['timed_events'],c['read_every']; reads=(n+r-1)//r
        jobs.append({'sequence':len(jobs)+1,'job_id':f"{kind}_{c['condition_id']}_w{warmup}_r{rep}_{method}",'phase':c['phase'],'kind':kind,'condition_id':c['condition_id'],'method':method,'profile':c['profile'],'batch_size':c['batch_size'],'read_every':r,'timed_events':n,'preload_events':c['preload_events'],'expected_timed_reads':reads,'warmup':warmup,'repeat':rep,'method_order_position':position,'status':'PLANNED','timeout_seconds':1800})
    smoke=[c for c in plan['conditions'] if c['phase']=='bridge' or (c['phase']=='alignment' and c['profile']=='CH') or (c['phase']=='batching' and c['batch_size']==256)]
    for c in smoke:
        for pos,m in enumerate(METHODS): add(c,'smoke',0,0,pos,m)
    for phase in ['bridge','alignment','batching','scale']:
        cs=[c for c in plan['conditions'] if c['phase']==phase]
        if phase=='scale':
            # Resource-order pilot, never pooled with measured repetitions.
            for c in sorted(cs,key=lambda x:(x['preload_events'],plan['workload_catalog'][x['workload_id']]['total_queries'],x['condition_id'])):
                for pos,m in enumerate(METHODS): add(c,'pilot',0,0,pos,m)
        for warmup,repeat in [(1,0)]+[(0,r) for r in range(5)]:
            ordered=list(cs)
            phase_offset=['bridge','alignment','batching','scale'].index(phase)*1000
            random.Random(ORDER_SEED+phase_offset+100*warmup+repeat).shuffle(ordered)
            for c in ordered:
                rotation=(repeat+cs.index(c))%4
                for pos,m in enumerate(METHODS[rotation:]+METHODS[:rotation]): add(c,'formal',repeat,warmup,pos,m)
    return jobs


def validate(plan,jobs):
    assert plan['status']=='PLAN_ONLY' and plan['execution_status']==plan['coverage_status']=='NOT_RUN'
    assert len(plan['conditions'])==25 and len(plan['workload_catalog'])==13
    assert sum(c['phase']=='scale' for c in plan['conditions'])==11
    assert len({c['condition_id'] for c in plan['conditions']})==25
    assert len({j['job_id'] for j in jobs})==len(jobs)==668
    assert Counter(j['kind'] for j in jobs)=={'formal':600,'smoke':24,'pilot':44}
    formal=[j for j in jobs if j['kind']=='formal']
    assert Counter(j['phase'] for j in formal)=={'bridge':48,'alignment':192,'batching':96,'scale':264}
    assert sum(j['warmup'] for j in formal)==100
    for c in plan['conditions']:
        assert c['read_every']%c['batch_size']==0
        assert c['batch_size']==1 or c['profile']=='CH'
        rows=[j for j in formal if j['condition_id']==c['condition_id']]
        for method in METHODS:
            mr=[j for j in rows if j['method']==method]
            assert len(mr)==6 and sorted((j['warmup'],j['repeat']) for j in mr)==[(0,r) for r in range(5)]+[(1,0)]
        if c['phase']=='scale':
            w=plan['workload_catalog'][c['workload_id']]
            assert w['live_entities']<=10**6 and w['preload_events']>=w['universe_pairs']+w['live_entities']
            assert w['total_queries']==w['nonempty_queries']+1 and c['timed_events']==8192
    assert jobs==expand(plan),'job expansion must be reproducible from plan'
    for path,digest in plan['source_snapshot'].items(): assert sha((ROOT/path).read_bytes())==digest,path
    for name,w in plan['workload_catalog'].items():
        if w['status']=='EXISTING_FROZEN_INPUT': assert sha((ROOT/w['path']).read_bytes())==w['sha256'],name
        else: assert w['path'] is None and w['sha256'] is None,'unbuilt scale inputs must not claim hashes'
    return {'status':'PLAN_VALIDATED_NOT_EXECUTED','unique_conditions':25,'formal_jobs':600,'warmup_jobs':100,'measured_jobs':500,'smoke_jobs':24,'scale_pilot_jobs':44,'scale_conditions_not_generated':11,'cost_alignment_formal_jobs':336,'scale_formal_jobs_upper_bound':264,'new_benchmarks_started':0,'gate':'HOLD_FOR_B2_OR_EVIDENCE'}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--output',type=Path)
    g.add_argument('--validate-plan',type=Path)
    args=p.parse_args()
    if args.validate_plan:
        directory=args.validate_plan
        manifest=json.loads((directory/'PLAN_FILES.json').read_bytes())
        for name,meta in manifest['files'].items():
            path=(directory/name).resolve();assert path.is_relative_to(directory.resolve())
            raw=path.read_bytes();assert len(raw)==meta['bytes'] and sha(raw)==meta['sha256'],name
        plan=json.loads((directory/'plan.json').read_bytes())
        jobs=list(csv.DictReader(io.StringIO((directory/'jobs_plan.csv').read_text(encoding='utf-8'))))
        for j in jobs:
            for k in ['sequence','batch_size','read_every','timed_events','preload_events','expected_timed_reads','warmup','repeat','method_order_position','timeout_seconds']:j[k]=int(j[k])
        result=validate(plan,jobs)
    else:
        directory=args.output;directory.mkdir(parents=True,exist_ok=False)
        plan=build();jobs=expand(plan);result=validate(plan,jobs)
        (directory/'plan.json').write_text(dump(plan),encoding='utf-8')
        with (directory/'jobs_plan.csv').open('x',encoding='utf-8',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(jobs[0]));writer.writeheader();writer.writerows(jobs)
        (directory/'plan_validation.json').write_text(dump(result),encoding='utf-8')
        (directory/'README.md').write_text('# V3 实验计划 r2，尚未执行\n\n600 正式 jobs 是全部条件可行时的上限，另24 smoke+44规模pilot。新公共日志/HTTP/批量runner、11规模输入均未实现/生成，coverage未运行。先读项目根10号方案与11号执行单。jobs_plan.csv中的PLANNED不代表子进程已启动。r2补充B1 TEMP事务与四方batch策略，r1保留。\n\n本目录已冻结计划文件hash。修改设计要新版本，不能直接改CSV并沿用旧coverage。source_snapshot是规划时现有代码，实际V3实现必须另绑。验证命令：`python scripts/plan_b2_alignment_scale_v3.py --validate-plan '+directory.relative_to(ROOT).as_posix()+'`。\n',encoding='utf-8')
        files={f.name:{'bytes':f.stat().st_size,'sha256':sha(f.read_bytes())} for f in sorted(directory.iterdir()) if f.is_file()}
        (directory/'PLAN_FILES.json').write_text(dump({'planner_sha256':sha(Path(__file__).read_bytes()),'files':files}),encoding='utf-8')
    print(dump(result))


if __name__=='__main__': main()
