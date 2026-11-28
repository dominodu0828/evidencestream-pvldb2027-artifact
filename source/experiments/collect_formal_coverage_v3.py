"""Collect boundary-exact, untimed coverage for one preregistered job phase."""
import argparse
import fcntl
import time
import sys
from pathlib import Path

from formal_runtime_v3 import digest, require, verify
from sealed_evidence_cache_v3 import release_sealed_job
from run_matrix_v3 import (CHILD, PHASE_COUNTS, PLAN, ROOT, coverage_index, coverage_key,
                           emit, manifest, preflight_binding, read, resource_preflight,
                           run_child, schedule, validate_job, verify_live_runtime)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--phase",choices=PHASE_COUNTS,required=True)
    for name in ("run-dir","lock","runtime"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--scale-manifest",type=Path)
    args=p.parse_args()
    args.run_dir=args.run_dir.resolve()
    require((args.phase=="cost")== (args.scale_manifest is None), "scale manifest required only for scale")
    scale=args.scale_manifest.resolve(strict=True) if args.scale_manifest else None
    lock=verify(read(args.lock))
    binding={"implementation":preflight_binding(),"lock_sha256":digest(args.lock),
             "runtime_sha256":digest(args.runtime),"phase":args.phase,
             "scale_manifest_sha256":digest(scale) if scale else None}
    plan=read(PLAN/"plan.json")
    names={v["condition_id"]:v["workload_id"] for v in plan["conditions"]}
    runtime=read(args.runtime)
    jobs=schedule(args.phase)
    policy=plan["resource_policy"]
    representatives={key:job for key,job in reversed([(coverage_key(j),j) for j in jobs])}
    index={"binding":binding,"entries":{},"scale_manifest":str(scale) if scale else None}
    with (Path(runtime["lease_dir"])/"live-matrix.lock").open("a") as lease:
        fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        verify_live_runtime(runtime,lock,plan)
        args.run_dir.mkdir()
        for key,job in representatives.items():
            name=names[job["condition_id"]]
            spec=read(scale)["workloads"][name] if scale else plan["workload_catalog"][name]
            path=((scale.parent if scale else ROOT)/spec["path"]).resolve(strict=True)
            require(digest(path)==spec["sha256"],f"input SHA mismatch: {name}")
            resource_preflight(policy,args.run_dir,0)
            directory=args.run_dir/job["job_id"]
            directory.mkdir()
            emit(directory/"job.json",job)
            command=[sys.executable,"-B",str(CHILD),str(directory/"job.json"),str(path),
                     str(args.runtime),str(directory/"evidence")]
            emit(directory/"command.json",command)
            start=time.monotonic_ns()
            code=run_child(command,directory,int(job["timeout_seconds"]))
            emit(directory/"exit.json",{"code":code,"wall_ns":time.monotonic_ns()-start})
            require(code==0,f"coverage child failed {code}: {directory}")
            validate_job(directory,job,spec["sha256"],coverage=True)
            emit(directory/"seal.json",{"binding":binding,"files":manifest(directory)})
            release_sealed_job(directory,args.run_dir.parent,'coverage_job_sealed')
            index["entries"][key]={"job":job,"directory":str(directory),"input":str(path),
                                   "input_sha256":spec["sha256"],"seal_sha256":digest(directory/"seal.json")}
        emit(args.run_dir/"coverage-index.json",index)
        coverage_index(args.run_dir/"coverage-index.json",jobs,binding)


if __name__=="__main__":
    main()
