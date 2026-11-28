"""Bind a native Feldera executable and account for task-owned B2 processes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import ProxyHandler, build_opener

PIPELINE = 'evidencestream_b2_native_optimized'
ROOT = Path(__file__).resolve().parents[1]
CGROUP = Path('/sys/fs/cgroup')
IDENTITY_FIELDS = ('id', 'name', 'platform_version', 'program_version', 'program_config', 'runtime_config')


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def resource_config():
    return {key: (CGROUP/key).read_text().strip() for key in ('cpu.max', 'memory.max', 'cpuset.cpus.effective')} | {
        'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
        'client_cpu_affinity': sorted(os.sched_getaffinity(0)),
    }


def pipeline_status(base_url, name):
    url = urlsplit(base_url)
    if url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port:
        raise ValueError('native benchmark requires its task-owned IPv4 loopback API')
    opener = build_opener(ProxyHandler({}))
    with opener.open(base_url.rstrip('/')+'/v0/pipelines/'+quote(name,safe=''), timeout=10) as response:
        return json.load(response)


def live_controls(native):
    import psutil

    exe = native/'pipeline-manager'
    managers = []
    for proc in psutil.process_iter(['exe']):
        if proc.info['exe'] == str(exe) and proc.is_running():
            managers.append(proc)
    if len(managers) != 1:
        raise RuntimeError(f'expected exactly one task-owned manager at {exe}')
    manager = managers[0]
    args = manager.cmdline()
    control_workers = manager.environ().get('FELDERA_HTTP_WORKERS', '4')
    if '--http-workers' in args:
        control_workers = args[args.index('--http-workers')+1]
    for flag, value in (('--bind-address','127.0.0.1'),('--runner-working-directory',str(native/'runner')),
                        ('--pg-embed-working-directory',str(native/'pg'))):
        if flag not in args or args[args.index(flag)+1] != value:
            raise RuntimeError(f'unexpected native manager flag {flag}')
    pid_file = (native/'pg/postmaster.pid').read_text().splitlines()
    postgres = psutil.Process(int(pid_file[0]))
    if pid_file[1] != str(native/'pg') or str(native/'pg') not in postgres.cmdline():
        raise RuntimeError('embedded PostgreSQL identity differs from the task data directory')
    return manager, postgres, control_workers


def capture_binding(native, base_url):
    state = pipeline_status(base_url,PIPELINE)
    if state['program_status']!='Success' or state['program_config']['profile']!='optimized':
        raise RuntimeError('optimized Feldera executable unavailable')
    if state['runtime_config']['workers']!=1 or state['runtime_config']['hosts']!=1:
        raise RuntimeError('expected one dataflow worker and one host')
    if state['runtime_config']['fault_tolerance']['model']!='none':
        raise RuntimeError('expected SQLite D1 and full replay recovery')
    sql = (ROOT/'src/feldera_program.sql').read_bytes()
    if state['program_code'].encode() != sql:
        raise RuntimeError('live SQL differs from the project SQL')
    prefix = f"pipeline_{state['id']}_v{state['program_version']}_sc_"
    paths=list((native/'compiler/rust-compilation/pipeline-binaries').glob(prefix+'*'))
    if len(paths)!=1:
        raise RuntimeError('compiled executable identity is ambiguous')
    binary = paths[0]
    sha = file_hash(binary)
    if not binary.name.endswith('_ic_'+sha):
        raise RuntimeError('compiled executable integrity checksum mismatch')
    manager, _, control_workers = live_controls(native)
    poll_seconds = float(os.environ.get('FELDERA_COMPLETION_POLL_SECONDS','0.01'))
    if not 0 < poll_seconds <= 1:
        raise RuntimeError('invalid completion poll interval')
    return {
        'pipeline': {key:state[key] for key in IDENTITY_FIELDS},
        'base_url':base_url, 'native_root':str(native),
        'runtime_mode':'official_release_native_local_pipeline_build',
        'resources':resource_config(), 'http_workers':control_workers,
        'manager_cpu_affinity':manager.cpu_affinity(),
        'sql_sha256':hashlib.sha256(sql).hexdigest(),
        'adapter_sha256':file_hash(ROOT/'src/feldera_adapter.py'),
        'runner_helper_sha256':file_hash(__file__),
        'manager_sha256':file_hash(native/'pipeline-manager'),
        'pipeline_executable_sha256':sha,
        'pipeline_executable':str(binary),
        'timing_boundary':'manager and compilation pre-staged; per-repetition pipeline start and SQLite setup timed',
        'durability':'D1_SQLite_WAL_FULL',
        'completion_poll_seconds':poll_seconds,
    }


def checked_binding(path):
    raw=Path(path).read_bytes()
    expected=json.loads(raw)
    actual=capture_binding(Path(expected['native_root']),expected['base_url'])
    if actual != expected:
        raise RuntimeError('running Feldera binary, platform or runtime configuration differs from the binding')
    for key, value in (('FELDERA_PIPELINE',PIPELINE),('FELDERA_BASE_URL',expected['base_url'])):
        if os.environ.get(key)!=value:
            raise RuntimeError(f'{key} differs from the binding')
    if pipeline_status(expected['base_url'],PIPELINE)['deployment_status']!='Stopped':
        raise RuntimeError('dedicated benchmark pipeline must be stopped before setup')
    return expected, hashlib.sha256(raw).hexdigest()


class ProcessAccounting:
    """Sample RSS components independently during the existing repetition phases."""

    def __init__(self, binding):
        native = Path(binding['native_root'])
        self.manager, self.postgres, _ = live_controls(native)
        pipeline=binding['pipeline']
        self.workspace=native/'runner'/f"pipeline-{pipeline['id']}"
        self.executable=self.workspace/f"program_{pipeline['id']}_v{pipeline['program_version']}"
        self.expected_hash=binding['pipeline_executable_sha256']
        self.pipeline=None

    def pipeline_process(self):
        import psutil

        try:
            if self.pipeline is not None and self.pipeline.is_running() and self.pipeline.status()!=psutil.STATUS_ZOMBIE:
                return self.pipeline
        except psutil.NoSuchProcess:
            pass
        self.pipeline=None
        for child in self.manager.children():
            try:
                if child.exe()==str(self.executable):
                    self.pipeline=child
                    return child
            except psutil.NoSuchProcess:
                continue
        return None

    def sample(self):
        import psutil

        def usage(proc):
            try:
                return {'rss':proc.memory_info().rss,'threads':proc.num_threads()}
            except psutil.NoSuchProcess:
                return {'rss':0,'threads':0}

        pipeline=self.pipeline_process()
        pg_procs=[usage(p) for p in [self.postgres,*self.postgres.children()]]
        return {
            'manager':usage(self.manager),
            'pipeline':usage(pipeline) if pipeline else {'rss':0,'threads':0},
            'postgres':{k:sum(row[k] for row in pg_procs) for k in ('rss','threads')},
        }

    def prove_active(self):
        pipeline = self.pipeline_process()
        if pipeline is None:
            raise RuntimeError('B2 pipeline process unavailable')
        sha=file_hash(Path('/proc')/str(pipeline.pid)/'exe')
        if sha!=self.expected_hash:
            raise RuntimeError('deployed executable differs from the bound compiled executable')
        return {'pid':pipeline.pid,'executable_sha256':sha,
                'threads':pipeline.num_threads(),'affinity':pipeline.cpu_affinity()}

    def storage_bytes(self):
        storage=self.workspace/'storage'
        logical=allocated=0
        for root, _, names in os.walk(storage):
            for name in names:
                file=Path(root)/name
                if file.is_file() and not file.is_symlink():
                    stat=file.stat()
                    logical+=stat.st_size
                    allocated+=stat.st_blocks*512
        return {'path':str(storage),'apparent_bytes':logical,'allocated_bytes':allocated}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--native-root',type=Path,required=True)
    parser.add_argument('--base-url',default='http://127.0.0.1:18080')
    args=parser.parse_args()
    print(json.dumps(capture_binding(args.native_root.resolve(),args.base_url),indent=2,sort_keys=True))
