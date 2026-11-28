"""One gated BENCH_PROTOCOL_V2 repetition with complete serialized read evidence."""
import argparse
import ctypes
import datetime
import hashlib
import json
import math
import pathlib
import sqlite3
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / '.deps')]
from engines import B0, B1, Candidate

METHODS = {'B0_full_sql': B0, 'B1_indexed_partition': B1, 'C_delta': Candidate}
B2_METHOD = 'B2_feldera'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def percentile_ns(values, percentile):
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered) / 100) - 1))
    return ordered[index] / 1e6


def os_peak_working_set():
    try:
        import ctypes.wintypes

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong),
                        ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                        ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return int(counters.PeakWorkingSetSize)
    except Exception:
        pass
    return None


def persistence_bytes(db):
    return {suffix: (pathlib.Path(str(db) + suffix).stat().st_size
                     if pathlib.Path(str(db) + suffix).exists() else 0)
            for suffix in ('', '-wal', '-shm')}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('workload')
    parser.add_argument('method', choices=[*METHODS, B2_METHOD])
    parser.add_argument('warmup', type=int)
    parser.add_argument('repeat', type=int)
    parser.add_argument('read_every', type=int)
    parser.add_argument('db')
    parser.add_argument('out')
    parser.add_argument('coverage_manifest')
    parser.add_argument('--runtime-binding', type=pathlib.Path)
    args = parser.parse_args()
    use_b2 = args.method == B2_METHOD
    if use_b2 and args.runtime_binding is None:
        parser.error('a bound optimized executable is required for B2')
    if use_b2:
        from b2_runtime import ProcessAccounting, checked_binding
        from feldera_adapter import FelderaAdapter
        engine_class = FelderaAdapter
    else:
        engine_class = METHODS[args.method]
    if args.read_every <= 0:
        raise ValueError('read_every must be positive')

    workload_path = pathlib.Path(args.workload).resolve()
    coverage_path = pathlib.Path(args.coverage_manifest).resolve()
    coverage = json.loads(coverage_path.read_text(encoding='utf-8'))
    scenario = workload_path.stem
    if coverage['status'] != 'PASSED':
        raise RuntimeError('coverage manifest has not passed')
    if coverage.get('manifest_version') != 2:
        raise RuntimeError(
            'coverage manifest must be version 2 (with per-method evidence hashes and byte '
            'counts); v1 coverage is not accepted for timed runs')
    binding = accounting = None
    if use_b2:
        binding, binding_sha = checked_binding(args.runtime_binding)
        if coverage.get('b2')!='PASSED' or coverage.get('runtime_binding')!=binding or coverage.get('runtime_binding_sha256')!=binding_sha:
            raise RuntimeError('exact coverage for the configured optimized executable is missing')
        accounting = ProcessAccounting(binding)
    scenario_coverage = coverage['scenarios'][scenario]
    method_coverage = scenario_coverage['methods'][args.method]
    if method_coverage['status'] != 'PASSED':
        raise RuntimeError('method lacks exact-input correctness coverage')
    REQUIRED = ('output_evidence', 'output_evidence_sha256', 'output_evidence_bytes',
                'oracle_evidence', 'oracle_evidence_sha256', 'oracle_evidence_bytes')
    for field in REQUIRED:
        if field not in method_coverage:
            raise RuntimeError(f'coverage v2 missing required field {field} for {args.method}')
    input_bytes = workload_path.read_bytes()
    if sha256_bytes(input_bytes) != scenario_coverage['input_file_sha256']:
        raise RuntimeError('workload bytes differ from verified input')
    source_paths = ['src/engines.py','src/truth_v1.sql']
    if use_b2:
        source_paths.extend(('src/feldera_adapter.py','src/feldera_program.sql','experiments/b2_runtime.py'))
    for relative in source_paths:
        if sha256_bytes((ROOT / relative).read_bytes()) != coverage['sources'][relative]:
            raise RuntimeError(f'implementation hash mismatch: {relative}')
    if sha256_bytes((ROOT / 'SEMANTICS_V1.md').read_bytes()) != coverage['semantics_sha256']:
        raise RuntimeError('semantics hash mismatch')

    workload = json.loads(input_bytes)
    for label in ('output', 'oracle'):
        path = coverage_path.parent / method_coverage[f'{label}_evidence']
        data = path.read_bytes()
        if sha256_bytes(data) != method_coverage[f'{label}_evidence_sha256']:
            raise RuntimeError(f'{label} evidence file hash mismatch')
        if len(data) != method_coverage[f'{label}_evidence_bytes']:
            raise RuntimeError(f'{label} evidence byte count mismatch')
    oracle_path = coverage_path.parent / method_coverage['oracle_evidence']
    oracle = {}
    with oracle_path.open(encoding='utf-8') as f:
        for line in f:
            record = json.loads(line)
            oracle[record['arrival_index']] = canonical(record['output']).encode('utf-8')

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    db_path = pathlib.Path(args.db)
    if db_path.exists():
        raise FileExistsError(f'database already exists: {db_path}')

    ns = time.perf_counter_ns
    phases = ('startup','setup','stream','evidence','shutdown','recovery','recovery_evidence','recovery_shutdown')
    phase = 'startup'
    phase_peaks = dict.fromkeys(phases,0)
    component_peaks = {name: {key: {'rss':0,'threads':0} for key in ('manager','pipeline','postgres')}
                       for name in phases} if use_b2 else None
    component_baseline = accounting.sample() if use_b2 else None
    sample_errors = []
    stop = threading.Event()
    sampler = None
    have_psutil = False
    try:
        import psutil
        process = psutil.Process()

        def sample():
            while not stop.is_set():
                try:
                    current = phase
                    rss = process.memory_info().rss
                    phase_peaks[current] = max(phase_peaks[current],rss)
                    if accounting:
                        for key, values in accounting.sample().items():
                            peak = component_peaks[current][key]
                            for metric,value in values.items():
                                peak[metric] = max(peak[metric],value)
                except Exception as error:
                    sample_errors.append(str(error))
                    stop.set()
                stop.wait(0.01)

        sampler = threading.Thread(target=sample,daemon=True)
        sampler.start()
        have_psutil = True
    except ImportError:
        if use_b2:
            raise

    lifecycle_start = ns()
    phase = 'setup'
    setup_start = ns()
    engine_config = (workload['universe'], workload['queries'])
    engine = engine_class(db_path, *engine_config)
    setup_ns = ns() - setup_start
    barrier_setup = dict(engine.barrier_totals) if use_b2 else None
    generation = engine.generation if use_b2 else None
    if use_b2:
        assert engine.db.execute('PRAGMA journal_mode').fetchone()[0]=='wal'
        assert engine.db.execute('PRAGMA synchronous').fetchone()[0]==2

    updates = []
    reads = []
    samples = []
    scheduled_outputs = []
    final_payload = None
    last_read_arrival = 0
    phase = 'stream'
    stream_start = ns()
    for arrival, event in enumerate(workload['events'], 1):
        started = ns()
        accepted = engine.update(event)
        elapsed = ns() - started
        if accepted is not True:
            raise RuntimeError(f'benchmark input was not newly accepted at arrival {arrival}')
        updates.append(elapsed)
        sample_record = {'kind':'update','arrival_index':arrival,'event_id':event['event_id'],'elapsed_ns':elapsed}
        if use_b2:
            if engine.last_barrier is None:
                raise RuntimeError('accepted event has no barrier timing')
            sample_record['barrier'] = engine.last_barrier
        samples.append(sample_record)
        if arrival % args.read_every == 0:
            started = ns()
            output = engine.read()
            payload = canonical(output).encode('utf-8')
            elapsed = ns() - started
            reads.append(elapsed)
            scheduled_outputs.append((arrival, payload))
            samples.append({'kind': 'read', 'arrival_index': arrival, 'elapsed_ns': elapsed,
                            'output_bytes': len(payload), 'output_sha256': sha256_bytes(payload)})
            final_payload = payload
            last_read_arrival = arrival
    if last_read_arrival != len(workload['events']):
        started = ns()
        output = engine.read()
        final_payload = canonical(output).encode('utf-8')
        elapsed = ns() - started
        reads.append(elapsed)
        last_read_arrival = len(workload['events'])
        scheduled_outputs.append((last_read_arrival, final_payload))
        samples.append({'kind': 'read', 'arrival_index': last_read_arrival, 'elapsed_ns': elapsed,
                        'output_bytes': len(final_payload), 'output_sha256': sha256_bytes(final_payload)})
    stream_ns = ns() - stream_start

    phase = 'evidence'
    with (out_path.parent / 'timing_samples.jsonl').open('w', encoding='utf-8') as f:
        for sample_record in samples:
            f.write(canonical(sample_record) + '\n')
    scheduled_output_ok = True
    with (out_path.parent / 'outputs.jsonl').open('w', encoding='utf-8') as f:
        for arrival, payload in scheduled_outputs:
            matches = arrival in oracle and payload == oracle[arrival]
            scheduled_output_ok = scheduled_output_ok and matches
            f.write(canonical({'arrival_index': arrival, 'output': json.loads(payload),
                               'output_sha256': sha256_bytes(payload), 'oracle_match': matches}) + '\n')
    final_oracle_ok = (last_read_arrival in oracle and final_payload == oracle[last_read_arrival]
                       and sha256_bytes(final_payload) == method_coverage['final_output_sha256'])
    db_wal = persistence_bytes(db_path)
    online_process = accounting.prove_active() if use_b2 else None
    derived_online = accounting.storage_bytes() if use_b2 else None
    barrier_stream = {k:v-barrier_setup[k] for k,v in engine.barrier_totals.items()} if use_b2 else None

    phase = 'shutdown'
    started = ns()
    engine.close()
    shutdown_ns = ns() - started
    closed_bytes = persistence_bytes(db_path)
    derived_closed = accounting.storage_bytes() if use_b2 else None

    phase = 'recovery'
    started = ns()
    recovered = engine_class(db_path,*engine_config) if use_b2 else engine_class(db_path)
    recovered_payload = canonical(recovered.read()).encode('utf-8')
    recovery_ns = ns() - started
    recovery_output_ok = recovered_payload == final_payload
    phase = 'recovery_evidence'
    recovery_process = accounting.prove_active() if use_b2 else None
    derived_recovered = accounting.storage_bytes() if use_b2 else None
    barrier_recovery = dict(recovered.barrier_totals) if use_b2 else None
    if use_b2 and recovered.generation != generation+1:
        raise RuntimeError('recovery did not use a new generation')
    phase = 'recovery_shutdown'
    started = ns()
    recovered.close()
    recovery_shutdown_ns = ns() - started
    lifecycle_ns = ns() - lifecycle_start
    stop.set()
    if sampler:
        sampler.join()
    if sample_errors:
        raise RuntimeError(f'RSS sampling failed: {sample_errors[0]}')
    (out_path.parent/'recovery_output.json').write_text(recovered_payload.decode()+'\n',encoding='utf-8')
    if use_b2:
        with sqlite3.connect(db_path) as sql:
            ack_counts = sql.execute(
                "SELECT d.generation, count(*) FROM deliveries d JOIN accepted_events a USING(seq) "
                "WHERE d.state='derived_visible' AND d.step>0 AND d.token IS NOT NULL "
                "AND a.durable_log_ack_ns>0 AND a.durable_log_ack_ns<=d.input_accept_ack_ns "
                "AND d.input_accept_ack_ns<=d.derived_visible_ack_ns GROUP BY d.generation ORDER BY d.generation"
            ).fetchall()
        assert ack_counts==[(generation,len(workload['events'])),(generation+1,len(workload['events']))]
    else:
        ack_counts = None

    expected_reads = len(workload['events']) // args.read_every
    if len(workload['events']) % args.read_every:
        expected_reads += 1
    status = 'PASSED' if (scheduled_output_ok and final_oracle_ok and recovery_output_ok
                          and len(reads)==expected_reads) else 'FAILED'
    metrics = {
        'status': status,
        'protocol': 'BENCH_PROTOCOL_V2',
        'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'workload': scenario,
        'method': args.method,
        'warmup': args.warmup,
        'repeat': args.repeat,
        'read_every': args.read_every,
        'events': len(workload['events']),
        'reads': len(reads),
        'expected_reads': expected_reads,
        'last_read_arrival': last_read_arrival,
        'output_bytes': len(final_payload),
        'output_bytes_total': sum(len(payload) for _, payload in scheduled_outputs),
        'setup_ms': setup_ns / 1e6,
        'stream_e2e_ms': stream_ns / 1e6,
        'update_p50_ms': percentile_ns(updates, 50),
        'update_p95_ms': percentile_ns(updates, 95),
        'update_p99_ms': percentile_ns(updates, 99),
        'read_p50_ms': percentile_ns(reads, 50),
        'read_p95_ms': percentile_ns(reads, 95),
        'read_p99_ms': percentile_ns(reads, 99),
        'update_total_ms': sum(updates) / 1e6,
        'read_total_ms': sum(reads) / 1e6,
        'stream_unallocated_ms': (stream_ns - sum(updates) - sum(reads)) / 1e6,
        'shutdown_ms': shutdown_ns / 1e6,
        'recovery_ms': recovery_ns / 1e6,
        'recovery_shutdown_ms': recovery_shutdown_ns / 1e6,
        'lifecycle_total_ms': lifecycle_ns / 1e6,
        'scheduled_output_ok': scheduled_output_ok,
        'final_oracle_ok': final_oracle_ok,
        'recovery_output_ok': recovery_output_ok,
        'db_bytes_wal_included': sum(db_wal.values()),
        'db_file_bytes_by_suffix': db_wal,
        'db_bytes_closed': sum(closed_bytes.values()),
        'closed_file_bytes_by_suffix': closed_bytes,
        'phase_sampled_peak_rss_bytes': phase_peaks,
        'client_peak_rss_bytes': max(phase_peaks.values()) if have_psutil else None,
        'component_phase_sampled_peak_rss_and_threads': component_peaks,
        'component_idle_baseline_rss_and_threads': component_baseline,
        'pipeline_peak_rss_bytes': max(row['pipeline']['rss'] for row in component_peaks.values()) if use_b2 else None,
        'manager_peak_rss_bytes': max(row['manager']['rss'] for row in component_peaks.values()) if use_b2 else None,
        'postgres_peak_rss_bytes': max(row['postgres']['rss'] for row in component_peaks.values()) if use_b2 else None,
        'rss_requested_sampling_seconds': 0.01,
        'engine_version': binding['pipeline']['platform_version'] if use_b2 else 'sqlite '+sqlite3.sqlite_version,
        'pipeline_workers': binding['pipeline']['runtime_config']['workers'] if use_b2 else None,
        'manager_http_workers': binding['http_workers'] if use_b2 else None,
        'pipeline_binary_sha256': binding['pipeline_executable_sha256'] if use_b2 else None,
        'compilation_profile': binding['pipeline']['program_config']['profile'] if use_b2 else None,
        'runtime_binding_sha256': binding_sha if use_b2 else None,
        'online_pipeline_process':online_process,
        'recovery_pipeline_process':recovery_process,
        'derived_storage_allocated_bytes':derived_online['allocated_bytes'] if use_b2 else None,
        'derived_storage_by_phase':{'online':derived_online,'closed':derived_closed,'recovered':derived_recovered}
            if use_b2 else None,
        'completion_poll_seconds':binding['completion_poll_seconds'] if use_b2 else None,
        'completion_queries':barrier_stream['queries'] if use_b2 else None,
        'completion_sleeps':barrier_stream['sleeps'] if use_b2 else None,
        'completion_sleep_ms':barrier_stream['sleep_ns']/1e6 if use_b2 else None,
        'completion_wait_ms':barrier_stream['wait_ns']/1e6 if use_b2 else None,
        'completion_by_phase':{'setup':barrier_setup,'stream':barrier_stream,'recovery':barrier_recovery}
            if use_b2 else None,
        'b2_triple_ack_counts_by_generation':ack_counts,
        'b2_ack_database_sha256':sha256_bytes(db_path.read_bytes()) if use_b2 else None,
        'have_psutil': have_psutil,
        'os_peak_working_set_bytes': os_peak_working_set(),
        'sqlite_version': __import__('sqlite3').sqlite_version,
        'input_sha256': scenario_coverage['input_file_sha256'],
        'event_sequence_sha256': scenario_coverage['event_sequence_sha256'],
        'config_sha256': scenario_coverage['query_config_sha256'],
        'semantics_sha256': coverage['semantics_sha256'],
        'implementation_sha256': coverage['implementation_sha256'],
        'coverage_manifest': str(coverage_path),
        'coverage_manifest_sha256': sha256_bytes(coverage_path.read_bytes()),
    }
    out_path.write_text(json.dumps(metrics, indent=2), encoding='utf-8')
    if status != 'PASSED' or len(reads) != expected_reads:
        raise RuntimeError(f'benchmark acceptance failed; see {out_path}')
    print(json.dumps({'ok': True, 'out': str(out_path)}))


if __name__ == '__main__':
    main()
