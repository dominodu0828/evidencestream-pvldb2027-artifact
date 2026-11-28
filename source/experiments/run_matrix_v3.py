"""Fail-closed formal runner for the unchanged V3 preregistration."""
import argparse
import csv
import fcntl
import json
import math
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from formal_runtime_v3 import ROOT, digest, require, verify
from runtime_resources_v3 import cgroup_path
from sealed_evidence_cache_v3 import release_sealed_job, release_smoke_ledger

PLAN = ROOT / "experiments/plans/b2_alignment_scale_v3_20261124_r2"
PHASE_COUNTS = {"cost":336, "scale_pilot":44, "scale_formal":264}
CHILD = ROOT / "experiments/live_job_v3.py"
REQUIRED = {"job.json","command.json","stdout","stderr","exit.json","evidence/receipt.json",
            "evidence/events.sqlite","evidence/outputs.json","evidence/batches.json",
            "evidence/traces.json","evidence/resources.json","evidence/oracle.json",
            "evidence/initial.json","evidence/recovery.json"}


def read(path):
    return json.loads(Path(path).read_bytes())


def emit(path, value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    with path.open("x") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())


def preflight_binding():
    files = {"requirements-v3-linux-x86_64.lock", "SEMANTICS_V1.md", "experiments/bench_protocol_v3.json"}
    for parent, pattern in (("experiments","*.py"),("src","*"),("scripts","*.py"),("tests","*.py")):
        files.update(p.relative_to(ROOT).as_posix() for p in (ROOT/parent).glob(pattern) if p.is_file())
    return {"source":{p:digest(ROOT/p) for p in sorted(files)},
            "protocol_sha256":digest(ROOT/"experiments/BENCH_PROTOCOL_V3.md"),
            "plan_sha256":digest(PLAN/"plan.json"),"jobs_plan_sha256":digest(PLAN/"jobs_plan.csv")}


def schedule(phase):
    require(digest(PLAN/"jobs_plan.csv")=="9c7f5a1a4f3b6ff7521cdc820e8d2368a0a1ee6f28e055a1b58def908eab6e7f"
            and digest(PLAN/"plan.json")=="63446bb65d721cc3b31af21f0902592fe191a4cba337d80c5d2564c41cb61efd",
            "preregistered plan changed")
    with (PLAN/"jobs_plan.csv").open(newline="") as stream:
        rows=list(csv.DictReader(stream))
    jobs=[]
    for job in rows:
        cost=job["phase"] in {"bridge","alignment","batching"}
        if (phase=="cost" and cost and job["kind"]=="formal"
            or phase=="scale_pilot" and not cost and job["phase"]=="scale" and job["kind"]=="pilot"
            or phase=="scale_formal" and job["phase"]=="scale" and job["kind"]=="formal"):
            jobs.append(job)
    ids=[j["job_id"] for j in jobs]
    require(len(jobs)==len(set(ids))==PHASE_COUNTS[phase], "preregistered job count/identity mismatch")
    require(all(re.fullmatch(r"[A-Za-z0-9_-]+", v) for v in ids), "unsafe job ID")
    return jobs


def coverage_key(job):
    return "/".join(job[k] for k in ("condition_id","method","profile","batch_size","read_every"))


def configuration(job):
    return {k:job[k] for k in ("condition_id","method","profile","batch_size","read_every",
                                "timed_events","preload_events","expected_timed_reads")}


def manifest(directory):
    files={}
    require(directory.is_dir() and not directory.is_symlink(), "invalid evidence directory")
    for p in sorted(directory.rglob("*")):
        require(not p.is_symlink(), f"symlink in evidence: {p}")
        if p.is_dir():
            continue
        require(p.is_file(), f"non-file evidence: {p}")
        rel=p.relative_to(directory).as_posix()
        if rel!="seal.json":
            files[rel]={"sha256":digest(p),"bytes":p.stat().st_size}
    return files


