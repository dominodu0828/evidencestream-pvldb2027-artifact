"""Real Linux cache diagnostic, not an engine or benchmark acceptance run."""
import hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'experiments')]
from sealed_evidence_cache_v3 import release_sealed_job,resource_snapshot
from runtime_resources_v3 import cgroup_path,require_finite_limits

def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def main():
    root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=False)
    group=cgroup_path();cores,memory=require_finite_limits(group)
    assert cores==4 and memory==16*2**30
    assert 'evidencestream-cache-probe-' in group.name
    assert (group/'memory.swap.max').read_text().strip()=='0'
    runtime={'pid':os.getpid(),'cgroup':str(group),
             'proc_self_cgroup':Path('/proc/self/cgroup').read_text(),
             'controls':{name:(group/name).read_text() for name in ('cpu.max','memory.max','memory.swap.max','cpuset.cpus.effective')}}
    rows=[];block=os.urandom(1024*1024)
    for index in range(4):
        job=root/'diagnostic'/str(index);(job/'evidence').mkdir(parents=True)
        payload=job/'evidence/payload.bin'
        with payload.open('xb') as out:
            for _ in range(128):out.write(block)
            out.flush();os.fsync(out.fileno())
        (job/'exit.json').write_text('{"code":0}')
        (job/'evidence/receipt.json').write_text('{"status":"PASS","scope":"CACHE_DIAGNOSTIC_ONLY"}')
        files={p.relative_to(job).as_posix():{'bytes':p.stat().st_size,'sha256':digest(p)}
               for p in job.rglob('*') if p.is_file()}
        (job/'seal.json').write_text(json.dumps({'binding':{'scope':'CACHE_DIAGNOSTIC_ONLY'},'files':files}))
        first=release_sealed_job(job,root,'real_linux_diagnostic')
        assert all(digest(job/name)==value['sha256'] for name,value in files.items())
        second=release_sealed_job(job,root,'post_integrity_check_diagnostic')
        before=int(first['before']['memory.current']);after=int(first['after']['memory.current'])
        reduction=before-after
        assert reduction>=96*2**20,('insufficient actual reclamation',before,after)
        row={'iteration':index,'payload_bytes':payload.stat().st_size,'before_bytes':before,
             'after_bytes':after,'reclaimed_bytes':reduction,'post_hash_bytes':int(second['after']['memory.current'])}
        rows.append(row);print(json.dumps(row),flush=True)
    assert max(r['post_hash_bytes'] for r in rows)-min(r['post_hash_bytes'] for r in rows)<64*2**20
    result={'status':'PASS','scope':'REAL_LINUX_CACHE_DIAGNOSTIC_NOT_BENCHMARK','iterations':rows,
            'runtime':runtime,'final_resource_snapshot':resource_snapshot()}
    (root/'receipt.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({'status':'PASS','receipt':str(root/'receipt.json')}),flush=True)

if __name__=='__main__':main()
