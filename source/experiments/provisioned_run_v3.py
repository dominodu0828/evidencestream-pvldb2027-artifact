"""Execute an authorized first session on the provisioned, isolated Linux host.

All phases fail closed, retain their originals, and use the preregistered plans.
This controller does not purchase resources or alter host security settings.
"""
import argparse,datetime,hashlib,json,os,signal,subprocess,sys,time,traceback,threading,math,shutil
from pathlib import Path
from formal_runtime_v3 import ROOT,digest,snapshot
from runtime_resources_v3 import cgroup_path,require_finite_limits
from sealed_evidence_cache_v3 import release_sealed_job

def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x') as f:
        json.dump(value,f,indent=2,sort_keys=True); f.write('\n'); f.flush(); os.fsync(f.fileno())

def api(path='',body=None,method=None):
    import urllib.request
    request=urllib.request.Request('http://127.0.0.1:18080'+path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type':'application/json'},method=method)
    with urllib.request.urlopen(request,timeout=20) as response:
        raw=response.read()
        return json.loads(raw) if raw else None

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--native',type=Path,required=True)
    p.add_argument('--run-dir',type=Path,required=True)
    p.add_argument('--hours',type=float,default=4)
    p.add_argument('--scale-manifest',type=Path,required=True)
    args=p.parse_args()
    native=args.native.resolve(); base=native.parent; run=args.run_dir.resolve()
    run.mkdir(parents=True,exist_ok=False)
    started=time.monotonic(); deadline=started+args.hours*3600
    manager=None
    heartbeat_stop=threading.Event()
    active={'step':'STARTUP'}
    def progress(stage,**fields):
        record={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'stage':stage,
                'elapsed_seconds':time.monotonic()-started,'research_gate':'HOLD',**fields}
        with (run/'progress.jsonl').open('a') as f:
            f.write(json.dumps(record,sort_keys=True)+'\n'); f.flush();os.fsync(f.fileno())
        print(json.dumps(record),flush=True)
    def step(name,command,timeout=1800):
        remaining=deadline-time.monotonic()
        if remaining<=0: raise TimeoutError('first-session budget exhausted before '+name)
        active['step']=name
        d=run/'steps'/name;d.mkdir(parents=True)
        write(d/'command.json',command);progress('RUNNING',step=name)
        begin=time.monotonic()
        with (d/'stdout').open('wb') as out,(d/'stderr').open('wb') as err:
            proc=subprocess.Popen(command,stdout=out,stderr=err,start_new_session=True)
            try: code=proc.wait(timeout=min(timeout,remaining))
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid,signal.SIGKILL);proc.wait();code=124
        write(d/'exit.json',{'code':code,'seconds':time.monotonic()-begin})
        progress('PASS' if code==0 else 'FAIL',step=name,code=code)
        if code: raise RuntimeError(f'{name} failed with exit {code}; see {d}')
    python=sys.executable
    os.environ['PYTHONPATH']=os.pathsep.join(str(ROOT/p) for p in ('src','experiments','tests'))
    def heartbeat():
        while not heartbeat_stop.wait(300):
            completed={}
            for phase in ('smoke-coverage','smoke','cost-coverage','cost','scale-coverage','scale_pilot','scale-formal-coverage','scale_formal'):
                completed[phase]=sum(1 for p in (run/phase).glob('*/evidence/receipt.json')
                                     if json.loads(p.read_bytes()).get('status')=='PASS')
            progress('HEARTBEAT',step=active['step'],completed=completed)
            report={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    'step':active['step'],'completed':completed,'research_gate':'HOLD'}
            temp=run/'status-latest.tmp';temp.write_text(json.dumps(report,indent=2)+'\n')
            temp.replace(run/'status-latest.json')
    heartbeat_thread=threading.Thread(target=heartbeat,daemon=True)
    heartbeat_thread.start()
    try:
        cores,memory=require_finite_limits(cgroup_path())
        assert cores==4 and memory==16*2**30,(cores,memory)
        env={**os.environ,'LD_LIBRARY_PATH':str(native/'deps/rdkafka/lib')}
        # Source changes are complete before this point. Startup and compilation
        # caches are separately recorded and never included as stream timing.
        with (run/'manager.log').open('wb') as log:
            manager=subprocess.Popen([str(base/'start-manager.sh')],stdout=log,stderr=log,env=env)
        for _ in range(90):
            if manager.poll() is not None: raise RuntimeError('manager exited during startup')
            try:
                state=api('/v0/pipelines/evidencestream_b2_native_optimized');break
            except Exception: time.sleep(1)
        else: raise TimeoutError('manager startup timeout')
        assert state['program_status']=='Success'
        assert state['program_config']['profile']=='optimized'
        assert state['platform_version']=='0.388.0+7f8e9ee121c4dcb718f857a501d26170faea4f2e'
        assert state['program_code'].encode()==(ROOT/'src/feldera_program.sql').read_bytes()
        binaries=list((native/'compiler/rust-compilation/pipeline-binaries').glob(f"pipeline_{state['id']}_v{state['program_version']}_sc_*"))
        assert len(binaries)==1
        binary=binaries[0];binary_sha=digest(binary);assert binary.name.endswith('_ic_'+binary_sha)
        wheel=next((base/'artifacts').glob('psutil-7.2.2-*.whl'))
        lock=snapshot(wheel,native/'pipeline-manager',binary)
        write(run/'linux-artifacts.lock.json',lock)
        runtime={'name':state['name'],'id':state['id'],'base_url':'http://127.0.0.1:18080',
            'lease_dir':str(native/'locks'),'binary':str(binary),'binary_sha256':binary_sha,
            'manager_pid':manager.pid,'manager_binary':str(native/'pipeline-manager'),
            'manager_sha256':digest(native/'pipeline-manager'),
            'pipeline':{k:state[k] for k in ('id','program_status','platform_version','program_config','runtime_config')},
            'smoke_dir':str(run/'smoke'),'cgroups':lock['cgroups'],'cgroup_path':str(cgroup_path()),
            'cargo_lock_sha256':digest(native/'compiler/rust-compilation/Cargo.lock')}
        write(run/'runtime.json',runtime)
        runtime_file=str(run/'runtime.json');lock_file=str(run/'linux-artifacts.lock.json')
        progress('RUNTIME_LOCKED',binary_sha256=binary_sha)
        step('runtime-lock',[python,'-B',str(ROOT/'experiments/formal_runtime_v3.py'),lock_file])
        step('regression',[python,'-B',str(ROOT/'tests/verify_v3_local_semantics.py'),str(run/'four-way-regression'),'--live-runtime',runtime_file],3600)
        step('faults',[python,'-B',str(ROOT/'tests/verify_v3_live_faults.py'),runtime_file,str(run/'live-faults')])
        step('batch-edges',[python,'-B',str(ROOT/'tests/verify_v3_live_batch_edges.py'),runtime_file,str(run/'batch-edges')])
        step('smoke-coverage',[python,'-B',str(ROOT/'experiments/live_matrix_v3.py'),runtime_file,str(run/'smoke-coverage')],3600)
        step('smoke',[python,'-B',str(ROOT/'experiments/live_matrix_v3.py'),runtime_file,str(run/'smoke'),'--coverage',str(run/'smoke-coverage')],3600)
        progress('SMOKE_24_PASSED')
        step('cost-coverage',[python,'-B',str(ROOT/'experiments/collect_formal_coverage_v3.py'),'--phase','cost',
             '--run-dir',str(run/'cost-coverage'),'--lock',lock_file,'--runtime',runtime_file],5400)
        from run_matrix_v3 import read,schedule,verify_smoke_prerequisites
        coverage=run/'cost-coverage/coverage-index.json'
        auth={'status':'AUTHORIZED_FOR_PHASE','binding':read(coverage)['binding'],
              'job_ids':[j['job_id'] for j in schedule('cost')],'coverage_sha256':digest(coverage),
              'smoke_ledger_sha256':verify_smoke_prerequisites(run/'runtime.json'),
              'basis':'User instruction 2026-11-25: pass gates then run experiments for first few hours',
              'session_budget_seconds':args.hours*3600}
        write(run/'cost-authorization.json',auth)
        command=[python,'-B',str(ROOT/'experiments/run_matrix_v3.py'),'--phase','cost','--run-dir',str(run/'cost'),
                 '--lock',lock_file,'--runtime',runtime_file,'--coverage',str(coverage),
                 '--authorization',str(run/'cost-authorization.json'),
                 '--sealed-authorization-sha256',digest(run/'cost-authorization.json'),
                 '--budget-seconds',str(max(1,int(deadline-time.monotonic())))]
        step('cost-static-preflight',command+['--preflight-only'])
        step('cost',command,max(1,int(deadline-time.monotonic())))
        progress('COST_336_PASSED')
        write(run/'cost-checkpoint.json',{'status':'COST_COMPLETE_SCALE_PENDING','research_gate':'HOLD','cost_jobs':336})
        scale=args.scale_manifest.resolve(strict=True)
        scale_data=read(scale)
        assert scale_data['generator_sha256']==digest(ROOT/'experiments/gen_scale_workloads_v3.py')
        assert scale_data['history_axis_pairing']=='PASS' and len(scale_data['workloads'])==11
        for spec in scale_data['workloads'].values():
            assert digest(scale.parent/spec['path'])==spec['sha256']
        def scale_coverage(phase,folder):
            step(folder,[python,'-B',str(ROOT/'experiments/collect_formal_coverage_v3.py'),
                 '--phase',phase,'--run-dir',str(run/folder),'--lock',lock_file,
                 '--runtime',runtime_file,'--scale-manifest',str(scale)],max(1,int(deadline-time.monotonic())))
            return run/folder/'coverage-index.json'
        def scale_phase(phase,coverage,previous,resource=None):
            authorization={'status':'AUTHORIZED_FOR_PHASE','binding':read(coverage)['binding'],
                'job_ids':[j['job_id'] for j in schedule(phase)],'coverage_sha256':digest(coverage),
                'smoke_ledger_sha256':verify_smoke_prerequisites(run/'runtime.json'),
                'basis':auth['basis'],'previous_run':str(run/previous),
                'previous_receipt_sha256':digest(run/previous/'phase-receipt.json')}
            if resource:
                authorization.update(resource_gate=str(resource),resource_gate_sha256=digest(resource))
            path=run/(phase+'-authorization.json');write(path,authorization)
            command=[python,'-B',str(ROOT/'experiments/run_matrix_v3.py'),'--phase',phase,
                '--run-dir',str(run/phase),'--lock',lock_file,'--runtime',runtime_file,
                '--coverage',str(coverage),'--authorization',str(path),
                '--sealed-authorization-sha256',digest(path),
                '--budget-seconds',str(max(1,int(deadline-time.monotonic())))]
            step(phase+'-static-preflight',command+['--preflight-only'])
            step(phase,command,max(1,int(deadline-time.monotonic())))
        coverage=scale_coverage('scale_pilot','scale-coverage')
        scale_phase('scale_pilot',coverage,'cost')
        progress('SCALE_44_PILOT_PASSED')
        pilot=run/'scale_pilot'
        elapsed=sum(read(pilot/j['job_id']/'exit.json')['wall_ns']/1e9 for j in schedule('scale_pilot'))
        pilot_phase_exit=run/'steps/scale_pilot/exit.json'
        pilot_wall=read(pilot_phase_exit)['seconds']
        assert read(pilot_phase_exit)['code']==0 and pilot_wall>=elapsed
        # Reserve one more coverage pass plus six formal repetitions. The
        # runner independently validates memory/disk samples and exact seals.
        remaining=deadline-time.monotonic()
        # Include validation/cache-management costs observed outside child timers.
        estimate=math.ceil(pilot_wall*7+120)
        if estimate>remaining:
            write(run/'first-session-receipt.json',{'status':'COST_AND_PILOT_COMPLETE_FORMAL_SCALE_DEFERRED',
                'research_gate':'HOLD','cost_jobs':336,'scale_pilot_jobs':44,'scale_formal_jobs':0,
                'remaining_seconds':remaining,'estimated_required_seconds':estimate})
            progress('SCALE_FORMAL_DEFERRED_SESSION_BUDGET',remaining_seconds=remaining,estimate_seconds=estimate)
            return
        resource=run/'scale-resource-gate.json'
        from run_matrix_v3 import PLAN,manifest
        policy=read(PLAN/'plan.json')['resource_policy']
        peak=0;observed_free=math.inf;block_bytes={}
        for job in schedule('scale_pilot'):
            directory=pilot/job['job_id']
            for sample in read(directory/'evidence/resources.json'):
                peak=max(peak,sample['memory_current']);observed_free=min(observed_free,sample['disk_free'])
            condition=job['condition_id']
            block_bytes[condition]=block_bytes.get(condition,0)+sum(v['bytes'] for v in read(directory/'seal.json')['files'].values())
            release_sealed_job(directory,run,'pilot_resource_summary')
        reserve=max(block_bytes.values())*policy['disk_reserve_next_block_uncompressed_multiplier']
        minimum=max(policy['min_disk_free_gib']*2**30,reserve)
        if peak>=policy['memory_no_new_block_fraction']*memory or min(observed_free,shutil.disk_usage(run).free)<minimum:
            write(run/'first-session-receipt.json',{'status':'COST_AND_PILOT_COMPLETE_FORMAL_SCALE_RESOURCE_HOLD',
                 'research_gate':'HOLD','peak_memory':peak,'minimum_disk_bytes':minimum})
            progress('SCALE_FORMAL_RESOURCE_HOLD')
            return
        write(resource,{'status':'PASS','pilot_receipt_sha256':digest(pilot/'phase-receipt.json'),
             'job_ids':[j['job_id'] for j in schedule('scale_formal')],
             'budget_seconds':int(remaining),'pilot_elapsed_seconds':elapsed,
             'pilot_phase_wall_seconds':pilot_wall,'pilot_phase_exit_sha256':digest(pilot_phase_exit),
             'estimated_coverage_and_formal_seconds':estimate,
             'peak_memory':peak,'minimum_disk_bytes':minimum,
             'basis':'Runner must independently validate sealed pilot memory, disk and wall-time bounds.'})
        coverage=scale_coverage('scale_formal','scale-formal-coverage')
        scale_phase('scale_formal',coverage,'scale_pilot',resource)
        write(run/'first-session-receipt.json',{'status':'ALL_PHASES_COMPLETE','research_gate':'HOLD',
            'cost_jobs':336,'scale_pilot_jobs':44,'scale_formal_jobs':264})
        progress('ALL_PHASES_PASSED')
    except BaseException as exc:
        progress('STOPPED',reason=repr(exc))
        write(run/'failure.json',{'error':repr(exc),'traceback':traceback.format_exc()})
        raise
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=2)
        if manager and manager.poll() is None:
            try: api('/v0/pipelines/evidencestream_b2_native_optimized/stop?force=true',{},'POST')
            except Exception: pass
            manager.send_signal(signal.SIGINT)
            try:manager.wait(timeout=30)
            except subprocess.TimeoutExpired:manager.kill();manager.wait()

if __name__=='__main__': main()