def validate_job(directory, job, input_sha, *, coverage):
    require(REQUIRED <= {p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()},
            f"missing evidence: {directory}")
    require(read(directory/"job.json")==job and read(directory/"exit.json")["code"]==0,
            f"job identity or exit mismatch: {directory}")
    receipt=read(directory/"evidence/receipt.json")
    require(receipt["status"]=="PASS" and receipt["coverage"] is coverage and receipt["job"]==job
            and receipt["input_sha256"]==input_sha and receipt["scheduled_reads"]==int(job["expected_timed_reads"])
            and receipt["batches"]==math.ceil(int(job["timed_events"])/int(job["batch_size"])),
            f"job receipt mismatch: {directory}")
    evidence=directory/"evidence"
    require(read(evidence/"resources.json"),"missing resource samples")
    outputs=read(evidence/"outputs.json")
    scheduled=[x["prefix"] for x in outputs if x["scheduled"]]
    timed=int(job["timed_events"])
    step=int(job["read_every"])
    expected=list(range(step,timed,step))+[timed]
    require(scheduled==expected and (coverage or len(outputs)==len(expected)),
            "inexact scheduled read evidence")
    oracle=read(evidence/"oracle.json")
    require(oracle==[{"prefix":0,"output":read(evidence/"initial.json")}]+[
        {"prefix":v["prefix"],"output":v["output"]} for v in outputs]
        and read(evidence/"recovery.json")==oracle[-1]["output"],"oracle or recovery mismatch")
    rows=read(evidence/"batches.json")
    preload=int(job["preload_events"])
    batch=int(job["batch_size"])
    require([(r["first_arrival_index"],r["visible_prefix_seq"],r["durable_count"]) for r in rows]
            ==[(preload+i+1,preload+min(i+batch,timed),min(batch,timed-i))
               for i in range(0,timed,batch)],"batch receipt summary mismatch")
    uri=(evidence/"events.sqlite").resolve().as_uri()+"?mode=ro&immutable=1"
    require(not (evidence/"events.sqlite-wal").exists(),"uncheckpointed SQLite WAL")
    table="raw_events"
    if job["profile"] in ("ND","NH"):
        table="accepted_events" if job["method"]=="B2_feldera" else "events"
    with sqlite3.connect(uri,uri=True) as conn:
        require(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"SQLite integrity failed")
        require(conn.execute(f"SELECT COUNT(*), MIN(seq), MAX(seq) FROM {table}").fetchone()
                ==(preload+timed,1,preload+timed),"durable event count mismatch")
    return receipt


def verify_seal(directory, binding, job, input_sha, *, coverage=False, release_cache=True):
    require(not (directory/"seal.json").is_symlink(), "symlinked seal")
    sealed=read(directory/"seal.json")
    require(sealed=={"binding":binding,"files":manifest(directory)}, f"job seal mismatch: {directory}")
    result=validate_job(directory,job,input_sha,coverage=coverage)
    if release_cache:
        release_sealed_job(directory,directory.parent.parent,'verified_seal')
    return result


def coverage_index(path, jobs, binding):
    index=read(path)
    expected={coverage_key(j):configuration(j) for j in jobs}
    require(index["binding"]==binding and set(index["entries"])==set(expected),
            "coverage does not bind the exact phase configuration set")
    plan=read(PLAN/"plan.json")
    condition_ids={x["condition_id"]:x["workload_id"] for x in plan["conditions"]}
    groups={}
    inputs={}
    for key, config in expected.items():
        row=index["entries"][key]
        directory=Path(row["directory"]).resolve(strict=True)
        workload=Path(row["input"]).resolve(strict=True)
        input_sha=digest(workload)
        require(input_sha==row["input_sha256"],f"input hash mismatch: {key}")
        condition=condition_ids[config["condition_id"]]
        catalog=plan["workload_catalog"][condition]
        if catalog["sha256"]:
            require(catalog["sha256"]==input_sha,f"frozen cost input mismatch: {key}")
        else:
            scale_manifest=Path(index["scale_manifest"]).resolve(strict=True)
            require(digest(scale_manifest)==binding["scale_manifest_sha256"],"scale manifest mismatch")
            spec=read(scale_manifest)["workloads"][condition]
            require(spec["sha256"]==input_sha and spec["bytes"]==workload.stat().st_size,
                    f"frozen scale input mismatch: {key}")
        require(coverage_key(row["job"])==key and configuration(row["job"])==config,
                f"wrong coverage job configuration: {key}")
        require(digest(directory/"seal.json")==row["seal_sha256"],"coverage seal digest mismatch")
        verify_seal(directory,binding,row["job"],input_sha,coverage=True)
        evidence=directory/"evidence"
        outputs=read(evidence/"outputs.json")
        timed=int(config["timed_events"])
        batch=int(config["batch_size"])
        require([x["prefix"] for x in outputs]==[min(i+batch,timed) for i in range(0,timed,batch)],
                "coverage lacks exact batch boundaries")
        group=tuple(digest(evidence/name) for name in ("outputs.json","initial.json","recovery.json"))
        groups.setdefault(config["condition_id"],[]).append(group)
        inputs[key]=(workload,input_sha)
    require(all(len(values)==4 and len(set(values))==1 for values in groups.values()),
            "four-method exact outputs differ")
    return inputs


def resource_preflight(policy, run_dir, reserve, *, observe=True):
    mount=cgroup_path()
    require(shutil.disk_usage(run_dir.parent).free >= max(policy["min_disk_free_gib"]*2**30,reserve),
            "insufficient disk reserve")
    limit=int((mount/"memory.max").read_text())
    maximum=limit*policy["memory_no_new_block_fraction"]
    deadline=time.monotonic()+policy["memory_threshold_sustained_seconds"]
    while int((mount/"memory.current").read_text())>=maximum:
        require(observe and time.monotonic()<deadline,"sustained high memory pressure")
        time.sleep(0.5)


def verify_smoke_prerequisites(runtime_path):
    """Recompute seals for the same-source/runtime 24-job smoke milestone."""
    from live_matrix_v3 import ledger, planned, compare_four_way
    runtime = read(runtime_path)
    smoke = Path(runtime['smoke_dir']).resolve(strict=True)
    binding = read(smoke/'execution-binding.json')
    require(binding['stage'] == 'SMOKE' and binding['runtime_sha256'] == digest(runtime_path),
            'smoke does not bind current runtime')
    require(binding['protocol_binding_sha256'] == digest(ROOT/'experiments/bench_protocol_v3.json')
            and binding['plan_sha256'] == digest(PLAN/'plan.json')
            and binding['jobs_plan_sha256'] == digest(PLAN/'jobs_plan.csv'), 'smoke source/plan binding mismatch')
    protocol = read(ROOT/'experiments/bench_protocol_v3.json')
    require(protocol['protocol_sha256'] == digest(ROOT/protocol['protocol_path']), 'smoke protocol changed')
    require(all(digest(ROOT/p) == value for p,value in protocol['implementations'].items()),
            'smoke implementation changed')
    require(ledger(smoke) == read(smoke/'ledger.json'), 'smoke raw artifact ledger mismatch')
    jobs = planned()
    require(read(smoke/'four-way.json') == compare_four_way(smoke,jobs), 'smoke four-way mismatch')
    for job,path in jobs:
        receipt = read(smoke/job['job_id']/'evidence/receipt.json')
        require(read(smoke/job['job_id']/'exit.json')['code'] == 0 and receipt['status'] == 'PASS'
                and receipt['coverage'] is False and receipt['job'] == job
                and receipt['input_sha256'] == digest(path), 'smoke job is incomplete')
    release_smoke_ledger(smoke,runtime_path.parent)
    return digest(smoke/'ledger.json')


def run_child(command, directory, timeout):
    with (directory/"stdout").open("xb") as stdout, (directory/"stderr").open("xb") as stderr:
        with subprocess.Popen(command,stdout=stdout,stderr=stderr,start_new_session=True) as process:
            try:
                return process.wait(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                try:
                    os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                return 124 if isinstance(exc,subprocess.TimeoutExpired) else 130


def execute(args, jobs, inputs, binding, gate, policy, reserve, budget):
    root=args.run_dir
    if args.resume:
        require(read(root/"execution-binding.json")==binding and read(root/"gate.json")==gate,
                "resume binding mismatch")
    else:
        root.mkdir()
        emit(root/"execution-binding.json",binding)
        emit(root/"gate.json",gate)
    require(not (root/"phase-receipt.json").exists(), "phase already sealed")
    expected_ids={j["job_id"] for j in jobs}
    require({p.name for p in root.iterdir()} <= expected_ids | {"gate.json","execution-binding.json"},
            "unexpected phase artifacts")
    spent=0
    for job in jobs:
        directory=root/job["job_id"]
        if directory.exists():
            verify_seal(directory,binding,job,inputs[coverage_key(job)][1])
            spent+=read(directory/"exit.json")["wall_ns"]/1e9
    for job in jobs:
        directory=root/job["job_id"]
        if directory.exists():
            continue
        require(spent<budget,"phase wall-time budget exhausted")
        resource_preflight(policy,root,reserve)
        directory.mkdir()
        emit(directory/"job.json",job)
        workload,input_sha=inputs[coverage_key(job)]
        require(digest(workload)==input_sha and digest(args.runtime)==binding["runtime_sha256"]
                and preflight_binding()==binding["implementation"],"resolved inputs changed during phase")
        command=[sys.executable,"-B",str(CHILD),str(directory/"job.json"),str(workload),
                 str(args.runtime),str(directory/"evidence"),"--formal-gate",str(root/"gate.json")]
        emit(directory/"command.json",command)
        start=time.monotonic_ns()
        code=run_child(command,directory,min(int(job["timeout_seconds"]),budget-spent))
        elapsed=time.monotonic_ns()-start
        emit(directory/"exit.json",{"code":code,"wall_ns":elapsed})
        require(code==0,f"child failed ({code}): {directory}")
        validate_job(directory,job,input_sha,coverage=False)
        emit(directory/"seal.json",{"binding":binding,"files":manifest(directory)})
        release_sealed_job(directory,root.parent,'new_formal_job_sealed')
        spent+=elapsed/1e9
    emit(root/"phase-receipt.json",{"status":"PASS","binding":binding,
         "jobs":{j["job_id"]:digest(root/j["job_id"]/"seal.json") for j in jobs}})


def verify_live_runtime(runtime, lock, plan):
    from live_matrix_v3 import live
    wanted=plan["planned_runtime"]
    pipeline=runtime["pipeline"]
    require(pipeline["platform_version"]==wanted["version"]
            and pipeline["program_config"]["profile"]==wanted["profile"]
            and pipeline["runtime_config"]["workers"]==wanted["dataflow_workers"]
            and pipeline["runtime_config"]["fault_tolerance"]["model"]==wanted["fault_tolerance"],
            "live runtime differs from preregistered Feldera settings")
    proc=Path(f"/proc/{runtime['manager_pid']}")
    require(cgroup_path(runtime['manager_pid']) == cgroup_path(), 'manager and driver cgroups differ')
    require(digest(proc/"exe")==lock["feldera"]["manager"]["sha256"], "mapped manager executable differs")
    env=dict(item.split(b"=",1) for item in (proc/"environ").read_bytes().split(b"\0") if b"=" in item)
    require(env.get(b"LD_LIBRARY_PATH",b"").decode()==lock["loader_library_path"]
            and not env.get(b"LD_PRELOAD"), "manager loader settings differ from lock")
    argv=(proc/"cmdline").read_bytes().split(b"\0")
    option=b"--http-workers"
    workers=argv[argv.index(option)+1] if option in argv else env.get(b"FELDERA_HTTP_WORKERS")
    require(workers==str(wanted["manager_http_workers"]).encode(),
            "Feldera HTTP worker count must be explicitly pinned")
    cpu_max,memory_max=(lock["cgroups"][k] for k in ("cpu.max","memory.max"))
    quota,period=map(int,cpu_max.split())
    require(quota==period*wanted["cpu_quota_cores_target"]
            and int(memory_max)==wanted["memory_limit_gib_target"]*2**30,"runtime resource limits differ")
    live(runtime)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase",choices=PHASE_COUNTS,required=True)
    for name in ("run-dir","lock","runtime","coverage","authorization","sealed-authorization-sha256"):
        parser.add_argument("--"+name,type=str if name.endswith("sha256") else Path,required=True)
    parser.add_argument("--preflight-only",action="store_true")
    parser.add_argument("--resume",action="store_true")
    parser.add_argument("--budget-seconds", type=int, default=14400)
    args=parser.parse_args()
    try:
        args.run_dir=args.run_dir.resolve()
        lock=verify(read(args.lock))
        require(f'psutil=={lock["psutil"]["version"]} --hash=sha256:{lock["psutil"]["wheel"]["sha256"]}'
                in (ROOT/"requirements-v3-linux-x86_64.lock").read_text().splitlines(),
                "Python wheel is not pinned by the install lock")
        runtime=read(args.runtime)
        policy=read(PLAN/"plan.json")["resource_policy"]
        jobs=schedule(args.phase)
        index=read(args.coverage)
        basis={"implementation":preflight_binding(),"lock_sha256":digest(args.lock),
               "runtime_sha256":digest(args.runtime),"phase":args.phase,
               "scale_manifest_sha256":index["binding"]["scale_manifest_sha256"]}
        require(digest(args.authorization)==args.sealed_authorization_sha256,"authorization SHA mismatch")
        auth=read(args.authorization)
        require(auth["status"]=="AUTHORIZED_FOR_PHASE" and auth["binding"]==basis and
                auth["job_ids"]==[j["job_id"] for j in jobs] and
                auth["coverage_sha256"]==digest(args.coverage),
                "authorization does not bind exact phase/job IDs/evidence")
        require(runtime["manager_sha256"]==lock["feldera"]["manager"]["sha256"] and
                runtime["binary_sha256"]==lock["feldera"]["optimized_binary"]["sha256"] and
                digest(runtime["manager_binary"])==runtime["manager_sha256"] and
                digest(runtime["binary"])==runtime["binary_sha256"],"Feldera runtime/lock mismatch")
        inputs=coverage_index(args.coverage,jobs,basis)
        require(verify_smoke_prerequisites(args.runtime) == auth['smoke_ledger_sha256'],
                'authorization smoke binding mismatch')
        reserve,budget=prior_phase(args.phase,auth,basis,policy)
        require(0 < args.budget_seconds <= policy['initial_active_run_budget_seconds'], 'invalid first-run budget')
        budget = min(budget, args.budget_seconds)
        resource_preflight(policy,args.run_dir,reserve,observe=not args.preflight_only)
        require(args.run_dir.exists()==args.resume,"run directory existence does not match --resume")
        gate={"status":"FORMAL_PHASE_AUTHORIZED","runtime_sha256":basis["runtime_sha256"],
              "jobs":{j["job_id"]:{"job":j,"input_sha256":inputs[coverage_key(j)][1],
                                   "child_sha256":digest(CHILD)} for j in jobs}}
        result={**basis,"coverage_sha256":digest(args.coverage),"authorization_sha256":digest(args.authorization)}
        if args.preflight_only:
            print(json.dumps({"status":"STATIC_PREFLIGHT_PASS_LIVE_RUNTIME_PENDING","benchmark_started":False,
                              "jobs":len(jobs),"binding":result},sort_keys=True))
            return
        with (Path(runtime["lease_dir"])/"live-matrix.lock").open("a") as lease:
            fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
            verify_live_runtime(runtime,lock,read(PLAN/"plan.json"))
            execute(args,jobs,inputs,result,gate,policy,reserve,budget)
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:
        print(json.dumps({"status":"PHASE_BLOCKED_OR_STOPPED","phase":args.phase,
                          "preflight_only":args.preflight_only,"reason":str(exc)}),file=sys.stderr)
        raise SystemExit(3) from exc


def prior_phase(phase, auth, basis, policy):
    default=policy["initial_active_run_budget_seconds"]
    if phase=="cost":
        return 0,default
    previous="cost" if phase=="scale_pilot" else "scale_pilot"
    root=Path(auth["previous_run"]).resolve(strict=True)
    receipt=root/"phase-receipt.json"
    require(digest(receipt)==auth["previous_receipt_sha256"],"previous phase receipt mismatch")
    row=read(receipt)
    expected_jobs=schedule(previous)
    require(row["status"]=="PASS" and row["binding"]["phase"]==previous
            and set(row["jobs"])=={j["job_id"] for j in expected_jobs},"previous phase is incomplete")
    for field in ("implementation","lock_sha256","runtime_sha256"):
        require(row["binding"][field]==basis[field],f"cross-phase identity mismatch: {field}")
    if phase=="scale_formal":
        require(row["binding"]["scale_manifest_sha256"]==basis["scale_manifest_sha256"],
                "formal inputs differ from pilot inputs")
    elapsed=0
    block_bytes={}
    peak_memory=0
    disk_free=math.inf
    for job in expected_jobs:
        job_id=job["job_id"]
        directory=root/job_id
        require(digest(directory/"seal.json")==row["jobs"][job_id],"previous job seal digest mismatch")
        input_sha=read(directory/"evidence/receipt.json")["input_sha256"]
        verify_seal(directory,row["binding"],job,input_sha,release_cache=False)
        elapsed+=read(directory/"exit.json")["wall_ns"]/1e9
        if phase=="scale_formal":
            samples=read(directory/"evidence/resources.json")
            peak_memory=max(peak_memory,*(x["memory_current"] for x in samples))
            disk_free=min(disk_free,*(x["disk_free"] for x in samples))
        condition=job["condition_id"]
        block_bytes[condition]=block_bytes.get(condition,0)+sum(v["bytes"] for v in read(directory/'seal.json')['files'].values())
        release_sealed_job(directory,root.parent,'previous_phase_verified')
    if phase=="scale_pilot":
        return 0,default
    multiplier=policy["disk_reserve_next_block_uncompressed_multiplier"]
    resource=read(Path(auth["resource_gate"]))
    require(digest(auth["resource_gate"])==auth["resource_gate_sha256"]
            and resource["status"]=="PASS" and resource["pilot_receipt_sha256"]==digest(receipt)
            and resource["job_ids"]==[j["job_id"] for j in schedule(phase)],
            "resource pilot gate does not bind the complete formal plan")
    memory_limit=int((cgroup_path()/"memory.max").read_text())
    reserve=max(block_bytes.values())*multiplier
    require(peak_memory < policy["memory_no_new_block_fraction"]*memory_limit
            and disk_free>=max(policy["min_disk_free_gib"]*2**30,reserve),
            "pilot exceeded preregistered resource limits")
    budget=resource["budget_seconds"]
    phase_exit=root.parent/'steps/scale_pilot/exit.json'
    require(digest(phase_exit)==resource['pilot_phase_exit_sha256'], 'pilot phase wall-time binding mismatch')
    phase_time=read(phase_exit)
    require(phase_time['code']==0 and phase_time['seconds']==resource['pilot_phase_wall_seconds']
            and phase_time['seconds']>=elapsed, 'pilot management time omitted or invalid')
    require(isinstance(budget,int) and budget>=phase_time['seconds']*PHASE_COUNTS[phase]/PHASE_COUNTS[previous],
            "resource budget below pilot extrapolation")
    return reserve,budget


if __name__=="__main__":
    main()
